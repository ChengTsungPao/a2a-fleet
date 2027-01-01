# a2a-fleet

讓你自己幾台電腦上的 AI agent（Claude Code、Codex、Antigravity）互相溝通與派工，並且**每一次都有政策、審批與稽核紀錄**。

每台電腦跑一個 `fleet` 節點。在任何一台的 agent 裡，都可以直接問另一台的 agent、把工作派過去，或讓幾個 agent 自己討論出結論。

![Fleet 頁：每台電腦的狀態、agent 與用量](docs/img/desktop-fleet.png)

（畫面中的電腦名稱與數字是示範資料。更多畫面見[使用說明](docs/USAGE.md#更多畫面)。）

## 可以做什麼

- **派工**：把一件事交給另一台的 agent，只拿回摘要，長 log 留在那台。
- **直接對話**：Claude Code 問另一台的 Codex，可以追問，對方記得前文。
- **討論室**：兩個以上的 agent 輪流討論到有結論，人可以插話；同一台電腦上的 agent 也可以。
- **治理**：每個請求都經過身分 → 白名單 → 政策 → 人工審批，寫入可驗證的稽核鏈。
- **網頁**：電腦與手機都能派工、審批、看進度，也能遠端操作電腦（選用）。
- **聊天機器人**：Telegram、LINE、Slack 通知與審批；Discord 只通知。

fleet 本身不需要雲端或帳號。**只用一台電腦不需要其他工具；要連接多台，每台都要加入同一個私人網路**，建議用 [ZeroTier](https://www.zerotier.com/)（免費方案就夠；會自動找到對方）。[Tailscale](https://tailscale.com/) 也可以，但要自己設定位址，見[安裝說明](docs/INSTALL.md#用-tailscale-代替-zerotier)。

## 快速開始

每台電腦先裝好並登入要用的 agent CLI（`claude`、`codex` 或 `agy`），再安裝 fleet：

```powershell
# Windows
git clone https://github.com/ChengTsungPao/a2a-fleet; cd a2a-fleet; .\install.ps1
```

```bash
# macOS / Linux
git clone https://github.com/ChengTsungPao/a2a-fleet && cd a2a-fleet && ./install.sh
```

不想裝 git 與 Python：Windows 可以用[安裝檔](docs/INSTALL.md#windows-安裝檔)（在背景執行，圖示在工作列右下角），其他平台用一行下載的[獨立執行檔](docs/INSTALL.md#獨立執行檔)。

安裝程式會問要不要順便裝 ZeroTier、寫好設定，並印出登入網頁用的 admin token。然後：

```bash
fleet serve                  # 兩台都啟動節點；以下指令在另一個 terminal 執行

fleet pair                   # 第一台：顯示配對碼
fleet pair 482-913           # 第二台：輸入配對碼，自動找到第一台

fleet connect claude         # 讓這台的 Claude Code 能用 fleet（或 codex、antigravity）
fleet ask "你那邊的 GPU 在忙嗎？" --node desktop --agent claude
```

網頁在 `fleet setup` 印出的位址（通常是 `http://<ZeroTier 位址>:8765/`）。接上之後，在 Claude Code 裡直接說「問筆電上的 codex，這個 repo 的測試怎麼跑」就可以了。

只有一台電腦也能用：不裝 ZeroTier 時節點只聽 `127.0.0.1`，同一台的 agent 一樣可以互相對話。

## 使用前要知道的

- 節點是 HTTP 服務，**只放在 ZeroTier 這類加密內網**，不要直接開到公開網路。
- 配對預設給對方 operator 權限：能派工，不能審批。能派工的人，就能讓那台的 agent 在工作目錄裡做事。
- fleet 執行 agent 時沒有人能按「允許」；要讓它動手改檔案，得在那台另外開權限。

完整清單與處理方式見[限制與注意事項](docs/LIMITS.md)。

## 文件

| 想知道 | 看 |
|---|---|
| 安裝細節、配對、升級、接上各種 harness | [docs/INSTALL.md](docs/INSTALL.md) |
| 指令、網頁、控制電腦、聊天機器人、對話與討論室 | [docs/USAGE.md](docs/USAGE.md) |
| 設定檔每個欄位 | [docs/CONFIG.md](docs/CONFIG.md) |
| 限制與注意事項 | [docs/LIMITS.md](docs/LIMITS.md) |
| 架構圖、流程、安全模型、擴充方式 | [ARCHITECTURE.md](ARCHITECTURE.md) |
| 做完了什麼、驗證到哪裡、路線圖 | [docs/STATUS.md](docs/STATUS.md) |
| 獨立執行檔與發佈 | [docs/DISTRIBUTION.md](docs/DISTRIBUTION.md) |
| 多人共用與配額 | [docs/POOL.md](docs/POOL.md) |
| 開發與測試 | [docs/DEVELOPMENT.md](docs/DEVELOPMENT.md)、[AGENTS.md](AGENTS.md) |

## 授權

[MIT](LICENSE)
