# 07. Partition 深入討論

延伸自 [06. Time Bucket 設計](06-time-bucket.md)。前一篇講到「time bucket 真正的價值在於可以當 partition key」，但這個結論底下還壓著很多沒有展開的東西：partition 究竟是什麼？是 NoSQL 才有嗎？以分鐘為粒度的話會不會切出無數個 partition？舊資料堆積怎麼辦？這篇沿著這條線一路推下去。

## 先釐清「partition」這個字

直覺上「partition」聽起來是 NoSQL 的東西 — DynamoDB、Cassandra 一開口就是 partition key。但實際上 **Postgres 從 PG 10 開始就原生支援 partition**，而且非常成熟：

```sql
CREATE TABLE jobs (
    id BIGINT,
    scheduled_at TIMESTAMP,
    time_bucket TEXT,
    status TEXT
) PARTITION BY LIST (time_bucket);

CREATE TABLE jobs_2026052214 PARTITION OF jobs
    FOR VALUES IN ('2026052214');

SELECT * FROM jobs WHERE time_bucket = '2026052214';
-- → planner 自動只掃 jobs_2026052214 這張子表
```

支援三種策略：`PARTITION BY RANGE`、`LIST`、`HASH`。MySQL、Oracle、SQL Server 也都有。**這是 RDBMS 的標準功能，不是 NoSQL 專利。**

那為什麼會有「partition 是 NoSQL 的東西」這種感覺？因為**同一個字在兩個世界裡指的不是同一件事**：

- 在 SQL 世界，partition 是「把一張大表切成多個子表，但都在同一台機器上」 — 目的是讓 query planner 能 prune 掉不相關的子表，提升單機查詢效能。更精確的英文叫 *horizontal partitioning* 或 *table partitioning*。
- 在 NoSQL 世界，partition 是「把資料散到多台機器上」 — 目的是水平擴展、負載分散。更精確的英文叫 *sharding* 或 *distribution*。

簡單講：**SQL partition ≈ 把檔案櫃裡的文件分成幾個抽屜；NoSQL partition ≈ 把文件分散到不同辦公室。** 兩者層級不同。

```
SQL Partition（單機內的組織）
┌───────────────────────────────────┐
│  Postgres Server (一台機器)        │
│  ┌─────────┐ ┌─────────┐ ┌──────┐ │
│  │partition│ │partition│ │ ...  │ │
│  │   14    │ │   15    │ │      │ │
│  └─────────┘ └─────────┘ └──────┘ │
│  查詢進來 → planner 決定掃哪幾個    │
└───────────────────────────────────┘

NoSQL Partition（跨機器的分散）
┌─────────┐  ┌─────────┐  ┌─────────┐  ┌─────────┐
│ Node 1  │  │ Node 2  │  │ Node 3  │  │ Node 4  │
│  hash   │  │  hash   │  │  hash   │  │  hash   │
│  0-25%  │  │  25-50% │  │  50-75% │  │  75-100%│
└─────────┘  └─────────┘  └─────────┘  └─────────┘
       ▲          ▲          ▲          ▲
       └──────────┴──────────┴──────────┘
              Client / Router
        (用 partition key 算 hash → 路由)
```

而且這兩個世界正在合流 — Citus（Postgres 擴充）、CockroachDB、Spanner、TiDB、Vitess 都是「分散式 SQL」，把 NoSQL 的 sharding 能力帶進關聯式資料庫。「分散式 = NoSQL」這個等號早就不成立。

## 不管哪種 partition，都有「該切多細」的問題

釐清了 partition 是什麼之後，下一個問題是：粒度該怎麼選？如果 `get_time_bucket()` 用分鐘為單位，一小時就是 60 個 partition，一年下來是 525,600 個 — 這個數量級的 partition 是合理的嗎？

答案是：**看系統，但「上限」不是固定數字，而是 metadata 開銷、planner 成本、跨 partition fan-out 成本的綜合結果。**

| 系統             | 容忍度                      |
| -------------- | ------------------------ |
| **PostgreSQL** | Planner 處理 >1000 個會明顯變慢，PG12+ 改善但仍不建議無限累積 |
| **MySQL**      | 單表 partition 硬上限 **8192 個**，會直接撞牆 |
| **DynamoDB**   | 無 partition 上限，但每個 partition 受限於 3000 RCU / 1000 WCU / 10GB |
| **Cassandra**  | 理論上 2^64 個，但單個 partition 建議 < 100MB |
| **Kafka**      | 單 broker 建議 < 4000，過多會拖垮 controller |

但更重要的不是上限的絕對值，而是「太細」和「太粗」各自會踩到什麼坑。

**太細（minute-level bucket）的問題：**
- Partition 數量爆炸，planner 解析 query 變慢
- 跨 partition 查詢變貴 — 查「過去 1 小時」要 fan-out 到 60 個 partition 再 merge
- 單一 partition 資料太少，I/O 不划算（一次 disk seek 只讀到幾筆）
- Metadata routing 表膨脹（特別是 NoSQL）

**太粗（day-level bucket）的問題：**
- Hot partition — 當天所有讀寫都打到同一個 partition，違反負載分散的初衷，會被 throttle
- 單 partition 過大 — 累積百萬筆後讀取效能急遽下降
- Range scan 退化 — bucket 縮小範圍的效果變差，一桶就涵蓋 24 小時

所以選 bucket 粒度有兩個經驗法則：**配合查詢頻率**（watcher 每秒輪詢一次的話，hour bucket 內 3600 秒的 range scan 完全不慢），以及**配合寫入速率**（目標是讓單個 partition 控制在 10MB ~ 100MB 之間）。

這就解釋了為什麼 `06-time-bucket.md` 用的是 `%Y%m%d%H`（hour-level）：task scheduler 寫入量小、watcher 每秒輪詢、清理時 `DROP PARTITION` 一次砍一小時，三個條件都剛好。

## 但 hour bucket 一年也會累積到八千多個

`24 × 365 = 8,760`，接近一萬個 partition。對 Postgres 來說已經偏多，對 MySQL 來說只差一點就撞 8192 的硬上限。這個數字會讓人懷疑 partition 設計是不是不能久用。

但這裡有個關鍵的觀念翻轉：**你不需要真的累積這麼多。Partition 的價值之一就是「舊資料可以瞬間 DROP」，所以實務上會搭配 retention policy，讓 partition 數量維持在常數區間。**

```
保留策略：只留最近 30 天
─────────────────────────────────
活躍 partition 數量 = 24 × 30 = 720 個  ✓ 健康
─────────────────────────────────

每天跑一次 cron：
  DROP PARTITION '2026042200';   -- 砍掉 30 天前那一小時
  CREATE PARTITION '2026052300'; -- 預先建好明天那一小時
```

這就是所謂的 **rolling partition** — partition 不是線性累積，而是滾動式的、有進有出。

更進一步，真實系統還會做「**分層 + 不同粒度**」：

```
過去 7 天   → hour partition  (168 個)   高頻查詢，細粒度
過去 30 天  → day partition   (30 個)    偶爾查，中粒度
過去 1 年   → month partition (12 個)    archive，粗粒度
1 年以上    → 移到 cold storage
─────────────────────────────────────────
總計活躍 partition: ~210 個            非常健康
```

Hot data 用細 bucket，cold data rollup 成粗 bucket。這樣 partition 數量不會爆，又能兼顧不同時間段的查詢效率。

## 不過「直接刪掉舊資料」其實也不對

到這裡可能會有個直覺反應：把 30 天前的資料 `DROP` 掉聽起來太粗暴了，業務上需要稽核、需要 audit log、需要事後分析，怎麼可能直接刪？

這個直覺是對的。**前面講「DROP PARTITION」其實是省略了 archive 那一步** — 實務上幾乎沒有系統會真的把資料刪掉，而是搬到更便宜的儲存層後才刪。Partition 設計的真正威力，就在於它讓這個搬遷變成原子操作。

標準的 data lifecycle 架構長這樣：

```
┌──────────────────┐         ┌──────────────────┐         ┌──────────────────┐
│  Hot Storage     │         │  Warm Storage    │         │  Cold Storage    │
│  (OLTP DB)       │         │  (Data Warehouse)│         │  (S3 / Glacier)  │
│                  │         │                  │         │                  │
│  Postgres / MySQL│  ──→    │  BigQuery /      │  ──→    │  Parquet on S3   │
│  - 最近 30 天    │  archive│  Snowflake /     │  archive│  - 1 年以上      │
│  - 高頻讀寫       │  job    │  ClickHouse      │  job    │  - 法規 / audit  │
│  - 貴            │         │  - 30 天 ~ 1 年  │         │  - 超便宜        │
└──────────────────┘         │  - 分析查詢       │         └──────────────────┘
                             │  - 中等便宜       │
                             └──────────────────┘
```

每一層的成本和延遲差一個數量級，但**資料永遠不會真的不見**，只是換了個更便宜的地方住。Hot storage 貴但快，cold storage 慢但成本接近零。

Archive job 的典型流程：

```python
def archive_old_partitions():
    old_buckets = list_partitions_older_than(days=30)

    for bucket in old_buckets:
        # 1. 從 partition dump 資料（範圍明確，超快）
        rows = pg.query(f"SELECT * FROM jobs_{bucket}")

        # 2. 寫到 warm storage
        s3.upload(f"archive/jobs/{bucket}.parquet", rows)

        # 3. 確認寫入成功，才 DROP 原 partition
        if verify_archive(bucket):
            pg.execute(f"DROP TABLE jobs_{bucket}")
```

關鍵在步驟 2 和 3 的順序 — 先 archive 成功，再 drop。中間掛了 partition 還在，下次再跑就好（idempotent）。

而為什麼 partition 設計讓這件事這麼漂亮？對照沒有 partition 的世界就懂了：

```sql
-- 沒 partition：直接刪
DELETE FROM jobs WHERE created_at < NOW() - INTERVAL '30 days';
-- → 產生大量 dead tuples，磁碟沒釋放，要 VACUUM FULL，
--   但 VACUUM FULL 會鎖表⋯⋯整個維護視窗都不能服務

-- 有 partition：detach + drop
ALTER TABLE jobs DETACH PARTITION jobs_2026042200;
DROP TABLE jobs_2026042200;
-- → metadata 操作，毫秒級，磁碟立刻釋放，
--   不產生 dead tuples，不影響主表
```

`DROP PARTITION` 本質上只是「改 metadata + 刪檔案」，這就是為什麼 partition 是 production-grade 系統處理大量時序資料的標準做法。

查詢分層後的資料，通常會有一層 abstraction 隱藏細節：

```python
def get_job_history(job_id, time_range):
    if time_range.is_recent(days=30):
        return postgres.query(...)        # 走 hot
    elif time_range.is_within(years=1):
        return bigquery.query(...)        # 走 warm
    else:
        return s3_query.read_parquet(...) # 走 cold
```

所以更精確的講法應該是：**retention policy 控制的是 hot storage 的資料壽命，超過期限的資料會被 archive job 搬到 warm / cold storage，再從 hot 砍掉。Partition 只是讓這個搬遷高效且原子的機制。**

## 回到 `time_bucket` 的設計價值

繞了這麼一圈回頭看 `get_time_bucket()` 這個一行的 strftime，會發現它撐起的東西其實很多 — 它不只是個查詢索引，而是整個資料生命週期的座標系統。

更重要的是，**這個設計在不同規模下都成立**：

```
小規模 → Postgres 單機，用 time_bucket 做 SQL partition
        ↓ 量變大
中規模 → Citus，把 time_bucket 當 distribution column，跨機器 shard
        ↓ 再變大
大規模 → DynamoDB / Cassandra，time_bucket 當 partition key
```

同一個函式、同一個 schema 設計，從 SQL 單機 partition 一路擴展到 NoSQL 跨機器 sharding，schema 都不用大改。Watcher 的查詢邏輯、archive job 的批次邊界、retention policy 的執行單位 — 都是這個 bucket 在串。

這就是為什麼 `06-time-bucket.md` 的 hint 把它叫做 "Design decision" — 它定義的不只是查詢的形狀，而是整個系統未來怎麼長大的路徑。
