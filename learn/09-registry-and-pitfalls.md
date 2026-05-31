# 09. Registry Pattern 與實作細節

承 [08-mcp-server-structure.md](08-mcp-server-structure.md) 的 Layer 3（Router）。這份筆記聚焦兩個 TODO 的實作、Registry pattern 的設計意圖、以及常見 pitfalls。

## 兩個 TODO 的實作

### TODO 1 — `TOOL_REGISTRY`

```python
TOOL_REGISTRY: dict = {
    "task.create": handle_create_task,
    "task.list":   handle_list_tasks,
    "task.status": handle_get_status,
    "task.cancel": handle_cancel_task,
}
```

**寫法細節**：

- Key 必須**完全對應** `TOOL_DEFINITIONS` 裡的 `name`（含 namespace 的點），否則 LLM 呼叫時會找不到
- Value 是**函式物件本身（不要加括號）** — 是 `handle_create_task`，不是 `handle_create_task()`
- 寫在 module 層級 — module import 時就建好，O(1) 查表

### TODO 2 — `route_tool_call`

```python
def route_tool_call(tool_name: str, arguments: dict, db: Session) -> dict:
    handler = TOOL_REGISTRY.get(tool_name)
    if handler is None:
        return {"error": f"Unknown tool: {tool_name}"}
    return handler(db, **arguments)
```

**逐行解釋**：

1. **`TOOL_REGISTRY.get(tool_name)`** — 用 `.get()` 不用 `[...]`，因為 LLM 可能呼錯名字。`[]` 會丟 `KeyError` 讓整個 server 噴掉；`.get()` 回 `None`，可以 graceful error 回應
2. **回 `{"error": ...}` 而不是 raise** — MCP tool 的失敗應該是「結構化錯誤訊息」回給 LLM，讓它知道哪裡錯、可以自我修正。raise exception 會被 SDK 包成系統錯誤，LLM 拿到的訊息不友善
3. **`handler(db, **arguments)`** — 這就是為什麼 handler 用 `*` 強制 keyword-only：`arguments` 是 LLM 傳來的 dict（例如 `{"description": "...", "scheduled_at": "..."}`），用 `**` 解包正好對到 handler 的 keyword 參數

## Design Question 5：Registry vs if-elif

PROMPT.md 第 5 題問「為什麼用 registry 不用 if-elif」。

### if-elif 寫法（壞例子）

```python
def route_tool_call(name, args, db):
    if name == "task.create":
        return handle_create_task(db, **args)
    elif name == "task.list":
        return handle_list_tasks(db, **args)
    elif name == "task.status":
        return handle_get_status(db, **args)
    elif name == "task.cancel":
        return handle_cancel_task(db, **args)
    else:
        return {"error": f"Unknown tool: {name}"}
```

四個工具還看得下去，**第 20 個工具的時候**：

- 函式變超長，cyclomatic complexity 高
- 每次加 tool 都要動 router 邏輯 → **違反 Open/Closed Principle**
- 要列出所有 tool name 給其他系統用？要正則 grep 自己的程式碼
- 要做 middleware（logging、metrics、auth）？每個 elif 都要插一段

### Registry 寫法

- 加 tool = 加一行 dict entry，**router 程式碼永遠不動**
- 要列所有 tool name？`TOOL_REGISTRY.keys()` 一行
- 要加 middleware？在 `route_tool_call` 包一次就所有 tool 都套到
- Unit test 可以直接 mock 整個 registry

### 通用心法

這就是「**資料驅動派發**」(data-driven dispatch) — **把「分支邏輯」變成「查表」**。是寫框架/插件系統時的基本功，遠超 MCP 的範圍：

- Express.js 的 router（path → handler）
- Django URLConf（URL pattern → view function）
- Redux reducer 的 action handler map
- 任何 plugin 系統的 hook registry

**遇到「一堆 if-elif 對應一堆 handler」就改 dict**。

## Design Question 4：Tool 命名 `task.create` vs `createTask`

為什麼用 `task.create` 而非 `createTask`？

**LLM 選工具的準確率，受命名格式影響**：

| 命名風格 | 例子 | 影響 |
|---------|------|------|
| `namespace.verb`（推薦） | `task.create`、`task.list`、`db.query`、`user.delete` | LLM 在 prompt 裡視覺上能分群，先選 namespace 再選 verb，準確率高 |
| `camelCase verb+noun` | `createTask`、`listTasks`、`queryDb` | 平鋪的字串，沒有結構提示，工具一多 LLM 容易選錯 |
| `snake_case` | `create_task`、`list_tasks` | 介於兩者之間，比平鋪好但沒分群 |

**Namespace 像目錄結構**：
- `task.*` → 所有跟 task 有關的操作
- `db.*` → 直接的 DB 操作
- `user.*` → 帳號相關

LLM 看到 `task.*` 群組，比較容易意識到「這是一組相關的工具」，呼叫時不會把 `db.query` 跟 `task.list` 搞混。

## 常見 Pitfalls 清單

實作 MCP server 時容易踩的坑：

### 函式簽名

- `@server.list_tools()` 和 `@server.call_tool()` **必須是 `async`** — SDK 的 event loop 用 `await` 呼叫
- 回傳型別嚴格：`list_tools()` 必須回 `list[Tool]`，`call_tool()` 必須回 `list[TextContent]`
- 參數順序不能改：`call_tool(name: str, arguments: dict)`

### Registry

- Key 必須**完全對應** `TOOL_DEFINITIONS.name`（含 namespace 的點）
- Value 是函式物件本身，**不要加括號**（`handle_create_task` 對，`handle_create_task()` 錯）
- 用 `.get()` 不用 `[]` 查表 — graceful error 比 KeyError 友善

### Handler 設計

- 用 `*` 強制 keyword-only 參數，配合 `**arguments` 解包
- Handler 寫 **sync**（不要 `async`）— SQLAlchemy 正常用，由 `asyncio.to_thread()` 包成 async
- 接收 `db: Session` 由外面注入，不要在 handler 裡自己 `SessionLocal()` — 方便測試 mock

### 錯誤處理

- Tool 失敗回 `{"error": ...}` dict，**不要 raise exception** — 讓 LLM 能讀懂並自我修正
- 系統級錯誤（DB 連不上之類）才 raise，由 SDK 包成 JSON-RPC error response

### Tool Definitions

- `description` 要寫清楚 — LLM 直接靠這個決定要不要選這個工具
- `inputSchema` 是標準 JSON Schema，可以用 `required` 列出必填欄位
- 命名用 `namespace.verb`，LLM 選工具準確率更高

### 同步協定 + 非同步業務的混搭

```python
# call_tool 是 async（協定要求）
@server.call_tool()
async def call_tool(name: str, arguments: dict) -> list[TextContent]:
    db = SessionLocal()
    try:
        # 用 to_thread 把 sync handler 丟到 thread pool
        result = await asyncio.to_thread(route_tool_call, name, arguments or {}, db)
    finally:
        db.close()
    return [TextContent(type="text", text=json.dumps(result, default=str))]
```

**為什麼這樣寫**：

- MCP 協定 I/O 是 async（讀 stdin、寫 stdout 都不能 block event loop）
- 但業務邏輯用 SQLAlchemy，是 sync API
- 直接在 async 函式裡呼叫 sync 的 DB 操作 → **block 整個 event loop，其他 tool call 都卡住**
- `asyncio.to_thread()` 把 sync 函式丟到 thread pool，event loop 繼續處理別的訊息

**通用原則**：async I/O server 裡的 sync 阻塞操作（DB、檔案 I/O、CPU 密集計算）都要用 `to_thread` 隔離。

## 驗證寫對了

填完兩個 TODO 後：

```bash
cd scaffold
source .venv/bin/activate
npx @modelcontextprotocol/inspector python -m app.mcp_server
```

照 PROMPT.md 的 6 個步驟測，重點看：

- **Connect** → 看到 4 個 tools 列出來 → 代表 `list_tools` + `TOOL_DEFINITIONS` 通了
- **task.create** 帶過去時間 → 拿到 `job_id`，等 10 秒後 status 變 `completed` → 代表 router + handler + watcher + worker 全鏈路通了
- **task.cancel** 一個 future job → 變 `cancelled`
- **task.list** → 看到全部

4 個 tool 都通，就完整做完一個 MCP server 了。架構上跟 production 的差別只剩 **transport** 跟 **scale**，協定層和分層思維是一樣的。
