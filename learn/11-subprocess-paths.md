# 11. Subprocess 環境下的相對路徑陷阱

## 為什麼這份筆記重要

MCP server 會被當成 subprocess 跑（Claude Desktop fork、Inspector spawn、Docker exec…）。**程式碼裡所有相對路徑的行為，會跟著 spawn 它的 parent 改變**。Inspector 能跑、Claude Desktop 卻壞，幾乎都是這類問題。

這份筆記從第一原理推導，建立一個能跨工具通用的判斷框架。

## §1. 路徑的本質：絕對 vs 相對

```
絕對路徑：/Users/chaoting-sun/Documents/foo.txt   ← 從 / 開始，自足
相對路徑：./foo.txt                                ← 「相對於某起點」，不自足
```

相對路徑**沒給起點，就沒有意義**。同一個字串 `./foo.txt`，依起點不同，指到完全不同的檔案。

## §2. 那個起點是什麼 → cwd

OS 給每個 process 內建一個狀態：**cwd（current working directory）**。

每次程式用相對路徑，OS 自動接到 cwd 後面：

```
程式寫     ：open("./foo.txt")
OS 翻譯為  ：open(cwd + "/foo.txt")
真實去開   ：/home/alice/foo.txt   （假設 cwd = /home/alice）
```

**相對路徑 = cwd + 相對部分**。cwd 變，指到的檔案就變。

## §3. cwd 從哪來 → 從 parent process 繼承

**OS 規則**：A spawn B 時，B 的初始 cwd = A 當下的 cwd（除非 A 明確指定）。

```
你 (cwd = ~)
    │
    ├── cd scaffold              cwd = ~/scaffold
    │
    └── spawn: python
            ↓ 繼承
        python (cwd = ~/scaffold)
            │
            └── open("./foo.txt") → 真實去開 ~/scaffold/foo.txt
```

**所以你在 terminal 開發時，cwd 是你自己 `cd` 過去的位置，相對路徑「剛好都對」**。這個直覺到 subprocess 環境就會崩。

## §4. 同個 server，三個 parent 三種 cwd

| 環境 | Parent | Subprocess 的初始 cwd |
|------|--------|---------------------|
| Terminal 手動跑 | 你的 shell | 你 `cd` 過去的位置（通常 `scaffold/`） |
| MCP Inspector | 你的 shell（透過 `npx`） | 同上 — 一路繼承 |
| Claude Desktop | macOS launcher | Claude.app 啟動時的位置（**不是你的專案**） |

**Inspector 跟手動跑會通，是因為 cwd「碰巧」對齊；Claude Desktop 是真正考驗你程式碼的環境。**

## §5. 同個 bug，兩件衣服

samuel 在練習裡踩到的兩個錯，根源是同一個。

### 衣服 1：`ModuleNotFoundError: No module named 'app'`

```bash
python -m app.mcp_server
```

`python -m` 在 cwd 找 `app/` 資料夾。Claude Desktop 環境的 cwd 不是 scaffold → 找不到。

### 衣服 2：`unable to open database file`

```python
DATABASE_URL = "sqlite:///./chatgpt_task.db"
```

那個 `./` 也是吃 cwd。Claude Desktop 環境下解析到某個沒寫權限的位置 → SQLite 開不了檔。

**兩個錯誤是同一個原則的兩個症狀**：
> 相對路徑 → 仰賴 cwd → cwd 在 subprocess 環境是 parent 給的 → parent 不是你預期，就壞。

## §6. Claude Desktop config 的隱性陷阱：`cwd` 欄位不一定生效

PROMPT.md 範例和很多教學文章寫：

```json
{
  "mcpServers": {
    "task-scheduler": {
      "command": "...",
      "args": [...],
      "cwd": "/path/to/scaffold"     ← 寫了不一定有用
    }
  }
}
```

**實測**：Claude Desktop 目前對 `cwd` 欄位的支援不可靠 — 設了往往被忽略。官方明確支援的只有 `command`、`args`、`env` 三個。

### 證據

1. samuel 設了 `cwd` 還是噴 `unable to open database file`（log 確認）
2. 社群普遍使用 shell wrapper workaround：
   ```bash
   sh -lc "cd <PATH> && exec python -m app.mcp_server"
   ```
   如果 `cwd` 欄位有效，這個 workaround 就沒必要存在

### 為什麼 PROMPT.md 卻寫 `cwd`

`cwd` 是**通用 MCP server config 的常見欄位**，其他 client（VS Code Continue、Cursor 等）有支援。PROMPT.md 抄了通用範例但沒針對 Claude Desktop 驗證。**這是個值得提醒的「文件 vs 實作落差」**。

### 兩種繞過方法

**方法 A：用 `env` 設 PYTHONPATH 解 module import**

```json
"env": {
  "PYTHONPATH": "/abs/path/to/scaffold"
}
```

讓 Python 不依賴 cwd 也能找到 `app.mcp_server`。**但只解 module import，不解程式內的檔案路徑**。

**方法 B：用 shell wrapper 真正改 cwd**

```json
{
  "command": "/bin/sh",
  "args": ["-c", "cd /abs/path/scaffold && exec /abs/path/.venv/bin/python -m app.mcp_server"]
}
```

shell 進去後先 `cd`，再 `exec` python — 把 cwd 在 shell 層級設好。

## §7. 三種解法，三個層次

從**最 hack** 到**最正確**：

### 解法 A（弱）：config 對齊 cwd（PYTHONPATH 或 shell wrapper）

只是把外部環境調整到「程式假設的位置」。換個部署方式（Docker、systemd、cron）又要重來。

### 解法 B（推薦）：程式碼用 `__file__` 錨定

```python
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
DATABASE_URL = f"sqlite:///{BASE_DIR / 'chatgpt_task.db'}"
```

關鍵：`__file__` 是「這個 .py 檔自己的絕對路徑」，**跟 cwd 完全無關**。不管誰 spawn、cwd 是什麼，DB 永遠在固定位置。

Django、Flask、FastAPI 專案都這樣做。

### 解法 C（production）：環境變數

```python
import os
DATABASE_URL = os.environ.get(
    "DATABASE_URL",
    f"sqlite:///{Path(__file__).resolve().parent.parent / 'chatgpt_task.db'}"
)
```

開發時用 `__file__` 自動找；上線時用環境變數覆寫指向外部 DB。**把「路徑」這件事完全從程式碼裡抽離**。

## §8. 為什麼 module import 沒辦法用解法 B

你可能想：「那 `-m app.mcp_server` 也用 `__file__` 解就好啦？」

**不行 — `__file__` 只在 module 載入成功之後才存在**。連 import 都還沒成功，哪來的 `__file__`？

所以 module import 路徑只能用：

| 方法 | 怎麼做 |
|------|-------|
| 設 cwd | 透過 shell wrapper（Claude Desktop） / `cwd` 欄位（其他 client） |
| 設 PYTHONPATH | config `env` 加 PYTHONPATH |
| 裝成套件 | `pip install -e .`，import 不再依賴 cwd |
| Console script | `pyproject.toml` 註冊 entry point，安裝後直接執行 |

**module 路徑和檔案路徑各有解法**。實務常見組合：
- module 路徑 → config 設 PYTHONPATH 或 shell wrapper
- 檔案路徑 → 程式碼用 `__file__`

## §9. 診斷流程（之後再遇到怎麼查）

### Step 1：看 MCP server log

```bash
tail -80 ~/Library/Logs/Claude/mcp-server-<name>.log
```

| 錯誤 | 指向 |
|------|------|
| `ModuleNotFoundError` | cwd / PYTHONPATH 沒對 |
| `unable to open database file` / `FileNotFoundError` | 程式內相對路徑 + cwd 不對 |
| `ImportError` | 用錯 python（沒走 venv） |

### Step 2：在 server 啟動時印 cwd

`app/mcp_server.py` 最上面加：

```python
import os, sys
print(f"[DEBUG] cwd = {os.getcwd()}", file=sys.stderr)
print(f"[DEBUG] sys.path = {sys.path}", file=sys.stderr)
```

`stderr` 直接寫進 log，重啟 Claude Desktop 後看 log，**親眼確認 Claude Desktop 給你的 cwd**。比所有猜測直接。

### Step 3：驗證 config JSON 合法

```bash
python -m json.tool ~/Library/Application\ Support/Claude/claude_desktop_config.json
```

## §10. 通用原則（記下來）

**「會被當 subprocess 跑的程式碼，不能假設 cwd 是什麼。」**

延伸：

1. 不要寫 `open("data.txt")`、`sqlite:///./db.db`
2. 用 `Path(__file__).parent` 錨定
3. 可變動的路徑用環境變數
4. Module 路徑用 `cwd` 設定或 PYTHONPATH 或 console script
5. **不要假設 config 欄位都有效** — 不同 MCP client 的 schema 不一樣，Claude Desktop vs VS Code vs Cursor 都有差
6. **Log 是你最好的朋友** — 比看 config 有用

適用範圍**遠超 MCP**：Docker entrypoint、systemd service、cron job、Kubernetes Job、Lambda、CI/CD step — 任何 supervisor 啟動的程式都吃這套。

## 一句話總結

> **相對路徑在開發時看起來「都對」，是因為你的 terminal 把 cwd 餵好了。換到 subprocess 環境，這個假設第一個崩。**
>
> 修的順序：先讓程式碼不依賴 cwd（`__file__`），再考慮環境設定。倒過來只是換個位置踩同個坑。
