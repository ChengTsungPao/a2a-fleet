# a2a-fleet

讓你自己的電腦、手機與（之後的）雲端上的 AI agent 互相溝通與派工，並且**每一次都有政策、審批與稽核紀錄**。

每台機器跑一個 `fleet` daemon。在任何一台的 Claude Code、Codex 或 Antigravity 裡，都可以直接問另一台電腦上的 agent、把工作派過去，或讓幾個 agent 開一個討論室自己談出結論。

- 想知道**有哪些功能**：看下面的[功能地圖](#功能地圖)。
- 想**裝起來用**：從[安裝與配對](#2-安裝與配對)開始，大約五個指令。
- 想**讀懂或修改程式**：看 [ARCHITECTURE.md](ARCHITECTURE.md)；協作規則在 [AGENTS.md](AGENTS.md)。

## 功能地圖

每個框是一塊功能。實線框是已實作，虛線框是尚未建立。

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

| 原始構想 | 在這裡是什麼 | 狀態 |
|---|---|---|
| 0 地打地 | 派工；不同 harness 在各自的 terminal 直接對話；多 agent 討論室 | 已實作 |
| 1 手機操作 | 網頁派工、審批（電腦與手機版面）；獨立的 `pc_remote` 控制電腦；聊天機器人通知與審批（Telegram、LINE、Slack、Discord） | 已實作（網頁版；App 未做） |
| 2 算力市集 | 改成私有算力池：標籤、自動挑機器、用量計量 | 已實作（不含公開市集與金流） |
| 3 雲地 A2A | 地端主動連出的反向通道；對話可跨雲地並等待離線節點；AWS 分階段 | 通道與映像檔已實作，AWS 尚未建立 |

## 畫面

電腦與手機是同一套頁面的兩種版面，功能相同。

**電腦**

（畫面中的電腦名稱、對話與數字都是示範資料。）

![Fleet 頁：節點、雲端佔位、配對碼、用量](docs/img/desktop-fleet.png)

![兩個不同 harness 在兩台機器上的討論](docs/img/desktop-room.png)

![任務詳情：左邊結果、右邊 log](docs/img/desktop-task.png)

![Map 頁：所有節點與連線](docs/img/desktop-map.png)

![PC Remote 狀態頁](docs/img/desktop-remote.png)

**手機**

<p>
<img src="docs/img/phone-pair.png" width="230" alt="手機上顯示配對碼">
<img src="docs/img/phone-room.png" width="230" alt="手機上的討論室">
<img src="docs/img/direct-line.png" width="230" alt="Harness 之間的直接對話">
<img src="docs/img/phone-remote.png" width="230" alt="手機上的 PC Remote">
<img src="docs/img/remote-controls.png" width="230" alt="PC Remote 控制頁">
</p>

## 目錄

1. [它解決什麼問題](#1-它解決什麼問題)
2. [安裝與配對](#2-安裝與配對)
3. [把 harness 接上來](#3-把-harness-接上來)
4. [日常使用](#4-日常使用)
5. [Harness 之間直接對話](#5-harness-之間直接對話)
6. [Agent 討論室（Rooms）](#6-agent-討論室rooms)
7. [限制與注意事項](#7-限制與注意事項)
8. [設定檔參考](#8-設定檔參考)
9. [需求對照與驗證範圍](#9-需求對照與驗證範圍)
10. [路線圖](#10-路線圖)
11. [開發與測試](#11-開發與測試)

---

## 1. 它解決什麼問題

- **遠端 shell**（`ssh host cmd`）會把所有輸出灌回主 agent 的 context。這裡是**委派**：對方節點啟動自己的 agent，只回摘要與 `session_id`，長 log 留在執行節點。
- **同步的 MCP 工具**會撞到 tool timeout。這裡全部非同步：立刻回傳，之後短暫等待或輪詢。
- **不同 harness 各自為政**。這裡任何 harness 都用同一組工具，Claude Code 可以問另一台的 Codex，反過來也行。
- **多數工具不管誰批准了什麼**。這裡每個請求都經過身分 → 硬限制 → 政策 → 人工審批，並寫入雜湊鏈稽核紀錄。對話的每一輪、手機的每一個操作也一樣。

## 2. 安裝與配對

前提：兩台電腦都加入同一個 [ZeroTier](https://www.zerotier.com/) 網路，而且在 [ZeroTier Central](https://my.zerotier.com/) 的網路成員列表裡**勾選授權（Auth）**每一台；沒授權的成員拿不到 ZeroTier 位址。要從**手機**開網頁，手機也要裝 ZeroTier App、加入同一個網路並同樣被授權。要在某台跑哪個 agent，那台就要裝好並登入該 CLI（`claude`、`codex`、`agy`）。

還沒裝 ZeroTier 也沒關係：`fleet setup` 找不到 ZeroTier 位址時會問要不要**順便安裝並加入網路**（Enter = 要，再貼上 16 碼的 network ID），然後等你在 ZeroTier Central 勾 Auth、拿到位址才繼續。安裝需要系統管理員權限：Windows 會跳出 UAC 視窗，macOS / Linux 會用 sudo 問密碼。加入網路則先走 ZeroTier 本機 API（用 ZeroTier App 替使用者存的 token，不用管理員權限）；不行才跳 UAC / sudo；連這也不行（例如 agent 的 terminal 跳不出 UAC）就印出手動步驟（ZeroTier App → Join New Network），並繼續等位址，人做完就接著跑。不想被問就加 `--no-zerotier`；不在鍵盤前（例如由 agent 代跑）就直接指定：`.\install.ps1 --zerotier <network id>`。之後也可以單獨跑 `fleet zerotier <network id>`。都不裝的話只會聽 `127.0.0.1`，其他機器連不到（補救方式見 [7.2](#72-配對與網路)）。

### 2.1 每台電腦：安裝

```powershell
# Windows
gh repo clone ChengTsungPao/a2a-fleet; cd a2a-fleet; .\install.ps1
```

```bash
# macOS / Linux
gh repo clone ChengTsungPao/a2a-fleet && cd a2a-fleet && ./install.sh
```

安裝程式會：裝 [uv](https://docs.astral.sh/uv/)（若沒有）→ 安裝 `fleet` 與 `pc-remote` 指令 → 執行 `fleet setup`。`fleet setup` 會自動：

- 找到這台的 ZeroTier 位址並只在那個位址上提供服務（沒有就問要不要安裝並加入，見上）；
- 選一個沒被佔用的埠（8765，被佔用就用 8766、8767）；
- 建立工作目錄（預設 `~/fleet-work`，agent 只能在這裡面工作）；
- 寫好設定檔 `~/.a2a-fleet/fleet.toml`，並啟用這台已安裝的 agent（`claude`、`codex`、`agy`，不在 PATH 上也會到各自的安裝資料夾找）；
- 產生 admin token，印出一次，並存在本機（設定檔旁的 `~/.a2a-fleet/admin.token`）讓 `fleet` 指令免設定。**用瀏覽器或手機登入網頁時貼的就是這個 admin token**；忘了就打開那個檔案看。

**之後有變動（加入了 ZeroTier、裝了新的 agent）就再跑一次安裝 script。** 已設定過的節點會被補到跟這台電腦一致：改聽 ZeroTier 位址、啟用新裝的 agent，舊設定檔留成 `fleet.toml.bak-*`，admin token 不變；改完重啟節點即可。

接著開一個新的 terminal：

```bash
fleet serve          # 啟動節點（會佔住這個 terminal，按 Ctrl+C 停止）
fleet autostart      # 選用：之後登入時自動啟動
```

`fleet serve` 會一直佔住它所在的 terminal，所以下面的 `fleet pair`、`fleet connect` 等指令要在**另一個 terminal** 執行。也可以用 `fleet up`（第一次會先 setup，然後同樣在前景執行），或用 `fleet autostart` 讓它在背景跑。

### 2.2 配對兩台電腦

兩台都要先啟動節點（`fleet serve` 或 `fleet up`）。以下指令在**另一個 terminal** 執行。

在**已經在跑的那台**（例如桌機）：

```bash
fleet pair
#   Pairing code:  482-913
#   On the other computer run:  fleet pair 482-913
```

在**新的那台**（例如筆電）：

```bash
fleet pair 482-913
#   Found 'desktop' at http://10.147.0.1:8765
#   Paired with 'desktop'.
```

就這樣。新電腦會在 ZeroTier 內網自己找到正在顯示配對碼的那台，雙方交換 token，**不用重啟、不用複製 token、不用改設定檔**。之後：

```bash
fleet nodes                      # 兩台都會列出來
fleet ask "你那邊的 GPU 在忙嗎？" --node desktop --agent claude
```

也可以在網頁上做：Fleet 頁 →「Pair a computer」→ 一邊按「Show a code here」，另一邊按「Enter a code from the other computer」→「Find computers」。

其他相關指令：

```bash
fleet discover                   # 列出 ZeroTier 內網上的 fleet 節點
fleet discover --subnet 10.147.0.0/24  # 探索什麼都沒找到時，指定要掃描的網段（例如 Tailscale 或沒被認出的介面）
fleet pair 482-913 --subnet 10.147.0.0/24   # 配對時也一樣可以指定網段
fleet pair 482-913 --host 10.147.0.1   # 不靠探索，直接指定對方位址（Tailscale 或不同 port 時用）
fleet pair --role viewer         # 對方在這台只能看，不能派工（預設 operator）
fleet unpair laptop              # 取消配對（兩邊各做一次）
```

配對碼是六位數、只能用一次、10 分鐘內有效、錯 5 次就失效。**目前配對只支援 ZeroTier 內網，不支援經雲端配對。**

**不想裝 Python？** 也可以直接用獨立執行檔（一個檔案，`fleet` 與 `pc-remote` 都在裡面）。執行檔由 release 流程在 Windows、macOS、Linux 上建置並實際啟動檢查；下載方式、限制與目前尚未公開發佈的說明見 [docs/DISTRIBUTION.md](docs/DISTRIBUTION.md)。裝好後 `fleet up` 一個指令就會完成設定並啟動。

### 2.3 升級

先停止節點（Ctrl+C 或結束背景程序），再：

```bash
# macOS / Linux
cd a2a-fleet && git pull && ./install.sh
```

```powershell
# Windows（PowerShell 5.1 不支援 &&）
cd a2a-fleet; git pull; .\install.ps1
```

設定與配對資料都會保留。

## 3. 把 harness 接上來

每個 harness 連到**自己這台**的節點，由節點轉送到其他機器。

```bash
fleet connect claude         # Claude Code
fleet connect codex          # Codex
fleet connect antigravity    # Antigravity（指令是 agy）
fleet connect <其他名稱>     # 印出通用的 stdio 設定，貼進該 harness 的 MCP 設定
```

`fleet connect` 會發一個以該 harness 命名的 token（角色 operator，可派工、不可審批），並執行該 harness 自己的 MCP 註冊指令。加 `--print` 只顯示會執行的指令，不發 token，也不改任何東西：指令裡的 token 位置顯示為 `<TOKEN>`，真的執行時才會建立。

各 harness 的支援與驗證狀況：

| Harness | 當發話方（接 MCP） | 當回答方（被派工、被問） | 驗證 |
|---|---|---|---|
| Claude Code | HTTP MCP | `kind = "claude"` | 兩個方向都實測過 |
| Codex | stdio 橋接（也支援 HTTP） | `kind = "codex"` | 兩個方向都實測過（發話用 stdio） |
| Antigravity（`agy`） | HTTP MCP 與 stdio 橋接 | `kind = "antigravity"` | 兩個方向都實測過，含 thread 接續與三方討論 |
| Hermes | stdio 橋接 | 未設定 | 只驗證到連線並列出 14 個工具，沒有實際呼叫 |
| 其他支援 MCP 的 harness | stdio 橋接 | `kind = "command"`（要能從 stdin 讀 prompt） | 未實測 |

手動設定時的參考：

```json
// Claude Code（Streamable HTTP）
{ "mcpServers": { "fleet": { "type": "http", "url": "http://10.147.0.1:8765/mcp",
    "headers": { "Authorization": "Bearer ${FLEET_TOKEN}" } } } }
```

```json
// 任何支援 stdio MCP 的 harness
{ "mcpServers": { "fleet": { "command": "fleet", "args": ["--url", "http://10.147.0.1:8765", "mcp-stdio"],
    "env": { "FLEET_TOKEN": "flt_..." } } } }
```

`fleet mcp-stdio` 不含任何邏輯，只把 stdin 的每一行 JSON-RPC 轉給節點的 `/mcp`，所以工具、權限、稽核都在節點上，所有 harness 行為一致。

要讓某個 harness 當**回答方**，在那台的 `fleet.toml` 加上對應的 agent（`claude` 與 `codex` 預設已有）：

```toml
[agents.antigravity]
kind = "antigravity"
# extra_args = ["--mode", "accept-edits"]
```

## 4. 日常使用

### 4.1 在 harness 裡

接上之後直接用自然語言，harness 會自己呼叫工具：

- 「問筆電上的 codex，這個 repo 的測試怎麼跑」→ `ask_agent`
- 「把補測試這件事丟給筆電做」→ `start_task` → `wait_task`
- 「讓桌機的 claude 和筆電的 codex 討論 API 的重試策略，六輪內給我結論」→ `start_conversation`

### 4.2 在 terminal

在裝好的那台上，`fleet` 指令不需要任何環境變數。

```bash
fleet nodes                                                  # 節點與可用 agent
fleet ask "這個 repo 的測試怎麼跑？" --node laptop --agent codex   # 直接問另一台的 agent
fleet ask "那幫我跑一次" --thread c_1e8d9eabc828             # 接續同一段對話
fleet run "依規格補完測試" --node laptop --mem mem://project-x/api-spec --wait
fleet run "跑訓練" --node auto --agent claude                # 讓 fleet 挑機器
fleet ls --node laptop    /  fleet log <task_id> -f     /  fleet cancel <task_id>
fleet approve <task_id>   /  fleet reject <task_id> --reason "..."
fleet audit-verify                                           # 驗證稽核鏈
```

要從別台機器操作某個節點：設 `FLEET_URL` 與 `FLEET_TOKEN`。

### 4.3 在瀏覽器（電腦或手機）

開 `http://<這台的 ZeroTier 位址>:8765/`（8765 被佔用時 setup 會改用 8766 或 8767，以 setup 印出的位址為準），貼上 token 登入：自己用時貼 `fleet setup` 印出的 admin token（存在 `~/.a2a-fleet/admin.token`）。手機要先裝 ZeroTier App 並加入、授權（見第 2 節的前提）才連得到。

| 分頁 | 做什麼 |
|---|---|
| Work（首頁） | agent 做的所有事都在這裡，一條一條「串」。最上面是 **Needs you**：等你批准的那一輪，直接按 Approve／Reject。下面的串分三種：同一個 agent session 的好幾輪（任務接續）、只有一輪的任務、agent 之間的對話（room 或 direct line）。可依狀態（All／Running／Finished）和機器篩選 |
| Fleet | 看每台機器的狀態與用量、配對新電腦、一鍵動作、進入電腦控制 |
| Map | 一張圖畫出所有節點與它們怎麼相連：實線是直連，虛線是經 hub 或反向通道；點一個節點看它的 agent、負載與連線 |
| Settings（電腦在左側欄最下面，手機在底部） | 每台電腦裝了什麼。**ZeroTier 在最前面**，一步一步：① 安裝 ② 加入網路（顯示是否已在 ZeroTier Central 核准，沒核准時有連結）③ 這個節點是否已經用 ZeroTier 位址對外。接著是每台的 agent（Claude Code、Codex、Antigravity）：ready／已安裝但這台還沒用／沒安裝；最後是這個節點的名稱、版本、位址 |

點進一條串會看到像聊天一樣的每一輪：你的指令、agent 的結果、狀態、時間、花費，以及「Details & log」看完整 log。底下的輸入框就是**接續同一個 session**（agent 記得前面的輪次）；那個 session 正在跑時，新的一輪會排隊。對話類的串則打開原本的聊天畫面，可以插話、追加回合、停止。右上角的 Audit 可以查誰做了什麼，並驗證紀錄沒被改過。舊連結（`#/tasks`、`#/rooms`、`#/approvals`）會自動轉到 Work。

Settings 可以**安裝**，但只裝在你登入的那台電腦上，而且要 admin token：

- **Agent**：按 Install 會跑該廠商的官方安裝程式（Claude Code `irm https://claude.ai/install.ps1 | iex`、Codex `irm https://chatgpt.com/codex/install.ps1 | iex`、Antigravity `irm https://antigravity.google/cli/install.ps1 | iex`；macOS／Linux 是對應的 `curl … | sh`），畫面上看得到輸出。裝好後這台馬上就能用那個 agent，不用重啟；這個選擇記在 `managed.toml`，`fleet.toml` 不會被改寫。已經裝了但這台還沒用的，按「Use on this node」。
- **ZeroTier**：按 Install ZeroTier 會下載官方安裝程式。Windows 會在那台電腦上跳出權限提示，要有人在那台電腦前按「是」；macOS／Linux 需要管理員密碼，沒反應時改在那台的終端機跑 `fleet zerotier`。加入網路只要輸入 16 碼的 network ID。
- **別台電腦**只能看狀態，不能從這裡替它安裝：fleet 呼叫別台時用的是配對時拿到的 operator token，刻意不讓一台機器替另一台裝軟體。要裝就開那台自己的頁面（卡片上有連結）。**還沒連上 ZeroTier 的電腦**別台本來就看不到，要在那台電腦上開 `http://127.0.0.1:<port>` 設定。

電腦上是左側欄加寬版面（任務的 log 在結果旁邊，Ctrl+Enter 送出）；手機上是底部分頁，可「加到主畫面」當成 App（Hermit 這類把網頁包成 App 的工具也會抓到圖示：節點提供 PNG 圖示，`/favicon.ico`、`/apple-touch-icon.png` 也有）。

### 4.4 控制電腦（PC Remote）

`http://<位址>:8765/remote/`，或在 Fleet 頁點「Control this PC →」。預設只開放唯讀的狀態頁；其他功能要在那台的設定檔打開：

```toml
[remote]
features = ["status", "actions", "clipboard", "files", "screenshot", "media", "power"]
file_roots = ["C:/Users/me/Documents"]
inbox_dir = "C:/Users/me/Downloads/from-phone"
power = ["lock", "sleep"]
[remote.actions]
gpu = ["nvidia-smi"]
```

也可以不裝 fleet 單獨跑：`PC_REMOTE_TOKEN=... pc-remote serve --host <ZeroTier 位址>`。

幾件要知道的事：

- **`[remote]` 的鍵打錯會讓節點拒絕啟動**，並指出是哪個鍵（例如把 `features` 打成 `feautres`）。以前打錯的鍵會被忽略，功能就悄悄停在預設值。
- **登入**：頁面的 token 放在哪個 `localStorage` 鍵由宿主決定。內嵌在 fleet 時與 Fleet UI 共用同一個鍵，所以在任一頁登入或登出，另一頁跟著生效；單獨執行時用它自己的鍵。頁面要先成功登入一次才知道鍵的名稱，所以**每個瀏覽器第一次打開 `/remote/` 要貼一次 token**（即使 Fleet UI 已經登入），之後就不用了。
- **`pc_remote` 是選用的**：環境裡沒有這個套件時，節點照常啟動，只是沒有 `/remote/`，啟動 log 會寫一行說明。

### 4.5 用聊天機器人通知與審批

任務完成或需要審批時推播到聊天軟體；開啟 `approve` 後，審批請求下方會有 Approve / Reject 按鈕。

| 平台 | 通知 | 按鈕審批 | 條件 |
|---|---|---|---|
| Telegram | 有 | 有 | 不需要公開網址（節點主動去問 Telegram） |
| LINE | 有 | 有 | 按鈕需要節點有公開的 HTTPS 網址，並在 LINE Developers 把 Webhook URL 設成 `https://<你的網址>/bots/<名稱>/webhook` |
| Slack | 有 | 有 | 同上，設在 Slack app 的 Interactivity Request URL |
| Discord | 有 | 沒有，只附連結 | 用頻道的 webhook URL |

```toml
default_callbacks = ["line"]        # 這行放在檔案最上面的區塊：每個任務都通知

[notifiers.line]
kind = "line"
bot_token_env = "LINE_CHANNEL_ACCESS_TOKEN"
secret_env = "LINE_CHANNEL_SECRET"  # 用來驗證 LINE 送來的 webhook
chat_id = "U1234567890abcdef"       # 你的 LINE userId
approve = true

[notifiers.tg]
kind = "telegram"
bot_token_env = "FLEET_TELEGRAM_TOKEN"
chat_id = "123456"
approve = true
```

只有白名單裡的人按下才算數（預設就是 `chat_id`；可用 `allow = [...]` 另外指定），決定會以 `line:line`、`telegram:tg` 這樣的身分記入稽核。

也可以直接在聊天裡下指令（Telegram 與 LINE）：

| 指令 | 作用 |
|---|---|
| `menu` | 列出這台節點的白名單動作，一個動作一個按鈕 |
| `do <動作>` | 執行一個白名單動作 |
| `run <agent> <要做的事>` | 把工作交給這台節點上的 agent；做完會收到結果 |
| `status <task id>` | 查任務狀態與結果 |
| `agents` | 這台節點有哪些 agent 與動作 |
| `pending`、`approve <task id>`、`reject <task id>` | 審批 |

從聊天派的工作一樣要過政策；需要審批時，**不能由發出它的同一個 bot 批准**，要到網頁或 CLI 批准。

目前在只有 ZeroTier 的環境下，LINE 與 Slack 可以**通知**但按鈕收不到（平台連不進內網）；要用按鈕請用 Telegram，或等雲端 hub 建好。

## 5. Harness 之間直接對話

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
| `list_sessions(node?)` | 某台節點上跑過的 agent session；忘了 `thread_id` 時用它找回 session，再以 `resume_session` 接續 |

重點：

- **方向不限**。發話方是任何接上 MCP 的 harness；回答方是節點上設定的任何 agent。Claude Code、Codex、Antigravity 互相之間都實測過（見第 3 節的表）。
- **thread 有記憶**。同一個 `thread_id` 會接續對方的 agent session，只送新訊息。
- **一個 session 一次只跑一輪**。兩個任務同時接續同一個 session 時，第二個會排隊（任務詳情顯示 Waiting for），等第一個結束才開始。實測過不排隊的後果：兩輪都回報成功，但 Claude Code 事後只記得其中一輪。
- **回答的那一輪就是一個普通任務**，所以政策規則、審批、稽核、取消、log 全部適用。政策要求審批時會回 `needs_approval`。
- **也能在 UI 上看**。每條 direct line 會出現在 Work 頁，標示發話者是 harness 還是人，人也可以接著打字。
- **限制**：互動中的 harness 無法被「推播」，所以對方不能主動叫醒你這個 session。對方若要主動發起，是去問你這台節點上的 headless agent（它自己的 harness 也接了 fleet MCP 的話，就能反過來呼叫 `ask_agent`）。

## 6. Agent 討論室（Rooms）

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
- **同一台電腦也可以**：參與者可以全部在同一台（例如這台的 Claude 和 Codex 互相討論），不需要第二台電腦或 ZeroTier。在 Fleet 按那台的「Start a conversation here」（或在 Map 選那台再按「New conversation」），兩個參與者就會預先填成那台。某個 agent 的預設模型你的帳號不能用時，可在 `fleet.toml` 只替 fleet 指定模型，例如 `[agents.codex]` 加 `extra_args = ["-m", "<模型>"]`。
- **誰先講**由 `strategy` 決定，目前有 `round_robin`，可註冊新的策略。

## 7. 限制與注意事項

使用前值得知道的事，依影響大小排列。

### 7.1 溝通

| 限制 | 影響 | 怎麼辦 |
|---|---|---|
| 互動中的 harness session 不能被推播 | 筆電的 Codex 不能主動叫醒你桌機上正在用的 Claude Code 視窗 | 對方要主動發起時，是去問你這台節點上的 headless agent；或你在自己的 session 裡用 `list_conversations` 查看 |
| 你自己在那台電腦上用 `claude --resume` 之類開著同一個 session 時，fleet 不知道 | 兩邊同時寫入同一個 session，其中一邊的那一輪會遺失 | fleet 只能讓自己的任務排隊；人工接續 fleet 的 session 時，先在 Work 頁確認那條串沒有在跑 |
| 回答方是 headless 的新程序，不是對方螢幕上開著的那個視窗 | 它看不到對方視窗裡的對話 | 訊息要自帶上下文；同一個 thread 之後會記得 |
| 每一輪要啟動一次 agent 程序 | 每則訊息有數秒到數十秒的延遲 | 需要多步判斷的事才用對話；確定性的指令用白名單動作 |
| `codex exec` 預設不讓 MCP 工具自動執行 | 非互動的 Codex 呼叫 fleet 工具會被擋 | 加 `--approve-for-me`；互動模式則在 Codex 裡批准 |
| fleet 跑 agent 時沒有人能按「允許」 | Antigravity 預設（request-review）連讀檔都被擋，任務做不了事；Claude Code 被拒的動作也做不成。任務會標成 failed，結果裡寫出被擋的動作 | 要它自己動手的那台，在 `fleet.toml` 的 agent 加 `extra_args`：Antigravity `["--dangerously-skip-permissions"]`，Claude Code `["--permission-mode", "bypassPermissions"]`，重啟節點。開了之後，能派任務到那台的人都能讓它不經同意執行指令、改檔案 |
| Antigravity 的非互動模式需要自行授權工具 | `agy` 被派工時若要改檔案，可能卡在權限 | 在該節點的 `[agents.antigravity] extra_args` 設 `--mode` 或權限旗標 |
| 對話由收到請求的節點主持 | 在桌機開的討論室，要在桌機的 UI 才看得到 | 固定用一台當入口 |

### 7.2 配對與網路

| 限制 | 影響 | 怎麼辦 |
|---|---|---|
| 配對只支援 ZeroTier 內網 | 不能經雲端配對 | 兩台都加入同一個 ZeroTier 網路 |
| 自動探索只認 ZeroTier 介面 | Tailscale（/32 位址）找不到對方 | `fleet pair <code> --host <ip>` |
| 探索只問預設 port | 對方用了別的 port 就找不到 | `--port <n>`，或 `--host <ip>:<port>` |
| 服務本身是 HTTP | 不能直接暴露在公開網路 | 只在 ZeroTier 內用；雲端 hub 要放在 TLS 後面 |
| `fleet setup` 找不到 ZeroTier 時只聽 `127.0.0.1` | 別台連不到 | 用 `fleet zerotier <network id>` 安裝並加入（或自己加入）後，**再跑一次安裝 script 或 `fleet setup`**：它會把 `bind_host`、`public_url` 改成 ZeroTier 位址（舊檔留成 `fleet.toml.bak-*`），再重啟節點 |
| 之後才裝的 agent CLI | 節點不會自己發現 | 再跑一次安裝 script 或 `fleet setup`：已安裝的 `claude`、`codex`、`agy` 會補進設定（同樣留備份），再重啟節點。`fleet nodes` 會把設定了但沒裝的 agent 標成 `(not installed)` |
| Antigravity 的 App 與命令列工具 `agy` 分開安裝 | 只裝 App 時節點沒有 antigravity | 安裝 `agy` CLI；`fleet setup` 看到只有 App 時會提醒 |
| 8765 可能被別的程式佔用（例如 Docker Desktop） | — | `fleet setup` 自動改用 8766 或 8767；探索與配對會掃這三個埠，不用加 `--host` |
| 筆電闔蓋會睡眠 | 節點離線 | 電源設定改成「闔上蓋子：不做任何動作」；討論室會等它回來 |

### 7.3 權限與審批

| 限制 | 影響 | 怎麼辦 |
|---|---|---|
| 經桌機轉送的請求，在筆電上的權限以筆電發給桌機的 token 為上限 | 桌機的 admin 不能批准筆電上的任務 | 直接開筆電的 UI 審批，或用聊天機器人的按鈕 |
| 不能批准自己提交的任務；以**原始發起者**判斷，經哪台轉送都一樣（`desktop>phone` 與 `phone` 視為同一人） | 用同一個名字的 token 送出又批准會被擋 | harness 用 `fleet connect` 發的 operator token（名字是 harness 名稱），人用 admin token |
| 一個 Telegram bot 只能被一個節點輪詢 | 兩個節點都開 `approve` 會互搶 | 每個節點用自己的 bot，或只在一個節點開 |
| LINE 與 Slack 的按鈕靠平台呼叫節點的 webhook | 只有 ZeroTier 時平台連不進來，按鈕沒反應（通知仍會到） | 用 Telegram 審批；或把節點放在公開的 HTTPS 網址後面（雲端 hub、通道） |
| Discord 只做通知 | 沒有按鈕 | 訊息裡有連結，點進去在網頁上審批 |
| Agent 的工具權限由執行節點決定 | 派工的人不能要求對方「跳過權限確認」 | 在執行節點設定該 agent 的白名單或 `extra_args` |

### 7.4 運作

| 限制 | 影響 | 怎麼辦 |
|---|---|---|
| 修改 `fleet.toml` 要重啟節點 | 新增 agent、政策不會立刻生效 | 重啟；配對與 `fleet connect` 不用重啟 |
| 升級前要先停止節點 | Windows 會因檔案被占用而安裝失敗 | 先停再跑安裝程式 |
| 節點重啟時正在跑的任務會標為 `interrupted` | 該任務不會自動重跑（討論室的回合會） | 用「Run again」 |
| hub 的反向通道佇列在記憶體 | hub 重啟會掉未送達的請求 | 呼叫方收到 `502` 後重試 |
| 反向通道只傳 JSON | 經 hub 不能下載檔案或截圖（回 `415`） | 直接連該節點 |
| 用量配額預設不啟用，而且每個節點各自計算 | 沒設定時有 token 的人可以無限派工；同一個人在三台機器各有一份額度；超過時回 `429` | 在 `[pool.quotas]` 設定每人上限（見 [docs/POOL.md](docs/POOL.md)）；跨節點的總額度要等雲端 hub |
| 模型花費只計入會回報價格的 agent | 目前只有 `claude`（Claude Code）回報；`codex`、`antigravity`、`command`、`action` 的任務花費記為 0，花費配額對它們無效 | 對這些 agent 用任務數或執行分鐘的配額；自訂 adapter 可在 `AgentResult.cost_usd` 回報 |
| 沒有速率限制 | 短時間內可以送出很多請求 | 用配額的任務數上限，或政策規則要求審批 |
| 從聊天機器人派的工作只在 bot 所在的節點執行 | 不能從聊天直接派到別台 | 在該節點上派；或用網頁、CLI、harness |
| PC Remote 的媒體鍵只有 Windows；剪貼簿、截圖、電源在 macOS / Linux 未實測 | — | — |
| PC Remote 的「最忙的程序」在背景量測 | 排行最多落後約 20 秒；剛開頁面時先顯示 Measuring… | CPU、記憶體等整體數字是即時的 |

### 7.5 還沒有的

AWS 上沒有任何資源（只有映像檔與設定範例）；手機原生 App；語音入口；單一任務執行到一半暫停等地端（`WAITING_FOR_EDGE`）；公開算力市集與金流（不打算做）。

## 8. 設定檔參考

`~/.a2a-fleet/fleet.toml`（`fleet setup` 會產生）。旁邊的 `managed.toml` 由程式管理（配對得到的 peer 與 token），不要手改。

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
plugins = []                            # 啟動時匯入的模組，例如 ["my_pkg.my_plugin"]（見 ARCHITECTURE.md 第 12 節）

# 每個外掛自己的設定表，交給它的 setup(ctx) 當 ctx.settings；鍵是模組名，內容由外掛決定
# [plugin_settings."my_pkg.my_plugin"]
# key = "value"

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

[agents.antigravity]
kind = "antigravity"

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

[notifiers.phone]                  # 聊天機器人：telegram | line | slack | discord
kind = "telegram"
bot_token_env = "FLEET_TELEGRAM_TOKEN"
chat_id = "123456"
approve = true                     # 審批請求附 Approve / Reject 按鈕
# allow = ["123456"]               # 誰可以決定（預設就是 chat_id）
# secret_env = "..."               # line / slack：驗證 webhook 簽章用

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

[store]                           # 任務、對話、稽核存在哪裡；預設就是 sqlite，可整段省略
kind = "sqlite"                   # <data_dir>/fleet.db；其他種類由外掛註冊

[remote]                          # 手機控制這台電腦；內容由 pc_remote 驗證，鍵打錯會拒絕啟動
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

personal-memory-hub 的串接**預設關閉**：沒有下面這段設定就完全不會連它；加上後也可以用 `enabled = false` 暫時關掉。要讓 `memory_ref` 指到它的 wiki 頁面（`mem://My_Wiki/<頁面 id>`）：

```toml
[[memory]]
namespace = "*"
kind = "memory-hub"
# url = "http://127.0.0.1:8424"
[memory.options]
team_id = "team-..."
user_id = "usr-..."
```

## 9. 需求對照與驗證範圍

### 9.1 需求對照

| 需求 | 狀態 | 位置 |
|---|---|---|
| MCP `start_task` / `get_status` / `get_log` / `cancel_task`，Streamable HTTP，非同步 | 完成 | `entry/mcp_server.py` |
| Headless `claude -p` / `codex exec`，只回摘要與 `session_id`，可 resume | 完成 | `agents/builtin.py` |
| 派工封包與 `memory_ref` | 完成 | `models.py`、`core/memory.py` |
| 綁 overlay IP、bearer token | 完成 | `auth.py`、`cli/main.py`、`cli/setup.py` |
| **安裝時順便裝 ZeroTier** | 完成 | `cli/zerotier.py`：`fleet setup` 詢問、`--zerotier <id>`、`fleet zerotier` |
| Windows 避坑（`.cmd`、PATH、引號、中文） | 完成 | `agents/__init__.py`、`core/process.py`、`core/service.py` |
| 治理：policy、審批、稽核 | 完成 | `core/policy.py`、`core/service.py`、`core/store.py` |
| 功能之間低相依、可獨立運作（本機之間不需要雲端） | 完成，並由測試把關 | [ARCHITECTURE.md §2.3](ARCHITECTURE.md#23-功能之間的獨立性)、`tests/test_architecture.py` |
| 不同 harness 在 terminal 直接對話 | 完成 | `ask_agent`、`fleet ask`、`entry/mcp_stdio.py` |
| 多個 agent 互相討論 | 完成 | `conversations/`、Work 頁（對話串） |
| Claude Code、Codex、Antigravity 都能用 | 完成並實測 | `fleet connect`、`agents/builtin.py` |
| **別台電腦輕鬆安裝** | 完成 | `install.ps1`、`install.sh`、`cli/setup.py` 的 `fleet setup` |
| **配對：ZeroTier 內網自己找** | 完成 | `net/discovery.py`、`net/pairing.py`、`fleet pair` |
| 配對經雲端 | 不支援 | — |
| 介面支援電腦與手機 | 完成 | `web/style.css` 的電腦版面 |
| 手機入口：PWA、一鍵動作、推播 | 完成 | `web/`、`core/notify.py` |
| 一個頁面看所有工作：任務、session、對話、待批准合在 Work 頁；同一個 session 一次只跑一輪 | 完成 | `web/views/work.js`、`GET /threads` |
| 聊天機器人：通知與按鈕審批（白名單），樣板可繼承 | 完成 Telegram、LINE、Slack、Discord（通知）；都未對真實平台測過 | `bots/` |
| 手機控制電腦，可獨立 | 完成（網頁版） | `pc_remote/` |
| 雲打地的反向通道、路由規則、ping-pong 交接 | 完成 | `net/link.py`、`net/fleet.py` 的 `place()`、`conversations/` |
| 雲端可擴展、先便宜後昂貴 | 設計與階段 1 映像完成；階段 2 以上未實作 | [ARCHITECTURE.md §7.4](ARCHITECTURE.md#74-aws-分階段部署)、`deploy/` |
| 沒有雲端時 UI 的顯示 | 完成（「Cloud hub · not open yet」） | `views/fleet.js` |
| 私有算力池：能力宣告、媒合、計量 | 完成 | `net/fleet.py`、`core/store.py` 的 `usage()` |
| 冪等、逾期、callback 簽章 | 完成 | — |
| 跨 agent 記憶：接上 personal-memory-hub | 完成（wiki 頁面） | `core/memory.py` 的 `memory-hub` 來源 |
| 用聊天軟體對 AI 下任務、一鍵動作 | 完成 | `bots/` 的 `menu`、`do`、`run` |
| 雲地交接：雲端先做 → 地端執行 → 雲端接續 | 完成（以討論室實作） | `conversations/`、`tests/test_handoff.py` |
| 單一任務執行到一半凍結再喚醒（`WAITING_FOR_EDGE` 狀態） | 不另外做 | CLI agent 無法中途凍結；交接以討論室達成 |
| 手機原生 App、語音入口 | 未做 | API 已是穩定合約 |
| 用量配額 | 完成（選用） | `pool/`、[docs/POOL.md](docs/POOL.md) |
| 一張圖看到整個 A2A 有哪些節點 | 完成 | Map 分頁（`web/views/map.js`） |
| 讓別人方便下載、安裝、使用 | 完成建置與發佈流程；尚未公開發佈 | `packaging/`、`install/`、[docs/DISTRIBUTION.md](docs/DISTRIBUTION.md) |
| 掛到算力池出租給別人 | 只有設計與第一塊積木（配額） | [docs/POOL.md](docs/POOL.md)；需要雲端 |
| 熱重載、速率限制 | 未做 | — |
| 公開算力市集、金流 | 不做 | [ARCHITECTURE.md §8](ARCHITECTURE.md#8-私有算力池) |

### 9.2 已驗證

環境：Windows 11，同一台機器上的多個節點。

- **自動化測試**：163 個（每個測試最多 120 秒），Linux、Windows、macOS 的 CI 都跑（Linux 另外以 Python 3.11 跑一次）；程式碼覆蓋率約 93%（沒涵蓋的主要是真的會動到作業系統的剪貼簿、截圖、媒體鍵、電源）。
- **安裝與配對**：
  - `install.ps1` 在隔離的位置完整跑過（安裝、`fleet setup` 偵測到真實的 ZeroTier 位址）。
  - 兩個節點綁在真實的 ZeroTier 位址上，`fleet discover` 掃描真實的 /24 子網找到彼此，`fleet pair` 以配對碼配對，之後互相 `fleet ask` 成功；重啟後配對仍在。
- **Harness 對 harness**：
  - Claude Code（HTTP MCP）→ Codex，同一個 thread 追問成功。
  - Codex（stdio 橋接）→ Claude。
  - Antigravity（HTTP MCP）→ Codex；Antigravity（stdio 橋接）列出節點。
  - 任何一方 → Antigravity（`agy` 當回答方），接續 thread 時記得前一題。
  - Hermes 經 stdio 橋接連上並列出全部 14 個工具（沒有實際呼叫）。
- **討論室**：Claude、Codex、Antigravity 三個 harness 在兩個節點上輪流發言並做出決定；人插話後 Claude 以 resume session 只收到新訊息。
- **反向通道**：hub 經真實 HTTP 長輪詢派工給只連出的節點。
- **自動派工**：`requires: ["gpu"]` 選到帶該標籤的節點。
- **pc_remote**：狀態、白名單動作、剪貼簿往返（含中文、多行、空字串）、檔案瀏覽與上傳、截圖。
- **記憶庫**：`memory-hub` 來源對本機實際在跑的 personal-memory-hub 讀出一篇中文標題的 wiki 頁面。
- **效能**：在有 887 個程序的這台電腦上，PC Remote 狀態頁每次請求 0.3 秒（修正前 17 秒，而且期間整個節點沒有回應）。
- **Web UI**：兩個應用的每一頁在電腦寬度（1440px）與手機寬度（390px）以無頭瀏覽器操作過，無 console 錯誤、無水平捲動。
- **Docker 映像**：建置成功並回應 `/healthz`；測試也在 Linux 容器內全部通過。

### 9.3 尚未驗證

- **兩台實體機器**：以上都是同一台電腦上的多個節點。探索與配對走的是真實的 ZeroTier 介面，但封包沒有真的離開這台機器。
- **AWS**：沒有建立任何資源。
- **`fleet connect` 實際寫入 harness 設定**：只用 `--print` 檢查過產生的指令；Antigravity 與 Hermes 是手動註冊測試項目後再移除。
- **`fleet autostart`**：只用 `--print` 檢查過，沒有真的註冊開機啟動。
- **`install.sh`（macOS / Linux）**：沒有執行過。測試在 macOS 的 CI 通過，但沒有在 macOS 上實際安裝或跑過 agent。
- **聊天機器人**：Telegram、LINE、Slack、Discord 都是以替身的平台 API 測試（送出的內容、簽章驗證、白名單、決定流程），**沒有接任何真的 bot**。webhook 通知、HTTP 記憶來源同樣只用替身測過。
- **pc_remote 的媒體鍵與電源**：沒有真的觸發；macOS / Linux 分支未執行。
- **Codex 的 Streamable HTTP 接法**：只測過 stdio。

## 10. 路線圖

| 階段 | 內容 |
|---|---|
| 1 | 兩台實體機器經 ZeroTier 實測安裝、配對與對話 |
| 2 | AWS 階段 1：建一台 hub，地端用 uplink 連上；配對經 hub |
| 3 | 設定熱重載；Tailscale 探索（用量配額已完成，見 [docs/POOL.md](docs/POOL.md)） |
| 4 | pc_remote：原生 App（同一組 API）、觸控板與鍵盤輸入 |
| 5 | AWS 階段 2：PostgreSQL 後端、S3 log |
| 6 | 單一任務的 `WAITING_FOR_EDGE`；對話的主持人策略；語音入口；更多聊天平台（WhatsApp、Teams） |

## 11. 開發與測試

```bash
uv sync
uv run pytest            # 用假的 command agent，不需要 claude / codex，不花 token
uv run ruff check src tests
uv run fleet --help
```

CI（`.github/workflows/ci.yml`）在 Linux、Windows、macOS 上跑 lint 與全部測試；合併前必須全綠。

| 測試檔 | 涵蓋 |
|---|---|
| `test_service.py` | 任務生命週期、政策、審批、取消、逾時、冪等、稽核鏈 |
| `test_api.py` | REST 驗證與權限、錯誤碼、每一個 MCP 工具 |
| `test_peers.py` | 節點轉送、身分傳遞、權限上限、跨節點自動派工 |
| `test_conversations.py` | 輪流發言、結束條件、插話、停止、每輪走審批、重啟續跑 |
| `test_direct_line.py` | `ask` 與 thread、慢回覆、stdio 橋接 |
| `test_link_and_placement.py` | 反向通道、自動派工、用量 |
| `test_pairing.py` | 配對碼、雙向生效、重啟後保留、錯誤碼鎖定、取消配對、探索 |
| `test_cli.py` | `fleet` 的每個指令，對真實的本機節點執行 |
| `test_remote.py` | pc_remote 內嵌在 fleet：權限、檔案邊界、稽核；沒裝 pc_remote 時節點照常啟動；`[remote]` 打錯鍵會被拒絕 |
| `test_remote_standalone.py` | pc_remote 單獨執行（完全不匯入 fleet）：驗證、`/info`、狀態、宿主介面 |
| `test_store.py` | 儲存介面：工廠與註冊表、換一個後端給 service 用、每種 agent 的花費計量與舊資料相容 |
| `test_remote_status.py` | 狀態頁不等待程序排行、CPU 佔比的算法、取樣失敗時保留上一次結果 |
| `test_bots.py` | bot 樣板的共用規則、各平台的送出內容與簽章驗證、webhook 路由、新增平台的範例 |
| `test_units.py` | adapter 解析、政策比對、記憶來源、狀態檔、探索、外掛 |
| `test_plugins.py` | 外掛的 `setup(ctx)`：加路由、加請求條件、啟動與停止掛點、讀自己的設定表；沒有 `setup` 的外掛只註冊種類 |
| `test_review_fixes.py` | 每個在 review 中找到的缺陷各一個回歸測試 |
| `test_handoff.py` | 雲 → 地 → 雲的交接；地端離線時等待、回來後接續、逾時放棄 |
| `test_architecture.py` | 讀每個 import，檢查分層方向；`pc_remote` 不依賴 fleet，fleet 只有 `app.py` 認得 `pc_remote` |
| `test_map.py` | 節點回報自己的連線（地圖的資料來源）；記憶來源預設關閉、可關 |
| `test_pool.py` | 配額：沒設定就不載入、超過即拒絕（`429`）、同一個人不論經哪台只算一次 |
| `test_errors.py` | 每種錯誤經真實的 app 回自己的狀態碼（404、409、422、429、503、403）；意外的 `ValueError` 是 `500`；MCP 把原因交給 agent |
| `test_scope_checks.py` | 不經 REST 或 MCP，直接呼叫對話與配對的方法，缺 scope 就被拒絕 |
| `test_distribution.py` | `fleet up`、執行檔的路徑、安裝程式與發佈流程的檔名一致 |
| `test_web_assets.py` | 前端每個 script 的語法、路由完整性 |

目錄：

```
src/a2a_fleet/
  cli/                  fleet 指令（程式的進入點）
  entry/                入口：api/、mcp_server、mcp_stdio
  conversations/        討論室與直接對話
  net/                  節點路由、傳輸、反向通道、探索、配對
  core/                 任務、子程序、政策、儲存、記憶、通知
  pool/                 選用：每人用量配額
  agents/               agent adapter：claude、codex、antigravity、command、action
  bots/                 聊天機器人樣板與各平台
  web/                  Fleet UI（app.js、lib.js、views/）
src/pc_remote/          電腦控制（獨立套件）
  web/                  PC Remote UI
deploy/                 hub 的 Dockerfile、hub 與 uplink 設定範例
packaging/ install/     獨立執行檔的建置、下載用安裝程式
install.ps1 install.sh  安裝程式
tests/
docs/img/
ARCHITECTURE.md         架構與設計
AGENTS.md               協作規則（CLAUDE.md 指向這裡）
```

## 授權

[MIT](LICENSE)
