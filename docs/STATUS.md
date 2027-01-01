# 完成度、驗證範圍與路線圖

回到 [README](../README.md)。

## 原始構想

| 原始構想 | 在這裡是什麼 | 狀態 |
|---|---|---|
| 0 地打地 | 派工；不同 harness 在各自的 terminal 直接對話；多 agent 討論室 | 已實作 |
| 1 手機操作 | 網頁派工、審批（電腦與手機版面）；獨立的 `pc_remote` 控制電腦；聊天機器人通知與審批（Telegram、LINE、Slack、Discord） | 已實作（網頁版；App 未做） |
| 2 算力市集 | 改成私有算力池：標籤、自動挑機器、用量計量 | 已實作（不含公開市集與金流） |
| 3 雲地 A2A | 地端主動連出的反向通道；對話可跨雲地並等待離線節點；AWS 分階段 | 通道與映像檔已實作，AWS 尚未建立 |

## 需求對照

| 需求 | 狀態 | 位置 |
|---|---|---|
| MCP `start_task` / `get_status` / `get_log` / `cancel_task`，Streamable HTTP，非同步 | 完成 | `entry/mcp_server.py` |
| Headless `claude -p` / `codex exec`，只回摘要與 `session_id`，可 resume | 完成 | `agents/builtin.py` |
| 派工封包與 `memory_ref` | 完成 | `models.py`、`core/memory.py` |
| 綁 overlay IP、bearer token | 完成 | `auth.py`、`cli/main.py`、`cli/setup.py` |
| **安裝時順便裝 ZeroTier** | 完成 | `cli/zerotier.py`：`fleet setup` 詢問、`--zerotier <id>`、`fleet zerotier` |
| Windows 避坑（`.cmd`、PATH、引號、中文） | 完成 | `agents/__init__.py`、`core/process.py`、`core/service.py` |
| 治理：policy、審批、稽核 | 完成 | `core/policy.py`、`core/service.py`、`core/store.py` |
| 功能之間低相依、可獨立運作（本機之間不需要雲端） | 完成，並由測試把關 | [ARCHITECTURE.md §2.3](../ARCHITECTURE.md#23-功能之間的獨立性)、`tests/test_architecture.py` |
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
| 雲端可擴展、先便宜後昂貴 | 設計與階段 1 映像完成；階段 2 以上未實作 | [ARCHITECTURE.md §7.4](../ARCHITECTURE.md#74-aws-分階段部署)、`deploy/` |
| 沒有雲端時 UI 的顯示 | 完成（「Cloud hub · not open yet」） | `views/fleet.js` |
| 私有算力池：能力宣告、媒合、計量 | 完成 | `net/fleet.py`、`core/store.py` 的 `usage()` |
| 冪等、逾期、callback 簽章 | 完成 | — |
| 跨 agent 記憶：接上 personal-memory-hub | 完成（wiki 頁面） | `core/memory.py` 的 `memory-hub` 來源 |
| 用聊天軟體對 AI 下任務、一鍵動作 | 完成 | `bots/` 的 `menu`、`do`、`run` |
| 雲地交接：雲端先做 → 地端執行 → 雲端接續 | 完成（以討論室實作） | `conversations/`、`tests/test_handoff.py` |
| 單一任務執行到一半凍結再喚醒（`WAITING_FOR_EDGE` 狀態） | 不另外做 | CLI agent 無法中途凍結；交接以討論室達成 |
| 手機原生 App、語音入口 | 未做 | API 已是穩定合約 |
| 用量配額 | 完成（選用） | `pool/`、[POOL.md](POOL.md) |
| 一張圖看到整個 A2A 有哪些節點 | 完成 | Map 分頁（`web/views/map.js`） |
| 讓別人方便下載、安裝、使用 | 完成：Repo 已公開，第一個 release 是 v0.2.0；Windows 安裝檔、背景圖示與更新從 v0.3.0 起；還沒有簽章 | `packaging/`、`install/`、[DISTRIBUTION.md](DISTRIBUTION.md) |
| 掛到算力池出租給別人 | 只有設計與第一塊積木（配額） | [POOL.md](POOL.md)；需要雲端 |
| 熱重載、速率限制 | 未做 | — |
| 公開算力市集、金流 | 不做 | [ARCHITECTURE.md §8](../ARCHITECTURE.md#8-私有算力池) |

## 已驗證

環境：Windows 11；多數項目是同一台機器上的多個節點，跨機器的部分另外註明。

- **自動化測試**：316 個（每個測試最多 120 秒），Linux、Windows、macOS 的 CI 都跑（Linux 另外以 Python 3.11 跑一次）；程式碼覆蓋率約 93%（沒涵蓋的主要是真的會動到作業系統的剪貼簿、截圖、媒體鍵、電源）。
- **安裝與配對**：
  - `install.ps1` 在隔離的位置完整跑過（安裝、`fleet setup` 偵測到真實的 ZeroTier 位址）。
  - 兩個節點綁在真實的 ZeroTier 位址上，`fleet discover` 掃描真實的 /24 子網找到彼此，`fleet pair` 以配對碼配對，之後互相 `fleet ask` 成功；重啟後配對仍在。
- **Windows 安裝檔**：在第二台實體電腦上取代從原始碼安裝的舊版，設定與配對都保留；結束節點後自動重啟；允許防火牆後，從另一台問它的 agent 得到回答。
- **兩台實體電腦**：經 ZeroTier 配對，互相看得到狀態，並從一台問另一台的 agent 得到回答。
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

## 尚未驗證

- **AWS**：沒有建立任何資源。
- **`fleet connect` 實際寫入 harness 設定**：只用 `--print` 檢查過產生的指令；Antigravity 與 Hermes 是手動註冊測試項目後再移除。
- **`fleet autostart`**：Windows 的註冊方式以測試用的排程驗證過（一般權限可註冊、沒有執行時限），沒有驗證真的登入後啟動；macOS / Linux 只用 `--print` 檢查過。
- **`install.sh`（macOS / Linux）**：沒有執行過。測試在 macOS 的 CI 通過，但沒有在 macOS 上實際安裝或跑過 agent。
- **聊天機器人**：Telegram、LINE、Slack、Discord 都是以替身的平台 API 測試（送出的內容、簽章驗證、白名單、決定流程），**沒有接任何真的 bot**。webhook 通知、HTTP 記憶來源同樣只用替身測過。
- **pc_remote 的媒體鍵與電源**：沒有真的觸發；macOS / Linux 分支未執行。
- **Codex 的 Streamable HTTP 接法**：只測過 stdio。

## 路線圖

| 階段 | 內容 |
|---|---|
| 2 | AWS 階段 1：建一台 hub，地端用 uplink 連上；配對經 hub |
| 3 | 設定熱重載；Tailscale 探索（用量配額已完成，見 [POOL.md](POOL.md)） |
| 4 | pc_remote：原生 App（同一組 API）、觸控板與鍵盤輸入 |
| 5 | AWS 階段 2：PostgreSQL 後端、S3 log |
| 6 | 單一任務的 `WAITING_FOR_EDGE`；對話的主持人策略；語音入口；更多聊天平台（WhatsApp、Teams） |
