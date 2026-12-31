# a2a-fleet 架構

這份文件給要讀懂或修改程式的人。安裝與使用請看 [README](README.md)；協作規則看 [AGENTS.md](AGENTS.md)。

## 目錄

1. [功能地圖](#1-功能地圖)
2. [系統架構](#2-系統架構)
3. [主要流程](#3-主要流程)
4. [後端設計](#4-後端設計)
5. [治理與安全模型](#5-治理與安全模型)
6. [安裝、探索與配對的設計](#6-安裝探索與配對的設計)
7. [雲地整合與 AWS 分階段部署](#7-雲地整合與-aws-分階段部署)
8. [私有算力池](#8-私有算力池)
9. [手機控制電腦（pc_remote）](#9-手機控制電腦pc_remote)
10. [前端設計](#10-前端設計)
11. [UI / UX 設計](#11-ui--ux-設計)
12. [擴充點](#12-擴充點)
13. [設計決定與已知限制](#13-設計決定與已知限制)

---

## 1. 功能地圖

每個框是一塊功能，框裡是它包含的能力。實線框是已實作，虛線框是尚未建立。

```mermaid
flowchart TB
  subgraph ENTRY["① 入口 · 從哪裡進來"]
    direction LR
    E1["MCP<br/>Claude Code · Codex · Antigravity<br/>（HTTP 或 stdio 橋接）"]
    E2["CLI<br/>fleet ask · run · pair"]
    E3["Web UI<br/>電腦版面 · 手機版面"]
    E4["REST API<br/>捷徑 · 腳本"]
  end
  subgraph TALK["② 溝通 · agent 之間做什麼"]
    direction LR
    T1["派工<br/>start_task → 摘要 + session"]
    T2["直接對話<br/>ask_agent，thread 有記憶"]
    T3["多方討論 Rooms<br/>輪流發言、人可插話"]
  end
  subgraph GOV["③ 治理 · 每個請求依序經過 1 → 4，全程寫入稽核鏈"]
    direction LR
    G1["1 身分與角色<br/>viewer · operator · admin"]
    G2["2 硬限制<br/>agent、目錄白名單"]
    G3["3 政策規則<br/>allow · deny · 需審批"]
    G4["4 人工審批<br/>UI · CLI · 聊天機器人<br/>Telegram · LINE · Slack"]
    G5[("稽核鏈<br/>可驗證是否被竄改")]
  end
  subgraph RUN["④ 執行 · 在哪台跑、用誰跑"]
    direction LR
    R1["自動派工<br/>標籤 + 負載"]
    R2["Agent adapter<br/>claude · codex · antigravity<br/>command · action"]
    R3["記憶參照<br/>mem://… 由執行端拉"]
    R4["用量計量<br/>誰用了多少"]
  end
  subgraph NET["⑤ 連線 · 機器怎麼加入與互通"]
    direction LR
    N1["安裝與設定<br/>install · fleet setup"]
    N2["探索<br/>掃 ZeroTier 子網"]
    N3["配對<br/>一次性配對碼"]
    N4["HTTP peer<br/>內網直連"]
    N5["反向通道<br/>NAT 後主動連出"]
  end
  subgraph PC["⑥ 電腦控制 pc_remote · 可獨立"]
    direction LR
    P1["狀態"]
    P2["白名單動作"]
    P3["剪貼簿"]
    P4["檔案"]
    P5["螢幕截圖"]
    P6["媒體鍵 · 電源"]
  end
  subgraph CLOUD["⑦ 雲端 hub · AWS（尚未建立）"]
    direction LR
    C1["階段 1：單機 + SQLite<br/>映像檔已備妥"]
    C2["階段 2 以上：受管服務<br/>尚無程式碼"]
  end
  ENTRY --> TALK --> GOV --> RUN --> NET
  ENTRY -- "Web UI" --> PC
  PC -. "操作同樣寫入稽核鏈" .-> GOV
  NET -. "之後" .-> CLOUD
  classDef planned stroke-dasharray: 5 4
  class CLOUD,C1,C2 planned
```

| 區塊 | 一句話 | 主要程式 |
|---|---|---|
| 入口 | 人與 harness 從哪裡進來。四種入口共用同一套核心，不含業務邏輯 | `entry/`、`cli/`、`web/` |
| 溝通 | agent 之間做什麼：派一件事、直接對話、多方討論 | `core/service.py`、`conversations/` |
| 治理 | 每個請求都要過的關卡，以及事後可查的紀錄 | `auth.py`、`core/policy.py`、`core/store.py`、`bots/` |
| 執行 | 在哪台跑、用哪個 agent、帶什麼上下文、用了多少 | `net/fleet.py`、`agents/`、`core/memory.py` |
| 連線 | 機器怎麼加入、怎麼找到彼此、怎麼互通 | `net/`、`cli/setup.py`、`cli/zerotier.py`（安裝 ZeroTier、加入網路） |
| 電腦控制 | 用手機或另一台電腦操作這台電腦；獨立套件 | `pc_remote/` |
| 雲端 | 之後加入的 AWS hub；現在只有映像檔與設定範例 | `deploy/` |

## 2. 系統架構

### 2.1 機器之間

```mermaid
flowchart LR
  subgraph Desktop["桌機 node"]
    CC["Claude Code"]
    DA["fleet daemon"]
  end
  subgraph Laptop["筆電 node"]
    CX["Codex / Antigravity"]
    LA["fleet daemon"]
    AG["headless agents<br/>claude · codex · agy"]
  end
  subgraph Cloud["雲端 hub（AWS，尚未建立）"]
    HA["fleet daemon<br/>node_kind = cloud"]
  end
  Phone["手機或另一台電腦的瀏覽器"]
  CC -- "MCP" --> DA
  CX -- "MCP（HTTP 或 stdio 橋接）" --> LA
  Phone -- "Web UI + REST" --> DA
  DA <-- "ZeroTier 上的 HTTP peer<br/>（用配對碼建立）" --> LA
  LA --> AG
  LA -. "uplink：主動連出、長輪詢" .-> HA
  DA -. "uplink" .-> HA
```

每台機器跑同一份程式。地端與雲端的差別只在設定檔（`node_kind`、`peers`、`uplinks`）。

### 2.2 一個節點內部

上層只依賴下層；入口不含業務邏輯。

```mermaid
flowchart TB
  subgraph Surfaces["入口"]
    MCP["entry/mcp_server.py"]
    STDIO["entry/mcp_stdio.py"]
    REST["entry/api/"]
    WEB["web/ · pc_remote/web/"]
    CLI["cli/main.py · cli/setup.py"]
  end
  AUTH["auth.py<br/>token → Principal（角色、scope）"]
  subgraph Core["核心"]
    CONV["conversations/<br/>rooms、direct line"]
    PAIR["pairing.py · discovery.py · state.py<br/>配對、探索、持久化"]
    FLEET["fleet.py<br/>節點路由、自動派工"]
    SVC["service.py<br/>提交、審批、佇列、執行"]
  end
  BOT["bots/<br/>telegram、line、slack、discord"]
  subgraph Plugins["可替換的部分（各有註冊表）"]
    TR["transports.py · link.py<br/>http、mailbox"]
    AD["agents/<br/>claude、codex、antigravity、command、action"]
    MEMR["memory.py"]
    NOT["notify.py<br/>webhook、交給它的 notifier"]
    POL["policy.py"]
  end
  ST["store.py<br/>SQLite：任務、對話、稽核鏈"]
  PCR["pc_remote（獨立套件）"]
  STDIO --> MCP
  MCP --> AUTH
  REST --> AUTH
  WEB --> REST
  CLI --> REST
  AUTH --> CONV
  AUTH --> PAIR
  AUTH --> FLEET
  AUTH --> PCR
  CONV --> FLEET
  PAIR --> FLEET
  FLEET --> SVC
  FLEET --> TR
  SVC --> POL
  SVC --> AD
  SVC --> MEMR
  SVC --> NOT
  SVC --> ST
  BOT -- "決定、派工" --> SVC
  BOT -- "登記收通知" --> NOT
```

三個貫穿全體的設計決定：

1. **入口不含邏輯**。MCP、REST、CLI、UI 都只是轉接，所以新增入口（原生 App、語音）不用動核心。權限也不在入口檢查：`Fleet`、`ConversationManager`、`PairingManager` 的每個方法都拿呼叫者並自己檢查 scope（`tests/test_scope_checks.py` 不經入口直接驗證），所以新的入口忘不掉。
2. **對話建立在任務之上**。Rooms 和 direct line 的每一輪都是一個任務，治理只需要做一次。聊天機器人派的工作也是任務。
3. **節點都是同一份程式**，而且**設定檔歸使用者、狀態檔歸程式**：`fleet.toml` 永遠不會被程式改寫，配對學到的東西寫在旁邊的 `managed.toml`。

### 2.3 功能之間的獨立性

每一塊功能都可以在沒有上層功能的情況下運作。這是刻意的：本機之間的使用不該依賴雲端，電腦控制不該依賴 fleet。

| 你只想要 | 需要的部分 | 不需要 |
|---|---|---|
| 一台電腦上派工給自己的 agent、有審批與稽核 | `core` | 其他節點、配對、ZeroTier、雲端 |
| 自己的幾台電腦互相派工與對話 | `core` + `net`（ZeroTier 內網的 HTTP peer） | 雲端 hub、反向通道、聊天機器人 |
| 多個 agent 的討論室 | 上面再加 `conversations` | 雲端 |
| 手機或另一台電腦操作這台電腦 | `pc_remote`（可單獨執行 `pc-remote serve`） | 整個 fleet |
| 聊天軟體通知與審批 | `core` + `bots`（Telegram 不需要公開網址） | 其他節點、雲端 |
| 從外面連回家、跨 NAT | 再加一台 hub 與 `uplinks` | 只有這裡才需要雲端 |
| 把機器分給別人用並限制用量 | 再加 `pool`（`[pool.quotas]`） | 雲端（跨節點的總額度才需要） |

對應到設定檔：沒有 `[[peers]]` 就是單機；沒有 `[[uplinks]]` 就不碰雲端；`[remote] enabled = false`（或環境裡沒有 `pc_remote` 套件）就沒有電腦控制；沒有 `[notifiers.*]` 就沒有聊天機器人。每一項都是「不設定就不存在」，而不是「要另外關掉」。

## 3. 主要流程

### 3.1 一個請求走過的路

```mermaid
flowchart LR
  A["入口<br/>MCP · REST · CLI · UI"] --> B["身分<br/>bearer token → 角色"]
  B --> C["路由<br/>本機 · peer · auto"]
  C --> D["硬限制<br/>agent 存在、目錄在白名單"]
  D --> E["政策規則<br/>allow · deny · require_approval"]
  E --> F["人工審批<br/>UI · CLI · 聊天機器人"]
  F --> G["執行<br/>headless agent"]
  G --> H["回傳<br/>摘要 + session_id"]
  B -.-> L[("稽核鏈")]
  D -.-> L
  E -.-> L
  F -.-> L
  G -.-> L
```

### 3.2 新電腦加入：安裝、探索、配對

```mermaid
sequenceDiagram
  participant A as 桌機（已在 fleet 裡）
  participant B as 新電腦
  Note over B: install.ps1 / install.sh<br/>→ fleet setup：偵測 ZeroTier IP、寫設定、產生 admin token
  Note over B: fleet serve
  A->>A: fleet pair（或 UI「Show a code here」）→ 顯示 482-913
  B->>B: fleet pair 482-913
  B->>A: 逐一詢問 ZeroTier 子網 GET /pair/hello
  A-->>B: { node: "desktop", pairing_open: true }
  B->>A: POST /pair/claim { code, 我的名字, 我的 port, 給 A 用的 token }
  A->>A: 驗證配對碼（一次性、10 分鐘、錯 5 次鎖定）<br/>把 B 存成 peer、發給 B 一個 token
  A-->>B: { node: "desktop", 給 B 用的 token }
  Note over A,B: 雙方立刻可以互相派工（不用重啟），並寫入各自的 managed.toml
```

### 3.3 Harness 對 harness（direct line）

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
  Note over LA,CX: 同一個 thread 會 resume 同一個 session，對方記得前文
```

### 3.4 多方討論（room）

```mermaid
flowchart LR
  H["人或 harness<br/>start_conversation"] --> O["主持節點的協調器"]
  O -- "第 1 輪：任務" --> A["claude @ 桌機"]
  A -- "訊息" --> O
  O -- "第 2 輪：任務" --> B["codex @ 筆電"]
  B -- "訊息" --> O
  O -- "第 3 輪：任務" --> C["antigravity @ 桌機"]
  C -- "訊息" --> O
  O -. "直到有人說 [[DONE]]、達到回合上限、或被停止" .-> O
```

協調器的每一輪分三步，各是一個函式：`_submit_when_reachable`（節點離線就等）→ `_follow`（跟著任務直到結束，人按停止就取消）→ `_record`（把結果變成訊息，或結束對話）。每一步之後狀態都存進 SQLite，每一輪帶冪等鍵，所以節點重啟會自動接續而不重跑。

### 3.5 雲打地（反向通道）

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

## 4. 後端設計

### 4.1 模組

程式依功能地圖分層，每一層只能匯入它下面的層：

```
src/a2a_fleet/
  cli/              程式的進入點（fleet 指令）；唯一可以組裝全部的地方
    main.py           日常指令：serve、run、ask、ls、log、approve…
    setup.py          加入 fleet：setup、discover、pair、connect、autostart
    zerotier.py       fleet zerotier 指令（實作在 host/zerotier.py）
    tray.py           fleet tray（Windows 背景圖示，看顧節點）、fleet upgrade
  app.py            組裝 ASGI app
  entry/            ① 入口：不含業務邏輯
    api/              REST，依領域分檔：tasks、conversations、pairing、link、public
    mcp_server.py     MCP 工具
    mcp_stdio.py      stdio ↔ HTTP 橋接
  conversations/    ② 溝通：討論室與直接對話（建立在 net 與 core 之上）
    model.py          對話是什麼：參與者、訊息、紀錄
    turns.py          誰先講（策略）、對每個參與者說什麼（prompt）
    manager.py        協調器：開始、插話、ask、停止、回合迴圈
  net/              ⑤ 連線：節點怎麼找到彼此、怎麼互通（建立在 core 之上）
    fleet.py          多節點路由、auto 派工；peer 可在執行中新增與移除。回傳 `Task`、`LogChunk`、`AuditEvent`，
                      peer 的回應只在這裡驗證一次（多的欄位忽略、少的用預設值；讀不懂的回 502）
    transports.py     PeerTransport 介面與 http 實作
    link.py           mailbox transport（hub 端）與 LinkClient（地端主動連出）
    discovery.py      找出 ZeroTier 介面與子網，逐一詢問 /pair/hello
    pairing.py        配對碼視窗、claim / join、撤銷、為本機 harness 發 token
  core/             ③④ 一個節點自己做的事；完全不知道有其他節點
    service.py        任務：提交、審批、取消、佇列、狀態轉換
    process.py        子程序：啟動、餵 prompt、砍掉整個程序樹
    policy.py         硬限制與政策規則
    errors.py         請求的錯誤類別與各自的 HTTP 狀態碼（FleetError、NotFound、Conflict、Refused…）
    store.py          儲存介面 Store、工廠 open_store 與 SQLite 後端：任務、對話、雜湊鏈稽核、用量彙總
    memory.py         memory_ref 解析與 provider 註冊表
    notify.py         推播：webhook，以及交給它的 notifier（bot 就是這樣進來的）
  bots/             聊天機器人：ChatBot 樣板 + telegram、line、slack、discord，以及 webhook 路由（在 core 之上，由 app 掛上）
  pool/             選用：每人用量配額（只有設定了才會掛上去）
  plugins.py        外掛的約定：setup(ctx)、PluginContext、匯入 plugins 列的模組
  agents/           agent adapter：claude、codex、antigravity、command、action
  host/             這台電腦：ZeroTier 與 agent CLI 的狀態與安裝（只跑固定的官方安裝程式）；fleet setup 與 Settings 頁共用。`updates.py` 找、核對、安裝新版
  auth.py           token → Principal（角色、scope）
  config.py         fleet.toml 的 schema 與範本；載入時合併 managed.toml（`[remote]` 只當成一般資料，不匯入 pc_remote）
  state.py          程式管理的狀態檔：managed.toml、admin.token
  models.py         DelegationPacket、Task、TaskStatus、LogChunk、AuditEvent
  web/              Fleet UI
src/pc_remote/      ⑥ 電腦控制（獨立套件，不匯入 a2a_fleet）
```

```mermaid
flowchart TB
  CLI["cli/"] --> APP["app.py"]
  APP --> ENTRY["entry/"]
  ENTRY --> CONV["conversations/"]
  CONV --> NET["net/"]
  NET --> CORE["core/"]
  CORE --> PLUG["agents/"]
  PLUG --> BASE["auth · config · state · models"]
  APP -- "setup(ctx)" --> OPT["bots/ · pool/ · 設定檔的 plugins"]
  OPT --> CORE
  APP -.-> PCR["pc_remote（獨立）"]
```

`bots` 與 `pool` 不在主線上：`core` 不匯入它們，只有 `app` 認識它們，並用和外掛相同的 `setup(ctx)` 把它們掛到節點上（見第 12 節）。聊天機器人會呼叫 `service.submit` / `service.decide`，所以它在 `core` 之上；`core` 只提供 `NotificationHub.add(name, notify)` 讓人把 notifier 交給它，沒有 `bots` 套件也能執行。

這個方向由 `tests/test_architecture.py` 把關：它讀每個檔案的 import，對照允許的依賴表，有人加了反向依賴 CI 就會失敗。`pc_remote` 只有 `app.py` 可以匯入，而且是在掛載時才匯入：沒裝這個套件，節點照常運作。要找某個功能，先看功能地圖的區塊，再進對應的資料夾。

### 4.2 派工封包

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
| `resume_session` | 接續先前任務回傳的 `session_id`。同一節點上同一個 agent 的同一個 session 一次只跑一個任務，其餘維持 queued 並在 `meta.waiting_for` 記下正在用它的任務 |
| `callback` | 完成時要通知的 notifier 名稱 |
| `idempotency_key` | 同一呼叫者重送相同 key 會拿到原任務 |
| `labels` | 自由標籤；對話的回合會帶 `conversation` 與 `participant` |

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

對話的狀態較簡單：`running` → `completed` / `stopped` / `failed`，並可由新訊息重新打開。回合進行中時 `current` 欄位顯示誰在發言與該任務的狀態（含 `waiting_for_node`、`pending_approval`）。

### 4.4 執行細節（Windows 的坑在這裡處理）

| 問題 | 處理方式 |
|---|---|
| `claude` 是 `.cmd` shim，無法直接啟動 | 找到後改用 `cmd.exe /d /c <path>` |
| 引號地獄、中文 prompt 壞掉 | prompt 一律走 stdin；命令列只有固定旗標 |
| 非互動環境 PATH 不同 | 找不到時明確報錯，可在 `agents.<name>.command` 填絕對路徑 |
| 長 log 塞爆呼叫端 | 輸出直接寫入本地檔案，用 offset 分段讀；分段切在字元邊界上，中文不會被切壞 |
| Python 寫的 agent 在 Windows 用 ANSI 編碼讀 stdin | 預設給子程序 `PYTHONUTF8=1`，prompt 與輸出一律 UTF-8 |
| Headless 權限確認卡死 | 權限由**執行節點**的設定或 `extra_args` 決定，呼叫端不能指定 |
| 取消時子程序殘留 | Windows 用 `taskkill /T /F`，POSIX 用 process group |

內建 agent 種類：

| `kind` | 啟動方式 | 結果解析 |
|---|---|---|
| `claude` | `claude -p --output-format stream-json --verbose [--resume id]` | `result` 事件的文字、`session_id`、花費（`total_cost_usd`） |
| `codex` | `codex exec [resume id] --json --skip-git-repo-check -` | 最後一則 `agent_message`、`thread_id`；不回報花費 |
| `antigravity` | `agy --input-format stream-json --output-format stream-json [--conversation id]`；prompt 以一行 NDJSON 從 stdin 送入 | `result` 事件的 `response`、`conversation_id`；不回報花費 |
| `command` | 任何從 stdin 讀 prompt 的 CLI（本地模型、其他 harness 的 headless 模式、自訂腳本） | 輸出尾段為摘要；不回報花費 |
| `action` | 白名單動作表；`instruction` 只是動作名稱，不會被執行 | 同上 |

花費的計量與 harness 無關：adapter 把這次執行的花費放在 `AgentResult.cost_usd`（不知道就留 `None`），service 存到任務的 `cost_usd`，`Store.usage` 加總的就是這個欄位。這個欄位出現之前存下的任務只有 Claude Code 的 `meta.total_cost_usd`，查詢時仍會算進去。目前內建的 adapter 只有 `claude` 會填：`codex` 與 `antigravity` 這裡解析的事件裡沒有價格（這一點是讀程式與測試用的輸出樣本確認的，沒有實際執行這兩個 CLI 驗證）。

### 4.5 REST API（`/api/v1`）

所有 `/api/v1` 端點都需要 `Authorization: Bearer <token>`。下表的 scope 由路由背後的 `Fleet`、`ConversationManager`、`PairingManager` 檢查，不是路由本身。任務、用量、稽核端點接受 `?node=`；對話與配對只作用在收到請求的節點。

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
| `GET /settings` | read | 這台（或 `?node=`）的 ZeroTier（是否安裝、service、加入的網路與核准狀態、overlay 位址）、三種 agent CLI（是否安裝、路徑、這台是否提供）、進行中的安裝與輸出 |
| `POST /settings/install` | admin | `{"what": "zerotier"|"claude"|"codex"|"antigravity"}`：在**這台**背景執行官方安裝程式（固定指令，不接受呼叫者給的指令）；agent 裝好後寫進 managed.toml 並立刻提供，不用重啟。帶別台的 `?node=` 會被拒絕 |
| `POST /settings/agents/{kind}/enable` | admin | CLI 已安裝但這台沒提供時，開始提供 |
| `POST /settings/zerotier/join` | admin | 透過 ZeroTier 本機 API 加入網路（不需系統管理員權限，和 ZeroTier 自己的 App 一樣） |
| `GET /threads` | read | 這個節點（或 `?node=`）最近 500 個任務依「串」分組：同一個 agent session 的任務一串，沒有 session 的任務自成一串，屬於對話的任務不列（對話本身就是它們的串）。每串有 `key`、agent、標題、輪數、最後結果、`in_use`、`pending_approval` |
| `GET /thread?key=` | read | 一條串的每一輪（由舊到新）。`task:<id>` 在 agent 回報 session 後會改成 `<agent>:<session>`，回應裡的 `key` 是目前的值 |
| `GET /pool/quota` | read | 呼叫者在目前時間窗的用量與上限（沒設定 `[pool.quotas]` 時回 `{"enabled": false}`） |
| `GET /audit`、`/audit/verify` | read | 稽核事件、驗證雜湊鏈 |
| `POST /pair/open`、`GET /pair/status` | admin | 顯示一次性配對碼；查詢是否已有人配對 |
| `POST /pair/join` | admin | 用對方顯示的配對碼加入 |
| `DELETE /peers/{name}` | admin | 取消配對並撤銷對方的 token |
| `POST /tokens` | admin | 為本機的 harness 發 token（`fleet connect` 用） |
| `GET /discover` | admin | 在 ZeroTier 子網找其他節點 |
| `POST /link/poll`、`/link/respond` | 節點 token | 反向通道，只給地端節點用 |
| `/remote/*` | read / control | 電腦控制 |

不需要 token 的端點只有四個，各有自己的憑證：

| 路徑 | 用途 |
|---|---|
| `GET /healthz` | 存活檢查 |
| `GET /pair/hello` | 探索用：回節點名稱、版本、是否正在顯示配對碼 |
| `POST /pair/claim` | 以配對碼換 token；配對碼就是憑證 |
| `POST /bots/<name>/webhook` | 聊天平台送來的事件；平台的簽章就是憑證 |

互動式文件在 `/docs`。錯誤一律回 `{"detail": "原因"}`，狀態碼如下：

| 狀態碼 | 意思 | 程式裡的錯誤類別（`core/errors.py`） |
|---|---|---|
| `401` | 沒有或錯誤的 token | （驗證中介層） |
| `403` | 權限不足、配對碼錯誤 | `PermissionError`、`PairingError` |
| `404` | 找不到任務、對話、節點 | `NotFound` |
| `409` | 狀態不允許（已決定、還在回覆中、已停止） | `Conflict` |
| `422` | 被拒絕：違反硬限制或政策、`memory_ref` 錯誤、參數錯誤 | `Refused`（`PolicyError` 是同一個類別）、`MemoryRefError` |
| `429` | 用量配額已滿，時間窗移動後會再開放 | `QuotaExceeded` |
| `503` | `auto` 派工時沒有在線節點符合 agent 與標籤 | `NoCapacity` |
| `502` | 對方節點連不上 | `PeerError` |
| `500` | 程式錯誤：不屬於上面任何一類的例外 | — |

這些類別都繼承 `FleetError`，自帶狀態碼；`app.py` 只有一個處理它們的地方（另加 `PermissionError` → `403`）。peer 回的錯誤保留原狀態碼。MCP 工具遇到這些錯誤時，agent 會看到同一句原因；其他例外只會看到「Error executing tool」。

### 4.6 MCP 工具

| 類別 | 工具 |
|---|---|
| 節點 | `list_nodes` |
| 派工 | `start_task`、`wait_task`、`get_status`、`get_log`、`cancel_task`、`list_tasks`、`list_sessions` |
| 直接對話 | `ask_agent`、`get_reply` |
| 多方對話 | `start_conversation`、`get_conversation`、`post_message`、`stop_conversation`、`list_conversations` |

回傳一律是精簡格式。會等待的工具最多等 50 秒，沒完成就再呼叫一次。**沒有審批工具**：審批是人的動作，只能從 UI、CLI、REST 或聊天機器人的按鈕進行。

### 4.7 資料儲存

| 位置 | 內容 | 誰寫 |
|---|---|---|
| `fleet.toml` | 節點設定 | 你（程式只在 `fleet init` / `setup` / `token new` 時寫入，之後不改寫） |
| `managed.toml` | 配對得到的 peer（含我方在對方的 token）、我方發出的 token 雜湊 | 程式（配對、`fleet connect`） |
| `admin.token` | 本機 admin token，讓本機的 `fleet` 指令免設定 | `fleet setup` |
| `<data_dir>/fleet.db` | SQLite（WAL）：`tasks`、`conversations` 各是索引欄位加一份 JSON 文件；`audit` 只增不改 | 程式 |
| `<data_dir>/logs/<task_id>.out\|.err` | agent 的原始輸出 | 程式 |

儲存後端可以換：其他程式只依賴 `core/store.py` 的 `Store` 介面（一個 Protocol，列出目前用到的每個方法），而且只透過 `open_store(cfg)` 取得實例；它依 `[store] kind`（預設 `sqlite`）從註冊表 `STORES` 挑後端，不認得的種類在啟動時報錯。現在只有 SQLite 一個後端。

`managed.toml` 與 `admin.token` 以「先寫暫存檔再置換」的方式寫入，在 POSIX 上權限是 600。超過 `retention_days` 的已結束任務與 log 會清掉；稽核不清。

### 4.8 聊天機器人樣板

所有平台共用一個樣板類別 `bots.ChatBot`；平台子類別只回答「怎麼跟這個平台說話」。

| 樣板（`ChatBot`）負責 | 平台子類別負責 |
|---|---|
| 把事件變成訊息，審批請求加上 Approve / Reject | `send(text, link, actions)`：送出一則訊息 |
| 白名單：只有 `allow`（預設是 `chat_id`）裡的人能決定 | `reply(incoming, text)`：回覆一次按壓或指令 |
| 以 `<平台>:<notifier 名稱>` 的身分做決定並寫入稽核 | 輪詢型：`fetch()` 回傳新事件 |
| 文字指令，一個指令一個方法（`cmd_<動詞>`）：審批（`pending`、`approve`、`reject`）與派工（`menu`、`do`、`run`、`status`、`agents`） | Webhook 型：`verify()` 驗簽章、`parse()` 解析事件 |
| 輪詢迴圈、webhook 進入點（`/bots/<name>/webhook`，由 `bots.setup(ctx)` 用 `ctx.add_router` 掛上；不在 `/api/` 下所以不需要 token，憑證是平台的簽章） | |

```mermaid
flowchart LR
  EV["事件<br/>approval.requested · task.finished"] --> T["ChatBot.notify()<br/>組訊息、決定要不要按鈕"]
  T --> S["子類別 send()"]
  S --> P(("聊天平台"))
  P -- "按鈕或文字" --> R["子類別 fetch() 或 verify()+parse()"]
  R --> D["ChatBot.dispatch()<br/>白名單 → 決定或指令"]
  D --> SVC["service.decide()<br/>照常走審批規則與稽核"]
  D --> RP["子類別 reply()"]
```

| 平台 | 收事件的方式 | 需要公開網址 | 按鈕審批 | 設定 |
|---|---|---|---|---|
| Telegram | 長輪詢 | 不需要 | 有 | `bot_token_env`、`chat_id` |
| LINE | Webhook（`x-line-signature`，HMAC-SHA256） | **需要** HTTPS | 有 | `bot_token_env`、`secret_env`、`chat_id` |
| Slack | Webhook（`v0` 簽章，五分鐘內有效） | **需要** HTTPS | 有 | `bot_token_env`、`secret_env`、`chat_id`、`allow` |
| Discord | 不接收 | 不需要 | 沒有（只附連結） | `url` 或 `secret_env` |

新增一個平台就是一個小檔案（`tests/test_bots.py` 裡有一個完整可跑的例子）：

```python
from a2a_fleet.bots import ChatBot, Incoming, register_bot

@register_bot("myplatform")
class MyBot(ChatBot):
    receives = "webhook"                      # 或 "poll"；只送不收則為 None

    def send(self, text, link, actions): ...  # 呼叫平台的送訊息 API
    def verify(self, headers, body): ...      # 驗證平台的簽章
    def parse(self, headers, body): ...       # 回傳 [Incoming(sender=..., press=... 或 text=...)]
    def reply(self, incoming, text): ...      # 回覆
```

### 4.9 記憶參照的來源

`memory_ref`（`mem://<namespace>/<key>`）由執行節點解析，派工的人只傳參照。格式錯誤或沒有對應來源時在提交當下就回 `422`。

| `kind` | 參照的意思 | 設定 |
|---|---|---|
| `file` | `<root>/<namespace>/<key>`（可省略 `.md`、`.txt`） | `root` |
| `http` | `GET <url>`，`{namespace}` 與 `{key}` 會被代入 | `url`、`token_env` |
| `memory-hub` | personal-memory-hub 的 wiki 頁面：`mem://<wiki 名稱或 id>/<頁面 id>` | `url`（預設 `http://127.0.0.1:8424`）、`options.team_id`、`options.user_id` |

`memory-hub` 來源呼叫的是該專案知識服務的 API（列出 wiki、讀頁面），與它自己的 MCP server 用的是同一組。頁面名稱可以是中文。

## 5. 治理與安全模型

| 機制 | 內容 |
|---|---|
| Token | 設定檔只存 SHA-256；產生時顯示一次 |
| 角色 | `viewer`（read）、`operator`（read、run、control）、`admin`（另加 approve、admin） |
| 硬限制 | 未知 agent、不在 `allowed_workdirs` 的目錄，直接拒絕並記入稽核 |
| 政策規則 | 依序比對 `agents`、`callers`、`workdirs`、`instruction_regex`，第一條命中的生效。轉送來的呼叫者是 `節點>…>發起者`，`callers` 比對其中任何一跳 |
| 審批 | 需要 `approve`；預設不能審批自己的任務（以原始發起者判斷，不看經過哪台）；決定只接受一次；逾時的請求在決定當下就會被擋，不等清理程序 |
| 審批的入口 | Web UI、`fleet approve`、REST、聊天機器人的按鈕（Telegram、LINE、Slack）。**MCP 沒有審批工具**：agent 不能批准 agent |
| 聊天機器人 | 只接受白名單裡的發話者；以 `<平台>:<notifier>` 的身分記錄；白名單外的按壓、簽章錯誤的 webhook 都被拒絕並寫入稽核 |
| 稽核鏈 | 竄改任何一筆，`audit/verify` 會指出斷點。任務、對話、配對、電腦控制都記在同一條鏈上 |
| 綁定位址 | 預設 `127.0.0.1`；`fleet setup` 會選 ZeroTier 位址；設成 `0.0.0.0` 會拒絕啟動 |
| 配對 | 六位數、一次性、10 分鐘有效、錯 5 次鎖定；只有 admin 能開啟或加入 |
| 跨節點身分 | 轉送時對方記為 `desktop>phone`；只有 `forwarder` token 能轉述 |
| 跨節點權限 | 轉送請求的權限以 peer token 的角色為上限；經 hub 來的請求以 uplink 的 `role` 為上限 |
| 反向通道 | 只有與 peer 同名的 token 能收該 peer 的信；地端只接受 `/api/v1` 下的請求 |
| Webhook | `HMAC-SHA256` 簽章（`X-Fleet-Signature`） |

## 6. 安裝、探索與配對的設計

目標：在另一台電腦上，從零到能互相派工，不需要複製 token、不需要手改設定檔。

| 步驟 | 指令 | 做了什麼 | 設計考量 |
|---|---|---|---|
| 安裝 | `install.ps1` / `install.sh` | 裝 uv（若沒有）、用 `uv tool install` 裝 `fleet` 與 `pc-remote`、執行 `fleet setup` | 不需要先有 Python 環境；可重複執行來升級 |
| 設定 | `fleet setup` | 偵測 ZeroTier 位址當作 `bind_host`、建立工作目錄、寫 `fleet.toml`、產生 admin token 並存成 `admin.token` | 沒有 ZeroTier 時只聽 `127.0.0.1` 並明講；再跑一次不會改任何東西 |
| 探索 | `fleet discover` | 走訪 ZeroTier 子網的每個位址，問 `GET /pair/hello` | 只掃 overlay 介面，不掃實體區網與網際網路；大於 /20 的子網拒絕掃描 |
| 配對 | `fleet pair` ↔ `fleet pair <code>` | 一邊顯示配對碼，另一邊找到它並交換 token | 見下方 |
| 接上 harness | `fleet connect claude\|codex\|antigravity` | 發一個 operator token 並向該 harness 註冊 MCP server | 其他 harness 會印出通用的 stdio 設定 |
| 開機啟動 | `fleet autostart` | Windows 工作排程、macOS launchd、Linux systemd user unit | `--print` 只顯示會做什麼 |
| 背景執行（Windows） | `fleet tray` | 無視窗啟動 `fleet serve` 並看顧它；登入啟動用 `HKCU\...\Run` | 安裝檔裝的就是它；已有節點在跑時只顯示狀態 |
| 更新 | `fleet upgrade` | 查 GitHub 最新 release、核對 SHA256、換掉程式 | 只用於下載版；原始碼安裝會提示用 `git pull` |

配對的細節：

- **配對碼是唯一的憑證**。`/pair/claim` 不需要 token，所以它一次性、限時、限次，而且只有 admin 能開啟視窗。
- **雙向一次完成**。加入方先為對方產生 token 並隨 claim 送出；對方驗證後回傳給加入方的 token。任何一步失敗，加入方會撤銷剛產生的 token。
- **位址不用填**。顯示配對碼的一方用連線的來源位址當作對方的位址；加入方用它找到對方時的位址。
- **不用重啟**。`Authenticator.add()` 與 `Fleet.add_peer()` 讓新的 token 與 peer 立刻生效。
- **不改你的設定檔**。學到的東西寫進 `managed.toml`；`fleet.toml` 裡同名的項目優先。
- **角色**。預設雙方互給 `operator`（可派工、不可審批），可用 `--role` 調整。

目前不支援的：

- **經雲端配對**。配對只在 ZeroTier 內網進行；雲端 hub 建好後，節點與 hub 之間仍要手動設定 uplink。
- **Tailscale 自動探索**。Tailscale 發的是 /32 位址，沒有子網可掃；可用 `fleet pair <code> --host <ip>` 指定位址配對。
- **配對過程的加密**。交換走 HTTP，依賴 ZeroTier 的加密；不要在公開網路上配對。

## 7. 雲地整合與 AWS 分階段部署

### 7.1 四個方向怎麼通

| 方向 | 做法 | 狀態 |
|---|---|---|
| 地 → 地 | overlay 上的 HTTP peer | 已實作 |
| 地 → 雲 | 一般 HTTP peer（設定 uplink 時自動建立） | 已實作 |
| 雲 → 地 | 地端主動連出並長輪詢（mailbox），hub 順著連線交付工作 | 已實作 |
| 雲 → 雲 | 一般 HTTP peer | 已實作（同一機制） |

地端不需要開任何 port。hub 上的佇列目前在記憶體中：hub 重啟時未送達的請求會遺失，呼叫方會收到 `502` 並可重試；對話則會自動等待節點回來。

### 7.2 派雲端還是地端

`target_node = "auto"` 加上 `requires` 標籤即可表達原始構想的路由規則：

| 任務條件 | 寫法 |
|---|---|
| 無狀態、可平行、資料公開 | `requires: ["cloud"]` |
| 需要未 commit 的現場、已登入的 session、私密檔案 | 指定該台機器，或 `requires: ["edge"]` 加自訂標籤 |
| 需要 GPU | `requires: ["gpu"]` |
| 需要內網或特定硬體 | 自訂標籤，例如 `requires: ["office-lan"]` |

每個節點自動帶有作業系統（`windows`、`linux`…）與種類（`edge`、`cloud`）兩個標籤，其餘在設定檔的 `labels` 自訂。

### 7.3 Handoff（雲端等地端）

原始構想的「凍結 → 地端執行 → resume」不需要另一套機制：一個 room 裡放一個雲端參與者與一個地端參與者，就是 ping-pong 交接。狀態每一步都存在 hub 的資料庫，沒有程序需要一直開著；地端離線時協調器會等待並重試；地端回來後從斷點繼續。

目前沒有做的是「單一任務執行到一半暫停、等外部結果再繼續」的 `WAITING_FOR_EDGE` 狀態。

這條路有測試：`tests/test_handoff.py` 跑「雲端先做 → 地端離線時等待 → 地端回來後執行 → 雲端用地端的結果完成」，以及地端始終沒回來時在設定的等待時間後放棄。

### 7.4 AWS 分階段部署

原則：**先用最便宜的單機，流量與可靠性需求上來才換貴的服務**，而且每一階只換掉一個元件。雲端 hub 跑的是同一份程式，只是設定不同。

| 階段 | 適用 | AWS 元件 | 程式要改什麼 | 大致成本（估計，請以官方報價為準） |
|---|---|---|---|---|
| 0 | 現在 | 無。全部在自己的機器上，UI 顯示「Cloud hub · not open yet」 | 無 | 0 |
| 1 | 個人使用、要從外面連回家 | 一台最小的 Lightsail 或 EC2（arm64），跑 `deploy/Dockerfile` 的映像；SQLite 放在磁碟；前面放 Caddy 提供 TLS；定期把 `/data` 備份到 S3 | **無**，只需設定檔（`deploy/hub.example.toml`） | 每月數美元 |
| 2 | 多人、要受管服務與自動復原 | ECS Fargate 單一 task + ALB；資料庫換 RDS PostgreSQL；log 放 S3；密鑰放 SSM Parameter Store | 寫一個實作 `Store` 介面的 PostgreSQL 後端並 `@register_store("postgres")`（呼叫端不用改）；log 讀寫抽成介面 | 每月數十美元 |
| 3 | 多 task 水平擴充 | 多個 Fargate task；Aurora Serverless；mailbox 換 SQS 或 ElastiCache；CloudWatch | 新增一種 transport（佇列跨 task）；對話協調器加租約避免重複驅動 | 每月上百美元起 |
| 4 | 雲端也跑 agent | Fargate / Batch 按任務啟動容器，或接 Bedrock | 新增 agent adapter 種類 | 依用量 |

為了讓這條路走得通，現在已經做好的事：

- 雲端與地端是同一個映像與同一份設定格式。映像檔已建置並啟動驗證過。
- 節點之間的傳輸是可替換的介面（`http`、`mailbox`，之後可加 `sqs`）。
- 任務與對話以 JSON 文件儲存，換資料庫時 schema 很小；儲存已經是介面加註冊表（`Store`、`open_store`），新後端不用改呼叫端。
- 節點有 `node_kind` 與 `[cloud]` 欄位，UI 會顯示供應商、區域與階段。

**尚未做的事要說清楚**：AWS 帳號下沒有建立任何資源；階段 2 以上需要的 PostgreSQL 後端、S3 log、佇列 transport 都還沒有程式碼；沒有 CloudFormation / Terraform 範本。

階段 1 的步驟：

```bash
# 在 AWS 的機器上
docker build -f deploy/Dockerfile -t a2a-fleet .
#   deploy/hub.example.toml 是完整的設定檔（不要先跑 fleet init，否則鍵會重複）。
#   先改好 node_name、public_url 與 [[peers]]，再整份放進 volume（以容器裡的 fleet 使用者寫入）：
docker run --rm -i -v fleet-data:/data a2a-fleet sh -c 'cat > /data/fleet.toml' < deploy/hub.example.toml
#   建立管理者 token，並為每台地端機器建立同名 token（token new 會把它附加到 /data/fleet.toml）：
docker run --rm -v fleet-data:/data a2a-fleet fleet token new --name admin --role admin
docker run --rm -v fleet-data:/data a2a-fleet fleet token new --name desktop --role operator --forwarder
docker run -d --name fleet -p 8765:8765 -v fleet-data:/data a2a-fleet
```

named volume 裡的檔案沒辦法直接編輯。之後要改設定，用同樣的方式把新檔案寫進去再 `docker restart fleet`，或用 `docker cp fleet:/data/fleet.toml .` 取出、改完 `docker cp` 回去（`docker cp` 寫入的檔案屬於 root，要再 `docker exec -u root fleet chown fleet /data/fleet.toml`）。想直接在主機上編輯，就改用 bind mount：`-v /srv/fleet:/data`，並先 `sudo chown 1000 /srv/fleet`（映像裡 `fleet` 使用者的 uid）。

地端機器把 `deploy/edge-uplink.example.toml` 的內容加進自己的設定檔，並把上面的 token 放進 `HUB_TOKEN`。

## 8. 私有算力池

原始構想的公開算力市集（陌生人接單、Escrow、提現）沒有做，理由與原文件的結論相同：住宅 IP 的主要買家是灰色用途、agent 輸出無法以雜湊驗收、沙盒與金流的門檻高。保留下來、而且對自己或互信的小圈子有用的部分是：

| 市集的元件 | 這裡的對應 | 狀態 |
|---|---|---|
| 節點宣告能力 | `labels`、可用 agent、目前負載，在 `list_nodes` 與 Fleet 頁可見 | 已實作 |
| 媒合 | `target_node = "auto"`：在線、有該 agent、具備所有 `requires` 標籤者中選負載最低的；平手時選本機 | 已實作 |
| 計量 | `GET /usage`：每個呼叫者在每個節點、每個 agent 的任務數、執行時間、模型花費（花費只計入會回報價格的 agent，見 §4.4） | 已實作 |
| 斷線處理 | 對話會等待節點回來；一般任務回 `502` 由呼叫方重試 | 部分 |
| 配額 | 每個呼叫者的用量上限 | 已實作（選用，`pool/`，見 [docs/POOL.md](docs/POOL.md)） |
| 定價、結算、陌生人節點 | — | 不做 |

如果之後要讓朋友的機器加入，只要互發 token 並把對方設成 peer；計量資料已經足夠做事後的分攤。

## 9. 手機控制電腦（pc_remote）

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

- **宿主介面（`Host`）有兩個函式與兩個給網頁的值**：`require(permission)` 回答「這個人能不能看／能不能操作」，`audit(actor, action, detail)` 記錄操作；`token_key` 是網頁存 token 的 `localStorage` 鍵，`home` 是回到宿主自己頁面的連結（可以沒有）。內嵌在 fleet 時用 fleet 的 token、稽核鏈與 Fleet UI 的鍵；單獨執行時用一個 token、自己的鍵、沒有回首頁的連結。
- **網頁只呼叫 `/api/v1/remote`**。它需要知道的宿主資訊（token 的鍵、回首頁的連結、呼叫者的名字與權限）都由 `GET /info` 回傳，不再呼叫 fleet 的 `/api/v1/me`，也不寫死 fleet 的鍵。
- **設定由 pc_remote 自己驗證**。fleet 的設定檔把 `[remote]` 當成一般資料；`app.py` 掛載時才交給 `RemoteConfig` 驗證（不認得的鍵會報錯），並把啟用的功能清單交給 service 放進節點資訊。環境裡沒有 `pc_remote` 時，節點照常啟動，只是沒有電腦控制。
- **API 就是合約**。之後做 App 只要呼叫同一組端點，伺服器不用改。
- **單獨執行**：`PC_REMOTE_TOKEN=... pc-remote serve --config remote.toml --host <overlay IP>`。

要拆成獨立套件，還剩什麼：

| 項目 | 現況 |
|---|---|
| fleet 的設定層匯入 `pc_remote` | 已解決：`config.py` 不匯入；只有 `app.py` 在掛載時匯入，而且沒裝也能跑 |
| 網頁依賴 fleet 的 `localStorage` 鍵、`/api/v1/me` 與首頁連結 | 已解決：都由宿主經 `/info` 提供 |
| core 讀 remote 設定來回報功能清單 | 已解決：由掛載的地方提供 |
| 測試只經由 fleet 測 pc_remote | 已解決：`tests/test_remote_standalone.py` 完全不匯入 fleet（共用的 `conftest.py` 仍會匯入 fleet，拆 repo 時這個檔要帶著自己的 conftest） |
| 共用一份 `pyproject.toml`、同一個 wheel | **還沒拆**。兩個套件放在同一個發行檔裡，`fleet` 與 `pc-remote` 兩個指令一起安裝 |

打包這一步刻意沒有做成「選用的 extra」，因為它不會帶來實際的分離：`psutil` 不只 pc_remote 用，fleet 的探索（`net/discovery.py`）也用，只有 `pillow`（截圖）是 pc_remote 獨有；而且兩個套件在同一個 wheel 裡，extra 只能少裝一個 `pillow`，不能少裝 `pc_remote` 本身，卻要多維護一個「預設安裝要包含自己的 extra」的寫法，並動到安裝程式、Docker 映像與 PyInstaller 建置。真正要拆的時候要做的是：

1. 把 `src/pc_remote/` 與 `tests/test_remote_standalone.py`、`test_remote_status.py`、`test_fix_clipboard.py` 搬到新的 repo，給它自己的 `pyproject.toml`（依賴：`fastapi`、`uvicorn`、`pydantic`、`psutil`、`pillow`；指令 `pc-remote`）。
2. 這個 repo 的 `pyproject.toml` 拿掉 `pillow` 與 `pc-remote` 指令、`packages` 拿掉 `src/pc_remote`，並把 `pc-remote` 列為選用依賴（例如 `a2a-fleet[remote]`）；安裝程式與 `packaging/build.py`（`--collect-data pc_remote`）、`packaging/fleet_entry.py` 改成裝或打包那個選用依賴。
3. `tests/test_remote.py`（內嵌測試）留在這裡，沒裝 pc_remote 時略過。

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

## 10. 前端設計

兩個網頁應用，都是免 build 的原生 ES module，由 daemon 直接提供。**同一套頁面同時支援電腦與手機**：900px 以上是電腦版面，以下是手機版面。

**Fleet UI**（`src/a2a_fleet/web/`）

| 檔案 | 內容 |
|---|---|
| `index.html` | 外殼：頂列、分頁列、內容區、浮動按鈕 |
| `app.js` | 路由與登入。新增頁面＝寫一個 view、加進 `ROUTES` |
| `lib.js` | 共用：DOM 建構（`h`、`fill`）、API client、格式化、輪詢計時器、二次點擊確認按鈕、Ctrl+Enter 送出 |
| `views/fleet.js` | 總覽數字、節點卡（可直接在那台開對話）、雲端佔位卡、配對卡、用量表（長條比較任務數） |
| `views/map.js` | 節點地圖：把 `/nodes` 回傳的節點與 `links` 畫成 SVG，由上到下分四層：雲端 hub、本機、已配對的電腦、只經由 peer 得知的電腦（虛線）；一層放不下就換行（手機一列兩個），所以連線都在層與層之間，標籤不會被方框蓋住；連線會繞過中間的節點；一開始就選取本機並顯示它的詳情 |
| `views/work.js` | Work 頁：待批准的輪次、所有串（任務串＋對話；像收件匣，依今天、昨天、更早分組，每個 agent 有固定顏色的頭像，見 `lib.js` 的 `avatar`）、一條任務串的聊天畫面與接續輸入框 |
| `views/rooms.js` | 建立對話（`#/rooms/new?node=<名稱>` 把參與者都預填在同一台）、聊天畫面（含 direct line）；列表在 Work |
| `views/tasks.js` | 單一任務的詳情（含即時 log；認得 Claude、Codex、Antigravity 的事件流） |
| `views/settings.js` | 各台的 ZeroTier（安裝、加入、核准、對外位址三個步驟）與 agent CLI 狀態；在登入的這台安裝或啟用 |
| `views/audit.js`、`compose.js` | 稽核、新增任務 |
| `style.css` | 設計 token → 版面 → 元件 → 電腦版面的 media query |

**PC Remote UI**（`src/pc_remote/web/`）：`index.html`、`app.js`、`style.css`，只呼叫 `/api/v1/remote`。

技術決定：

| 決定 | 理由 |
|---|---|
| 不用框架、沒有 build | 節點只需要 Python；安裝後即可用 |
| 一頁一個模組，共用的放 `lib.js` | view 之間互不依賴，改一頁不會影響別頁 |
| 一套 HTML、用 CSS 切換電腦與手機版面 | 不維護兩份頁面；功能永遠一致 |
| Hash routing | 不需伺服器端 fallback；通知連結可直接開到某個任務或對話 |
| 輪詢而非 WebSocket | 手機鎖屏會砍長連線；分頁在背景時暫停 |
| 遠端文字只用文字節點 | 任務 log 與 agent 訊息是不可信輸入，絕不經過 `innerHTML` |
| 確認用「再點一次」而不是對話框 | 手機與電腦都順，且不依賴瀏覽器的 `confirm()` |
| 配對卡是長壽命元素 | 頁面每 10 秒重畫時，不會洗掉正在顯示的配對碼或輸入到一半的內容 |
| Token 存 `localStorage` | 每個節點是獨立 origin；`401` 時自動清除。兩個 UI 在同一節點時共用登入：PC Remote 從 `/info` 得知宿主用的鍵並記住它的名稱（所以每個瀏覽器第一次開 `/remote/` 要登入一次） |

路由：

| 路由 | 畫面 |
|---|---|
| `#/work`（首頁） | 待批准的輪次與所有串 |
| `#/work/<node>/<key>` | 一條任務串 |
| `#/fleet` | 節點、雲端狀態、配對、用量 |
| `#/map` | 節點地圖：所有節點與連線 |
| `#/settings` | 各台的 ZeroTier 與 agent CLI；安裝 |
| `#/rooms/new`、`#/rooms/<id>` | 建立對話、聊天 |
| `#/tasks/<id>/<node>` | 單一任務詳情與 log（通知裡的連結指向這裡） |
| `#/audit` | 稽核（右上角連結） |
| `#/tasks`、`#/rooms`、`#/approvals`、`#/sessions` | 舊的列表頁，轉到 `#/work` |
| `#/new?node=&agent=&resume=&workdir=` | 新增任務或接續 session |
| `/remote/#status`、`#controls`、`#clipboard`、`#files`、`#screen` | PC Remote |

更新頻率：任務詳情與對話 1.5 秒（僅進行中）、列表與審批 5 秒、節點與用量 10 秒、電腦狀態 4 秒。

沒有 build 步驟，所以由測試把關：`tests/test_web_assets.py` 用 `node --check` 檢查每個 script 的語法，並確認每個 view 都有被路由引用。

快取：首頁不快取；`app.js` 與 `style.css` 從 `/static/<版本>/` 載入，版本是 UI 檔案內容的雜湊，所以升級後網址就變了，view 模組的相對 import 也跟著換到新網址。所有靜態檔都帶 `Cache-Control: no-cache`（沒變時只回 304）。實測過沒有這兩項時，手機在升級後拿到新首頁卻繼續跑舊的 `app.js`／`style.css`：沒有對話、分頁擠在左邊、點 Fleet 變回舊畫面。圖示與 manifest 留在固定的 `/static/` 網址。

## 11. UI / UX 設計

### 11.1 設計原則

1. **電腦與手機都是完整的介面**。在電腦前用寬螢幕版面看全貌、對照 log；離開電腦用手機派工、批准、控制電腦。兩邊功能相同。
2. **能用 API 就不看畫面**。介面呈現的是任務、訊息與控制項，不是另一台電腦的螢幕。
3. **結果優先於過程**。任務頁先顯示狀態與摘要；電腦上 log 在旁邊，手機上在下方。
4. **審批要能在十秒內做完**。卡片上直接有誰、哪台、哪個目錄、要做什麼、命中哪條規則。
5. **危險動作再點一次確認，安全動作一鍵完成**。
6. **狀態不只靠顏色**。每個狀態都有文字；進行中另有脈動點（尊重 `prefers-reduced-motion`）。
7. **還沒有的東西要說清楚**。沒有雲端節點時，Fleet 頁顯示虛線框的「Cloud hub · not open yet」並說明現況。

### 11.2 兩種版面

| | 電腦（≥ 900px） | 手機 |
|---|---|---|
| 導覽 | 左側欄，Settings 在最下面 | 底部四個分頁（Work、Fleet、Map、Settings），拇指可及；Audit 在右上角 |
| Fleet | 節點卡並排成多欄 | 單欄 |
| 任務詳情 | 左邊摘要與操作、右邊 log（log 固定在視窗內，可各自捲動） | 摘要在上、log 在下 |
| 列表（任務、對話） | 卡片多欄 | 單欄 |
| 聊天、表單 | 限制在好讀的寬度（約 820px） | 滿版 |
| 輸入 | Ctrl+Enter（或 Cmd+Enter）送出；有 hover 回饋 | 觸控目標至少 44px |
| PC Remote | 左側欄；狀態卡多欄 | 底部分頁；大按鈕 |

### 11.3 資訊架構

```
Work（首頁，分頁上有待批准數）
  ├─ Needs you：待批准的輪次 ── Approve／Reject
  └─ 串（All／Running／Finished，依機器篩選）
       ├─ 任務串 ── 每一輪的聊天畫面 ── 接續同一個 session（正在跑時排隊）／Details & log ── 任務詳情
       └─ 對話（room、direct line）── 聊天畫面（插話、追加回合、停止）
Fleet ──── 節點卡（一鍵動作、Control this PC →）／雲端狀態／配對／用量
Map ────── 節點與連線
Settings ── ZeroTier（安裝 → 加入 → 核准 → 對外位址）／agent CLI（安裝、啟用）／這個節點
Audit（右上角）
＋ 浮動按鈕「New task」；New task 頁可改成「start a discussion」建立對話

PC Remote（/remote/）：Status／Controls／Clipboard／Files／Screen
```

### 11.4 各畫面

| 畫面 | 使用者要回答的問題 | 設計 |
|---|---|---|
| Fleet | 哪些機器活著、在忙嗎、花了多少？ | 節點卡：種類、在線、佇列、agent、標籤；雲端佔位；用量表 |
| 配對 | 怎麼把另一台電腦加進來？ | 兩個選擇：「Show a code here」顯示大字配對碼並等待；「Enter a code」輸入配對碼後按「Find computers」，從清單選對方 |
| Settings | 這台電腦準備好了嗎？缺什麼？ | ZeroTier 放最前面，用編號步驟呈現，完成的打勾；還沒核准時直接給 Central 的連結；還沒連上時說明只有這台能開這頁。agent 一列一個：狀態、路徑、Install／Use on this node；安裝時顯示輸出。別台只顯示狀態，附上開它自己頁面的連結 |
| Work | 有什麼要我處理？agent 們在做什麼、做完沒？ | 最上面是待批准的輪次（指令、提交者、規則、Approve／Reject）；下面每條串一張卡：標題、狀態、agent 與機器、輪數、最後結果 |
| 串 | 這個 agent 做過哪幾輪、要不要接著做？ | 聊天式：你的指令靠右、agent 的結果靠左（狀態、時間、花費、log）；底下輸入框接續同一個 session |
| 聊天 | 現在誰在講、我要不要介入？ | 每個參與者一個顏色；外部發話者靠右並標示 harness 或 person；「某某 is working… watch」連到該回合的任務 |
| 建立對話 | 讓誰跟誰談什麼？ | 預設帶入兩個不同 harness、盡量在不同機器；可增減參與者 |
| Task | 這一輪細節是什麼？ | 狀態 → 指令 → 結果 → 操作 → 細節（收合）→ log；返回它所在的串或對話 |
| Audit | 紀錄可信嗎？ | 頂端顯示鏈是否完整；事件倒序 |
| New task | 派什麼給誰？ | 節點（含 Auto）、agent、指令；Auto 時出現「Required labels」 |
| Remote · Status | 電腦現在怎樣？ | 大數字加進度條，超過 90% 變色 |
| Remote · Controls | 我要它做什麼？ | 動作是大按鈕，結果直接顯示；媒體鍵九宮格；電源需再點一次 |
| Remote · Clipboard | 把這段字送過去 | 一個文字框，「Send to computer」「Get from computer」 |
| Remote · Files | 拿檔案、送檔案 | 資料夾清單，點檔案下載；「Send a file」上傳到收件匣 |
| Remote · Screen | 非看畫面不可時 | 按下才擷取；可切換 Live view 與原尺寸 |

### 11.5 互動細節

- 指令草稿自動保存；記住上次的節點與 agent；送出帶冪等鍵。
- 聊天畫面只有在使用者停在底部時才自動捲動。
- Direct line 上每送一則訊息就要求對方回一次；room 裡可選「只加入訊息」或「再追加 N 回合」。
- 錯誤以底部 toast 顯示伺服器回的原因。
- 截圖頁明講「只有在你要求時才擷取，而且每次都會記錄」。

### 11.6 視覺與無障礙

- 顏色 token 集中在 `:root`，隨系統切換深淺色。Fleet 用青綠、PC Remote 用藍，一眼分得出在哪個應用。
- 觸控目標至少 44px（PC Remote 48px 以上）；輸入框 16px 避免 iOS 聚焦放大；尊重瀏海與手勢列。
- 表單欄位都有標籤；鍵盤焦點有外框；toast 用 `aria-live`；圖示按鈕有 `aria-label`。

## 12. 擴充點

擴充分兩種，都寫在自己的模組裡，模組列在設定檔的 `plugins`：

1. **註冊一個新的種類**（下表多數項目）：「註冊表 + 設定檔的一個欄位」。模組在啟動時被匯入，匯入就完成註冊。
2. **掛到執行中的節點上**：模組另外定義 `setup(ctx)`，`app` 在節點組好、開始服務前呼叫一次。

`ctx`（`a2a_fleet.plugins.PluginContext`）裡有：

| 欄位 | 用途 |
|---|---|
| `cfg`、`service`、`fleet`、`conversations` | 設定、本機節點（任務、`store.audit`、`notify`、`admission_checks`）、含 peer 的 fleet、對話 |
| `add_router(router)` | 加 REST 路由。路由在節點的 bearer token 檢查之後；scope 要在路由裡自己用 `caller().require(...)` 檢查 |
| `on_startup(fn)`、`on_shutdown(fn)` | 節點啟動後、停止前各呼叫一次（一般函式或 async 函式皆可；停止時後登記的先跑） |
| `settings` | 這個外掛自己的設定表：`[plugin_settings."<模組名>"]`，沒寫就是空的 |

內建的選用功能走同一條路：`pool.setup(ctx)`（`pool/__init__.py`，最短的參考範例）與 `bots.setup(ctx)`（連 webhook 路由也是它自己掛的）。`app.py` 不為它們各寫一段，`core` 也不替它們保留欄位。


| 想加什麼 | 怎麼加 | 設定 |
|---|---|---|
| 新的 agent / harness 當回答方 | 繼承 `AgentAdapter`，`@register("kind")`；或直接用 `command` 種類 | `[agents.<name>] kind = "..."` |
| 新的 harness 當發話方 | 接 MCP；在 `cli/setup.py` 的 `harness_commands` 加一行就能用 `fleet connect` | — |
| 新的聊天指令 | 在 `ChatBot`（或某個平台的子類別）加一個 `cmd_<動詞>` 方法 | — |
| 新的記憶庫 | `@register_provider("kind")` | `[[memory]] kind = "..."` |
| 新的儲存後端（PostgreSQL…） | 寫一個具備 `Store` 介面每個方法的類別，用 `@register_store("kind")` 註冊一個「拿設定、回傳實例」的函式 | `[store] kind = "..."` |
| 新的聊天平台（WhatsApp、Teams…） | 繼承 `ChatBot`，`@register_bot("kind")`，實作 send 與收事件的方法 | `[notifiers.<name>] kind = "..."` |
| 新的單向通知管道 | `@register_notifier("kind")` | `[notifiers.<name>] kind = "..."` |
| 請求的額外條件（配額、時段…） | 在 `setup(ctx)` 裡 `ctx.service.admission_checks.append(check)`；拒絕就丟 `PolicyError`（`422`）或 `QuotaExceeded`（`429`），兩者都在 `core/errors.py`，都會寫入稽核 | `[plugin_settings."<模組名>"]` |
| 外掛路由的錯誤 | 丟 `core/errors.py` 的類別（`NotFound`、`Conflict`、`Refused`…），回應會帶對應的狀態碼與原因；其他例外是 `500` | — |
| 自己的 REST 路由、背景工作 | 在 `setup(ctx)` 裡 `ctx.add_router(...)`、`ctx.on_startup(...)` / `ctx.on_shutdown(...)` | `[plugin_settings."<模組名>"]` |
| 新的節點傳輸（SQS、MQTT） | 繼承 `PeerTransport`，`@register_transport("kind")` | `[[peers]] transport = "..."` |
| 新的對話回合策略（主持人點名） | `@register_strategy("name")` | 對話的 `strategy` |
| 新的探索方式（Tailscale、mDNS） | 在 `net/discovery.py` 加一個回傳位址清單的函式 | — |
| 核心的新 REST 領域 | 在 `entry/api/` 加一個有 `routes(r, ...)` 的模組，並在 `__init__.py` 呼叫 | — |
| 新的入口（語音、原生 App） | 呼叫 REST 或 MCP | — |
| 新的 UI 頁面 | 在 `views/` 加一個模組並加進 `ROUTES` | — |
| pc_remote 的新功能或新平台 | 在 `system.py` 加一個函式、在 `api.py` 加一個端點 | `[remote] features` |
| 把 pc_remote 嵌進別的程式 | 實作 `Host(require, audit, token_key, home)` 並呼叫 `build_router` | — |

範例：把任何有非互動模式的 CLI 設成回答方（不必寫程式）

```toml
[agents.local-llm]
kind = "command"
argv = ["ollama", "run", "qwen2.5-coder"]
```

範例：自訂 agent adapter 與回合策略（`tests/test_units.py` 有同樣的例子在跑）

```python
# my_fleet_plugins.py，並在 fleet.toml 寫 plugins = ["my_fleet_plugins"]
from a2a_fleet.agents import AgentAdapter, AgentResult, Invocation, register
from a2a_fleet.conversations import register_strategy

@register("my-agent")
class MyAgentAdapter(AgentAdapter):
    def build(self, task, prompt):
        return Invocation(["my-agent-cli", "--non-interactive"], stdin=prompt)

    def parse(self, stdout, stderr, exit_code):
        return AgentResult(ok=exit_code == 0, summary=stdout.read_text(encoding="utf-8")[-4000:])

@register_strategy("last_first")
def last_first(conv):
    return conv.participants[-1 - conv.turn % len(conv.participants)]
```

範例：掛到節點上的外掛，用自己的設定表（`tests/test_plugins.py` 有同樣的例子在跑）

```toml
plugins = ["my_pkg.office_hours"]

[plugin_settings."my_pkg.office_hours"]
open = 9
close = 18
```

```python
# my_pkg/office_hours.py
import time

from fastapi import APIRouter

from a2a_fleet.auth import caller
from a2a_fleet.core.policy import PolicyError


def setup(ctx):
    open_, close = ctx.settings.get("open", 9), ctx.settings.get("close", 18)

    def office_hours_only(packet, who):          # 一個請求的額外條件
        if not open_ <= time.localtime().tm_hour < close:
            raise PolicyError(f"this node only takes work between {open_}:00 and {close}:00")

    ctx.service.admission_checks.append(office_hours_only)

    router = APIRouter(prefix="/api/v1/office-hours")

    @router.get("")
    async def hours():
        caller().require("read")
        return {"open": open_, "close": close}

    ctx.add_router(router)
    ctx.on_startup(lambda: ctx.service.store.audit("system", "office_hours.enabled", None, open=open_, close=close))
```

## 13. 設計決定與已知限制

| 決定 | 理由 | 代價 |
|---|---|---|
| 委派 agent 而不是遠端 shell | 主 agent 只收摘要，context 不會被 log 塞滿 | 每次委派是兩份 token（巢狀） |
| 全部非同步、短暫等待 | 避開 MCP tool timeout | 呼叫方要處理「還在跑，再問一次」 |
| 對話建立在任務之上 | 治理只做一次；對話的每一輪都可審批、可稽核 | 每一輪要啟動一次 agent 程序，比常駐 session 慢 |
| SQLite 單檔 | 零維運；任務與對話是 JSON 文件，加欄位免 migration | 單節點寫入；雲端多副本要換後端（介面與註冊表已備好，後端還沒寫） |
| 設定檔與狀態檔分開 | 配對不會破壞你手寫的設定 | 要看兩個檔才知道完整狀態（`fleet nodes` 可查） |
| 服務本身用 HTTP | 內網由 ZeroTier 加密，省去憑證管理 | 不可直接對外；雲端 hub 要放在 TLS 後面 |
| 探索用逐一詢問 | 不需要目錄服務，沒有東西離開你的網路 | /24 約需數秒；只適用有子網的 overlay |
| 審批不給 agent | agent 不能批准 agent | 一定要有人（UI、CLI、聊天機器人） |
| 逐一查詢程序的工作不放在請求路徑上 | 在 Windows 上每個程序要數毫秒，而且查詢時握著直譯器鎖，會讓整個節點停住 | 程序排行在背景量測（Windows 用子程序），結果最多落後約 20 秒 |
| 前端不用框架 | 沒有 build、沒有 node 工具鏈 | 沒有元件庫；由測試檢查語法 |

已知限制（使用上會遇到的，完整清單見 [docs/LIMITS.md](docs/LIMITS.md)）：

- 互動中的 harness session 不能被推播；對方要主動發起時，是去問這台節點上的 headless agent。
- hub 的 mailbox 在記憶體裡，hub 重啟會掉未送達的請求；反向通道只傳 JSON，檔案與截圖要直接連該節點。
- 修改 `fleet.toml` 要重啟節點（配對與 `fleet connect` 不用）。
- 升級前要先停止節點，否則 Windows 會因檔案被占用而安裝失敗。
- 沒有速率限制。用量配額是選用的（`[pool.quotas]`，見 [docs/POOL.md](docs/POOL.md)）。
- 一個 Telegram bot 只能被一個節點輪詢；LINE 與 Slack 的按鈕需要節點有公開的 HTTPS 網址（雲端 hub 或通道）。
