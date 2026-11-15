# a2a-fleet

讓一台電腦上的 agent（Claude Code、Codex、手機、語音助理）把工作派給你其他電腦上的 agent，並且**每一次派工都有政策、審批與稽核紀錄**。

每台機器跑一個 `fleet` daemon。它同時提供三個入口，背後是同一套核心：

| 入口 | 給誰用 | 位置 |
|---|---|---|
| MCP（Streamable HTTP） | Claude Code / Codex 等 agent 自己判斷何時委派 | `/mcp` |
| REST API | 手機捷徑、語音 agent manager、腳本、其他節點 | `/api/v1` |
| Web UI（PWA） | 人：派工、看結果、審批、查稽核 | `/` |

<p><img src="docs/img/fleet.png" width="260" alt="手機版 Fleet 頁"> <img src="docs/img/tasks.png" width="260" alt="手機版 Tasks 頁"></p>

## 目錄

1. [它解決什麼問題](#1-它解決什麼問題)
2. [快速開始](#2-快速開始)
3. [系統架構](#3-系統架構)
4. [後端設計](#4-後端設計)
5. [治理與安全模型](#5-治理與安全模型)
6. [前端設計](#6-前端設計)
7. [UI / UX 設計](#7-ui--ux-設計)
8. [擴充點](#8-擴充點)
9. [設定檔參考](#9-設定檔參考)
10. [需求對照與現況](#10-需求對照與現況)
11. [路線圖](#11-路線圖)
12. [開發與測試](#12-開發與測試)

---

## 1. 它解決什麼問題

桌機上的 agent 想把重活丟給筆電或 GPU 機，但現有做法各有缺口：

- **遠端 shell**（`ssh host cmd`）：主 agent 要吃進所有輸出，context 很快被 log 塞滿。
- **同步的 MCP 工具**：長任務會撞到 MCP tool timeout。
- **多數委派工具**：只管「讓 agent 做更多」，不管「誰在哪台機器做了什麼、誰批准的」。

a2a-fleet 的做法：

- **委派而不是遠端執行**：對方節點啟動自己的 headless agent，主 agent 只收到**摘要與 `session_id`**，長 log 留在執行節點，需要時才分段拉。
- **全部非同步**：`start_task` 立刻回傳，之後輪詢；沒有任何一個呼叫會等到逾時。
- **只傳指令與記憶參照**：派工封包帶 `memory_ref`（`mem://namespace/key`），由執行節點自己去記憶庫拉上下文，不搬整串對話。
- **治理層內建**：每個請求都經過身分 → 硬限制 → 政策規則 →（需要時）人工審批，全程寫入雜湊鏈稽核紀錄。

## 2. 快速開始

需求：Python 3.11 以上、[uv](https://docs.astral.sh/uv/)；要跑哪個 agent，該節點就要裝好並登入該 CLI（`claude`、`codex`）。

### 2.1 在「被派工」的機器（例：筆電）

```bash
git clone https://github.com/ChengTsungPao/a2a-fleet && cd a2a-fleet
uv sync

# 產生設定檔與 admin token（只顯示一次）。--bind 填這台的 overlay IP（ZeroTier / Tailscale）
uv run fleet init --node-name win-laptop --bind 10.147.0.2 --workdir C:/Project

# 給桌機一個 token：operator 可派工不可審批；--forwarder 讓它能轉述原始呼叫者
uv run fleet token new --name desktop --role operator --forwarder

uv run fleet serve
```

設定檔預設在 `~/.a2a-fleet/fleet.toml`，可用 `--config` 或 `FLEET_CONFIG` 指定。

### 2.2 在「派工」的機器（例：桌機）

**方式 A：讓 Claude Code 直接連筆電的 MCP**（最簡單）

```json
{
  "mcpServers": {
    "laptop": {
      "type": "http",
      "url": "http://10.147.0.2:8765/mcp",
      "headers": { "Authorization": "Bearer ${LAPTOP_TOKEN}" }
    }
  }
}
```

之後在 Claude Code 裡說「把補測試這件事丟給筆電做」，它會自己呼叫 `start_task` → `wait_task` → 讀摘要。

**方式 B：桌機也跑一個節點，把筆電設為 peer**（一個入口管整個 fleet）

在桌機的 `fleet.toml` 加上：

```toml
[[peers]]
name = "win-laptop"
url = "http://10.147.0.2:8765"
token_env = "LAPTOP_TOKEN"   # 環境變數名稱，值是 2.1 產生的 desktop token
```

桌機的 MCP、REST、Web UI 就能用 `target_node = "win-laptop"` 派工，並在同一個畫面看到所有節點。

### 2.3 命令列

```bash
export FLEET_URL=http://127.0.0.1:8765 FLEET_TOKEN=flt_...

fleet nodes                                           # 節點與可用 agent
fleet run "依規格補完測試" --node win-laptop --mem mem://project-x/api-spec --wait
fleet run "接著把 lint 也修掉" --node win-laptop --resume <session_id> --wait
fleet ls --node win-laptop                            # 任務列表
fleet log <task_id> --node win-laptop -f              # 追 log
fleet cancel <task_id> --node win-laptop
fleet approve <task_id>        /  fleet reject <task_id> --reason "..."
fleet audit-verify                                    # 驗證稽核鏈
```

### 2.4 手機

用手機瀏覽器開 `http://<overlay IP>:8765/`，貼上 token，再「加到主畫面」即成為全螢幕 App。固定動作可用 HTTP Shortcuts 之類的工具打 `POST /api/v1/quick/<動作名>`。

## 3. 系統架構

```mermaid
flowchart LR
  subgraph Desktop["桌機 node"]
    CC["Claude Code / Codex<br/>(MCP client)"]
    DA["fleet daemon"]
  end
  Phone["手機 PWA / 捷徑 / 語音"]
  subgraph Laptop["筆電 node"]
    LA["fleet daemon"]
    AG["headless agent<br/>claude -p / codex exec"]
    MEM[("記憶庫")]
  end
  CC -- "MCP /mcp" --> DA
  Phone -- "REST /api/v1 + Web UI" --> DA
  DA -- "PeerTransport (overlay 上的 REST)" --> LA
  CC -. "也可直連" .-> LA
  LA --> AG
  AG -. "memory_ref" .-> MEM
  LA -- "推播：完成 / 待審批" --> Phone
```

單一節點內部分層，上層只依賴下層：

```mermaid
flowchart TB
  subgraph Surfaces["入口（薄）"]
    MCP["mcp_server.py"]
    REST["api.py"]
    WEB["web/ (PWA)"]
    CLI["cli.py"]
  end
  AUTH["auth.py：bearer token → Principal（角色、scope）"]
  FLEET["fleet.py：節點路由（本機或轉送）"]
  TR["transports.py：PeerTransport 註冊表"]
  SVC["service.py：FleetService（提交、審批、取消、佇列、執行、清理）"]
  POL["policy.py"]
  MEMR["memory.py"]
  NOT["notify.py"]
  AD["agents/：AgentAdapter 註冊表"]
  ST["store.py：SQLite（任務 + 稽核鏈）"]
  MCP --> AUTH
  REST --> AUTH
  WEB --> REST
  CLI --> REST
  AUTH --> FLEET
  FLEET --> SVC
  FLEET --> TR
  SVC --> POL
  SVC --> MEMR
  SVC --> NOT
  SVC --> AD
  SVC --> ST
```

關鍵決定：**MCP、REST、CLI、Web UI 都不含業務邏輯**，全部經過 `Fleet` → `FleetService`。新增一個入口（例如 Telegram bot、語音）只需要再寫一層薄的轉接。

## 4. 後端設計

### 4.1 模組

| 檔案 | 職責 |
|---|---|
| `config.py` | 單一 TOML 設定檔的 schema（pydantic）與 `fleet init` 範本 |
| `models.py` | `DelegationPacket`、`Task`、`TaskStatus`、`LogChunk`、`AuditEvent` |
| `auth.py` | Token 雜湊比對、角色與 scope、ASGI 驗證中介層、呼叫者 context |
| `policy.py` | 硬限制（agent 存在、workdir 白名單）與規則評估 |
| `service.py` | 本機核心：提交、審批、取消、worker 佇列、子程序執行、逾時、清理 |
| `agents/` | Agent adapter：把一個任務變成子程序，再把輸出解析成結果 |
| `memory.py` | `memory_ref` 解析與 provider 註冊表 |
| `notify.py` | 推播（Telegram、HMAC 簽章 webhook）與 notifier 註冊表 |
| `store.py` | SQLite：任務文件、雜湊鏈稽核紀錄 |
| `fleet.py` | 多節點路由：本機處理或經 transport 轉送 |
| `transports.py` | `PeerTransport` 介面與內建的 `http` 實作 |
| `api.py` / `mcp_server.py` | REST 與 MCP 兩個入口 |
| `app.py` | 組裝 ASGI app |
| `cli.py` | `fleet` 指令（節點管理 + REST client） |

### 4.2 派工封包

```json
{
  "target_node": "win-laptop",
  "agent": "claude",
  "instruction": "依剛才的規格補完測試",
  "workdir": "C:\\Project",
  "memory_ref": ["mem://project-x/api-spec"],
  "resume_session": null,
  "callback": ["phone"],
  "timeout_s": 1800,
  "idempotency_key": "補測試-2026-11-15",
  "labels": { "source": "voice" }
}
```

| 欄位 | 說明 |
|---|---|
| `target_node` | 執行節點；省略代表收到請求的這台 |
| `agent` | 執行節點上設定的 agent 名稱 |
| `instruction` | 指令。經 **stdin** 傳給 agent，不經命令列，所以中文、引號、換行都安全 |
| `workdir` | 執行節點上的工作目錄，必須在該節點的 `allowed_workdirs` 內 |
| `memory_ref` | 由執行節點解析後放在指令前面 |
| `resume_session` | 接續先前任務回傳的 `session_id` |
| `callback` | 完成時要通知的 notifier 名稱（設定在執行節點） |
| `idempotency_key` | 同一呼叫者重送相同 key 會拿到原任務，不會重跑 |
| `labels` | 自由標籤，留給上層系統（語音 manager、排程）使用 |

### 4.3 任務狀態機

```mermaid
stateDiagram-v2
  [*] --> queued: 政策 allow
  [*] --> pending_approval: 政策 require_approval
  [*] --> rejected: 政策 deny
  pending_approval --> queued: 人工 approve
  pending_approval --> rejected: 人工 reject
  pending_approval --> expired: 超過 approval_ttl_s
  pending_approval --> cancelled
  queued --> running: worker 取出
  queued --> cancelled
  running --> succeeded
  running --> failed
  running --> cancelled: 砍掉整個程序樹
  running --> timed_out
  running --> interrupted: daemon 重啟
```

- 審批決定**只接受一次**；重複送出回 `409`。
- 併發數由 `max_concurrent_tasks` 控制，其餘排隊；daemon 重啟後 `queued` 的任務會重新入列，`running` 的標為 `interrupted`（agent 程序已不在，不假裝它還在跑）。
- 取消與逾時會砍掉整個程序樹（Windows 用 `taskkill /T /F`，POSIX 用 process group）。

### 4.4 執行細節（Windows 的坑都在這裡處理）

| 問題 | 處理方式 |
|---|---|
| `claude` 是 `.cmd` shim，`CreateProcess` 無法直接啟動 | `resolve_command()` 找到後改用 `cmd.exe /d /c <path>` 啟動 |
| cmd 引號地獄、中文 prompt 壞掉 | prompt 一律走 stdin；命令列只有固定旗標 |
| 非互動環境 PATH 不同 | 找不到執行檔時明確報錯，並可在 `agents.<name>.command` 填絕對路徑 |
| 長 log 塞爆呼叫端 | stdout / stderr 直接寫入節點本地檔案；用 offset 分段讀取 |
| Headless 權限確認卡死 | 權限由**執行節點**自己的 `settings.json` 白名單或 `extra_args` 決定，呼叫端無法指定 |

內建 agent 種類：

| `kind` | 啟動方式 | 結果解析 |
|---|---|---|
| `claude` | `claude -p --output-format stream-json --verbose [--resume id]` | 取 `result` 事件的文字、`session_id`、花費 |
| `codex` | `codex exec [resume id] --json --skip-git-repo-check -` | 取最後一則 `agent_message`、`thread_id` |
| `command` | 任意從 stdin 讀 prompt 的 CLI（本地 LLM、自訂腳本） | 輸出尾段為摘要，exit code 決定成敗 |
| `action` | 白名單動作表；`instruction` 只是動作名稱，**不會被當成指令執行** | 同上 |

### 4.5 REST API（`/api/v1`）

所有端點都需要 `Authorization: Bearer <token>`。除了 `/me`、`/node`、`/nodes`，其餘都接受 `?node=`，由收到請求的節點代為轉送。

| 方法與路徑 | Scope | 說明 |
|---|---|---|
| `GET /me` | 任意 | 目前 token 的名稱、角色、scope |
| `GET /node` | read | 本節點資訊（agent、佇列數） |
| `GET /nodes` | read | 本節點加所有 peer 的狀態 |
| `POST /tasks` | run | 提交派工封包，回傳任務 |
| `GET /tasks` | read | 列表；`status`（可重複）、`limit`、`before` |
| `GET /tasks/{id}` | read | 任務詳情 |
| `GET /tasks/{id}/log` | read | 分段 log；`offset`（負數表示從尾端）、`limit`、`stream` |
| `POST /tasks/{id}/cancel` | run | 取消（限提交者本人或 admin） |
| `POST /tasks/{id}/approval` | approve | `{"decision": "approve" \| "reject", "reason": ""}` |
| `POST /quick/{name}` | run | 一鍵執行白名單動作 |
| `GET /audit` | read | 稽核事件；`limit`、`before_seq`、`task_id` |
| `GET /audit/verify` | read | 驗證雜湊鏈 |

另有不需驗證的 `GET /healthz`。互動式 API 文件在 `/docs`。

錯誤對應：`401` 未驗證、`403` scope 不足或自我審批、`404` 找不到任務或節點、`409` 狀態不允許、`422` 違反硬限制、`502` peer 無法連線。peer 回的錯誤會保留原狀態碼。

### 4.6 MCP 工具（`/mcp`）

| 工具 | 說明 |
|---|---|
| `list_nodes` | 節點、是否在線、各自能跑哪些 agent |
| `start_task` | 派工，立刻回傳 `task_id` |
| `wait_task` | 最多等 50 秒（低於常見的 MCP 逾時），沒完成就再呼叫一次 |
| `get_status` | 目前狀態；完成後含 `summary`、`session_id` |
| `get_log` | 分段讀 log，預設最後 4000 bytes |
| `cancel_task` | 取消 |
| `list_tasks` | 最近的任務 |

回傳一律是精簡格式（`task_id`、`status`、`summary`、`session_id`…），不含完整任務文件，節省呼叫端的 token。

**MCP 沒有審批工具**，這是刻意的：審批是人的動作，只能從 Web UI、CLI 或 REST 進行。

### 4.7 資料儲存

- `<data_dir>/fleet.db`（SQLite, WAL）
  - `tasks`：少數索引欄位加一份 JSON 文件。`Task` 加欄位不需要 migration。
  - `audit`：只增不改，每筆含前一筆的雜湊。
- `<data_dir>/logs/<task_id>.out|.err`：原始輸出。
- 超過 `retention_days` 的已結束任務與 log 會被清掉；稽核紀錄不清。

## 5. 治理與安全模型

每個請求依序通過五關：

```mermaid
flowchart LR
  A["1. 身分<br/>bearer token"] --> B["2. Scope<br/>角色決定能做什麼"]
  B --> C["3. 硬限制<br/>agent 存在、workdir 在白名單"]
  C --> D["4. 政策規則<br/>allow / deny / require_approval"]
  D --> E["5. 人工審批<br/>（需要時）"]
  E --> F["執行"]
  A -.-> L[("稽核鏈")]
  C -.-> L
  D -.-> L
  E -.-> L
  F -.-> L
```

| 機制 | 內容 |
|---|---|
| Token | 設定檔只存 SHA-256；`fleet token new` 產生時顯示一次 |
| 角色 | `viewer`（read）、`operator`（read、run）、`admin`（read、run、approve、admin） |
| 硬限制 | 未知 agent、不存在或不在 `allowed_workdirs` 的目錄，直接拒絕並記入稽核 |
| 政策規則 | 依序比對 `agents`、`callers`、`workdirs`、`instruction_regex`，第一條命中的生效 |
| 審批 | 需要 `approve` scope；預設**不能審批自己提交的任務**；超過 `approval_ttl_s` 自動過期 |
| 稽核鏈 | 每筆事件的雜湊包含前一筆雜湊；竄改任何一筆，`audit/verify` 會指出斷點 |
| 綁定位址 | 預設 `127.0.0.1`；設成 `0.0.0.0` 時 `fleet serve` 拒絕啟動，除非明確加 `--allow-any-interface` |
| 跨節點身分 | 轉送時帶上原始呼叫者，對方記為 `desktop>phone`；只有標記 `forwarder` 的 token 能這樣做 |
| 跨節點權限 | 轉送請求在對方節點的權限**以 peer token 的角色為上限**。桌機的 admin 到了筆電，如果筆電只發給桌機 operator token，就只是 operator |
| Webhook | 以 `HMAC-SHA256` 簽章（`X-Fleet-Signature`），接收端可驗證來源 |

**部署時仍需自己做的事**：把服務綁在 overlay IP、用 ZeroTier Flow Rules 或 Tailscale ACL 只開放這個 port；傳輸加密依賴 overlay 網路（服務本身是 HTTP）。

**審批的實務安排**：要批准筆電上的任務，請用筆電節點的 admin token 直接開筆電的 Web UI（手機存兩個書籤即可），或讓筆電發給桌機的 token 具備 admin 角色。前者較安全，是建議做法。

## 6. 前端設計

位置：`src/a2a_fleet/web/`，由 daemon 直接提供靜態檔。

| 檔案 | 內容 |
|---|---|
| `index.html` | 外殼：頂列、分頁列、內容區、新增任務按鈕 |
| `app.js` | 單一 ES module：API client、router、六個畫面 |
| `style.css` | 設計 token（顏色、字體、間距）→ 版面 → 元件 |
| `manifest.webmanifest`、`icon.svg` | 可安裝到主畫面 |

技術決定與理由：

| 決定 | 理由 |
|---|---|
| 不用框架、沒有 build 步驟 | 節點只需要 Python；`git pull` 後即可用，沒有 node 工具鏈要維護 |
| Hash routing | 不需要伺服器端的 fallback 路由；通知裡的連結可直接開到某個任務 |
| 輪詢而非 WebSocket | 手機鎖屏會砍掉長連線；分頁在背景時停止輪詢，回到前景自動續接 |
| 所有遠端文字用 `textContent` | 任務 log 是不可信輸入，絕不經過 `innerHTML` |
| Token 存 `localStorage` | 每個節點是獨立 origin；`401` 時自動清除並回登入頁 |
| 畫面是純函式 `view(render, args, query)` | 新增一頁等於在 `VIEWS` 加一個函式，再加一個分頁連結 |

路由：

| 路由 | 畫面 |
|---|---|
| `#/fleet` | 節點總覽、一鍵動作 |
| `#/tasks` | 跨節點任務列表，可依節點與狀態篩選 |
| `#/tasks/<id>/<node>` | 任務詳情：指令、結果、即時 log、操作 |
| `#/approvals` | 待審批佇列 |
| `#/audit` | 稽核紀錄與鏈驗證結果 |
| `#/new?node=&agent=&resume=&workdir=` | 新增任務或接續 session |

更新頻率：任務詳情 1.5 秒（僅進行中）、列表與審批 5 秒、節點 10 秒。

Log 呈現：預設把 Claude `stream-json` 與 Codex `--json` 的事件流轉成可讀的行（助理文字、`▸ 工具名稱 參數`），可切換成原始輸出。

## 7. UI / UX 設計

### 7.1 設計原則

1. **手機優先**。主要情境是人不在電腦前：派一件事、收到通知、批准或拒絕。桌面版是同一套版面加寬。
2. **能用 API 就不看畫面**。不做遠端桌面；介面呈現的是任務與結果，不是另一台電腦的螢幕。
3. **結果優先於過程**。任務頁先顯示狀態與摘要，log 在下方，細節收合。
4. **審批要能在十秒內做完**。審批卡片直接顯示「誰、在哪台、哪個目錄、要做什麼、命中哪條規則」，按鈕就在卡片上。
5. **危險動作要確認，安全動作不囉嗦**。取消與拒絕會確認；送出、批准一鍵完成。
6. **狀態不只靠顏色**。每個狀態都有文字標籤；進行中另有脈動點（尊重 `prefers-reduced-motion`）。

### 7.2 資訊架構

```
Fleet（節點）──── 一鍵動作
Tasks（任務）──── 任務詳情 ──── 接續 session / 再跑一次 / 取消
Approvals（審批，分頁上有待辦數）
Audit（稽核）
＋ New task（任何頁面都在右下角）
```

- 手機：底部四個分頁，拇指可及；「New task」是右下角的浮動按鈕。
- 桌面（≥ 900px）：分頁列變成左側欄，內容區置中限寬。

### 7.3 各畫面

| 畫面 | 使用者要回答的問題 | 設計 |
|---|---|---|
| Sign in | 我怎麼進來？ | 單一欄位貼 token，並提示如何產生 |
| Fleet | 哪些機器活著、在忙嗎？ | 每節點一張卡：在線狀態、執行中／排隊／待審批數、可用 agent、一鍵動作 |
| Tasks | 最近做了什麼、成功了嗎？ | 指令兩行截斷、狀態標籤、節點與 agent、提交者、時間、摘要預覽 |
| Task | 結果是什麼？還在跑嗎？ | 狀態 → 指令 → 錯誤或審批提示 → 結果 → 操作 → 細節（收合）→ log |
| Approvals | 這件事該不該放行？ | 完整指令、提交者、節點、目錄、命中的規則；Approve / Reject |
| Audit | 紀錄可信嗎？發生過什麼？ | 頂端顯示鏈是否完整；事件依時間倒序，可點回任務 |
| New task | 我要派什麼給誰？ | 節點、agent、指令三個必要欄位；工作目錄、記憶參照、接續 session、逾時收在 Options |

### 7.4 互動細節

- 指令草稿會自動保存，切走再回來不會遺失；送出後清除。
- 記住上次選的節點與 agent。
- 任務完成後可「Continue this session」（帶入 `resume_session`）或「Run again」（帶回原指令）。
- 送出任務時帶 `idempotency_key`，連點或網路重試不會產生重複任務。
- 錯誤以底部 toast 顯示伺服器回的原因（例如「a requester cannot approve their own task」）。
- Log 區只在使用者停在底部時自動捲動，往上看舊內容時不會被拉走。

### 7.5 視覺與無障礙

- 顏色 token 集中在 `:root`，隨系統自動切換深淺色。
- 觸控目標至少 44px；輸入框字級 16px，避免 iOS 聚焦時放大。
- 尊重瀏海與手勢列（`env(safe-area-inset-*)`）。
- 表單欄位都有對應的 `<label>`；鍵盤焦點有明顯外框；toast 使用 `aria-live`。
- 等寬字只用在 ID、路徑、log。

## 8. 擴充點

所有擴充都是「註冊表 + 設定檔的一個欄位」，不需要改核心。自己的模組列在設定檔的 `plugins`，啟動時會被匯入：

```toml
plugins = ["my_fleet_plugins"]
```

| 想加什麼 | 怎麼加 | 設定 |
|---|---|---|
| 新的 agent CLI | 繼承 `AgentAdapter`，`@register("kind")`，實作 `build()` 與 `parse()` | `[agents.<name>] kind = "..."` |
| 新的記憶庫 | `@register_provider("kind")` 的函式 `(cfg, namespace, key) -> str` | `[[memory]] kind = "..."` |
| 新的通知管道 | `@register_notifier("kind")` 的函式 | `[notifiers.<name>] kind = "..."` |
| 新的節點傳輸方式 | 繼承 `PeerTransport`，`@register_transport("kind")`，實作 `request()` | `[[peers]] transport = "..."` |
| 新的入口（bot、語音） | 呼叫 REST，或在程式內直接使用 `Fleet` | — |
| 新的 UI 頁面 | 在 `app.js` 的 `VIEWS` 加一個函式 | — |

範例：加一個本地模型 agent（不必寫程式）

```toml
[agents.local-llm]
kind = "command"
argv = ["ollama", "run", "qwen2.5-coder"]
```

範例：自訂 agent adapter

```python
# my_fleet_plugins.py
from a2a_fleet.agents import AgentAdapter, AgentResult, Invocation, register

@register("my-agent")
class MyAgentAdapter(AgentAdapter):
    def build(self, task, prompt):
        return Invocation(["my-agent-cli", "--non-interactive"], stdin=prompt)

    def parse(self, stdout, stderr, exit_code):
        return AgentResult(ok=exit_code == 0, summary=stdout.read_text(encoding="utf-8")[-4000:])
```

為後續功能預留的結構：

| 未來功能 | 已經有的基礎 |
|---|---|
| 節點在 NAT 後面或在雲端（雲打地） | `PeerTransport` 介面；新增 long-poll 或 MQTT transport 即可，上層不變 |
| 雲地 Handoff（凍結 → 地端跑 → resume） | 任務已有冪等鍵、逾期、可序列化的 JSON 狀態、HMAC 簽章 webhook |
| Claude 寫、Codex review 的多步流程 | 兩個任務加 `labels` 即可串接；流程編排可放在上層 |
| 語音 agent manager | REST 與 MCP 都是完整入口；`labels` 可標記來源 |

## 9. 設定檔參考

```toml
node_name = "win-laptop"          # fleet 內唯一
bind_host = "10.147.0.2"          # overlay IP；不要用 0.0.0.0
port = 8765
data_dir = "C:/Users/me/.a2a-fleet/data"
public_url = "http://10.147.0.2:8765"   # 通知裡的連結用

allowed_workdirs = ["C:/Project/**"]    # 絕對路徑 glob；空白代表什麼都不能跑
default_workdir = "C:/Project"
max_concurrent_tasks = 2
default_timeout_s = 1800
summary_max_chars = 4000
retention_days = 30
default_callbacks = ["phone"]           # 每個任務都通知
plugins = []

[auth]
allow_self_approval = false

[[auth.tokens]]
name = "desktop"
role = "operator"                 # viewer | operator | admin
token_sha256 = "..."              # 由 fleet token new 產生
forwarder = true                  # 只給 peer 節點

[agents.claude]
kind = "claude"
# command = "C:/Users/me/.local/bin/claude.exe"
extra_args = ["--permission-mode", "acceptEdits"]
timeout_s = 3600

[agents.codex]
kind = "codex"

[agents.action]
kind = "action"
[agents.action.actions]
gpu = ["nvidia-smi"]
crawl = ["powershell", "-File", "C:/Actions/crawl.ps1"]

[policy]
default_effect = "allow"          # allow | deny | require_approval
approval_ttl_s = 3600

[[policy.rules]]                  # 依序比對，第一條命中的生效；空白條件代表全部符合
name = "destructive-needs-approval"
effect = "require_approval"
instruction_regex = "(?i)\\b(deploy|production|rm -rf|force[- ]push)\\b"

[[policy.rules]]
name = "phone-read-only-repo"
effect = "deny"
callers = ["phone"]
workdirs = ["C:/Project/secrets/**"]

[[memory]]
namespace = "*"                   # 或指定 namespace
kind = "file"                     # mem://ns/key → <root>/ns/key(.md|.txt)
root = "C:/memory"
max_chars = 20000

[[memory]]
namespace = "hub"
kind = "http"
url = "http://10.147.0.1:9000/memory/{namespace}/{key}"
token_env = "MEMORY_HUB_TOKEN"

[notifiers.phone]
kind = "telegram"
bot_token_env = "FLEET_TELEGRAM_TOKEN"
chat_id = "123456"
events = ["task.finished", "approval.requested"]

[notifiers.manager]
kind = "webhook"
url = "http://10.147.0.1:7000/fleet-events"
secret_env = "FLEET_WEBHOOK_SECRET"

[[peers]]
name = "gpu-box"
url = "http://10.147.0.3:8765"
token_env = "GPU_BOX_TOKEN"
transport = "http"
```

密鑰一律放環境變數，設定檔只寫變數名稱。修改設定後需重啟節點。

## 10. 需求對照與現況

對照原始設計文件（A2A Side Project）的需求：

| 需求 | 狀態 | 位置 |
|---|---|---|
| 一個 MCP server 提供 `start_task` / `get_status` / `get_log` / `cancel` | 已完成 | `mcp_server.py` |
| MCP 用 Streamable HTTP，不用 SSE | 已完成 | `app.py` |
| 非同步工具，避開 MCP tool timeout | 已完成 | `start_task` + `wait_task` |
| Headless 啟動 `claude -p` / `codex exec` | 已完成 | `agents/builtin.py` |
| 只回摘要與 `session_id`，長 log 留在執行節點，可 resume | 已完成 | `service.py` |
| 派工封包含 `target_node`、`agent`、`instruction`、`memory_ref`、`workdir`、`callback` | 已完成 | `models.py` |
| `memory_ref`：執行節點自己拉上下文 | 已完成 | `memory.py` |
| 綁 overlay IP、bearer token，不可無認證 | 已完成 | `auth.py`、`cli.py` |
| Windows 避坑：`.cmd`、PATH、引號、中文 prompt | 已完成 | `agents/__init__.py` |
| 治理層：policy、審批、稽核 log | 已完成 | `policy.py`、`service.py`、`store.py` |
| 手機入口：PWA、一鍵動作 API（白名單，不拼字串） | 已完成 | `web/`、`POST /quick/{name}` |
| 完成才推播，不靠長連線 | 已完成 | `notify.py` |
| 冪等、逾期、callback 簽章 | 已完成 | `idempotency_key`、TTL、HMAC webhook |
| 多 agent（Claude、Codex、本地模型） | 已完成 | adapter 註冊表 |
| 多節點、同一入口管整個 fleet | 已完成 | `fleet.py`、`transports.py` |
| Telegram 內嵌按鈕直接審批、bot 指令派工 | 未做 | 目前 Telegram 只推播並附連結 |
| 雲打地（節點在 NAT 後、反向通道） | 未做 | 已預留 `PeerTransport` |
| 雲地 Handoff（checkpoint → 地端 → resume） | 未做 | 第二階段 |
| 語音入口 | 未做 | 可直接接 REST / MCP |
| 算力市集 | 不做 | 依原設計結論 |

### 已驗證與未驗證

已實測（Windows 11，同一台機器上兩個節點，經 localhost）：

- 32 個自動化測試全部通過（服務、REST、MCP、節點轉送）。
- 真實的 Claude Code 與 Codex 都跑過：派工、中文 prompt、`memory_ref`、`resume_session`。
- 真實的 Claude Code 作為 MCP client 連上 `/mcp`，自行完成 `list_nodes` → `start_task` → `wait_task`。
- Web UI 六個畫面在手機寬度（390px）與桌面寬度下操作過。

尚未實測：

- 兩台實體機器經 ZeroTier / Tailscale 連線（邏輯相同，但網路設定未驗證）。
- Telegram 與 webhook notifier、`http` 記憶 provider 對真實服務的呼叫。
- macOS / Linux（程式有對應分支，未執行過）。

## 11. 路線圖

| 階段 | 內容 |
|---|---|
| 1 | 兩台實體機器經 overlay 實測；Telegram bot 審批按鈕 |
| 2 | 反向 long-poll transport（節點不需開 port，可接雲端） |
| 3 | 雲地 Handoff：`WAITING_FOR_EDGE` 狀態、簽章的 resume 端點 |
| 4 | 流程編排（Claude 寫 → Codex review）、語音 manager 整合 |
| 5 | 設定熱重載、每個 token 的速率限制、稽核匯出 |

## 12. 開發與測試

```bash
uv sync
uv run pytest            # 32 tests；用假的 command agent，不需要 claude / codex
uv run fleet --help
```

測試用 `command` 種類的假 agent（一行 Python），所以不花 token、可在 CI 跑。節點轉送的測試以自訂的 in-process transport 連接兩個 app，同時示範了如何寫一個 transport。

目錄：

```
src/a2a_fleet/
  agents/            adapter 註冊表與內建種類
  web/               PWA（index.html、app.js、style.css）
  app.py api.py mcp_server.py cli.py
  service.py fleet.py transports.py
  auth.py policy.py memory.py notify.py store.py
  config.py models.py
tests/
docs/img/
```
