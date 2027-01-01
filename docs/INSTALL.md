# 安裝與配對

從零到兩台電腦互相對話，以及把 Claude Code、Codex、Antigravity 接上來。回到 [README](../README.md)。

前提：兩台電腦都加入同一個 [ZeroTier](https://www.zerotier.com/) 網路，而且在 [ZeroTier Central](https://my.zerotier.com/) 的網路成員列表裡**勾選授權（Auth）**每一台；沒授權的成員拿不到 ZeroTier 位址。要從**手機**開網頁，手機也要裝 ZeroTier App、加入同一個網路並同樣被授權。要在某台跑哪個 agent，那台就要裝好並登入該 CLI（`claude`、`codex`、`agy`）。

還沒裝 ZeroTier 也沒關係：`fleet setup` 找不到 ZeroTier 位址時會問要不要**順便安裝並加入網路**（Enter = 要，再貼上 16 碼的 network ID），然後等你在 ZeroTier Central 勾 Auth、拿到位址才繼續。安裝需要系統管理員權限：Windows 會跳出 UAC 視窗，macOS / Linux 會用 sudo 問密碼。加入網路則先走 ZeroTier 本機 API（用 ZeroTier App 替使用者存的 token，不用管理員權限）；不行才跳 UAC / sudo；連這也不行（例如 agent 的 terminal 跳不出 UAC）就印出手動步驟（ZeroTier App → Join New Network），並繼續等位址，人做完就接著跑。不想被問就加 `--no-zerotier`；不在鍵盤前（例如由 agent 代跑）就直接指定：`.\install.ps1 --zerotier <network id>`。之後也可以單獨跑 `fleet zerotier <network id>`。都不裝的話只會聽 `127.0.0.1`，其他機器連不到（補救方式見 [限制與注意事項](LIMITS.md#配對與網路)）。

## 每台電腦：安裝

```powershell
# Windows
git clone https://github.com/ChengTsungPao/a2a-fleet; cd a2a-fleet; .\install.ps1
```

```bash
# macOS / Linux
git clone https://github.com/ChengTsungPao/a2a-fleet && cd a2a-fleet && ./install.sh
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
fleet autostart      # 選用：之後登入時自動啟動（不需要系統管理員權限）
```

`fleet serve` 會一直佔住它所在的 terminal，所以下面的 `fleet pair`、`fleet connect` 等指令要在**另一個 terminal** 執行。也可以用 `fleet up`（第一次會先 setup，然後同樣在前景執行），或用 `fleet autostart` 讓它在背景跑。

## 配對兩台電腦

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

## 用 Tailscale 代替 ZeroTier

可以，但自動的部分都只認 ZeroTier，所以要手動指定位址。兩台都裝好 Tailscale 之後：

```bash
fleet setup --bind <這台的 Tailscale IP>     # 每台都要；已經設定過的改 fleet.toml 的 bind_host 與 public_url，再重啟節點
fleet pair                                   # 第一台：顯示配對碼
fleet pair 482-913 --host <第一台的 IP>      # 第二台
```

這種接法沒有實測過。**同一個區域網路**也能這樣指定位址，但節點是沒有加密的 HTTP，同網路的人可能看到 token，不建議。

## Windows 安裝檔

從 v0.3.0 起，[Releases](https://github.com/ChengTsungPao/a2a-fleet/releases/latest) 附有 `fleet-windows-x86_64-setup.exe`。下載後點兩下安裝，不需要系統管理員權限、git 或 Python。裝好後節點在背景執行，沒有視窗；工作列右下角的圖示按右鍵可以：

- **Open**：開啟網頁（第一次啟動會自動開）
- **Copy sign-in token**：複製登入網頁用的 admin token；它有完整權限，不要給別人
- **Start at login**：登入 Windows 時自動啟動
- **Check for updates**：檢查新版。每天也會自動檢查一次，有新版會通知，**按下 Install 才會安裝**；有任務在執行時不會安裝
- **Quit**：停止節點並關閉

`fleet` 指令也會加進 PATH（開新的 terminal 生效），配對與接 harness 的步驟同下。只用一台不需要其他工具。要連其他電腦，請在網頁的 Settings 頁安裝並加入 ZeroTier；拿到位址後，節點會在沒有任務時自動改聽 ZeroTier 位址並重新開啟網頁（手動設定過 `bind_host` 的不會動）。移除：Windows 設定 → 應用程式；設定與紀錄（`%USERPROFILE%\.a2a-fleet`）和工作目錄會留著，不要了再自己刪。

第一次啟動時，Windows 防火牆可能會問要不要允許 `fleet.exe`，**請按允許**；沒允許的話，這台自己用都正常，但其他電腦連不進來（從原始碼安裝改用安裝檔時也會再問一次，因為程式的位置變了）。錯過了見[限制與注意事項](LIMITS.md#配對與網路)。

安裝檔**沒有程式碼簽章**：Windows 可能顯示「Windows 已保護您的電腦」（其他資訊 → 仍要執行），防毒軟體也可能擋下。已經從原始碼安裝的電腦不要再裝一份。

## 獨立執行檔

不想裝 git 與 Python，可以用一個檔案的執行檔（`fleet` 與 `pc-remote` 都在裡面）：

```powershell
# Windows
irm https://github.com/ChengTsungPao/a2a-fleet/releases/latest/download/get.ps1 | iex
```

```bash
# macOS（Apple Silicon）/ Linux（x86_64）
curl -fsSL https://github.com/ChengTsungPao/a2a-fleet/releases/latest/download/get.sh | sh
```

裝好後 `fleet up` 一個指令就會完成設定並啟動。執行檔**沒有程式碼簽章**，Windows、macOS 或防毒軟體可能會警告或擋下；其他限制見 [DISTRIBUTION.md](DISTRIBUTION.md)。

## 升級

用 Windows 安裝檔裝的：圖示右鍵選單 → Check for updates，或 `fleet upgrade`。用獨立執行檔裝的：macOS / Linux 執行 `fleet upgrade` 後重啟節點；Windows 先停止節點，再跑一次 `get.ps1`。

從原始碼安裝的：先停止節點（Ctrl+C 或結束背景程序），再：

```bash
# macOS / Linux
cd a2a-fleet && git pull && ./install.sh
```

```powershell
# Windows（PowerShell 5.1 不支援 &&）
cd a2a-fleet; git pull; .\install.ps1
```

設定與配對資料都會保留。

## 把 harness 接上來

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
