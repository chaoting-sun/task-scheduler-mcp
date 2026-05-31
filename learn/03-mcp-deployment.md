# 03. MCP 的部署模式

## Desktop 版：server 是 Claude Desktop 自動 fork 的 subprocess

**手動開 terminal 跑 server 只在開發/測試時用**（例如配合 MCP Inspector）。

正式給 Claude Desktop 用時：

1. 在 `~/Library/Application Support/Claude/claude_desktop_config.json` 註冊：

```json
{
  "mcpServers": {
    "task-scheduler": {
      "command": "python",
      "args": ["-m", "app.mcp_server"],
      "cwd": "/path/to/your/project"
    }
  }
}
```

> ⚠️ **`cwd` 在 Claude Desktop 不可靠** — 實測它會被忽略，導致程式內的相對路徑（DB 檔、設定檔等）解析錯誤。詳見 [11-subprocess-paths.md](11-subprocess-paths.md)。建議改用 `env: { PYTHONPATH: ... }` + 程式內用 `Path(__file__)` 錨定檔案路徑。

2. **Claude Desktop 啟動時，會自動把 server 當 subprocess fork 出來**，透過 stdin/stdout 跟它講話
3. Claude Desktop 關閉時，subprocess 也跟著結束

```
Claude Desktop (parent process)
    │
    ├── 你的 MCP server (subprocess, via stdio)
    ├── 別人的 MCP server (subprocess, via stdio)
    └── ...
```

使用者體感上是「Claude Desktop 內建這個功能」，**不需要手動開 terminal**。

## 網頁版 AI（ChatGPT、Claude.ai）：要部署成遠端 server

MCP 協定本身定義了**三種 transport**：

| Transport | 用途 | Server 在哪 |
|-----------|------|------------|
| **stdio** | Desktop / CLI 客戶端 | 本機 subprocess |
| **HTTP + SSE**（舊） | 遠端 server | 雲端 / 任何有公網 URL 的地方 |
| **Streamable HTTP**（新，2025 標準） | 遠端 server | 同上 |

### 部署流程

把 MCP server 部署成有公網 HTTPS endpoint 的服務，例如：

```
https://your-scheduler.example.com/mcp
```

然後在 ChatGPT 或 Claude.ai 的設定裡加入這個 URL：
- ChatGPT 叫它 "connectors"
- Claude.ai 叫 "Custom integrations" / "Remote MCP servers"

```
┌─────────────────┐                    ┌────────────────────┐
│  ChatGPT 網頁    │                    │ 你的 MCP server     │
│  / Claude.ai    │  HTTPS + OAuth     │ (部署在 Cloud Run /  │
│                 │ ◄─────────────────►│  Fly.io / Vercel /  │
│  (在 OpenAI /   │  Streamable HTTP   │  你的 VPS)          │
│   Anthropic     │                    │                    │
│   的 server上)  │                    │                    │
└─────────────────┘                    └────────────────────┘
```

## 「中介」其實不是另一個程式，而是「網路層 + 認證」

- **不需要**：自己再寫一個 proxy 或 bridge
- **需要**：
  - **公網可達的 HTTPS endpoint**（網頁端不能跟 localhost 講話）
  - **OAuth 2.0 認證流程**（網頁 AI 需要使用者明確授權）
  - **多租戶處理**（HTTP server 同時服務多人，要區分 session/user）

## 實務對照表

| 情境 | Transport | 需要準備 |
|------|-----------|---------|
| 自己用 Claude Desktop | stdio | 寫 server 程式 + 改 config 檔 |
| 團隊內網共享 | stdio（每人本機跑）或 HTTP（內網 server） | 同上，或加上部署 |
| 給 Claude.ai 網頁版 | Streamable HTTP | 部署 + HTTPS + OAuth |
| 給 ChatGPT 全球使用者 | Streamable HTTP | 部署 + 上架 ChatGPT connector 目錄 |
| 開發測試 | stdio + MCP Inspector | 只要本機跑 `npx @modelcontextprotocol/inspector` |

## 從 stdio prototype 升級到網頁版的路徑

目前 `app/mcp_server.py` 只支援 stdio。要讓它變成網頁版可用：

1. 改寫 server 入口，從 `stdio_server()` 換成 `streamable_http_server()`
2. 加上 OAuth provider（或用 Auth0、Clerk）
3. SQLite 換成共享 DB（多使用者不能共用同一個 sqlite 檔）
4. 部署到 Cloud Run / Fly.io / Render
5. 在 Claude.ai 設定裡加入 endpoint URL

**stdio 版本是給單一使用者的本機原型；要走網頁版就是一個小型 SaaS 級的工程量**。這個練習刻意停在 stdio，讓你專注在「MCP 協定本身怎麼運作」。
