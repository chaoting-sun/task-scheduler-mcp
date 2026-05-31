# 08. MCP Server 的 5 層架構

## 不管哪個語言的 MCP SDK，骨架都是這 5 層

`mcp_server.py` 從上到下剛好就是這個順序：

```
┌─────────────────────────────────────────────────────────────┐
│ 5. Entry point        async def main() + stdio_server()     │ ← 啟動
├─────────────────────────────────────────────────────────────┤
│ 4. MCP wiring         @server.list_tools() / @call_tool()   │ ← 協定層
├─────────────────────────────────────────────────────────────┤
│ 3. Router/Dispatch    route_tool_call() + TOOL_REGISTRY     │ ← 派發
├─────────────────────────────────────────────────────────────┤
│ 2. Tool definitions   TOOL_DEFINITIONS (name, schema, desc) │ ← 給 LLM 看
├─────────────────────────────────────────────────────────────┤
│ 1. Handlers           handle_create_task() 等純業務邏輯       │ ← 真正幹活
└─────────────────────────────────────────────────────────────┘
```

每層職責**刻意分開** — 改業務邏輯不會動到協定層，反過來也是。這是分層設計的核心價值：換 transport / 加 middleware / 寫測試時，**只動該動的層**。

## 各層在做什麼（從下往上）

### Layer 1 — Handlers (`handle_`*)

```python
def handle_create_task(db: Session, *, description: str, scheduled_at: str) -> dict:
    ...
    return {"job_id": job.id, ...}
```

純 Python function，**完全不知道 MCP 存在**。可以單獨被 unit test 呼叫、被 REST API 包裝、被 CLI 用 — 它只關心「給我參數，我操作 DB，回傳結果 dict」。

關鍵設計：

- **同步函式**（不是 `async`）→ SQLAlchemy 可以正常用，不用搞 async DB
- **接收 `db: Session`** → DB session 由外面注入（dependency injection），方便測試 mock
- `***` 後面強制 keyword-only 參數** → 對應到 `route_tool_call` 用 `**arguments` 解包時不會錯位

### Layer 2 — Tool definitions (`TOOL_DEFINITIONS`)

```python
Tool(
    name="task.create",
    description="Schedule a new task for future execution",
    inputSchema={
        "type": "object",
        "properties": {...},
        "required": ["description", "scheduled_at"],
    },
),
```

這個 list **是給 LLM 看的「menu」**。當 client 發 `tools/list` 時，這個 list 被序列化成 JSON 回傳。LLM 讀完才知道：

- 你有哪些工具
- 每個工具叫什麼名字、做什麼用（`description` 直接影響 LLM 選對工具的準確率）
- 每個工具吃什麼參數、哪些 required（`inputSchema` 是標準的 JSON Schema）

### Layer 3 — Router (`route_tool_call` + `TOOL_REGISTRY`)

LLM 觸發 `tools/call` 時，會送來 `(tool_name, arguments)`。Router 的工作是 **「根據 name 找到對應 handler，把 args 塞進去呼叫」**。

詳細實作和 pitfalls 看 [09-registry-and-pitfalls.md](09-registry-and-pitfalls.md)。

### Layer 4 — MCP wiring (boilerplate)

```python
server: Server = Server("task-scheduler")

@server.list_tools()
async def list_tools() -> list[Tool]:
    return TOOL_DEFINITIONS

@server.call_tool()
async def call_tool(name: str, arguments: dict) -> list[TextContent]:
    db = SessionLocal()
    try:
        result = await asyncio.to_thread(route_tool_call, name, arguments or {}, db)
    finally:
        db.close()
    return [TextContent(type="text", text=json.dumps(result, ...))]
```

這層做三件事：

1. `**@server.list_tools()**` — 註冊「client 問『你有什麼工具？』時要回什麼」
2. `**@server.call_tool()**` — 註冊「client 真的呼叫工具時，怎麼處理」
3. `**asyncio.to_thread(...)**` — MCP 協定是 async I/O，但 handler 是 sync（用 SQLAlchemy）。`to_thread` 把 sync function 丟到 thread pool 跑，**避免 block event loop**

回傳格式必須是 `list[TextContent]`，內容是 JSON 字串 — 這是 MCP 規定的 tool response 格式。

### Layer 5 — Entry point

```python
async def main() -> None:
    Base.metadata.create_all(bind=engine)   # 建 DB schema
    start_scheduler()                        # 啟動 watcher + worker thread

    async with stdio_server() as (read_stream, write_stream):
        await server.run(read_stream, write_stream, ...)
```

`stdio_server()` 是 MCP SDK 包好的 context manager，把 stdin/stdout 轉成 async stream 給 server 用。`server.run()` 進入主迴圈，開始收 JSON-RPC 訊息。

**要換成網頁版？只要把 `stdio_server()` 換成 `streamable_http_server()` — 其他層完全不用動**。這就是分層的價值。

## 協定層 vs SDK 層（重要區分）

很多人會把 MCP 協定本身和 Python `mcp` SDK 的 API 混在一起。**它們是兩件事**。

### Layer A：MCP 協定（語言無關）

MCP 是個 wire protocol（基於 JSON-RPC 2.0），規定**在 stdin/stdout 或 HTTP 上要傳什麼樣的 JSON 訊息**。

協定層規定**兩件事必須存在**：


| JSON-RPC method | 用途                              |
| --------------- | ------------------------------- |
| `tools/list`    | client 問「你有什麼工具？」server 必須回工具清單 |
| `tools/call`    | client 說「呼叫某個工具」server 必須執行並回結果 |


實際 wire 上長這樣（可以在 Inspector 的「History」分頁看到）：

```json
// client → server
{"jsonrpc": "2.0", "id": 1, "method": "tools/list"}

// server → client
{"jsonrpc": "2.0", "id": 1, "result": {
  "tools": [
    {"name": "task.create", "description": "...", "inputSchema": {...}},
    ...
  ]
}}
```

**這層是規範**。不管用 Python、TypeScript、Go、Rust，最終吐到 stdout 的 JSON 必須長這個樣子。

### Layer B：Python `mcp` SDK 提供的「方便寫法」

`@server.list_tools()` 和 `@server.call_tool()` 是**這個 Python SDK 自己設計的 API**，不是協定的一部分。

它們的作用是：**「把你的 Python function 註冊成上面那兩個 JSON-RPC method 的 handler」**。

裝飾器在 import 時把 function 記錄到 server 物件的內部 dispatch table。之後 SDK 收到 `tools/list` JSON-RPC 訊息，就去查表找 function 呼叫，把回傳值序列化成 JSON。

**換成其他語言的 SDK，API 完全不一樣**：

```typescript
// TypeScript SDK
server.setRequestHandler(ListToolsRequestSchema, async () => {
  return { tools: TOOL_DEFINITIONS };
});
```

```go
// Go SDK
server.RegisterTool("task.create", schema, handleCreateTask)
```

但**最終在 wire 上吐的 JSON 一模一樣** — 協定是同一個。

### SDK 對函式簽名的硬性要求

```python
@server.list_tools()
async def list_tools() -> list[Tool]:   # ← 必須回 list[Tool]
    ...

@server.call_tool()
async def call_tool(
    name: str,                            # ← 必須收這兩個參數
    arguments: dict,
) -> list[TextContent]:                   # ← 必須回 list[TextContent]
    ...
```

- 兩個都**必須是 `async`** — SDK 的 event loop 用 `await` 呼叫
- **參數名稱可以改**，但**型別和順序不能改**
- **回傳型別嚴格** — 回 dict 或 str 都不行，SDK 序列化階段會炸

SDK 這樣設計是為了幫你**自動處理三件事**：

1. JSON-RPC 訊息的 parse / 序列化
2. error handling（exception 包成 JSON-RPC error response）
3. 協定握手（initialize、capabilities、ping/pong）

你只負責「給我 input、回我 output」，**協定細節 SDK 都吞掉了**。

### 心智模型

```
┌──────────────────────────────────────────────────────────┐
│  MCP 協定 (規範)                                          │
│  ─ tools/list、tools/call 必須存在                         │
│  ─ JSON 格式固定                                           │
└──────────────────────────────────────────────────────────┘
                          ▲
                          │ 各語言 SDK 把「呼叫你的 function」
                          │ 翻譯成「協定要求的 JSON」
                          │
┌──────────────────────────────────────────────────────────┐
│  Python mcp SDK (實作)                                    │
│  ─ @server.list_tools()  ← 註冊 list_tools handler         │
│  ─ @server.call_tool()   ← 註冊 call_tool handler          │
│  ─ 型別簽名是 SDK 的契約                                    │
└──────────────────────────────────────────────────────────┘
                          ▲
                          │ 你只寫業務邏輯
                          │
┌──────────────────────────────────────────────────────────┐
│  你的 code                                                │
│  ─ 回傳 TOOL_DEFINITIONS                                  │
│  ─ 呼叫 route_tool_call                                   │
└──────────────────────────────────────────────────────────┘
```

**一句話**：MCP 協定規定**外面要傳什麼 JSON**；`mcp` Python SDK 規定**裡面要寫什麼樣的 Python function**。前者是業界標準，後者是這個套件的選擇 — 換套件或換語言，後者會變。

## 完整 Request Lifecycle

一次 `task.create` 從頭到尾：

```
1. 使用者在 Claude Desktop 說：「幫我排一個明天 9 點的任務」

2. LLM 看 list_tools() 的回應（TOOL_DEFINITIONS）發現有 task.create

3. LLM 透過 stdio 送 JSON-RPC：
   { "method": "tools/call",
     "params": { "name": "task.create",
                 "arguments": { "description": "...",
                                "scheduled_at": "2026-05-23T09:00:00" } } }

4. mcp SDK 解析訊息，呼叫你註冊的 @call_tool() function
   → call_tool(name="task.create", arguments={...})

5. call_tool 開 DB session、用 asyncio.to_thread 把 sync 邏輯丟到 thread

6. thread 裡跑 route_tool_call("task.create", {...}, db)
   → TOOL_REGISTRY["task.create"] = handle_create_task
   → handle_create_task(db, description="...", scheduled_at="...")

7. handle_create_task 把 job 寫進 DB，回傳 {"job_id": 5, ...}

8. call_tool 把 dict 序列化成 JSON，包進 TextContent，回給 SDK

9. SDK 把 JSON-RPC response 寫到 stdout

10. Claude Desktop 收到結果，LLM 把它變成自然語言回給使用者：
    「好了，我幫你排了 job_id 5，明天 9 點執行」
```

**注意**：步驟 1~10 之間，背景的 `watcher_loop` thread 持續每 10 秒掃 DB；當到了明天 9 點，它會發現 job 到期，丟進 `job_queue`，`worker_loop` 取出來執行。**MCP server 只負責「收任務」，watcher/worker 負責「執行任務」，兩條線完全解耦**。

## 進階：除了 tools，協定還有什麼？

MCP 協定還定義了其他能力（PROMPT.md 的 bonus challenge 提到的）：


| 協定 method                          | 用途                       | Python SDK 裝飾器                                        |
| ---------------------------------- | ------------------------ | ----------------------------------------------------- |
| `tools/list`, `tools/call`         | 工具呼叫（你正在做的）              | `@server.list_tools()`, `@server.call_tool()`         |
| `resources/list`, `resources/read` | 暴露可讀資源（檔案、DB row、API 回傳） | `@server.list_resources()`, `@server.read_resource()` |
| `prompts/list`, `prompts/get`      | 暴露 prompt 模板給 client 用   | `@server.list_prompts()`, `@server.get_prompt()`      |


`tools` 是最常用的，但 **MCP 不只是「工具呼叫」協定 — 它是更廣的「LLM ↔ 外部世界」協定**。