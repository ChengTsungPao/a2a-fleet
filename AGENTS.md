# AGENTS.md

給在這個 repo 裡工作的 AI agent（Claude Code、Codex、Antigravity…）與人。簡介在 [README.md](README.md)（保持簡短，細節放 `docs/`），設計在 [ARCHITECTURE.md](ARCHITECTURE.md)。

## 這是什麼

a2a-fleet：每台機器跑一個 `fleet` daemon，讓不同機器、不同 harness 的 agent 互相派工與對話，每個請求都經過政策、審批與稽核。另含獨立套件 `pc_remote`（用手機或另一台電腦操作電腦）。

## 常用指令

```bash
uv sync
uv run pytest                    # 全部測試；不需要真的 claude / codex，不花 token
uv run ruff check src tests      # lint（含 import 排序）；加 --fix 自動修
uv run fleet --help
```

## 程式結構

```
src/a2a_fleet/
  cli/            fleet 指令，程式的進入點（main.py 日常指令、setup.py 安裝與配對）
  app.py          組裝 ASGI app
  entry/          入口：api/（依領域分檔）、mcp_server、mcp_stdio
  conversations/  討論室與直接對話（model、turns、manager）
  net/            節點路由、傳輸、反向通道、探索、配對
  core/           任務、子程序、政策、儲存、記憶、通知
  agents/         agent adapter（一種 harness 一個類別）
  bots/           聊天機器人：ChatBot 樣板 + 各平台（由 app 掛上，core 不認識它）
  pool/           選用：每人用量配額（設定了 [pool.quotas] 才掛上去）
  plugins.py      外掛的約定：setup(ctx) 與 PluginContext
  auth.py config.py state.py models.py
  web/            Fleet UI（免 build 的 ES module）
src/pc_remote/    電腦控制，獨立套件
tests/  deploy/  docs/img/  install.ps1  install.sh
```

依賴方向只有一個：`cli` → `app` → `entry` → `conversations` → `net` → `core` → `agents` → `auth`、`config`、`state`、`models`。`bots`（聊天機器人）與選用的 `pool`（用量配額）在主線旁邊、`core` 之上：只有 `app` 匯入它們，它們只依賴 `core`、`auth`、`config`、`models`，`core` 不匯入它們。兩者和設定檔 `plugins` 列的模組用同一個掛點：`app` 呼叫它們的 `setup(ctx)`（約定寫在 `plugins.py`）。**`tests/test_architecture.py` 會讀每個 import 檢查這個方向**；它失敗時，不是把依賴改對，就是連同 `ARCHITECTURE.md` 一起更新允許表，不要只改測試。

要加東西先看 ARCHITECTURE.md 的「擴充點」：多數擴充是「繼承一個類別或註冊一個函式」，不需要改核心。功能之間要能獨立運作（見 ARCHITECTURE.md §2.3）：本機之間的使用不可以依賴雲端。

## 不可以破壞的規則

1. **入口不含業務邏輯**。`entry/` 只做參數驗證與轉接。權限（含 `read`）由子系統自己檢查：任務、節點、log、稽核、用量在 `Fleet`，對話在 `ConversationManager`，配對在 `PairingManager`；新的入口不用、也不要再檢查一次。
2. **`pc_remote` 不可以匯入 `a2a_fleet`**（有測試把關）。它要能獨立執行、之後獨立成 repo。
3. **程式不改寫使用者的 `fleet.toml`**。配對等執行期學到的東西寫進 `managed.toml`。
4. **Prompt 與使用者文字只走 stdin，不上命令列**。命令列只放固定旗標。
5. **前端絕不用 `innerHTML` 放遠端文字**。任務 log 與 agent 訊息是不可信輸入。
6. **審批不開放給 agent**。MCP 不提供審批工具；審批只來自 UI、CLI、REST、聊天機器人。
7. **不需要 token 的端點只有**：`/healthz`、`/pair/hello`、`/pair/claim`、`/bots/<name>/webhook`，以及 `/remote/host.json`（遙控頁面自己的設定：token 存放的鍵名與回首頁的連結，不含任何資料）。新增這類端點前先想清楚它用什麼當憑證。
8. **Token 只存雜湊**；密鑰放環境變數或 `managed.toml`，不寫進 `fleet.toml`、不進 git。
9. **會改變狀態的操作都要寫稽核**（`store.audit`），而且稽核只增不改。
10. **服務預設不綁 `0.0.0.0`**。

## 改完要做的事

- **測試與 lint 全綠**。新功能要有測試；修 bug 先寫會失敗的測試。CI 在 Linux、Windows、macOS 都跑，三邊都要過。
- **三份文件一起更新**，內容要一致：
  1. `README.md` 只放簡介與快速開始；細節放 `docs/`：安裝 `INSTALL.md`、使用 `USAGE.md`、設定 `CONFIG.md`、限制 `LIMITS.md`、需求對照與驗證範圍 `STATUS.md`。
  2. `ARCHITECTURE.md`：功能地圖、流程圖、模組、設計決定。
  3. 設計總整理的 HTML artifact：<https://claude.ai/artifact/DAgySCHfDoUGdfZTBVvtC6> 的「實作 a2a-fleet」分頁。
- **限制要寫出來**。新功能有什麼做不到、什麼情況會失敗，寫進 `docs/LIMITS.md`。
- **驗證範圍要誠實**。`docs/STATUS.md` 分「已驗證」與「尚未驗證」；只用替身測過的，就寫只用替身測過。
- **介面同時支援電腦與手機**。改 UI 要在兩種寬度（約 1440px 與 390px）都看過。
- **流程圖要能讓第一次看的人看懂有哪些功能**。新增一塊功能時更新功能地圖。

## 測試時不要動到使用者的真實環境

這些是實際發生過的事故，請照做：

- **剪貼簿、媒體鍵、電源、螢幕**：測試一律用替身（monkeypatch）。真的要在本機驗證時，先存下原狀，用 `try/finally` 還原。
- **安裝程式**：`uv tool update-shell` 會改使用者的 PATH。在隔離目錄測試安裝時要避開它，或測完檢查並還原 PATH。
- **Harness 設定**（`claude mcp add`、`codex mcp add`、`agy mcp add`）：測試只檢查會產生的指令（`--print`）。要實測時用臨時名稱註冊，並保證事後移除。
- **開機啟動**：`fleet autostart` 只用 `--print` 測。
- **測試節點**：用臨時目錄（`FLEET_HOME`）與非預設的 port，結束時要停掉。

## Git 與合併

- 在分支上工作，開 PR；**CI 全綠才合併**。初期開發階段，CI 全綠且測試完整時可以直接合併。
- Commit 訊息結尾加上 agent 的 `Co-authored-by` trailer（前面空一行），例如 `Co-authored-by: Claude <noreply@anthropic.com>`。
- 不要提交：`.venv/`、`fleet.toml`、`managed.toml`、`admin.token`、資料庫與 log。

## 目前的狀態與下一步

以 `docs/STATUS.md`（需求對照、驗證範圍、路線圖）為準。最重要的未完成項目：第一個 release、AWS 上建立 hub、聊天機器人對真實平台的測試。
