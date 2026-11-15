# a2a-fleet

讓你自己的電腦、手機與（之後的）雲端上的 AI agent 互相溝通與派工，並且**每一次都有政策、審批與稽核紀錄**。

每台機器跑一個 `fleet` daemon。它把原始構想的四件事整合成一個系統：

| 原始構想 | 在這裡是什麼 | 狀態 |
|---|---|---|
| 0 地打地 | 一台機器的 agent 把工作派給另一台的 agent；不同 harness（Claude Code、Codex…）可以在各自的 terminal 直接對話 | 已實作 |
| 1 手機操作 | 手機網頁派工、審批；另有獨立的 `pc_remote` 用專屬控制項操作電腦 | 已實作（網頁版） |
| 2 算力市集 | 改成**私有算力池**：依標籤與負載自動挑機器，並記錄每個呼叫者用了多少 | 已實作（不含公開市集與金流） |
| 3 雲地 A2A | 地端主動連出的反向通道；對話可跨雲地並在節點離線時等待；AWS 分階段部署 | 通道與映像檔已實作，AWS 尚未建立 |

入口有四種，背後是同一套核心：

| 入口 | 給誰用 | 位置 |
|---|---|---|
| MCP（Streamable HTTP 或 stdio 橋接） | 任何 harness：Claude Code、Codex、Antigravity… | `/mcp`、`fleet mcp-stdio` |
| REST API | 手機捷徑、語音 agent manager、腳本、其他節點 | `/api/v1` |
| CLI | 你自己在 terminal | `fleet ask`、`fleet run`… |
| Web UI（PWA） | 派工、對話、審批、稽核；手機控制電腦 | `/`、`/remote/` |

<p>
<img src="docs/img/fleet.png" width="230" alt="Fleet 頁：節點、雲端佔位、用量">
<img src="docs/img/room.png" width="230" alt="Claude 與 Codex 的對話">
<img src="docs/img/direct-line.png" width="230" alt="Harness 之間的直接對話">
</p>
<p>
<img src="docs/img/remote-status.png" width="230" alt="PC Remote 狀態頁">
<img src="docs/img/remote-controls.png" width="230" alt="PC Remote 控制頁">
</p>

## 目錄

1. [它解決什麼問題](#1-它解決什麼問題)
2. [快速開始](#2-快速開始)
3. [Harness 之間直接對話](#3-harness-之間直接對話)
4. [Agent 對話（Rooms）](#4-agent-對話rooms)
5. [系統架構](#5-系統架構)
6. [後端設計](#6-後端設計)
7. [治理與安全模型](#7-治理與安全模型)
8. [雲地整合與 AWS 分階段部署](#8-雲地整合與-aws-分階段部署)
9. [私有算力池](#9-私有算力池)
10. [手機控制電腦（pc_remote）](#10-手機控制電腦pc_remote)
11. [前端設計](#11-前端設計)
12. [UI / UX 設計](#12-ui--ux-設計)
13. [擴充點](#13-擴充點)
14. [設定檔參考](#14-設定檔參考)
15. [需求對照與驗證範圍](#15-需求對照與驗證範圍)
16. [路線圖](#16-路線圖)
17. [開發與測試](#17-開發與測試)

---

## 1. 它解決什麼問題

- **遠端 shell**（`ssh host cmd`）會把所有輸出灌回主 agent 的 context。這裡是**委派**：對方節點啟動自己的 agent，只回摘要與 `session_id`，長 log 留在執行節點。
- **同步的 MCP 工具**會撞到 tool timeout。這裡全部非同步：立刻回傳，之後短暫等待或輪詢。
- **不同 harness 各自為政**。這裡任何 harness 都用同一組工具，Claude Code 可以問另一台的 Codex，反過來也行。
- **多數工具不管誰批准了什麼**。這裡每個請求都經過身分 → 硬限制 → 政策 → 人工審批，並寫入雜湊鏈稽核紀錄。對話的每一輪、手機的每一個操作也一樣。

## 2. 快速開始

需求：Python 3.11 以上、[uv](https://docs.astral.sh/uv/)。要在某台機器跑哪個 agent，那台就要裝好並登入該 CLI（`claude`、`codex`）。

### 2.1 每台機器：啟動節點

```bash
git clone https://github.com/ChengTsungPao/a2a-fleet && cd a2a-fleet
uv sync

# 產生設定檔與 admin token（只顯示一次）。--bind 填這台的 overlay IP（ZeroTier / Tailscale）
uv run fleet init --node-name win-laptop --bind 10.147.0.2 --workdir C:/Project

# 給另一台機器用的 token：operator 可派工不可審批；--forwarder 讓它能轉述原始呼叫者
uv run fleet token new --name desktop --role operator --forwarder

uv run fleet serve
```

設定檔預設在 `~/.a2a-fleet/fleet.toml`，可用 `--config` 或 `FLEET_CONFIG` 指定。

### 2.2 把節點互相認識（peer）

在桌機的 `fleet.toml` 加上筆電：

```toml
[[peers]]
name = "win-laptop"
url = "http://10.147.0.2:8765"
token_env = "LAPTOP_TOKEN"   # 環境變數名稱，值是筆電發給桌機的 token
```

之後桌機的所有入口都能用 `node = "win-laptop"` 指到筆電。

### 2.3 把 harness 接上來

每個 harness 連到**自己這台**的節點即可，由節點轉送到其他機器。

**Claude Code**（Streamable HTTP）

```json
{
  "mcpServers": {
    "fleet": {
      "type": "http",
      "url": "http://127.0.0.1:8765/mcp",
      "headers": { "Authorization": "Bearer ${FLEET_TOKEN}" }
    }
  }
}
```

**Codex**

```bash
# 方式一：Streamable HTTP
codex mcp add fleet --url http://127.0.0.1:8765/mcp --bearer-token-env-var FLEET_TOKEN

# 方式二：stdio 橋接
codex mcp add fleet --env FLEET_TOKEN=flt_... -- fleet --url http://127.0.0.1:8765 mcp-stdio
```

在非互動的 `codex exec` 下，MCP 工具呼叫需要批准，要加 `--approve-for-me` 才會執行。

**Antigravity 與其他支援 stdio MCP 的 harness**：用 stdio 橋接，設定是通用格式。

```json
{
  "mcpServers": {
    "fleet": {
      "command": "fleet",
      "args": ["--url", "http://127.0.0.1:8765", "mcp-stdio"],
      "env": { "FLEET_TOKEN": "flt_..." }
    }
  }
}
```

`fleet mcp-stdio` 不含任何邏輯，只把 stdin 的每一行 JSON-RPC 轉給節點的 `/mcp`，所以工具、權限、稽核都在節點上，所有 harness 行為一致。

### 2.4 在 terminal 直接用

```bash
export FLEET_URL=http://127.0.0.1:8765 FLEET_TOKEN=flt_...

fleet nodes                                                  # 節點與可用 agent
fleet ask "這個 repo 的測試怎麼跑？" --node win-laptop --agent codex   # 直接問另一台的 agent
fleet ask "那幫我跑一次" --thread c_1e8d9eabc828             # 接續同一段對話
fleet run "依規格補完測試" --node win-laptop --mem mem://project-x/api-spec --wait
fleet run "跑訓練" --node auto --agent claude                # 讓 fleet 挑機器
fleet ls --node win-laptop    /  fleet log <task_id> -f     /  fleet cancel <task_id>
fleet approve <task_id>       /  fleet reject <task_id> --reason "..."
fleet audit-verify                                           # 驗證稽核鏈
```

### 2.5 手機

用手機瀏覽器（經 ZeroTier）開 `http://<overlay IP>:8765/`，貼上 token，再「加到主畫面」。同一個節點的 `/remote/` 是電腦控制頁（見第 10 節）。

## 3. Harness 之間直接對話

你在桌機的 Claude Code 裡，想問筆電上的 Codex 一件事，再根據回答追問。這就是 **direct line**：

```mermaid
sequenceDiagram
  participant CC as Claude Code（桌機 terminal）
  participant DA as 桌機 fleet
  participant LA as 筆電 fleet
  participant CX as Codex（筆電，headless）
  CC->>DA: ask_agent(node="win-laptop", agent="codex", message)
  DA->>LA: 派一個任務（經政策、稽核）
  LA->>CX: codex exec（prompt 走 stdin）
  CX-->>LA: 回覆 + session id
  LA-->>DA: 摘要
  DA-->>CC: { status: "replied", reply, thread_id }
  CC->>DA: ask_agent(thread_id, message)
  Note over LA,CX: 同一個 thread 會 resume 同一個 Codex session，對方記得前文
```

| 工具 | 說明 |
|---|---|
| `ask_agent(message, node, agent, thread_id?, workdir?)` | 對另一台的 agent 說一句話。回 `replied`＋`reply`＋`thread_id`；超過約 45 秒還沒答完回 `working` |
| `get_reply(thread_id)` | `working` 或 `needs_approval` 時再等一次 |
| `list_conversations()` | 這個節點上的 thread 與 room |

重點：

- **方向不限**。發話方是任何接上 MCP 的 harness；回答方是節點上設定的任何 agent。實測過 Claude Code → Codex，以及 Codex → Claude。
- **thread 有記憶**。同一個 `thread_id` 會接續對方的 agent session，只送新訊息。
- **回答的那一輪就是一個普通任務**，所以政策規則、審批、稽核、取消、log 全部適用。政策要求審批時會回 `needs_approval`。
- **也能在 UI 上看**。每條 direct line 會出現在 Rooms 分頁，標示發話者是 harness 還是人，人也可以接著打字。
- **限制**：互動中的 harness 無法被「推播」，所以對方不能主動叫醒你這個 session。對方若要主動發起，是去問你這台節點上的 headless agent（它自己的 harness 也接了 fleet MCP 的話，就能反過來呼叫 `ask_agent`）。

## 4. Agent 對話（Rooms）

讓兩個以上的 agent 自己討論到有結論，例如桌機的 Claude 提案、筆電的 Codex 審查。

```mermaid
flowchart LR
  H["人或 harness<br/>start_conversation"] --> O["主持節點的協調器"]
  O -- "第 1 輪：任務" --> A["claude @ 桌機"]
  A -- "訊息" --> O
  O -- "第 2 輪：任務" --> B["codex @ 筆電"]
  B -- "訊息" --> O
  O -. "直到有人說 [[DONE]]、達到回合上限、或被停止" .-> O
```

- **每一輪是一個任務**：派到該參與者所在的節點，走同樣的政策、審批與稽核。
- **各自保有 session**：每個參與者只收到上次發言後的新訊息；沒有 session 的 agent（例如本地模型）則收到完整逐字稿。
- **人可以插話**：在 UI 或用 `post_message` 加一則訊息，並可追加回合重新打開已結束的對話。
- **結束條件**：有參與者在訊息結尾寫 `[[DONE]]`、達到 `max_turns`、被停止，或某一輪失敗。
- **可中斷續跑**：每一步都存進 SQLite，每一輪帶冪等鍵。節點重啟後自動接續，不會重跑已完成的回合；參與者的節點離線時會等待（預設最多一小時）而不是失敗。
- **誰先講**由 `strategy` 決定，目前有 `round_robin`，可註冊新的策略。

## 5. 系統架構

```mermaid
flowchart LR
  subgraph Desktop["桌機 node"]
    CC["Claude Code"]
    DA["fleet daemon"]
  end
  subgraph Laptop["筆電 node（可在 NAT 後）"]
    CX["Codex / Antigravity"]
    LA["fleet daemon"]
    AG["headless agents"]
  end
  subgraph Cloud["雲端 hub（AWS，尚未建立）"]
    HA["fleet daemon<br/>node_kind = cloud"]
  end
  Phone["手機 PWA"]
  CC -- "MCP" --> DA
  CX -- "MCP / stdio 橋接" --> LA
  Phone -- "REST + Web UI" --> DA
  DA <-- "HTTP peer（overlay）" --> LA
  LA --> AG
  LA -- "uplink：主動連出、長輪詢" --> HA
  DA -- "uplink" --> HA
  HA -. "mailbox：順著連線把工作交給地端" .-> LA
```

單一節點內部分層，上層只依賴下層：

```mermaid
flowchart TB
  subgraph Surfaces["入口（不含業務邏輯）"]
    MCP["mcp_server.py"]
    STDIO["mcp_stdio.py"]
    REST["api.py"]
    WEB["web/ 與 pc_remote/web/"]
    CLI["cli.py"]
  end
  AUTH["auth.py：token → Principal（角色、scope）"]
  CONV["conversations.py：rooms 與 direct line 的協調"]
  FLEET["fleet.py：節點路由與自動派工"]
  TR["transports.py / link.py：http、mailbox"]
  SVC["service.py：FleetService（提交、審批、取消、佇列、執行）"]
  POL["policy.py"]
  MEMR["memory.py"]
  NOT["notify.py"]
  AD["agents/"]
  ST["store.py：SQLite"]
  PCR["pc_remote（獨立套件）"]
  STDIO --> MCP
  MCP --> AUTH
  REST --> AUTH
  WEB --> REST
  CLI --> REST
  AUTH --> CONV
  AUTH --> FLEET
  AUTH --> PCR
  CONV --> FLEET
  FLEET --> SVC
  FLEET --> TR
  SVC --> POL
  SVC --> MEMR
  SVC --> NOT
  SVC --> AD
  SVC --> ST
```

三個貫穿全體的設計決定：

1. **入口不含邏輯**。MCP、REST、CLI、UI 都只是轉接，所以新增入口（Telegram bot、語音、原生 App）不用動核心。
2. **對話建立在任務之上**。Rooms 和 direct line 的每一輪都是一個任務，治理只需要做一次。
3. **節點都是同一份程式**。地端與雲端的差別只在設定檔（`node_kind`、peers、uplinks）。

## 6. 後端設計

### 6.1 模組

| 檔案 | 職責 |
|---|---|
| `config.py` | 單一 TOML 設定檔的 schema 與 `fleet init` 範本 |
| `models.py` | `DelegationPacket`、`Task`、`TaskStatus`、`LogChunk`、`AuditEvent` |
| `auth.py` | Token 雜湊比對、角色與 scope、驗證中介層、呼叫者 context |
| `policy.py` | 硬限制（agent 存在、workdir 白名單）與規則評估 |
| `service.py` | 本機核心：提交、審批、取消、worker 佇列、子程序執行、逾時、清理 |
| `agents/` | Agent adapter：把任務變成子程序，再把輸出解析成結果 |
| `conversations.py` | Rooms 與 direct line：回合策略、prompt、續跑、等待離線節點 |
| `fleet.py` | 多節點路由、`auto` 派工、跨節點的任務／用量／稽核查詢 |
| `transports.py` | `PeerTransport` 介面與 `http` 實作 |
| `link.py` | `mailbox` transport（hub 端）與 `LinkClient`（地端主動連出） |
| `memory.py` | `memory_ref` 解析與 provider 註冊表 |
| `notify.py` | 推播（Telegram、HMAC 簽章 webhook） |
| `store.py` | SQLite：任務、對話、雜湊鏈稽核、用量彙總 |
| `api.py` / `mcp_server.py` / `mcp_stdio.py` | REST、MCP、stdio 橋接 |
| `app.py` | 組裝 ASGI app |
| `cli.py` | `fleet` 指令 |
| `pc_remote/` | 獨立套件：手機控制電腦（第 10 節） |

### 6.2 派工封包

```json
{
  "target_node": "win-laptop",
  "requires": [],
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
| `target_node` | 執行節點；省略代表收到請求的這台；`"auto"` 由 fleet 挑選 |
| `requires` | `auto` 時節點必須具備的標籤，例如 `["gpu"]`、`["cloud"]` |
| `agent` | 執行節點上設定的 agent 名稱 |
| `instruction` | 指令。經 **stdin** 傳給 agent，中文、引號、換行都安全 |
| `workdir` | 執行節點上的工作目錄，必須在該節點的 `allowed_workdirs` 內 |
| `memory_ref` | 由執行節點解析後放在指令前面，不搬整串對話 |
| `resume_session` | 接續先前任務回傳的 `session_id` |
| `callback` | 完成時要通知的 notifier 名稱 |
| `idempotency_key` | 同一呼叫者重送相同 key 會拿到原任務 |
| `labels` | 自由標籤；對話的回合會帶 `conversation` 與 `participant` |

### 6.3 任務狀態機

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

對話的狀態較簡單：`running` → `completed` / `stopped` / `failed`，並可由新訊息重新打開。回合進行中時 `current` 欄位顯示誰在發言與該任務的狀態（含 `waiting_for_node`、`pending_approval`）。

### 6.4 執行細節（Windows 的坑在這裡處理）

| 問題 | 處理方式 |
|---|---|
| `claude` 是 `.cmd` shim，無法直接啟動 | 找到後改用 `cmd.exe /d /c <path>` |
| 引號地獄、中文 prompt 壞掉 | prompt 一律走 stdin；命令列只有固定旗標 |
| 非互動環境 PATH 不同 | 找不到時明確報錯，可在 `agents.<name>.command` 填絕對路徑 |
| 長 log 塞爆呼叫端 | 輸出直接寫入本地檔案，用 offset 分段讀 |
| Headless 權限確認卡死 | 權限由**執行節點**的 `settings.json` 或 `extra_args` 決定，呼叫端不能指定 |
| 取消時子程序殘留 | Windows 用 `taskkill /T /F`，POSIX 用 process group |

內建 agent 種類：

| `kind` | 啟動方式 | 結果解析 |
|---|---|---|
| `claude` | `claude -p --output-format stream-json --verbose [--resume id]` | `result` 事件的文字、`session_id`、花費 |
| `codex` | `codex exec [resume id] --json --skip-git-repo-check -` | 最後一則 `agent_message`、`thread_id` |
| `command` | 任何從 stdin 讀 prompt 的 CLI（本地模型、其他 harness 的 headless 模式、自訂腳本） | 輸出尾段為摘要 |
| `action` | 白名單動作表；`instruction` 只是動作名稱，不會被執行 | 同上 |

### 6.5 REST API（`/api/v1`）

所有端點都需要 `Authorization: Bearer <token>`。任務、用量、稽核端點接受 `?node=`；對話由收到請求的節點主持。

| 方法與路徑 | Scope | 說明 |
|---|---|---|
| `GET /me`、`/node`、`/nodes` | read | 身分、本節點、全部節點 |
| `POST /tasks` | run | 提交派工封包 |
| `GET /tasks`、`/tasks/{id}`、`/tasks/{id}/log` | read | 列表、詳情、分段 log |
| `POST /tasks/{id}/cancel` | run | 取消（限提交者或 admin） |
| `POST /tasks/{id}/approval` | approve | 批准或拒絕 |
| `POST /quick/{name}` | run | 一鍵白名單動作 |
| `POST /ask`、`GET /ask/{thread_id}` | run / read | Direct line：發話並短暫等待；再等一次 |
| `POST /conversations` | run | 開始一個 room |
| `GET /conversations`、`/conversations/{id}` | read | 列表、逐字稿 |
| `POST /conversations/{id}/messages` | run | 插話，`more_turns` 追加回合 |
| `POST /conversations/{id}/stop` | run | 停止並取消進行中的回合 |
| `GET /usage` | read | 每個呼叫者與 agent 的任務數、時間、花費 |
| `GET /audit`、`/audit/verify` | read | 稽核事件、驗證雜湊鏈 |
| `POST /link/poll`、`/link/respond` | 節點 token | 反向通道，只給地端節點用 |
| `/remote/*` | read / control | 手機控制（第 10 節） |

另有不需驗證的 `GET /healthz`。互動式文件在 `/docs`。

錯誤對應：`401` 未驗證、`403` 權限不足、`404` 找不到、`409` 狀態不允許、`422` 違反硬限制或參數錯誤、`502` 對方節點連不上。peer 回的錯誤保留原狀態碼。

### 6.6 MCP 工具

| 類別 | 工具 |
|---|---|
| 節點 | `list_nodes` |
| 派工 | `start_task`、`wait_task`、`get_status`、`get_log`、`cancel_task`、`list_tasks` |
| 直接對話 | `ask_agent`、`get_reply` |
| 多方對話 | `start_conversation`、`get_conversation`、`post_message`、`stop_conversation`、`list_conversations` |

回傳一律是精簡格式。會等待的工具最多等 50 秒，沒完成就再呼叫一次。**沒有審批工具**：審批是人的動作，只能從 UI、CLI 或 REST 進行。

### 6.7 資料儲存

- `<data_dir>/fleet.db`（SQLite, WAL）
  - `tasks`、`conversations`：索引欄位加一份 JSON 文件，加欄位不需要 migration。
  - `audit`：只增不改，每筆含前一筆的雜湊。
- `<data_dir>/logs/<task_id>.out|.err`：原始輸出。
- 超過 `retention_days` 的已結束任務與 log 會清掉；稽核不清。

## 7. 治理與安全模型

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
| Token | 設定檔只存 SHA-256；產生時顯示一次 |
| 角色 | `viewer`（read）、`operator`（read、run、control）、`admin`（另加 approve、admin） |
| 硬限制 | 未知 agent、不在 `allowed_workdirs` 的目錄，直接拒絕並記入稽核 |
| 政策規則 | 依序比對 `agents`、`callers`、`workdirs`、`instruction_regex`，第一條命中的生效 |
| 審批 | 需要 `approve`；預設不能審批自己的任務；決定只接受一次；逾時過期 |
| 稽核鏈 | 竄改任何一筆，`audit/verify` 會指出斷點。任務、對話、手機操作都記在同一條鏈上 |
| 綁定位址 | 預設 `127.0.0.1`；設成 `0.0.0.0` 會拒絕啟動，除非加 `--allow-any-interface` |
| 跨節點身分 | 轉送時對方記為 `desktop>phone`；只有 `forwarder` token 能轉述 |
| 跨節點權限 | 轉送請求的權限以 peer token 的角色為上限；經 hub 來的請求以 uplink 的 `role` 為上限 |
| 反向通道 | 只有與 peer 同名的 token 能收該 peer 的信；地端只接受 `/api/v1` 下的請求 |
| Webhook | `HMAC-SHA256` 簽章（`X-Fleet-Signature`） |

**部署時仍需自己做的事**：服務本身是 HTTP，傳輸加密靠 overlay 網路（ZeroTier / Tailscale），並用 Flow Rules 或 ACL 只開這個 port。雲端 hub 對外時要放在 TLS 後面。

**審批的實務安排**：要批准筆電上的任務，用筆電節點的 admin token 直接開筆電的 UI。經桌機轉送會被擋，因為權限以 peer token 為上限。

## 8. 雲地整合與 AWS 分階段部署

### 8.1 四個方向怎麼通

| 方向 | 做法 | 狀態 |
|---|---|---|
| 地 → 地 | overlay 上的 HTTP peer | 已實作 |
| 地 → 雲 | 一般 HTTP peer（設定 uplink 時自動建立） | 已實作 |
| 雲 → 地 | 地端主動連出並長輪詢（mailbox），hub 順著連線交付工作 | 已實作 |
| 雲 → 雲 | 一般 HTTP peer | 已實作（同一機制） |

反向通道的流程：

```mermaid
sequenceDiagram
  participant E as 地端節點（NAT 後）
  participant H as 雲端 hub
  participant U as 使用者或 agent
  loop 持續
    E->>H: POST /link/poll（最多等 25 秒）
  end
  U->>H: 派工給地端
  H-->>E: poll 的回應帶著這個請求
  E->>E: 在本機 API 執行（身分 = hub>原呼叫者，權限以 uplink role 為上限）
  E->>H: POST /link/respond
  H-->>U: 結果
```

地端不需要開任何 port。hub 上的佇列目前在記憶體中：hub 重啟時未送達的請求會遺失，呼叫方會收到 `502` 並可重試；對話則會自動等待節點回來。

### 8.2 派雲端還是地端

`target_node = "auto"` 加上 `requires` 標籤即可表達原始構想的路由規則：

| 任務條件 | 寫法 |
|---|---|
| 無狀態、可平行、資料公開 | `requires: ["cloud"]` |
| 需要未 commit 的現場、已登入的 session、私密檔案 | 指定該台機器，或 `requires: ["edge"]` 加自訂標籤 |
| 需要 GPU | `requires: ["gpu"]` |
| 需要內網或特定硬體 | 自訂標籤，例如 `requires: ["office-lan"]` |

每個節點自動帶有作業系統（`windows`、`linux`…）與種類（`edge`、`cloud`）兩個標籤，其餘在設定檔的 `labels` 自訂。

### 8.3 Handoff（雲端等地端）

原始構想的「凍結 → 地端執行 → resume」不需要另一套機制：一個 room 裡放一個雲端參與者與一個地端參與者，就是 ping-pong 交接。狀態每一步都存在 hub 的資料庫，沒有程序需要一直開著；地端離線時協調器會等待並重試；地端回來後從斷點繼續。

目前沒有做的是「單一任務執行到一半暫停、等外部結果再繼續」的 `WAITING_FOR_EDGE` 狀態。

### 8.4 AWS 分階段部署

原則：**先用最便宜的單機，流量與可靠性需求上來才換貴的服務**，而且每一階只換掉一個元件。雲端 hub 跑的是同一份程式，只是設定不同。

| 階段 | 適用 | AWS 元件 | 程式要改什麼 | 大致成本（估計，請以官方報價為準） |
|---|---|---|---|---|
| 0 | 現在 | 無。全部在自己的機器上，UI 顯示「Cloud hub · not open yet」 | 無 | 0 |
| 1 | 個人使用、要從外面連回家 | 一台最小的 Lightsail 或 EC2（arm64），跑 `deploy/Dockerfile` 的映像；SQLite 放在磁碟；前面放 Caddy 提供 TLS；定期把 `/data` 備份到 S3 | **無**，只需設定檔（`deploy/hub.example.toml`） | 每月數美元 |
| 2 | 多人、要受管服務與自動復原 | ECS Fargate 單一 task + ALB；資料庫換 RDS PostgreSQL；log 放 S3；密鑰放 SSM Parameter Store | `Store` 加 PostgreSQL 後端；log 讀寫抽成介面 | 每月數十美元 |
| 3 | 多 task 水平擴充 | 多個 Fargate task；Aurora Serverless；mailbox 換 SQS 或 ElastiCache；CloudWatch | 新增一種 transport（佇列跨 task）；對話協調器加租約避免重複驅動 | 每月上百美元起 |
| 4 | 雲端也跑 agent | Fargate / Batch 按任務啟動容器，或接 Bedrock | 新增 agent adapter 種類 | 依用量 |

為了讓這條路走得通，現在已經做好的事：

- 雲端與地端是同一個映像與同一份設定格式。映像檔已建置並啟動驗證過。
- 節點之間的傳輸是可替換的介面（`http`、`mailbox`，之後可加 `sqs`）。
- 任務與對話以 JSON 文件儲存，換資料庫時 schema 很小。
- 節點有 `node_kind` 與 `[cloud]` 欄位，UI 會顯示供應商、區域與階段。

**尚未做的事要說清楚**：AWS 帳號下沒有建立任何資源；階段 2 以上需要的 PostgreSQL 後端、S3 log、佇列 transport 都還沒有程式碼；沒有 CloudFormation / Terraform 範本。

階段 1 的步驟：

```bash
# 在 AWS 的機器上
docker build -f deploy/Dockerfile -t a2a-fleet .
docker run --rm -v fleet-data:/data a2a-fleet fleet init --node-name hub --workdir /tmp
#   把 deploy/hub.example.toml 的內容合併進 /data/fleet.toml，並為每台地端機器建立同名 token：
docker run --rm -v fleet-data:/data a2a-fleet fleet token new --name desktop --role operator --forwarder
docker run -d --name fleet -p 8765:8765 -v fleet-data:/data a2a-fleet
```

地端機器把 `deploy/edge-uplink.example.toml` 的內容加進自己的設定檔，並把上面的 token 放進 `HUB_TOKEN`。

## 9. 私有算力池

原始構想的公開算力市集（陌生人接單、Escrow、提現）沒有做，理由與原文件的結論相同：住宅 IP 的主要買家是灰色用途、agent 輸出無法以雜湊驗收、沙盒與金流的門檻高。保留下來、而且對自己或互信的小圈子有用的部分是：

| 市集的元件 | 這裡的對應 | 狀態 |
|---|---|---|
| 節點宣告能力 | `labels`、可用 agent、目前負載，在 `list_nodes` 與 Fleet 頁可見 | 已實作 |
| 媒合 | `target_node = "auto"`：在線、有該 agent、具備所有 `requires` 標籤者中選負載最低的；平手時選本機 | 已實作 |
| 計量 | `GET /usage`：每個呼叫者在每個節點、每個 agent 的任務數、執行時間、模型花費 | 已實作 |
| 斷線處理 | 對話會等待節點回來；一般任務回 `502` 由呼叫方重試 | 部分 |
| 配額 | 每個呼叫者的用量上限 | 未做 |
| 定價、結算、陌生人節點 | — | 不做 |

如果之後要讓朋友的機器加入，只要互發 token 並把對方設成 peer；計量資料已經足夠做事後的分攤。

## 10. 手機控制電腦（pc_remote）

目的：不開遠端桌面，用手機原生大小的控制項操作電腦。原則是「能用 API 就不看畫面，非看不可才截圖」。

這是**獨立套件**（`src/pc_remote/`），不匯入 `a2a_fleet` 的任何東西（有測試把關），因為它是最有機會之後獨立出去的部分：

```mermaid
flowchart LR
  subgraph Clients["用戶端"]
    W["網頁（現在）"]
    N["原生 App（之後）"]
  end
  API["/api/v1/remote/*"]
  subgraph Hosts["宿主（擇一）"]
    F["a2a-fleet：token、角色、稽核鏈"]
    S["pc-remote serve：單一 token"]
  end
  CORE["pc_remote：build_router(config, Host)"]
  SYS["system.py：每個功能一個平台分支"]
  W --> API
  N --> API
  API --> CORE
  F --> CORE
  S --> CORE
  CORE --> SYS
```

- **宿主介面只有兩個函式**：`require(permission)` 回答「這個人能不能看／能不能操作」，`audit(actor, action, detail)` 記錄操作。內嵌在 fleet 時用 fleet 的 token 與稽核鏈；單獨執行時用一個 token。
- **API 就是合約**。之後做 App 只要呼叫同一組端點，伺服器不用改。
- **單獨執行**：`PC_REMOTE_TOKEN=... pc-remote serve --config remote.toml --host <overlay IP>`。

功能（除了 `status`，其他預設關閉，要在設定檔的 `[remote] features` 逐項打開）：

| 功能 | 端點 | 權限 | 說明 |
|---|---|---|---|
| `status` | `GET /status` | view | CPU、記憶體、磁碟、電池、GPU（`nvidia-smi`）、最忙的程序 |
| `actions` | `POST /actions/{name}` | control | 白名單指令表，手機只能選名稱，不能送指令字串 |
| `clipboard` | `GET` / `PUT /clipboard` | control | 手機打字送到電腦，或取回電腦的剪貼簿。讀取也算 control，因為可能含密碼 |
| `files` | `GET /files`、`/files/download`、`PUT /files/upload` | view / control | 只能瀏覽 `file_roots` 內；上傳只進 `inbox_dir`，不覆蓋既有檔案，有大小上限 |
| `screenshot` | `GET /screenshot` | control | 按下才擷取的靜態畫面，可開「Live view」每 2.5 秒更新 |
| `media` | `POST /media/{key}` | control | 播放／暫停、上下首、音量（目前只有 Windows） |
| `power` | `POST /power/{action}` | control | 鎖定、睡眠、重啟、關機；只開放 `power` 列出的項目，且必須帶 `confirm` |

所有會改變電腦狀態或讀取內容的操作都寫入稽核（記錄字數或位元組數，不記錄內容）。

平台支援：Windows 為主；剪貼簿、截圖、電源有 macOS / Linux 分支但未實測；媒體鍵只有 Windows。

## 11. 前端設計

兩個網頁應用，都是免 build 的原生 ES module，由 daemon 直接提供。

**Fleet UI**（`src/a2a_fleet/web/`）

| 檔案 | 內容 |
|---|---|
| `index.html` | 外殼：頂列、分頁列、內容區、浮動按鈕 |
| `app.js` | 路由與登入。新增頁面＝寫一個 view、加進 `ROUTES` |
| `lib.js` | 共用：DOM 建構（`h`、`fill`）、API client、格式化、輪詢計時器、二次點擊確認按鈕 |
| `views/fleet.js` | 節點卡、雲端佔位卡、用量表 |
| `views/rooms.js` | 對話列表、建立、聊天畫面（含 direct line） |
| `views/tasks.js` | 任務列表與詳情（含即時 log） |
| `views/approvals.js`、`audit.js`、`compose.js` | 審批、稽核、新增任務 |
| `style.css` | 設計 token → 版面 → 元件 |

**PC Remote UI**（`src/pc_remote/web/`）：`index.html`、`app.js`、`style.css`，只呼叫 `/api/v1/remote`。

技術決定：

| 決定 | 理由 |
|---|---|
| 不用框架、沒有 build | 節點只需要 Python；`git pull` 後即可用 |
| 一頁一個模組，共用的放 `lib.js` | view 之間互不依賴，改一頁不會影響別頁 |
| Hash routing | 不需伺服器端 fallback；通知連結可直接開到某個任務或對話 |
| 輪詢而非 WebSocket | 手機鎖屏會砍長連線；分頁在背景時暫停 |
| 遠端文字只用文字節點 | 任務 log 與 agent 訊息是不可信輸入，絕不經過 `innerHTML` |
| 確認用「再點一次」而不是對話框 | 手機上較順，且不依賴瀏覽器的 `confirm()` |
| Token 存 `localStorage` | 每個節點是獨立 origin；`401` 時自動清除。兩個 UI 在同一節點時共用登入 |

路由：

| 路由 | 畫面 |
|---|---|
| `#/fleet` | 節點、雲端狀態、用量 |
| `#/rooms`、`#/rooms/new`、`#/rooms/<id>` | 對話列表、建立、聊天 |
| `#/tasks`、`#/tasks/<id>/<node>` | 任務列表、詳情 |
| `#/approvals`、`#/audit` | 審批、稽核 |
| `#/new?node=&agent=&resume=&workdir=` | 新增任務或接續 session |
| `/remote/#status`、`#controls`、`#clipboard`、`#files`、`#screen` | PC Remote |

更新頻率：任務詳情與對話 1.5 秒（僅進行中）、列表與審批 5 秒、節點與用量 10 秒、電腦狀態 4 秒。

## 12. UI / UX 設計

### 12.1 設計原則

1. **手機優先**。主要情境是人不在電腦前：派一件事、看 agent 們談到哪、批准或拒絕、順手控制電腦。
2. **能用 API 就不看畫面**。介面呈現的是任務、訊息與控制項，不是另一台電腦的螢幕。
3. **結果優先於過程**。任務頁先顯示狀態與摘要，log 在下方。
4. **審批要能在十秒內做完**。卡片上直接有誰、哪台、哪個目錄、要做什麼、命中哪條規則。
5. **危險動作再點一次確認，安全動作一鍵完成**。
6. **狀態不只靠顏色**。每個狀態都有文字；進行中另有脈動點（尊重 `prefers-reduced-motion`）。
7. **還沒有的東西要說清楚**。沒有雲端節點時，Fleet 頁顯示虛線框的「Cloud hub · not open yet」並說明現況。

### 12.2 資訊架構

```
Fleet ──── 節點卡（一鍵動作、Control this PC →）／雲端狀態／用量
Rooms ──── 對話列表 ── 聊天畫面（插話、追加回合、停止）
                   └─ 建立對話（目標、參與者、回合上限）
Tasks ──── 任務詳情 ── 接續 session／再跑一次／取消
Approvals（分頁上有待辦數）
Audit
＋ 浮動按鈕：在 Rooms 是「New conversation」，其他頁是「New task」

PC Remote（/remote/）：Status／Controls／Clipboard／Files／Screen
```

- 手機：底部五個分頁；桌面（≥ 900px）變成左側欄。
- PC Remote 只顯示該台電腦有開啟的功能分頁。

### 12.3 各畫面

| 畫面 | 使用者要回答的問題 | 設計 |
|---|---|---|
| Fleet | 哪些機器活著、在忙嗎、花了多少？ | 節點卡：種類、在線、佇列、agent、標籤；雲端佔位；用量表 |
| Rooms | agent 們談了什麼、談完沒？ | 卡片：目標、參與者、回合進度、最後一則訊息 |
| 聊天 | 現在誰在講、我要不要介入？ | 每個參與者一個顏色；外部發話者靠右並標示 harness 或 person；「某某 is working… watch」連到該回合的任務 |
| 建立對話 | 讓誰跟誰談什麼？ | 預設帶入兩個不同 harness、盡量在不同機器；可增減參與者 |
| Tasks / Task | 做了什麼、結果是什麼？ | 狀態 → 指令 → 結果 → 操作 → 細節（收合）→ log；來自對話的任務可返回該對話 |
| Approvals | 該不該放行？ | 完整指令、提交者、節點、目錄、規則；Approve / Reject |
| Audit | 紀錄可信嗎？ | 頂端顯示鏈是否完整；事件倒序 |
| New task | 派什麼給誰？ | 節點（含 Auto）、agent、指令；Auto 時出現「Required labels」 |
| Remote · Status | 電腦現在怎樣？ | 大數字加進度條，超過 90% 變色 |
| Remote · Controls | 我要它做什麼？ | 動作是大按鈕，結果直接顯示；媒體鍵九宮格；電源需再點一次 |
| Remote · Clipboard | 把這段字送過去 | 一個文字框，「Send to computer」「Get from computer」 |
| Remote · Files | 拿檔案、送檔案 | 資料夾清單，點檔案下載；「Send a file」上傳到收件匣 |
| Remote · Screen | 非看畫面不可時 | 按下才擷取；可切換 Live view 與原尺寸 |

### 12.4 互動細節

- 指令草稿自動保存；記住上次的節點與 agent；送出帶冪等鍵。
- 聊天畫面只有在使用者停在底部時才自動捲動。
- Direct line 上每送一則訊息就要求對方回一次；room 裡可選「只加入訊息」或「再追加 N 回合」。
- 錯誤以底部 toast 顯示伺服器回的原因。
- 截圖頁明講「只有在你要求時才擷取，而且每次都會記錄」。

### 12.5 視覺與無障礙

- 顏色 token 集中在 `:root`，隨系統切換深淺色。Fleet 用青綠、PC Remote 用藍，一眼分得出在哪個應用。
- 觸控目標至少 44px（PC Remote 48px 以上）；輸入框 16px 避免 iOS 聚焦放大；尊重瀏海與手勢列。
- 表單欄位都有標籤；鍵盤焦點有外框；toast 用 `aria-live`；圖示按鈕有 `aria-label`。

## 13. 擴充點

所有擴充都是「註冊表 + 設定檔的一個欄位」。自己的模組列在設定檔的 `plugins`，啟動時匯入：

| 想加什麼 | 怎麼加 | 設定 |
|---|---|---|
| 新的 agent / harness | 繼承 `AgentAdapter`，`@register("kind")`；或直接用 `command` 種類 | `[agents.<name>] kind = "..."` |
| 新的記憶庫 | `@register_provider("kind")` | `[[memory]] kind = "..."` |
| 新的通知管道 | `@register_notifier("kind")` | `[notifiers.<name>] kind = "..."` |
| 新的節點傳輸（SQS、MQTT） | 繼承 `PeerTransport`，`@register_transport("kind")` | `[[peers]] transport = "..."` |
| 新的對話回合策略（主持人點名） | `@register_strategy("name")` | 對話的 `strategy` |
| 新的入口（bot、語音、App） | 呼叫 REST 或 MCP | — |
| 新的 UI 頁面 | 在 `views/` 加一個模組並加進 `ROUTES` | — |
| pc_remote 的新功能或新平台 | 在 `system.py` 加一個函式、在 `api.py` 加一個端點 | `[remote] features` |
| 把 pc_remote 嵌進別的程式 | 實作 `Host(require, audit)` 並呼叫 `build_router` | — |

範例：把任何有非互動模式的 harness 設成回答方（不必寫程式）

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

## 14. 設定檔參考

```toml
node_name = "win-laptop"          # fleet 內唯一；"auto" 是保留字
node_kind = "edge"                # edge | cloud
labels = ["gpu", "office-lan"]    # 自動派工用；另自動帶作業系統與種類
bind_host = "10.147.0.2"          # overlay IP；不要用 0.0.0.0
port = 8765
data_dir = "C:/Users/me/.a2a-fleet/data"
public_url = "http://10.147.0.2:8765"   # 通知連結與「Control this PC」連結用

allowed_workdirs = ["C:/Project/**"]    # 絕對路徑 glob；空白代表什麼都不能跑
default_workdir = "C:/Project"
max_concurrent_tasks = 2
default_timeout_s = 1800
summary_max_chars = 4000
retention_days = 30
conversation_node_wait_s = 3600         # 對話等待離線節點的上限
default_callbacks = ["phone"]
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
extra_args = ["--permission-mode", "acceptEdits"]
timeout_s = 3600

[agents.codex]
kind = "codex"

[agents.action]
kind = "action"
[agents.action.actions]
gpu = ["nvidia-smi"]

[policy]
default_effect = "allow"          # allow | deny | require_approval
approval_ttl_s = 3600

[[policy.rules]]                  # 依序比對，第一條命中的生效
name = "destructive-needs-approval"
effect = "require_approval"
instruction_regex = "(?i)\\b(deploy|production|rm -rf|force[- ]push)\\b"

[[memory]]
namespace = "*"
kind = "file"                     # mem://ns/key → <root>/ns/key(.md|.txt)
root = "C:/memory"

[[memory]]
namespace = "hub"
kind = "http"
url = "http://10.147.0.1:9000/memory/{namespace}/{key}"
token_env = "MEMORY_HUB_TOKEN"

[notifiers.phone]
kind = "telegram"
bot_token_env = "FLEET_TELEGRAM_TOKEN"
chat_id = "123456"

[notifiers.manager]
kind = "webhook"
url = "http://10.147.0.1:7000/fleet-events"
secret_env = "FLEET_WEBHOOK_SECRET"

[[peers]]                         # 可以直接連到的節點
name = "gpu-box"
url = "http://10.147.0.3:8765"
token_env = "GPU_BOX_TOKEN"
transport = "http"                # hub 上對 NAT 後的節點用 "mailbox"（不需 url）

[[uplinks]]                       # 這台主動連出到 hub
name = "hub"
url = "https://fleet.example.com"
token_env = "HUB_TOKEN"
role = "operator"

[cloud]                           # 只給 node_kind = "cloud" 的節點；目前僅供顯示
provider = "aws"
region = "ap-northeast-1"
tier = 1

[remote]                          # 手機控制這台電腦
enabled = true
features = ["status", "actions", "clipboard", "files", "screenshot", "media", "power"]
file_roots = ["C:/Users/me/Documents"]
inbox_dir = "C:/Users/me/Downloads/from-phone"
max_upload_mb = 200
power = ["lock", "sleep"]
[remote.actions]
gpu = ["nvidia-smi"]
```

密鑰一律放環境變數，設定檔只寫變數名稱。修改設定後需重啟節點。

## 15. 需求對照與驗證範圍

### 15.1 需求對照

| 需求 | 狀態 | 位置 |
|---|---|---|
| MCP `start_task` / `get_status` / `get_log` / `cancel`，Streamable HTTP，非同步 | 完成 | `mcp_server.py` |
| Headless `claude -p` / `codex exec`，只回摘要與 `session_id`，可 resume | 完成 | `agents/builtin.py` |
| 派工封包與 `memory_ref` | 完成 | `models.py`、`memory.py` |
| 綁 overlay IP、bearer token | 完成 | `auth.py`、`cli.py` |
| Windows 避坑 | 完成 | `agents/__init__.py`、`service.py` |
| 治理：policy、審批、稽核 | 完成 | `policy.py`、`service.py`、`store.py` |
| **不同 harness 在 terminal 直接對話** | 完成 | `ask_agent`、`fleet ask`、`mcp_stdio.py` |
| **多個 agent 互相討論** | 完成 | `conversations.py`、Rooms 分頁 |
| 任何 harness 都能接（Claude Code、Codex、Antigravity…） | 完成；Antigravity 未實測 | HTTP 與 stdio 兩種接法 |
| 手機入口：PWA、一鍵動作、推播 | 完成 | `web/`、`notify.py` |
| **手機控制電腦，可獨立** | 完成（網頁版） | `pc_remote/` |
| 雲打地的反向通道 | 完成 | `link.py` |
| 派雲端還是地端的路由規則 | 完成 | `fleet.place()` |
| 雲地 ping-pong 交接、離線等待、續跑 | 完成 | `conversations.py` |
| 雲端可擴展、先便宜後昂貴 | 設計與階段 1 映像完成；階段 2 以上未實作 | 第 8.4 節、`deploy/` |
| 沒有雲端時 UI 的顯示 | 完成（「Cloud hub · not open yet」） | `views/fleet.js` |
| 私有算力池：能力宣告、媒合、計量 | 完成 | `fleet.py`、`store.usage()` |
| 冪等、逾期、callback 簽章 | 完成 | — |
| 單一任務中途暫停等地端（`WAITING_FOR_EDGE`） | 未做 | — |
| Telegram 內嵌按鈕審批 | 未做 | 目前只推播並附連結 |
| 手機原生 App | 未做 | API 已是穩定合約 |
| 語音 agent manager 整合 | 未做 | 可接 REST / MCP |
| 用量配額、熱重載、速率限制 | 未做 | — |
| 公開算力市集、金流 | 不做 | 見第 9 節 |

### 15.2 已驗證

環境：Windows 11，同一台機器上的三個節點（兩個 edge、一個標為 cloud 的 hub），經 localhost。

- 59 個自動化測試全部通過。
- **Harness 對 harness**：
  - Claude Code（HTTP MCP）用 `ask_agent` 問另一個節點的 Codex，同一個 thread 追問成功。
  - Codex（stdio 橋接）用 `ask_agent` 問另一個節點的 Claude 成功。
  - `fleet ask` 在 terminal 問 Codex，接續 thread 時對方記得前一題的答案。
- **Room**：節點 A 的 Claude 與節點 B 的 Codex 輪流發言並達成結論；人插話後 Claude 以 resume session 只收到新訊息。
- **反向通道**：hub 經真實 HTTP 長輪詢派工給只連出的節點。
- **自動派工**：`requires: ["gpu"]` 選到帶該標籤的節點。
- **pc_remote**：狀態、白名單動作、剪貼簿往返（含中文、多行、空字串）、檔案瀏覽與上傳、截圖，都在真實機器上跑過。
- **Web UI**：Fleet、Rooms、聊天、任務、審批、稽核、PC Remote 各頁在手機寬度操作過。
- **Docker 映像**：建置成功並回應 `/healthz`。

### 15.3 尚未驗證

- 兩台實體機器經 ZeroTier / Tailscale（目前都是 localhost）。
- 任何 AWS 資源：沒有建立，階段 1 的步驟沒有在 AWS 上跑過。
- Antigravity：沒有實測，只確認 stdio 橋接對 Codex 可用。
- Codex 的 Streamable HTTP 接法（`--url`）：只測過 stdio。
- pc_remote 的媒體鍵與電源：只用替身測過，沒有真的觸發；macOS / Linux 分支未執行。
- Telegram、webhook、HTTP 記憶來源對真實服務。

## 16. 路線圖

| 階段 | 內容 |
|---|---|
| 1 | 兩台實體機器經 ZeroTier 實測；在 Antigravity 上實測 stdio 橋接 |
| 2 | AWS 階段 1：建一台 hub，地端用 uplink 連上 |
| 3 | Telegram 審批按鈕；用量配額 |
| 4 | pc_remote：原生 App（同一組 API）、觸控板與鍵盤輸入 |
| 5 | AWS 階段 2：PostgreSQL 後端、S3 log |
| 6 | 單一任務的 `WAITING_FOR_EDGE`；對話的主持人策略；語音整合 |

## 17. 開發與測試

```bash
uv sync
uv run pytest            # 59 tests；用假的 command agent，不需要 claude / codex，不花 token
uv run fleet --help
uv run pc-remote serve --help
```

測試檔與涵蓋範圍：

| 檔案 | 涵蓋 |
|---|---|
| `test_service.py` | 任務生命週期、政策、審批、取消、逾時、冪等、稽核鏈 |
| `test_api.py` | REST 驗證與權限、錯誤碼、MCP 工具 |
| `test_peers.py` | 節點轉送、身分傳遞、權限上限、跨節點自動派工 |
| `test_conversations.py` | 輪流發言、結束條件、插話、停止、每輪走審批、重啟續跑 |
| `test_direct_line.py` | `ask` 與 thread、慢回覆、stdio 橋接 |
| `test_link_and_placement.py` | 反向通道、自動派工、用量 |
| `test_remote.py` | pc_remote 內嵌與獨立執行、權限、檔案邊界、不依賴 fleet |

目錄：

```
src/a2a_fleet/          核心與入口
  agents/               agent adapter
  web/                  Fleet UI（app.js、lib.js、views/）
src/pc_remote/          手機控制電腦（獨立套件）
  web/                  PC Remote UI
deploy/                 Dockerfile、hub 與 uplink 設定範例
tests/
docs/img/
```
