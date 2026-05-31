# 04. 名詞解釋：stdio / Streamable HTTP / MCP Inspector

## 1. stdio（Standard Input / Output）

作業系統層級的概念，**不是 MCP 發明的東西**。每個 process 啟動時，OS 都會給它三條預設的「資料管道」：

```mermaid
flowchart LR
    K["鍵盤 / 上一個程式"] -->|stdin · fd 0| P[Your Process]
    P -->|stdout · fd 1| S["螢幕 / 下一個程式"]
    P -->|stderr · fd 2| E["螢幕（錯誤訊息）"]
```

日常例子：

- `echo "hello"` → 寫到 stdout
- `cat file.txt | grep foo` → 第一個 process 的 stdout 接到第二個的 stdin
- Python 的 `input()` 讀 stdin、`print()` 寫 stdout

### 在 MCP 的脈絡裡

Claude Desktop 啟動 server subprocess 時，把 server 的 stdin/stdout 接住，**用這兩條管道來回傳 JSON-RPC 訊息**：

```mermaid
sequenceDiagram
    participant CD as Claude Desktop
    participant S as 你的 MCP server
    CD->>S: 寫 JSON-RPC 到 server 的 stdin
    Note right of S: 處理
    S-->>CD: server 把回應寫到自己的 stdout
```

**優點**：超級簡單，不需要網路、port、認證 — OS 層級就保證了隔離。
**缺點**：只能 1 對 1，且必須在同一台機器上。

## 2. Streamable HTTP

### 普通 HTTP 的限制

```mermaid
sequenceDiagram
    participant C as Client
    participant S as Server
    C->>S: GET /api/foo
    Note right of S: 處理
    S-->>C: 200 OK + body
    Note over C,S: 連線結束
```

一次 request 對一次 response，講完就掛斷。對 MCP 來說兩個問題：

- LLM 可能要連續呼叫很多次工具 — 每次都重新建連線太貴
- Server 想主動「推訊息」給 client（例如「進度更新：30%」）— 普通 HTTP 做不到

### Streamable HTTP 的解法

2025 年制定的新 transport（取代舊的 HTTP+SSE）：

```mermaid
sequenceDiagram
    participant C as Client
    participant S as Server
    C->>S: POST /mcp（連線打開）
    S-->>C: 訊息 1 (tool result)
    S-->>C: 訊息 2 (進度更新)
    S-->>C: 訊息 3 (再一個 result)
    C->>S: 訊息 4 (下一個 tool call)
    S-->>C: 訊息 5 (它的 result)
    Note over C,S: 同一條連線持續推送，雙向多訊息
```

**「Streamable」= 同一條 HTTP 連線可以持續流動多個訊息，雙向都可以**。技術上用 HTTP chunked transfer encoding + SSE（Server-Sent Events）的混合方案。

### 為什麼 web 版 MCP 必須用它

- 網頁版 AI 跑在 OpenAI/Anthropic 的雲端，**沒辦法 fork 你電腦上的 subprocess**
- 唯一能跨網際網路講話的方法就是 HTTP
- 但又需要像 stdio 那樣「保持連線、雙向、多訊息」的特性
- → Streamable HTTP 就是「把 stdio 的能力搬到 HTTP 上」

## 3. MCP Inspector

官方提供的**測試 / 除錯工具**，給開發 MCP server 時用 — 完全不需要 LLM。

把它想成 **MCP 版的 Postman**：

```mermaid
flowchart LR
    B["瀏覽器 Inspector UI<br/>· 列出 tools<br/>· 手動填參數<br/>· 看回傳結果"]
    M["你的 MCP server<br/>app/mcp_server.py"]
    B <-->|stdio / HTTP| M
```

執行 `npx @modelcontextprotocol/inspector python -m app.mcp_server` 時：

1. Inspector 啟動，並**把你的 server 當 subprocess 跑起來**（用 stdio 接它）
2. Inspector 同時開一個本機 web server（通常在 `localhost:6274`）
3. 它把瀏覽器打開，你看到一個 GUI 可以：
  - 點「List Tools」→ 送 `tools/list` 給 server，把結果顯示出來
  - 選 tool、填參數、點「Call」→ 送 `tools/call`，把回傳秀出來
  - 看完整的 JSON-RPC 訊息往返記錄（debug 用）

### 為什麼這個工具很重要

- 沒有 Inspector：要驗證 server，得設定 Claude Desktop / 重啟 / 開對話 / 想辦法讓 LLM 呼叫到你的 tool — 慢，又混雜了 LLM 的不確定性
- 有 Inspector：可以**直接像測 API 一樣**戳 server，立刻看到 schema、回傳格式、錯誤訊息對不對
- 跟前端開發用 Postman 測 backend 是一樣的道理 — **先確保底層協定層正確，再去管 LLM 那一端**

## 三者放在一起看

```mermaid
flowchart LR
    subgraph local["本機自己用"]
        direction LR
        I1["MCP Inspector<br/>(測試用 GUI)"] -->|stdio| CD["Claude Desktop<br/>(正式 client)"]
    end
    subgraph web["網頁 AI 用"]
        direction LR
        I2["MCP Inspector<br/>(一樣可以測試)"] -->|Streamable HTTP| Cloud["ChatGPT / Claude.ai<br/>(正式 client)"]
    end
```

- **stdio / Streamable HTTP** 是兩種**講話的方式**（transport）— 同一個 server 邏輯，換不同 transport 就能服務不同 client
- **MCP Inspector** 是個**測試工具**，跟 transport 無關 — 它兩種都能戳

