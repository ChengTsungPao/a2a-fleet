# 限制與注意事項

回到 [README](../README.md)。使用前值得知道的事，依影響大小排列。

## 溝通

| 限制 | 影響 | 怎麼辦 |
|---|---|---|
| 互動中的 harness session 不能被推播 | 筆電的 Codex 不能主動叫醒你桌機上正在用的 Claude Code 視窗 | 對方要主動發起時，是去問你這台節點上的 headless agent；或你在自己的 session 裡用 `list_conversations` 查看 |
| 你自己在那台電腦上用 `claude --resume` 之類開著同一個 session 時，fleet 不知道 | 兩邊同時寫入同一個 session，其中一邊的那一輪會遺失 | fleet 只能讓自己的任務排隊；人工接續 fleet 的 session 時，先在 Work 頁確認那條串沒有在跑 |
| 回答方是 headless 的新程序，不是對方螢幕上開著的那個視窗 | 它看不到對方視窗裡的對話 | 訊息要自帶上下文；同一個 thread 之後會記得 |
| 每一輪要啟動一次 agent 程序 | 每則訊息有數秒到數十秒的延遲 | 需要多步判斷的事才用對話；確定性的指令用白名單動作 |
| `codex exec` 預設不讓 MCP 工具自動執行 | 非互動的 Codex 呼叫 fleet 工具會被擋 | 加 `--approve-for-me`；互動模式則在 Codex 裡批准 |
| fleet 跑 agent 時沒有人能按「允許」 | Antigravity 預設（request-review）連讀檔都被擋，任務做不了事；Claude Code 被拒的動作也做不成。任務會標成 failed，結果裡寫出被擋的動作 | 要它自己動手的那台，在 `fleet.toml` 的 agent 加 `extra_args`：Antigravity `["--dangerously-skip-permissions"]`，Claude Code `["--permission-mode", "bypassPermissions"]`，重啟節點。開了之後，能派任務到那台的人都能讓它不經同意執行指令、改檔案 |
| Antigravity 的非互動模式需要自行授權工具 | `agy` 被派工時若要改檔案，可能卡在權限 | 在該節點的 `[agents.antigravity] extra_args` 設 `--mode` 或權限旗標 |
| Antigravity 會一直等它自己的 MCP server 連上，沒有時限 | 某個 server 沒啟動成功時，任務停在 running、log 只有開頭一行 | 取消後重派；常發生就在那台執行 `agy mcp disable <名稱>` 停用那個 server。卡在哪個寫在 `~/.gemini/antigravity-cli/log/`（`still connecting`） |
| 對話由收到請求的節點主持 | 在桌機開的討論室，要在桌機的 UI 才看得到 | 固定用一台當入口 |

## 配對與網路

| 限制 | 影響 | 怎麼辦 |
|---|---|---|
| Windows 防火牆沒允許 `fleet.exe` | 這台自己用都正常，但其他電腦看它是離線（`ConnectTimeout`），而它看得到別人 | Windows 設定 → 防火牆 → 允許應用程式通過防火牆，勾選 `fleet.exe`（ZeroTier 網路通常屬於「公用」）；需要系統管理員。裝了其他防火牆軟體就在那裡允許 |
| 配對只支援 ZeroTier 內網 | 不能經雲端配對 | 兩台都加入同一個 ZeroTier 網路 |
| 自動探索只認 ZeroTier 介面 | Tailscale（/32 位址）找不到對方 | `fleet pair <code> --host <ip>` |
| 探索只問預設 port | 對方用了別的 port 就找不到 | `--port <n>`，或 `--host <ip>:<port>` |
| 服務本身是 HTTP | 不能直接暴露在公開網路 | 只在 ZeroTier 內用；雲端 hub 要放在 TLS 後面 |
| `fleet setup` 找不到 ZeroTier 時只聽 `127.0.0.1` | 別台連不到 | 用 `fleet zerotier <network id>` 安裝並加入（或自己加入）後，**再跑一次安裝 script 或 `fleet setup`**：它會把 `bind_host`、`public_url` 改成 ZeroTier 位址（舊檔留成 `fleet.toml.bak-*`），再重啟節點 |
| 之後才裝的 agent CLI | 節點不會自己啟用；Fleet 頁會寫「Installed but not used here」 | 在 Settings 按「Use on this node」（不用重啟）；或再跑一次安裝 script 或 `fleet setup`：已安裝的 `claude`、`codex`、`agy` 會補進設定（同樣留備份），再重啟節點。`fleet nodes` 會把設定了但沒裝的 agent 標成 `(not installed)` |
| Antigravity 的 App 與命令列工具 `agy` 分開安裝 | 只裝 App 時節點沒有 antigravity | 安裝 `agy` CLI；`fleet setup` 看到只有 App 時會提醒 |
| 8765 可能被別的程式佔用（例如 Docker Desktop） | — | `fleet setup` 自動改用 8766 或 8767；探索與配對會掃這三個埠，不用加 `--host` |
| 筆電闔蓋會睡眠 | 節點離線 | 電源設定改成「闔上蓋子：不做任何動作」；討論室會等它回來 |

## 權限與審批

| 限制 | 影響 | 怎麼辦 |
|---|---|---|
| 經桌機轉送的請求，在筆電上的權限以筆電發給桌機的 token 為上限 | 桌機的 admin 不能批准筆電上的任務 | 直接開筆電的 UI 審批，或用聊天機器人的按鈕 |
| 不能批准自己提交的任務；以**原始發起者**判斷，經哪台轉送都一樣（`desktop>phone` 與 `phone` 視為同一人） | 用同一個名字的 token 送出又批准會被擋 | harness 用 `fleet connect` 發的 operator token（名字是 harness 名稱），人用 admin token |
| 一個 Telegram bot 只能被一個節點輪詢 | 兩個節點都開 `approve` 會互搶 | 每個節點用自己的 bot，或只在一個節點開 |
| LINE 與 Slack 的按鈕靠平台呼叫節點的 webhook | 只有 ZeroTier 時平台連不進來，按鈕沒反應（通知仍會到） | 用 Telegram 審批；或把節點放在公開的 HTTPS 網址後面（雲端 hub、通道） |
| Discord 只做通知 | 沒有按鈕 | 訊息裡有連結，點進去在網頁上審批 |
| Agent 的工具權限由執行節點決定 | 派工的人不能要求對方「跳過權限確認」 | 在執行節點設定該 agent 的白名單或 `extra_args` |

## 運作

| 限制 | 影響 | 怎麼辦 |
|---|---|---|
| 防毒軟體可能擋下 fleet 或 agent 的程式 | 實際遇過 Symantec SONAR 隔離 `fleet.exe` 與某個 MCP server 的 `.exe`：節點突然消失，或 agent 的任務一直停在 running | 看防毒的偵測紀錄；確認是誤判後，由管理這台電腦的人加入例外 |
| `retention_days` 只清任務 | 對話紀錄會一直留在 `fleet.db` | — |
| `fleet autostart` 在 Windows 登入時會開一個主控台視窗 | 關掉視窗節點就停了 | 把視窗縮小；或用 Windows 安裝檔、`fleet tray`，在背景執行 |
| 修改 `fleet.toml` 要重啟節點 | 新增 agent、政策不會立刻生效 | 重啟；配對與 `fleet connect` 不用重啟 |
| 從原始碼升級前要先停止節點 | Windows 會因檔案被占用而安裝失敗 | 先停再跑安裝程式；Windows 安裝檔會自己停止並重啟節點 |
| 直接執行安裝檔更新時，不檢查有沒有任務在跑 | 執行中的任務會中斷 | 從圖示選單或 `fleet upgrade` 更新，有任務時會先擋下 |
| 節點重啟時正在跑的任務會標為 `interrupted` | 該任務不會自動重跑（討論室的回合會） | 用「Run again」 |
| hub 的反向通道佇列在記憶體 | hub 重啟會掉未送達的請求 | 呼叫方收到 `502` 後重試 |
| 反向通道只傳 JSON | 經 hub 不能下載檔案或截圖（回 `415`） | 直接連該節點 |
| 用量配額預設不啟用，而且每個節點各自計算 | 沒設定時有 token 的人可以無限派工；同一個人在三台機器各有一份額度；超過時回 `429` | 在 `[pool.quotas]` 設定每人上限（見 [POOL.md](POOL.md)）；跨節點的總額度要等雲端 hub |
| 模型花費只計入會回報價格的 agent | 目前只有 `claude`（Claude Code）回報；`codex`、`antigravity`、`command`、`action` 的任務花費記為 0，花費配額對它們無效 | 對這些 agent 用任務數或執行分鐘的配額；自訂 adapter 可在 `AgentResult.cost_usd` 回報 |
| 沒有速率限制 | 短時間內可以送出很多請求 | 用配額的任務數上限，或政策規則要求審批 |
| 從聊天機器人派的工作只在 bot 所在的節點執行 | 不能從聊天直接派到別台 | 在該節點上派；或用網頁、CLI、harness |
| PC Remote 的媒體鍵只有 Windows；剪貼簿、截圖、電源在 macOS / Linux 未實測 | — | — |
| PC Remote 的「最忙的程序」在背景量測 | 排行最多落後約 20 秒；剛開頁面時先顯示 Measuring… | CPU、記憶體等整體數字是即時的 |

## 還沒有的

AWS 上沒有任何資源（只有映像檔與設定範例）；手機原生 App；語音入口；單一任務執行到一半暫停等地端（`WAITING_FOR_EDGE`）；公開算力市集與金流（不打算做）。
