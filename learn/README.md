# ChatGPT Task Scheduler — 學習筆記

整理自和 Claude 的對話，記錄理解 MCP 與這個 prototype 過程中的關鍵概念。

## 目錄

1. [MCP 是什麼](01-mcp-basics.md) — MCP 的角色、它連接什麼、跟 Skills 的差別
2. [Skills、內建工具、MCP 的關係](02-skills-vs-tools.md) — 釐清三者各自負責什麼
3. [MCP 的部署模式](03-mcp-deployment.md) — Desktop（stdio）vs 網頁（Streamable HTTP）
4. [名詞解釋](04-terminology.md) — stdio、Streamable HTTP、MCP Inspector
5. [這個 Prototype 的架構](05-project-architecture.md) — 單 process 多 thread 的設計
6. [Time Bucket 設計](06-time-bucket.md) — 為什麼分桶、equality + range scan 的配合
7. [Partition 深入討論](07-partition-deep-dive.md) — Partition 數量限制、retention、archive、SQL vs NoSQL
8. [MCP Server 的 5 層架構](08-mcp-server-structure.md) — 各層職責、Request lifecycle、協定層 vs SDK 層
9. [Registry Pattern 與實作細節](09-registry-and-pitfalls.md) — 兩個 TODO 實作、Registry vs if-elif、常見 pitfalls
10. [Watcher 的 Look-back 陷阱](10-watcher-lookback.md) — Bucket mismatch 為什麼讓 task 卡在 pending、三種解法、Partition 系統的通用教訓
11. [Subprocess 環境下的相對路徑陷阱](11-subprocess-paths.md) — cwd 怎麼來、Claude Desktop config 的 `cwd` 陷阱、診斷流程、通用原則
