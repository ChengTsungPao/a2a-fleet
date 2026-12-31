# 讓別人也能用：發佈與安裝

這份文件說明 a2a-fleet 怎麼交到別人手上。目標是「下載一個檔案、跑一個指令」，不需要先裝 Python。

## 三種使用者

| 誰 | 想做什麼 | 需要的東西 | 現況 |
|---|---|---|---|
| 個人 | 自己的幾台電腦與手機之間互相派工、對話、控制 | 每台下載執行檔 → `fleet up` → 配對碼 | 可用（從 [Releases](https://github.com/ChengTsungPao/a2a-fleet/releases) 下載） |
| 小團隊、朋友 | 把彼此的機器配成一個私有池 | 同上，加上共用的 ZeroTier 網路；用量在 Fleet 頁可查 | 可用；要限制每個人的用量，設定 `[pool.quotas]`（見 [POOL.md](POOL.md)） |
| 想出租算力的人 | 把機器掛到公共的池子給別人用 | 雲端 hub、帳號、沙盒、計費 | 只有設計（見 [POOL.md](POOL.md)）；需要先把 AWS 那段架起來 |

每一層都不依賴下一層：個人使用完全不需要雲端，也不需要帳號。

## 安裝方式

| 方式 | 指令 | 需要 | 適合 |
|---|---|---|---|
| Windows 安裝檔（v0.3.0 起） | 下載 `fleet-windows-x86_64-setup.exe` 點兩下 | 什麼都不用 | 不想開 terminal 的 Windows 使用者 |
| 獨立執行檔 | Windows：`irm https://github.com/ChengTsungPao/a2a-fleet/releases/latest/download/get.ps1 \| iex`<br>macOS / Linux：`curl -fsSL https://github.com/ChengTsungPao/a2a-fleet/releases/latest/download/get.sh \| sh` | 什麼都不用 | 一般使用者 |
| 從原始碼 | `git clone https://github.com/ChengTsungPao/a2a-fleet && cd a2a-fleet && ./install.ps1`（或 `./install.sh`） | git；安裝程式會裝 uv | 開發者、想改程式的人 |
| 容器 | `docker build -f deploy/Dockerfile -t a2a-fleet .` | Docker | 雲端 hub |

裝好之後都是同一個指令：

```bash
fleet up            # 第一次會自動設定（選 ZeroTier 位址、產生 token），然後啟動
fleet pair          # 在另一台電腦上跑 fleet pair <配對碼>
fleet connect claude
```

## 獨立執行檔是怎麼做的

- `packaging/build.py` 用 PyInstaller 把 `fleet` 與 `pc-remote` 打成**一個檔案**（Windows 約 32 MB），網頁檔案包在裡面。
- 同一個檔案兩種用法：`fleet ...`，以及 `fleet pc-remote serve ...`（把檔名改成 `pc-remote` 也可以）。
- 平常的 PR 只跑檢查（`ci.yml`：lint 與測試）。建檔案用 `.github/workflows/release.yml`，兩種方式啟動：
  - **手動**（Actions → Release → Run workflow，可選任何分支）：檔案放在那次執行的 artifact，**預設不發佈**，適合拿測試版；下載 artifact 要登入 GitHub。勾選 publish 才會建立 tag 與 GitHub Release，而且只在 `main` 有效。
  - **推一個 `v*` 的 tag**：一樣會建檔，並且發佈。tag（去掉 `v`）與 `pyproject.toml` 的版本不同時不發佈。
- 每次都先在三個平台跑 lint 與測試，再於 Windows、macOS、Linux 各建置一次，**每個都會實際啟動並檢查**（設定、啟動、健康檢查、兩個網頁、`fleet nodes`、另外啟動 `fleet pc-remote serve`）。發佈時連同 wheel、Windows 安裝檔與下載用的安裝程式一起附上，`SHA256SUMS` 涵蓋所有附檔。
- 執行檔裡的 `fleet connect` 與 `fleet autostart` 會指向執行檔自己的路徑，所以放在哪裡都能用。

## Windows 安裝檔是怎麼做的

- `packaging/windows_installer.py` 用 PyInstaller 建一個資料夾，裡面的 `fleet.exe`（有主控台）與 `fleet-tray.exe`（沒有視窗）共用同一組檔案，再用 Inno Setup（`packaging/windows.iss`）包成安裝檔。只裝給目前的使用者：`%LOCALAPPDATA%\Programs\a2a-fleet`。
- `fleet-tray.exe` 就是 `fleet tray`（`cli/tray.py`）：在背景啟動 `fleet serve`、結束了就再啟動；已經有節點在跑時不會再開一個。節點的輸出在 `~/.a2a-fleet/serve.log`。
- 更新（`host/updates.py`）：向 GitHub 查最新的 release，下載安裝檔並核對 `SHA256SUMS`，再由安裝檔停止節點、換檔、重新啟動。**校驗碼只能證明檔案完整、與 release 上的相同**；沒有簽章，所以能不能信任發佈者，靠的是 GitHub 帳號的安全。因此預設不會自動安裝。
- release 工作流程會在 GitHub 的 Windows 機器上實際安裝、結束節點看它會不會重啟、在執行中覆蓋更新、再移除（`packaging/test_installer.ps1`；會改 PATH 與登入啟動，不要在自己的電腦上跑）。

## 目前的限制

| 限制 | 影響 | 之後 |
|---|---|---|
| 執行檔沒有程式碼簽章 | Windows SmartScreen、macOS Gatekeeper 會警告 | 申請簽章憑證；macOS 需要 notarization |
| 安裝檔與圖示只有 Windows，介面是英文 | macOS / Linux 要開 terminal 打一個指令 | 有人需要再做 |
| 更新要按一下才安裝 | 不會自己升級 | 有簽章後再考慮自動安裝 |
| 沒有上架 PyPI | 不能 `pip install a2a-fleet` | release 已會產生 wheel；需要帳號與套件名稱 |
| macOS 只有 Apple Silicon、Linux 只有 x86_64 | 其他架構（含 Intel Mac）要從原始碼安裝；`get.sh` 會說明並指向 `install.sh`（在 Rosetta 下執行的 shell 會自動選 Apple Silicon 版） | 在工作流程的 matrix 加一行 |
| 單檔執行檔每次啟動要先解壓 | 啟動多一兩秒 | 可改成資料夾形式 |

## 驗證範圍

- Windows 執行檔在本機建置，放到沒有 Python 環境的目錄執行：`setup`、`serve`、健康檢查、Fleet 與 PC Remote 兩個網頁、14 個 MCP 工具、`fleet nodes`、`fleet pc-remote` 都正常。
- 三個平台的建置與啟動檢查由 release 工作流程執行（每次執行前先在三個平台跑 lint 與測試；結果見 GitHub Actions 的 Release 工作流程紀錄）。
- v0.2.0 發佈後，在乾淨的 Ubuntu 24.04 容器用公開網址跑 `get.sh`：安裝、`fleet serve`、健康檢查都正常；`SHA256SUMS` 與所有附檔相符。
- **沒有驗證**：`get.ps1` 與 macOS 的 `get.sh` 實際安裝（只確認下載網址可用）、程式碼簽章、在別人的電腦上安裝。
