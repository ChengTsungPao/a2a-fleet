# 開發與測試

協作規則在 [AGENTS.md](../AGENTS.md)，設計在 [ARCHITECTURE.md](../ARCHITECTURE.md)。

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
| `test_tray_and_updates.py` | Windows 背景圖示：設定、啟動、結束後重啟、停止節點；更新：版本比較、校驗碼不符就拒絕、有任務時不安裝、保留登入啟動的選擇 |
| `test_repo_review.py` | 整個 repo review（2027-01-01）找到的缺陷，各一個回歸測試 |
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
packaging/ install/     獨立執行檔與 Windows 安裝檔的建置、下載用安裝程式
install.ps1 install.sh  安裝程式
tests/
docs/                   安裝、使用、設定、限制、完成度等文件；img/ 是畫面
ARCHITECTURE.md         架構與設計
AGENTS.md               協作規則（CLAUDE.md 指向這裡）
```
