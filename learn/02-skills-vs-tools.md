# 02. Skills、內建工具、MCP 的關係

## 常見誤解

「Skill 要執行操作時，都得走 MCP」— **錯**。

MCP 只是擴充工具的其中一種方式，**不是唯一通道**。

## Claude Code 的工具有三層來源

```
┌──────────────────────────────────────────────────────────────┐
│                      Claude Code (host)                      │
│                                                              │
│  ┌─────────────────┐  ┌─────────────────┐  ┌──────────────┐  │
│  │ Built-in tools  │  │   MCP tools     │  │   Skills     │  │
│  │ (內建，非 MCP)   │  │  (外部 server)   │  │ (markdown)   │  │
│  ├─────────────────┤  ├─────────────────┤  ├──────────────┤  │
│  │ Bash            │  │ mcp__gdrive__   │  │ pdf skill    │  │
│  │ Read / Write    │  │ mcp__github__   │  │ verify       │  │
│  │ Edit            │  │ mcp__ide__      │  │ review       │  │
│  │ WebFetch        │  │ (你寫的那種)      │  │ (流程指令)    │  │
│  │ TaskCreate      │  │                 │  │              │  │
│  └─────────────────┘  └─────────────────┘  └──────────────┘  │
└──────────────────────────────────────────────────────────────┘
```

### 三者的差別

- **Built-in tools**：Claude Code 自己 process 裡直接實作的工具（Bash、Read、Edit…），**完全不經過 MCP 協定**
- **MCP tools**：給第三方擴充用的標準介面（接 Google Drive、GitHub、自己寫的服務）。命名格式：`mcp__<server>__<tool>`
- **Skills**：Markdown 文件，描述「遇到某類任務該怎麼做」的流程

## PDF skill 的實際執行流程

當 skill 說「執行一個 Python script 來解析 PDF」：

1. 使用者問題觸發 → host 載入 skill 的 markdown 到 context
2. LLM 讀到「跑 `python parse_pdf.py xxx.pdf`」這類指令
3. LLM 呼叫 **`Bash` 工具**（built-in）執行命令
4. stdout/stderr 回到 LLM 當作下一步的輸入

**整個過程沒有 MCP 介入。** Bash 是 Claude Code 內建的，跟 Read 一樣，都是 host process 直接執行的本機操作。

## 什麼時候才需要 MCP？

當操作**跨越 host 的邊界**、需要連到外部 process 或服務時：

| 操作                         | 走哪個工具               | 為什麼                        |
| ---------------------------- | ------------------------ | ----------------------------- |
| 讀本機 PDF、跑 Python script | `Read` / `Bash`（內建）  | host 自己就能做               |
| 編輯本機檔案                 | `Edit` / `Write`（內建） | 同上                          |
| 抓網頁                       | `WebFetch`（內建）       | 同上                          |
| 從 Google Drive 拉檔案       | `mcp__gdrive__*`（MCP）  | 需要 OAuth、Google API client |
| 操作 IDE 的 diagnostics      | `mcp__ide__*`（MCP）     | IDE 是另一個 process          |
| task scheduler               | `mcp__task__*`（MCP）    | scheduler 是獨立 server       |

## 精準的心智模型

把它想成作業系統：

- **Built-in tools** ≈ kernel 提供的 syscall（檔案、process、網路）
- **MCP** ≈ 標準的 IPC 協定，讓你能 plug-in 額外的「服務」
- **Skills** ≈ SOP / runbook，告訴你**該用哪些 syscall 跟服務、用什麼順序**做事

Skill 本身不執行任何東西，它只是被 LLM 讀進去當「下一步該做什麼」的指引。真正的執行還是回到工具層 — 而工具層 90% 的時候是 built-in，少數需要外部服務時才走 MCP。

## 對 task scheduler prototype 的意涵

之所以要用 MCP，**不是因為它要跑 Python**（跑 Python 用 Bash 就好），而是因為它要把「排程能力」當成**一個獨立、可被多個 LLM client 共用的服務**暴露出去。這才是 MCP 真正的設計意圖。
