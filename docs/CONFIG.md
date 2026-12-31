# 設定檔參考

`~/.a2a-fleet/fleet.toml` 的每個欄位。回到 [README](../README.md)。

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
