# 01. MCP 是什麼

## 一句話定義

**MCP（Model Context Protocol）= LLM 客戶端（host） ↔ 外部工具/資料來源（server）之間的標準化協定。**

## 連接關係圖

```
┌─────────────────┐    MCP (JSON-RPC over     ┌──────────────────┐
│  LLM Client     │     stdio / HTTP / SSE)   │   MCP Server     │
│  (host)         │ ◄────────────────────────►│  (你寫的程式)     │
│                 │                            │                  │
│ Claude Desktop  │   tools / resources /      │ scheduler、DB、   │
│ Claude Code     │   prompts                  │ GitHub API、檔案 │
│ Cursor、ChatGPT │                            │ 系統…             │
└─────────────────┘                            └──────────────────┘
```

## 關鍵特性

- LLM **不直接執行**你的 Python code
- Client 看到 `tools/list` 回傳的 schema → 決定要呼叫哪個 tool → 透過 MCP 把參數送到 server
- Server 執行完把結果回傳給 LLM 當 context

## 對應到這個 prototype

- **Server 端**：`app/mcp_server.py` 用 stdio 跑起來，註冊 `task.create`、`task.list` 等 tool
- **Client 端**：`npx @modelcontextprotocol/inspector`（或 Claude Desktop）透過 stdin/stdout 跟 server 講話
- **協定**：JSON-RPC 訊息，定義 `tools/list`、`tools/call`、`resources/read`、`prompts/get` 這幾類能力

## MCP vs Skills


| 面向       | MCP                             | Skills（例如 Claude Code 的 agent-skills） |
| -------- | ------------------------------- | ------------------------------------- |
| **本質**   | 通訊協定（wire protocol）             | 指令文件 / prompt 模板                      |
| **誰在執行** | 你的 server 程式在自己的 process 裡跑     | LLM 自己照著 skill 的步驟做                   |
| **連接對象** | LLM ↔ 外部世界（DB、API、檔案系統）         | LLM ↔ 它自己的工作流程                        |
| **執行時機** | LLM 決定呼叫時，跨 process 發 JSON-RPC  | 載入到 prompt context，引導下一步推理            |
| **可重用性** | 任何支援 MCP 的 client 都能用同一台 server | 跟某個 agent host 綁定                     |
| **典型內容** | 程式碼（會真的副作用）                     | Markdown 文件（描述怎麼做事的流程）                |


## 口訣

- **MCP 給 LLM「手腳」** — 讓它能伸出去操作真實世界
- **Skills 給 LLM「腦袋的 SOP」** — 告訴它遇到某類任務該怎麼想、怎麼分步驟做

兩者**互補**：可以寫一個 skill「使用 task scheduler 時，先呼叫 task.list 確認沒衝突再 task.create」— skill 本身是文字流程，執行時會去 call MCP server 暴露的 tool。