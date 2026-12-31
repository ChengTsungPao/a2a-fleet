# 使用說明

回到 [README](../README.md)。設定檔的每個欄位見 [CONFIG.md](CONFIG.md)，使用上的限制見 [LIMITS.md](LIMITS.md)。

- [在 harness 裡](#在-harness-裡)、[在 terminal](#在-terminal)、[在瀏覽器](#在瀏覽器電腦或手機)
- [控制電腦（PC Remote）](#控制電腦pc-remote)
- [用聊天機器人通知與審批](#用聊天機器人通知與審批)
- [Harness 之間直接對話](#harness-之間直接對話)
- [Agent 討論室（Rooms）](#agent-討論室rooms)
- [更多畫面](#更多畫面)

## 在 harness 裡

接上之後直接用自然語言，harness 會自己呼叫工具：

- 「問筆電上的 codex，這個 repo 的測試怎麼跑」→ `ask_agent`
- 「把補測試這件事丟給筆電做」→ `start_task` → `wait_task`
- 「讓桌機的 claude 和筆電的 codex 討論 API 的重試策略，六輪內給我結論」→ `start_conversation`

## 在 terminal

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

## 在瀏覽器（電腦或手機）

開 `http://<這台的 ZeroTier 位址>:8765/`（8765 被佔用時 setup 會改用 8766 或 8767，以 setup 印出的位址為準），貼上 token 登入：自己用時貼 `fleet setup` 印出的 admin token（存在 `~/.a2a-fleet/admin.token`）。手機要先裝 ZeroTier App 並加入、授權（見[安裝的前提](INSTALL.md)）才連得到。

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

## 控制電腦（PC Remote）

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

## 用聊天機器人通知與審批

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

## Harness 之間直接對話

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

- **方向不限**。發話方是任何接上 MCP 的 harness；回答方是節點上設定的任何 agent。Claude Code、Codex、Antigravity 互相之間都實測過（見[支援表](INSTALL.md#把-harness-接上來)）。
- **thread 有記憶**。同一個 `thread_id` 會接續對方的 agent session，只送新訊息。
- **一個 session 一次只跑一輪**。兩個任務同時接續同一個 session 時，第二個會排隊（任務詳情顯示 Waiting for），等第一個結束才開始。實測過不排隊的後果：兩輪都回報成功，但 Claude Code 事後只記得其中一輪。
- **回答的那一輪就是一個普通任務**，所以政策規則、審批、稽核、取消、log 全部適用。政策要求審批時會回 `needs_approval`。
- **也能在 UI 上看**。每條 direct line 會出現在 Work 頁，標示發話者是 harness 還是人，人也可以接著打字。
- **限制**：互動中的 harness 無法被「推播」，所以對方不能主動叫醒你這個 session。對方若要主動發起，是去問你這台節點上的 headless agent（它自己的 harness 也接了 fleet MCP 的話，就能反過來呼叫 `ask_agent`）。

## Agent 討論室（Rooms）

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

## 更多畫面

電腦與手機是同一套頁面的兩種版面，功能相同。

**電腦**

（畫面中的電腦名稱、對話與數字都是示範資料。）

![Fleet 頁：節點、雲端佔位、配對碼、用量](img/desktop-fleet.png)

![兩個不同 harness 在兩台機器上的討論](img/desktop-room.png)

![任務詳情：左邊結果、右邊 log](img/desktop-task.png)

![Map 頁：所有節點與連線](img/desktop-map.png)

![PC Remote 狀態頁](img/desktop-remote.png)

**手機**

<p>
<img src="img/phone-pair.png" width="230" alt="手機上顯示配對碼">
<img src="img/phone-room.png" width="230" alt="手機上的討論室">
<img src="img/direct-line.png" width="230" alt="Harness 之間的直接對話">
<img src="img/phone-remote.png" width="230" alt="手機上的 PC Remote">
<img src="img/remote-controls.png" width="230" alt="PC Remote 控制頁">
</p>
