# 06. Time Bucket 設計

## `get_time_bucket()` 在做什麼

實作本質就一行：

```python
def get_time_bucket(scheduled_at: datetime) -> str:
    return scheduled_at.strftime("%Y%m%d%H")
```

例如 `datetime(2026, 5, 22, 14, 37, 0)` → `"2026052214"`。

**但這個 TODO 真正在考的是「為什麼要做這件事」 — 它是資料庫 partition key 的設計。**

## 為什麼要 time bucket：不是「range vs equality」這麼簡單

直覺說「equality 比 range scan 快」**方向對，但不完全是這樣**。實際上是：

> **「先做 equality 縮小範圍，再在範圍內做 range scan」** vs 「直接在整張表做 range scan」

### 沒有 time bucket（純 `scheduled_at` 索引）

```sql
SELECT * FROM jobs WHERE scheduled_at <= NOW() AND status = 'pending';
```

```
B-tree index on scheduled_at:
┌─────────────────────────────────────────────────────────────┐
│ 2024-01... → 2024-02... → ... → 2026-05-22 14:37  ← 起點    │
│                                                              │
│ DB 從「最小的 scheduled_at」開始，往前掃直到 NOW()           │
│ 這個範圍裡包含**所有歷史 jobs**（已完成的、已取消的、過期的）  │
│                                                              │
│ → 對每一筆再用 status 過濾 → 大部分被丟掉                    │
└─────────────────────────────────────────────────────────────┘
```

問題不是 range scan 本身慢 — B-tree range scan 其實很快。問題是**範圍太大**：歷史上累積的所有 job 都落在 `scheduled_at <= NOW()` 這個區間裡。

### 有 time bucket（複合條件）

```sql
SELECT * FROM jobs
WHERE time_bucket = '2026052214'   -- equality, 先縮範圍
  AND scheduled_at <= NOW()         -- range, 但只在這桶內
  AND status = 'pending';
```

```
Index on (time_bucket, scheduled_at):
┌─────────────────────────────────────────────────────────────┐
│ time_bucket = '2026052214'  ← 直接跳到這一桶                 │
│   ├─ scheduled_at = 14:00:05                                 │
│   ├─ scheduled_at = 14:12:30                                 │
│   ├─ scheduled_at = 14:30:00  ← 在這桶內做 range scan        │
│   └─ scheduled_at = 14:55:42                                 │
│                                                              │
│ 其他桶 ('2026052213'、'2026052215'、...) 完全不碰            │
└─────────────────────────────────────────────────────────────┘
```

**重點：不是「range 變 equality」，而是「先用 equality 把候選集從幾百萬縮到幾十，再 range scan」**。Range scan 還在做，只是規模小了好幾個數量級。

## Time bucket 真正的價值（更大規模 / 分散式環境）

只是「索引讓 range scan 變快」的話，加個 `(status, scheduled_at)` 複合索引也能解決，對中小規模其實夠用。

**Time bucket 真正的價值是：**


| 場景                                   | 沒 bucket                                      | 有 bucket                          |
| ------------------------------------ | --------------------------------------------- | --------------------------------- |
| **物理分區**（Postgres / MySQL partition） | 不行 — 一張大表                                     | 每個 bucket 可變成獨立分區，DB 連檔案都不開       |
| **NoSQL（DynamoDB / Cassandra）**      | 沒有 partition key 就不能用                         | bucket 直接當 partition key          |
| **分散式：跨機器分片**                        | 沒有 sharding key                               | bucket 決定資料落在哪台機器                 |
| **舊資料清理**                            | `DELETE WHERE scheduled_at < ...`（慢、要 vacuum） | `DROP PARTITION '2025010100'`（瞬間） |
| **熱資料快取**                            | 整張表都可能要 cache                                 | 只快取「現在這桶 + 下一桶」                   |


## 字串格式的踩坑

`"%Y%m%d%H"` 是好的（字典序 = 時間序）。

但寫成 `"%H%Y%m%d"` 就壞了 — `"142026052"` 排序起來會錯亂。

**字串格式必須讓「字典排序 = 時間排序」**，這樣未來要做範圍查詢（`time_bucket BETWEEN x AND y`）才會正確。

## `get_time_bucket()` 的角色

它是**寫入時的「歸檔工具」+ 查詢時的「索引鍵」**。

兩邊都會呼叫它：

- `task.create` 寫 DB 時，算出 bucket 一起存進去
- `find_due_jobs()` 查 DB 時，算出當前 bucket 來定址

兩邊用同一個函式，保證算出來的字串能對得起來。

## 接下 `find_due_jobs()` 怎麼寫

理解了 bucket 之後就很自然：

```python
def find_due_jobs(current_time, db):
    bucket = get_time_bucket(current_time)          # 算出「現在這桶」
    return db.query(Job).filter(
        Job.time_bucket == bucket,                  # 只看這桶
        Job.scheduled_at <= current_time,           # 真的到期了
        Job.status == "pending",                    # 還沒被處理
    ).all()
```

## 一句話總結

> `**scheduled_at` 是「精確時間」，適合算邏輯；`time_bucket` 是「時間的郵遞區號」，適合定址。**
>
> Watcher 不需要每次都翻全國地圖找信，它知道「現在這封信一定在 14 點這個區」— 直接去那個區的郵箱拿就好。

`get_time_bucket()` 看似只是 strftime 一行，**但它定義了整個 watcher 查詢的形狀** — 這就是為什麼 hint 把它叫做 "Design decision"。