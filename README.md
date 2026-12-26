# bitbrowser-fingerprint-setup

> 中文名：**指纹浏览器的设置**
> 把 URnetwork 住宅出口 IP 接进 BitBrowser 指纹浏览器，配出「住宅 IP + 全指纹伪装 + 设备 ID 伪装 + WebRTC 零泄露」的干净环境，并做 IP 纯净度与 7 项指纹审计。

[![skill](https://img.shields.io/badge/WorkBuddy-Skill-blue)]() [![platform](https://img.shields.io/badge/Windows-BitBrowser-lightgrey)]()

## 这是什么

一个 WorkBuddy / Claude 风格的 Skill 包：`SKILL.md` 是给 AI 读的操作手册，`scripts/` 是配套的自动化脚本。

| 文件 | 作用 |
|---|---|
| `SKILL.md` | 完整操作手册：核心概念 → 6 步标准流程 → 踩坑清单 → 验收标准 |
| `scripts/bb_preflight.py` | **换一台机器先跑它**：依赖 / BitBrowser API / 内核 / 代理连通性 / 出口性质，一键出 READY / NEED_SETUP / BLOCKED |
| `scripts/bb_core.py` | **新装 BitBrowser 必跑**：修内核「内核更新失败」（下载/解压/布局/登记 db.sqlite） |
| `scripts/bb_env.py` | 窗口管理：check / list / create / update / probe / detect |
| `scripts/bb_audit.py` | 7 项审计：出口 IP、WebRTC 泄露、时区语言一致性、Canvas、WebGL、Audio、webdriver |
| `scripts/bb_ip_purity.py` | IP 纯净度画像：ASN 类型、风险分（Scamalytics 等）、DNSBL、出口稳定性 |
| `scripts/bb_font_test.py` | 字体伪装有效性对照测试（白名单内/外各抽样 8 个字体） |
| `scripts/ur_bitbrowser.py` | 简版脚本：probe / apply / list / check |

## 安装

把整个目录放到 WorkBuddy 的技能目录：

```
~/.workbuddy/skills/bitbrowser-fingerprint-setup/
├── SKILL.md
├── README.md
└── scripts/
```

或直接用 `bitbrowser-fingerprint-setup.zip` 导入。

依赖：

```bash
pip install playwright py7zr
# Playwright 只用 connect_over_cdp，不需要 playwright install chromium
```

## 换机器 / 别的 Agent 调用前先看

这套流程依赖两样本机不一定有的东西：**已登录的 BitBrowser 客户端** + **一条可用的住宅代理 URL**。先预检：

```bash
python scripts/bb_preflight.py --proxy "<代理URL>"    # 或 --window <窗口ID>
# 退出码 0=READY / 1=NEED_SETUP / 2=BLOCKED
```

拿不到 URnetwork 代理时（没账号 / 没登录 / 30 GiB 日额度用尽 / 出口是机房 IP）：

- 先按顺序找：用户给的 URL → 已有 BitBrowser 窗口里存的 → 本机 Chrome 已登录的 `ur.io/app/proxies` 页面
- 都拿不到 → **停下问用户要代理 URL**；不要猜令牌、不代注册、不用公共免费代理、不直连本机网络硬跑
- 换成其它住宅代理（Bright Data / Oxylabs / IPRoyal / 自建 4G 出口）同样可用；只有机房代理时要在结论里写明「住宅属性不成立」
- 出口 IP 会漂（实测同一代理出现过 Telefonica `2.139.240.72`、Vodafone `95.63.43.65`，也出现过 Oracle 机房），**每次开窗前都要重测**

详见 `SKILL.md` 的「⚠️ 动手前必读」章节。

## 标准流程（摘要，详见 SKILL.md）

1. `python scripts/bb_env.py check` —— 确认 BitBrowser 在跑、Local API `127.0.0.1:54345` 可通
2. `python scripts/bb_core.py fetch 148` / `layout` / `register` —— 修复内核（新装机器必做）
3. 从 `ur.io/app/proxies` 复制 HTTPS 托管代理 URL（令牌在主机名第一段）
4. `python scripts/bb_env.py create --proxy "<url>" --name "UR-Residential-ES"`
5. 锁定地区指纹：`/browser/update/partial` 写 timeZone / languages / **webRTC=3** / fontType=1
6. `python scripts/bb_audit.py "127.0.0.1:<CDP端口>"` + `python scripts/bb_ip_purity.py "127.0.0.1:<CDP端口>"`

## 关键实测结论（踩坑精华）

- BitBrowser 的 **`webRTC` 默认值 `1` 会泄露真实公网 IP**（STUN srflx 直连出去）；必须设 **`3`**（`disable_non_proxied_udp`），实测 candidate 归零。
- `/browser/update`（全量）会**静默丢弃** `browserFingerPrint` 改动；只有 `/browser/update/partial` 能写时区/语言/webRTC/fontType。
- **设备级字段**（`computerName` / `macAddr` / `hardwareConcurrency` / `deviceMemory` / `totalDiskSpace` / `webGL*` / `webgpu`）**只有建窗 `/browser/add` 时能写入**，建完改不动。
- `POST /browser/fingerprint/random {browserId}` 会**立刻覆写**该窗口指纹（不是只返回样本），别乱调。
- CDP WebSocket 403 → 用 Playwright `connect_over_cdp("http://127.0.0.1:<port>")` 接管。
- BitBrowser 内核「内核更新失败」= `%APPDATA%\BitBrowser\db.sqlite` 的 `chrome_versions` 表为空 + 目录层级错位。
- 免费额度：BitBrowser 10 窗口 / 每天打开 50 次 / 每天新建 20 个；URnetwork HTTPS 代理 30 GiB/天（SOCKS5、仅住宅出口需 Pro）。

## 免责声明

本 skill 仅用于技术研究、地域内容测试与合规的多账号环境管理。请遵守目标网站的服务条款及当地法律法规，不得用于欺诈、刷量、规避风控等违规用途。
