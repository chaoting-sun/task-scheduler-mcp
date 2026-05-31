# 05. 這個 Prototype 的實際架構

## 初始的（不完全正確的）理解

1. MCP 的目的是讓 ChatGPT 透過 MCP 呼叫我們的 server
2. Server 把 scheduler 存進 DB
3. **另一個 server（Watcher）**定時掃 DB
4. 時間到了派發任務到 Worker，中間有 **Message Queue** 當 buffer

## 需要修正的兩個重點

### 修正 1：Watcher 不是「另一個 server」，是**同一個 process 裡的另一條 thread**

看 `scheduler.py:95-100`：

```python
def start_scheduler():
    watcher = threading.Thread(target=watcher_loop, daemon=True)
    worker = threading.Thread(target=worker_loop, daemon=True)
    watcher.start()
    worker.start()
```

整個 prototype 是**一個 Python process，裡面跑三條 thread**：

```
┌─────────────────────────────────────────────────┐
│        python -m app.mcp_server                 │
│        (單一 process)                            │
│                                                 │
│  ┌──────────────┐  ┌─────────┐  ┌───────────┐  │
│  │ MCP server   │  │ Watcher │  │ Worker    │  │
│  │ (main thread)│  │ thread  │  │ thread    │  │
│  │              │  │         │  │           │  │
│  │ 讀 stdin     │  │ 每 10s  │  │ 從 queue   │  │
│  │ 寫 stdout    │  │ 掃 DB    │  │ 拉 job    │  │
│  └──────┬───────┘  └────┬────┘  └─────┬─────┘  │
│         │               │              │       │
│         ▼               ▼              ▼       │
│  ┌──────────────────────────────────────────┐  │
│  │       SQLite DB  +  in-memory Queue      │  │
│  │       (共享狀態，同 process 內)            │  │
│  └──────────────────────────────────────────┘  │
└─────────────────────────────────────────────────┘
```

為什麼這樣設計？因為是 prototype，刻意把所有東西塞進一個 process：
- DB 用本機 SQLite（不用架 Postgres）
- Queue 用 Python 內建的 `queue.Queue`（不用架 SQS / RabbitMQ）
- 全部 in-process（不用 deploy 多個服務）

### 修正 2：Message Queue 在這裡是**「假的」**

看 `scheduler.py:12`：

```python
# In-memory queue (simulates SQS for prototype)
job_queue: queue.Queue[int] = queue.Queue()
```

只是 Python 標準函式庫的 `queue.Queue` — 一個**同 process 內的 thread-safe queue**，不是真正的 message queue middleware。註解寫得很誠實：「simulates SQS」。

## Production 版本長什麼樣

```
┌─────────────┐    ┌──────────┐    ┌─────────┐    ┌──────────┐
│ MCP Server  │───►│ Postgres │◄───│ Watcher │───►│   SQS /  │
│ (服務 1)    │    │  (DB)    │    │ (服務2) │    │  Kafka   │
└─────────────┘    └──────────┘    └─────────┘    └────┬─────┘
                                                       │
                                                       ▼
                                                  ┌─────────┐
                                                  │ Worker  │
                                                  │ (服務3) │
                                                  │ × N 台   │
                                                  └─────────┘
```

每個方塊都是**獨立 process / 獨立機器**，可以個別 scale（例如 worker 開 50 台、watcher 只要 1 台）。

## 對照表

| 層面 | Prototype 實際做法 | Production 應該長什麼樣 |
|------|------------------|----------------------|
| **MCP transport** | stdio（subprocess） | Streamable HTTP（公網 endpoint） |
| **DB** | 本機 SQLite 檔 | Postgres / DynamoDB |
| **MCP server** | 主 thread | 獨立服務（可多台） |
| **Watcher** | 同 process 的 thread | 獨立服務（1~2 台 + leader election） |
| **Queue** | `queue.Queue`（in-memory） | SQS / RabbitMQ / Kafka / Redis Streams |
| **Worker** | 同 process 的 thread | 獨立服務（按負載 scale，可能幾十台） |

## 為什麼這個練習這樣設計

把所有東西塞在一個 process，**目的不是教你 production 部署**，而是讓你在最簡單的環境下理解**架構模式本身**：

- 為什麼要 watcher / worker 分離（即使 in-process 也分 thread）
- 為什麼要 queue 當 buffer（即使是假 queue 也要走這個 pattern）
- 為什麼 DB schema 要做 time bucket partition
- 為什麼 MCP tool 要用 `task.create` 這種命名

**這些設計決策跟你用 in-memory 還是 SQS 無關 — pattern 是同一個**。等之後真的要 deploy，只是把每個元件換成對應的雲端服務而已，架構不會大改。

這也是為什麼 `PROMPT.md` 開頭就丟 5 個 Design Questions — 真正要學的是**這些 trade-off**，不是 SQLAlchemy 怎麼用。
