# VibeOne

<p align="center">
  <a href="README.md">English</a> · <strong>简体中文</strong>
</p>

**在手机上接手电脑上的 AI 编程任务。**

VibeOne 是一个自托管的网页控制台，直连运行在你本机的 **OpenAI Codex CLI** 和 **Antigravity CLI**。出门前让 Agent 开始修 bug 或重构，路上就能用手机查看实时进度、审阅 Git Diff、审批权限并继续发指令；所有代码、会话记录和账号凭证都保留在你自己的电脑上。

---

## 核心特性

- **本机打开即用，免登录隔离**：本机访问 `http://127.0.0.1:8765` 免登录直达工作台；服务端强制拒绝局域网、公网、反向代理直连及跨站请求，安全边界清晰。
- **通过端到端加密中继远程推进**：搭配独立的 [vibeone-relay](https://github.com/RokiLai/vibeone-relay)，手机或其他浏览器使用**邮箱 + Passkey** 登录即可远程查看流式输出、审阅 Git Diff、审批权限；iOS 添加到主屏幕后支持系统级 Web Push 推送。
- **按账号多设备绑定**：在电脑端设置里一键生成二维码或 12 位授权码，手机扫码绑定到账号后，同一账号下任意已登录设备均可直接连接该电脑工作台。
- **双引擎多账号秒切与协作**：统一管理多个 Codex 和 Antigravity 账号，支持启动后台预热、按账号记住模型/推理档位、Mermaid 图表渲染以及多账号 Agent 协作。
- **云端常驻 Muse（中继专属）**：Muse 聊天与 API Key 管理归属中继账号，无电脑在线也能直接使用；本地模式保持纯净，专注 Codex / Antigravity 本地开发。
- **基于官方 CLI 本地直连**：本机通过标准输入输出调用 `codex app-server --stdio` 与 `agy acp --stdio`（[Codex 集成指南](https://developers.openai.com/blog/codex-as-a-platform) · [Antigravity ACP 文档](https://antigravity.google/docs/cli/acp/)），代码、会话历史和 CLI 凭证都保留在你自己的电脑上。

---

## 快速开始

### 环境要求

- **Python 3.9+**、**Git**
- 至少安装并登录以下 CLI 之一：
  - **OpenAI Codex CLI (`codex`)**：已完成终端登录（`~/.codex` 或 `OPENAI_API_KEY`）
  - **Antigravity CLI (`agy`)**：已完成终端登录（多账号位于 `~/.config/agy/profiles/<name>`）

### 一键安装与升级（macOS / Linux）

首次安装需要 Git、Python 3.9+（含 venv 和 pip）及 curl。以下命令下载并执行官方仓库的安装脚本，默认克隆到 `~/Projects/vibeone`。可提前设置 `VIBEONE_INSTALL_DIR` 指定新目录。

```bash
curl -fsSL https://raw.githubusercontent.com/RokiLai/vibeone/main/install.sh | bash
```

已有仓库可直接在项目根目录执行 `./install.sh`。脚本会创建虚拟环境、安装依赖并在缺少 `.env` 时初始化配置，已有配置不会被覆盖。服务在后台启动后，直接在本机打开 `http://127.0.0.1:8765` 即可免登录使用。日志位于 `.cache/service.log`。

等待会话空闲后，在安装目录执行升级。升级会短暂中断服务。

```bash
cd ~/Projects/vibeone
./upgrade.sh
```

- 仅支持快进至当前分支的上游。有本地改动或分支分叉时会停止。新依赖就绪后才重启脚本管理的服务。启动健康检查失败时恢复原代码和虚拟环境，并尝试重新启动原服务。
- 保留 `.env`、数据库和上传目录。回滚不撤销数据库迁移，请在升级前备份重要数据。脚本管理的虚拟环境位于 `.cache/venv-*`，请勿清空该目录。
- 请用运行服务的账号升级。对于从当前目录按标准 `start.sh` 参数启动的服务，脚本会根据监听进程识别 macOS 图形会话中的 LaunchAgent 或 Linux 用户级、系统级 systemd 单元，并通过原服务管理器停启。当前账号需要有相应权限。脚本不会注册开机自启。
- 从终端直接运行的 `./start.sh` 会使用升级时的环境和 `.env` 在后台重新启动。若使用自定义命令、无法识别的管理器或临时环境变量，请先手动停服，执行 `./upgrade.sh --no-start`，再按原方式启动。此模式跳过健康检查。仅安装不启动时可用 `./install.sh --no-start`。

### 手动安装并启动

```bash
git clone https://github.com/RokiLai/vibeone.git
cd vibeone

python3 -m venv .venv
.venv/bin/pip install -r requirements.txt

cp .env.example .env
# 可选：如需远程访问，在 .env 中配置 VIBEONE_RELAY_URL 指向你的 VibeOne Relay

./start.sh
```

启动后在本机浏览器访问 `http://127.0.0.1:8765` 即可免登录使用。

---

## 手机远程访问（E2EE 中继）与 iPhone 推送

> **访问边界**：本机 VibeOne 仅允许本机回环地址（`127.0.0.1` / `localhost`）及进程内中继桥接访问，已禁用公网/局域网/反代直连。远程访问统一通过 **VibeOne Relay** 完成端到端加密通信（ECDH P-256 + HKDF-SHA256 + AES-256-GCM）。

### 通过 VibeOne Relay 远程连接

1. 部署并启动 `vibeone-relay`，在本机 `.env` 中配置 `VIBEONE_RELAY_URL`，重启 VibeOne。
2. 在手机或浏览器打开中继 HTTPS 域名，使用**邮箱 + Passkey** 登录账号（支持定向邀请注册）。
3. 将电脑绑定到账号：
   - **电脑端**：打开 `http://127.0.0.1:8765` → **设置 → 工作设备绑定 → 绑定账号**，生成二维码与 12 位授权码。
   - **手机端**：打开 **设置 → Relay 账号中心 → 添加设备**，扫码或输入授权码确认绑定。
4. 绑定到账号后，同一账号下登录的所有手机或浏览器均可直接连接该电脑工作台，随时可在两端解绑（不会删除本地项目和历史会话）。

### 开启 iPhone 推送通知（iOS PWA）

1. 在 `.env` 中设置 `VIBEONE_VAPID_SUBJECT=mailto:your@domain.com`（须为合法域名邮箱，不能用 `@localhost`），重启 VibeOne。
2. 在 iPhone Safari 打开中继 HTTPS 地址，点击分享菜单 → **添加到主屏幕**。
3. 从主屏幕图标打开 VibeOne，在应用设置中启用 Web Push 并允许系统通知。

---

## 环境变量说明

常用配置（完整模板见 [.env.example](.env.example)）：

| 变量名 | 必填 | 默认值 | 说明 |
| --- | --- | --- | --- |
| `VIBEONE_HOST` | 否 | `127.0.0.1` | 监听地址（保持回环地址） |
| `VIBEONE_PORT` | 否 | `8765` | 监听端口 |
| `VIBEONE_WORKDIR` | 否 | 项目根目录 | 默认打开的工作目录 |
| `VIBEONE_RELAY_URL` | 否 | 无 | 用于远程访问的 E2EE 中继地址 |
| `VIBEONE_VAPID_SUBJECT` | 否 | `mailto:admin@example.com` | Web Push VAPID 联系邮箱（需合法域名） |

<details>
<summary>展开更多高级配置（权限模式、预热、CLI 路径、LaunchAgent）</summary>

| 变量名 | 默认值 | 说明 |
| --- | --- | --- |
| `VIBEONE_DEFAULT_MODE` | `auto` | 新建/恢复会话时的默认权限模式 |
| `VIBEONE_PREWARM_PROFILES` | `all` | 启动时后台异步预热的账号（`all` / 逗号分隔账号名 / `none`） |
| `VIBEONE_MAX_UPLOAD_BYTES` | `26214400` (25MB) | 单张图片上传大小上限 |
| `VIBEONE_LAUNCHD_LABEL` | `local.vibeone` | macOS LaunchAgent 标识（配合 `.restart_after_turn` 自动重启） |
| `AGY_PROFILE` | 自动探测（优先已登录账号） | 首次启动默认选中的账号 |
| `AGY_PROFILES_DIR` | `~/.config/agy/profiles` | Antigravity 多账号目录 |
| `AGY_BIN` / `AGY_REAL_BIN` | 自动从 `~/.local/bin` 和 `PATH` 查找 | 指定 `agy` 可执行文件路径 |
| `CODEX_BIN` | 自动从 `PATH` / Homebrew 查找 | 指定 `codex` 可执行文件路径 |
| `CODEX_HOME` | `~/.codex` | 指定 Codex 配置目录 |

> 路径查找顺序为「环境变量优先 → `PATH` 与常见目录自动发现」，换机部署无需修改源码。

</details>

---

## 开发与测试

```bash
# 后端语法检查
.venv/bin/python -m py_compile server.py vibeone/*.py vibeone/engines/*.py

# 运行单元测试
.venv/bin/python -m unittest discover -s tests -v
```

- 修改前端文件（`index.html`、`static/*`）刷新浏览器即生效，无需重启后端。
- 修改后端 Python 代码需重启服务；若由 macOS LaunchAgent 托管，可在根目录创建 `.restart_after_turn` 触发当前回合结束后的无损重启。

<details>
<summary>查看项目目录结构</summary>

```text
vibeone/
├── server.py               # FastAPI 入口与 HTTP / WebSocket API
├── start.sh                # 一键启动脚本（自动加载 .env 与 PATH）
├── .env.example            # 环境变量配置模板
├── index.html              # 前端入口页面
├── manifest.json           # PWA Manifest
├── sw.js                   # Service Worker（离线缓存与 Web Push 通知）
├── requirements.txt        # Python 依赖
├── vibeone/
│   ├── config.py           # 环境变量、二进制路径与多账号配置解析
│   ├── host_access.py      # 本机回环与中继桥接访问边界
│   ├── device_binding.py   # 工作设备账号绑定与凭证管理
│   ├── account_channel.py  # 中继 v2 账号端到端加密通道
│   ├── store.py            # SQLite 会话、消息与元数据持久化
│   ├── auth_flow.py        # 网页内 CLI 账号登录流程管理
│   ├── push.py             # VAPID Web Push 推送管理
│   ├── quota.py            # 账号余量查询
│   ├── collaboration/      # 多账号 Agent 协作引擎与接口
│   ├── routes/             # 模块化 FastAPI 路由（会话、账号、中继、WS 等）
│   └── engines/
│       ├── acp.py          # Antigravity ACP 引擎封装
│       ├── codex.py        # OpenAI Codex App-Server 引擎封装
│       └── pool.py         # 多账号热切换连接池与后台预热
├── static/                 # 前端模块脚本与样式 (app-*.js, app.css)
├── vendor/                 # 本地前端依赖 (Tailwind CSS, marked, highlight.js, DOMPurify)
├── icons/                  # PWA 图标资源
└── tests/                  # 单元测试
```

</details>

---

## 许可证

VibeOne 采用 [MIT 许可证](LICENSE)。随项目分发的第三方前端依赖遵循[各自的许可证](vendor/README.md)。
