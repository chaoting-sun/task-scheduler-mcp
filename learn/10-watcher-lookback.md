# 10. Watcher 的 Look-back：Time Bucket 的執行陷阱

承 [06-time-bucket.md](06-time-bucket.md)。Bucket 概念本身沒問題，但 watcher **怎麼用** bucket 去查 DB 有個微妙的陷阱 — 實際跑起來才會發現。

## 症狀

照 PROMPT.md 的測試步驟建立 task：

```
task.create(description="...", scheduled_at="2025-01-01T00:00:00")
```

PROMPT.md 註解寫「past time so watcher picks it up immediately」— 但實際上 task **永遠停在 `pending`**，watcher 不會撿。

## 原因：Bucket Mismatch

對照 `get_time_bucket()` 和 `find_due_jobs()`：

```python
# task.create 時：用 task 的 scheduled_at 算 bucket
def handle_create_task(db, *, description, scheduled_at):
    dt = datetime.fromisoformat(scheduled_at)  # 2025-01-01 00:00:00
    job = Job(time_bucket=get_time_bucket(dt))  # "2025010100"
    ...

# watcher 跑的時候：用「現在」算 bucket
def find_due_jobs(current_time, db):
    bucket = get_time_bucket(current_time)      # "2026052214" (現在這小時)
    return db.query(Job).filter(
        Job.time_bucket == bucket,              # ← 只查現在這桶
        Job.scheduled_at <= current_time,
        Job.status == "pending",
    ).all()
```

兩邊算出來的 bucket 對不上：

|                      | bucket                         |
| -------------------- | ------------------------------ |
| Task 落在 DB 的位置  | `"2025010100"`（一年多前的桶） |
| Watcher 現在掃的位置 | `"2026052214"`（現在這桶）     |

**Watcher 從來沒打開過 task 在的那一桶**，即使 `scheduled_at <= now` 完全成立，task 還是看不到。

## 快速診斷

進 DB 看實際 bucket：

```bash
cd scaffold
sqlite3 scheduler.db "SELECT id, status, scheduled_at, time_bucket FROM jobs;"
```

對照當前 UTC bucket：

```bash
python -c "from datetime import datetime, UTC; print(datetime.now(UTC).strftime('%Y%m%d%H'))"
```

兩個 bucket 不同 → 確認是 mismatch。

## 三種解法

### A. 重測：用「當前小時內」的時間（最快驗證鏈路）

```
# 假設現在 UTC 是 2026-05-22 14:37
scheduled_at = "2026-05-22T14:30:00"
```

bucket 算出來 `"2026052214"`，跟 watcher 現在找的桶一致 → 10 秒內被撿走。

**用途**：確認你的 router + handler + watcher + worker 全鏈路是通的。

### B. 修 `find_due_jobs()` 同時掃「現在這桶 + 過去 N 桶」

Production 常見作法（防止 watcher 掛掉重啟後漏跑舊 job）：

```python
from datetime import timedelta

def find_due_jobs(current_time: datetime, db: Session) -> list[Job]:
    buckets = [
        get_time_bucket(current_time - timedelta(hours=h))
        for h in range(25)   # 現在 + 過去 24 小時
    ]
    return (
        db.query(Job)
        .filter(
            Job.time_bucket.in_(buckets),
            Job.scheduled_at <= current_time,
            Job.status == "pending",
        )
        .all()
    )
```

**Trade-off**：

- 視窗太短 → 漏 job
- 視窗太長 → 失去 partition 的效率優勢
- 通常根據「watcher 最長可能下線多久」+「業務上 job 最久能延遲多久」決定

### C. 上游擋掉「太遠的過去時間」

```python
def handle_create_task(db, *, description, scheduled_at):
    dt = datetime.fromisoformat(scheduled_at)
    if dt < _utcnow() - timedelta(hours=1):
        return {"error": "scheduled_at too far in the past"}
    ...
```

把問題挪到輸入驗證階段，watcher 維持「只看現在這桶」的單純邏輯。

## 為什麼這是個值得記住的教訓

這個陷阱濃縮了**任何 partition 設計都會遇到的問題**：

> **Partition 把資料切片變快，但你必須精確知道要查哪幾片。漏一片，整批資料就「不見了」**。

對照到其他系統：

| 系統                               | 同樣陷阱的長相                                                         |
| ---------------------------------- | ---------------------------------------------------------------------- |
| DynamoDB                           | 查資料一定要指定 partition key，沒指定就只能 Scan 整張表（很慢、很貴） |
| Kafka                              | Consumer 訂閱 partition 沒覆蓋完整 → 漏訊息                            |
| Postgres declarative partition     | Query 沒帶上 partition key → planner 退化成掃所有子表                  |
| 時序資料庫 (InfluxDB、TimescaleDB) | 查詢沒帶時間範圍 → 掃全表                                              |

**「Partition key 沒對齊」永遠是 partition 系統的第一類 bug。**

## 跟 Design Questions 的連結

PROMPT.md Design Question 1 問「Watcher vs Cron：為什麼要分開？」

這個陷阱揭示了**「掃描策略」本身就是一個獨立的設計問題**，跟「誰來執行 job」是兩件事：

- Cron 模式：時間到 → 直接執行該時間的 job（隱含假設：job 不會延誤）
- Watcher 模式：定期掃 → 找到該執行的 job → 派發

Watcher 的價值在於 **「可以容忍延遲、可以重試、可以批次處理」**，但前提是它的**掃描範圍要正確涵蓋所有可能的 job**。如果 watcher 只看「現在這桶」，就退化成了類似 cron 的脆弱性 — 一旦 watcher 下線過 1 小時，那段時間的 job 全部漏掉。

所以正確的 production watcher 通常會：

1. 看現在這桶（主要工作）
2. 加上一段 look-back 視窗（撿漏）
3. 處理完 job 後標記狀態，避免重複執行（idempotency）
4. 定期記錄 checkpoint，知道「掃到哪了」

這個 prototype 教的是骨架，這些 production 細節是進階題。

## 一句話總結

> **`get_time_bucket()` 在「寫入」和「查詢」兩邊都會用 — 兩邊算出來的 bucket 必須能對得起來，否則資料就像消失了**。
>
> Watcher 預設「只查現在這桶」是個合理但**狹隘**的起點，真實系統需要 look-back 視窗來容錯。
