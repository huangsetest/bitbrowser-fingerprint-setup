---
name: bitbrowser-fingerprint-setup
description: 「指纹浏览器的设置」——把 URnetwork 托管代理（住宅/家宽出口 IP）接入 BitBrowser（比特浏览器）指纹浏览器，配出「住宅 IP + 全指纹伪装 + 设备 ID 伪装 + WebRTC 零泄露」的干净环境，并做 IP 纯净度与 7 项指纹审计。用于跨境电商、多账号运营、广告投放验证、地域内容测试等需要「看起来像真实本地用户」的场景。当用户提到指纹浏览器设置、BitBrowser、比特浏览器、URnetwork、住宅代理、IP 纯净度、WebRTC 泄露、Canvas/WebGL/字体指纹伪装、设备 ID 伪装、多开环境时使用。
---

# 指纹浏览器的设置 · BitBrowser 指纹浏览器 + 住宅 IP 环境

把 URnetwork 的住宅出口 IP 桥接进 BitBrowser，并让浏览器指纹（时区、语言、Canvas、WebGL、Audio、字体、WebRTC、设备 ID）与出口 IP 所在地区完全自洽。

> 本文所有结论均在 Windows + BitBrowser（Chrome 内核 148）+ URnetwork 免费档 HTTPS 托管代理上**实测验证**过，踩坑点见文末。

## 何时用这个 skill

- 需要「一个看起来像西班牙/美国真实家宽用户」的浏览器环境
- 多账号运营，每个账号要独立干净的 IP + 独立指纹
- 验证自己的站点在特定地区的真实呈现
- 排查「IP 是住宅的，但被风控识别」的问题

## ⚠️ 动手前必读（给调用本 skill 的 Agent）

本 skill 依赖两样**换一台机器不一定有**的东西：① 本机装了 BitBrowser 且已登录、Local API 开着；② 一条可用的**住宅代理 URL**（URnetwork 托管代理，或其它商业/自建代理）。**不要假设一定有，先跑预检**：

```bash
python scripts/bb_preflight.py                          # 只查本机（依赖 / BitBrowser / 内核）
python scripts/bb_preflight.py --window <窗口ID>         # 顺带测该窗口里已保存的代理
python scripts/bb_preflight.py --proxy "<代理URL>"       # 测指定代理
```

退出码：`0=READY` 可继续 / `1=NEED_SETUP` 先修 WARN/FAIL / `2=BLOCKED` **拿不到可用代理，必须停下问用户**。

### 代理 URL 从哪来（按顺序试）

1. 用户已经给了 URL → 直接用（`--proxy`）
2. 本机 BitBrowser 里已有窗口存了代理 → `--window <id>` 读出来（`/browser/detail` 的 host/port）
3. 本机 Chrome 已登录 ur.io → 打开 `https://ur.io/app/proxies`，代理 URL 在页面的 `<title>` / `<meta>` 里（令牌 = 主机名第一段）
4. 以上都拿不到 → **停在第 2 步，直接问用户要代理 URL**。不要猜令牌、不要注册新账号、不要用公共免费代理

### 拿不到 URnetwork IP 时怎么处理

| 情况 | 现象 | 处理 |
|---|---|---|
| 本机没有 URnetwork 账号 / 没登录 | ur.io 跳登录页 | 不代注册、不套用别人的账号；告诉用户「请登录 ur.io 创建一条代理，或把代理 URL 给我」 |
| 令牌失效 / 免费档 30 GiB 日额度用尽 | 预检 `代理连通性` FAIL（403/407/空响应） | 让用户在 ur.io 重新取 URL，或换一条代理 |
| 出口是机房 IP（Oracle/AWS/Azure…） | 预检提示「疑似机房/云厂商」 | 免费档**不保证**住宅出口：多测几次看是否漂到家宽；仍是机房就如实告诉用户「住宅属性不成立，伪装效果打折」 |
| 出口国家/地区不对 | ipinfo 的 country ≠ 目标地区 | **不要**改时区去迁就 IP，也不要谎报地区；换代理或重取 URL |
| 完全没有代理 | — | **禁止**直连本机网络继续跑（等于暴露真实 IP）；**禁止**用公共免费代理、**禁止**编造代理或 IP |

> 出口 IP 本身会漂（实测同一代理：`2.139.240.72` Telefonica → `95.63.43.65` Vodafone → 也曾出现 Oracle 机房），所以**每次开窗前都要重测**，别拿上一次的结果当结论。

### 用户没有 URnetwork 时的替代方案

指纹伪装/审计部分与代理品牌无关，只要有一条 HTTPS / SOCKS5 代理 URL 就能用：

- 其它住宅代理（Bright Data / Oxylabs / IPRoyal / Smartproxy 等）→ `bb_env.py create --proxy "<url>"`
- 自建住宅出口（家里宽带 + 4G/5G 卡 + VPS 中转）→ 转成 https 或 socks5 代理
- 只有机房代理 → 流程能跑，但交付说明里必须写清「IP 类型 = 机房，住宅属性不成立」
- 一条代理都没有 → 只做本机指纹配置，**不要**输出「环境已伪装干净」的结论

### 输出纪律

- 每步结果用表格回给用户，不要只说「好了」
- 预检 FAIL / BLOCKED 就**停在那一步**，写清原因 + 可选下一步；不要静默降级、不要编造数据
- 报告 IP 时写全：IP / ASN / 国家城市 / 是否机房 / 风险分来源

## 核心概念

| 概念 | 说明 |
|---|---|
| URnetwork 托管代理 | URnetwork 客户端在 Windows 上没有本地代理端口，必须用托管代理 |
| HTTPS 代理 | 令牌放在**主机名首段**，所有套餐可用 |
| SOCKS5 代理 | 令牌放在**用户名**，仅 UR Pro 可用 |
| 出口性质 | 免费档也常能拿到真家宽（实测 AS3352 Telefonica 西班牙），但不是保证 |
| 指纹伪装层级 | 原生 Chromium 做不到，只有 BitBrowser 这类专业浏览器能在 C++ 层改 |

## 目录结构

```
scripts/
  bb_preflight.py  环境预检（依赖/BitBrowser/内核/代理连通性+出口性质），★ 别的机器上先跑这个
  bb_core.py       内核修复（下载/解压/布局/登记数据库）★ 新装 BitBrowser 必跑
  bb_env.py        窗口管理（check/list/create/update/probe/detect）
  bb_audit.py      7 项指纹与 IP 审计（Playwright CDP 接管，出 PASS/FAIL 报告）
  bb_ip_purity.py  IP 纯净度画像（ASN/类型/风险分/DNSBL/出口稳定性）
  bb_font_test.py  字体伪装有效性对照测试
  ur_bitbrowser.py 简版代理→窗口脚本（probe / apply / list / check）
```

Python 依赖：`pip install playwright py7zr`（Playwright 只用 `connect_over_cdp`，**不需要**下载浏览器内核）

---

## 标准流程

### 第 0 步：环境预检（一次查完）

```bash
python scripts/bb_preflight.py --proxy "<代理URL>"     # 有代理就一起测
python scripts/bb_preflight.py --window <窗口ID>        # 或用已有窗口里的代理
python scripts/bb_preflight.py                         # 只查本机
```

它会把「Python 依赖 / BitBrowser API / 内核 / 代理连通性 / 出口性质」逐项打 PASS-WARN-FAIL，并给结论 READY / NEED_SETUP / BLOCKED。等价于下面两条手工检查：

```bash
python scripts/bb_env.py check
python scripts/bb_core.py status
```

必须满足：进程在跑、`127.0.0.1:54345` 可访问、已登录、内核校验 PASS。

启动 BitBrowser 有个坑：**从 bash / PowerShell 直接启动会静默退出（ExitCode 0）**，必须走 explorer：

```powershell
Start-Process explorer.exe -ArgumentList '"C:\Users\<用户>\AppData\Local\Programs\BitBrowser\比特浏览器.exe"'
```

### 第 1 步：修复内核（新装必做）

现象：点窗口报「**内核更新失败，请重新启动客户端再打开**」，界面点更新内核也没反应。

根因有两层：

1. **`chrome_versions` 表为空**。客户端用 `kc(ver)` 查这张 SQLite 表判断本地有没有内核，查不到就判定"没有"，转去在线下载；而 `update.bitbrowser.cn` 对 axios 请求返回 **400**，于是永远失败。
2. **内核目录层级错位**。正确结构是
   ```
   %APPDATA%\BitBrowser\Chrome-bin\<chrome>\<fullVersion>\BitBrowser.exe
   ```
   例如 `Chrome-bin\148\148.0.7778.289\BitBrowser.exe`。直接解压 7z 会把 exe 留在外层，校验必然失败。

一键修复：

```bash
python scripts/bb_core.py status          # 诊断，有 FAIL 就往下走
python scripts/bb_core.py fetch 148       # 下载+解压+布局+登记，一步到位
python scripts/bb_core.py layout          # 只修目录层级
python scripts/bb_core.py register 148 148.0.7778.289   # 只登记数据库
```

**改完必须完全退出 BitBrowser 再启动**，否则内存里的旧判定不刷新。

### 第 2 步：拿到 URnetwork 代理 URL

在 `ur.io` 创建 hosted proxy 后拿到形如：

```
https://<长令牌>.by-us-fmt-5-edge-4.bringyour.com:7125
socks5h://<长令牌>:x@<主机>:<端口>        # 仅 UR Pro
```

拿到后先验一条（不通过就别往下走）：

```bash
python scripts/bb_preflight.py --proxy "<代理URL>"
```

> 这台机器拿不到 URnetwork 代理（没账号/没登录/额度用完/出口是机房）时，按上面「⚠️ 动手前必读」里的表格处理：**停下问用户，或换代理，不要硬跑**。

### 第 3 步：建窗口并绑定代理

```bash
python scripts/bb_env.py create --name "UR-Residential-ES" \
    --proxy "https://<令牌>.by-us-fmt-5-edge-4.bringyour.com:7125" \
    --core 148
```

底层调用 `/browser/add`，关键字段：

```json
{
  "proxyMethod": 2,
  "proxyType": "https",
  "host": "...", "port": 7125,
  "browserFingerPrint": {},
  "isIpCreateTimeZone": true,
  "isIpCreateLanguage": true,
  "isIpCreateWebRTC": 1,
  "isIpCreateCanvas": 1,
  "isIpCreateWebGL": 1,
  "isIpCreateAudio": 1,
  "isIpCreateFont": 1
}
```

`browserFingerPrint: {}` 传空对象即由服务端随机生成一套自洽指纹。

### 第 4 步：锁定地区指纹（关键，否则时区对不上）

`isIpCreateTimeZone: true` 看起来省事，但它依赖打开瞬间的 IP 探测结果，**实测经常来不及，浏览器仍用本机时区**。

必须显式锁定。用 `/browser/update/partial`：

```bash
python -c "
import json,urllib.request
op = urllib.request.build_opener(urllib.request.ProxyHandler({}))
body = json.dumps({
  'ids': ['<窗口ID>'],
  'browserFingerPrint': {
    'isIpCreateTimeZone': False,
    'timeZone': 'Europe/Madrid',
    'timeZoneOffset': -60,
    'isIpCreateLanguage': False,
    'languages': 'es-ES,es,en',
    'isIpCreateDisplayLanguage': False,
    'displayLanguages': 'es-ES',
    'webRTC': '3',
    'fontType': '1'
  }
}).encode()
r = op.open(urllib.request.Request('http://127.0.0.1:54345/browser/update/partial',
    data=body, headers={'Content-Type': 'application/json'}), timeout=60)
print(r.read().decode()[:200])
"
```

> ⚠️ **接口选择非常重要**
> - `/browser/update`（全量）：`browserFingerPrint` 里的改动**会被静默丢弃**，回弹成原值。它还要求 `proxyMethod` 等全量字段，否则报「请传入 proxyMethod」。
> - `/browser/update/partial`：参数是 `{ids: [...], ...}`，**只有这个能真正写入指纹字段**。
> - `/browser/proxy/update`：只改代理，不动指纹。

常用地区对照：

| 地区 | timeZone | timeZoneOffset（夏令时） | languages |
|---|---|---|---|
| 西班牙 | `Europe/Madrid` | `-120`（冬 `-60`） | `es-ES,es,en` |
| 美国东部 | `America/New_York` | `240`（冬 `300`） | `en-US,en` |
| 美国西部 | `America/Los_Angeles` | `420`（冬 `480`） | `en-US,en` |
| 英国 | `Europe/London` | `-60` | `en-GB,en` |

> `timeZoneOffset` 单位是**分钟**，符号与 `Date.getTimezoneOffset()` 一致（UTC+1 写作 `-60`）。

#### ⚠️ webRTC 必须设 3，默认 1 会泄露真实公网 IP

从客户端源码 `this.WebRTC` 的映射（实测确认）：

| 值 | 含义 | 后果 |
|---|---|---|
| `0` | HostIP = 本机 hostIP | 直接暴露真实内网/公网 IP ❌ |
| `1`（默认） | 不处理，走系统 | STUN 直连 → **srflx 暴露本机真实公网 IP** ❌（实测泄漏到 China Telecom） |
| `2` | `disableWebRtc = true` | 彻底关闭 WebRTC（有些站点会识别出被禁用） |
| `3` | `disable_non_proxied_udp` + `webRtcRemoteIp='-'` | 只允许走代理的 UDP，HTTPS 代理下拿不到任何 candidate ✅ **推荐** |

> `bb_audit.py` 的 WebRTC 解析已修：旧版用 `/\/\/\s*([^\s]+)/` 抓 candidate 地址，而 candidate 里根本没有 `//`（格式是 `candidate:... udp <prio> <addr> <port> typ srflx ...`），所以**一直误报 PASS**。现改为按空格切分取第 5 段。

### 第 4.5 步：设备级指纹（建窗时定，建完改不动）

设备级字段（`computerName` / `macAddr` / `hardwareConcurrency` / `deviceMemory` / `totalDiskSpace` / `webGL*` / `webgpu` / `webglparameterscode`）：

- ✅ 能伪装，且**建窗时指定才生效**：`POST /browser/add`，`browserFingerPrint` 里带上即可（`/browser/add` 用 `{...默认值, ...你传的}` 合并）
- ❌ **事后改不动**：`/browser/update/partial` 只白名单少数字段（时区/语言/webRTC/fontType/name…），传设备字段返回 `success` 但**静默不写**；`/browser/modify`、`/browser/update` 同样无效
- ⚠️ `POST /browser/fingerprint/random {browserId}` **会立刻把随机指纹写进该窗口**（不是"只返回样本"），会把已调好的 4核/8G/3050Ti 换成 28核/4G/RX6700XT 这种**自相矛盾的组合** → 别乱调，要随机就重新建窗
- 建窗时给一套**自洽**的设备参数：CPU 核数、内存、显卡、显存、磁盘容量要互相匹配（如 8核/8G/RTX 3050 Ti Laptop/500GB）

### 第 4.6 步：IP 纯净度画像

```bash
python scripts/bb_ip_purity.py "127.0.0.1:<CDP端口>"
```

在浏览器窗口内发起，确保走同一条代理出口。看四项：归属/ASN（是否住宅 ISP）、类型标记（hosting/proxy）、风险评分（scamalytics / proxycheck / ipapi.is）、DNSBL。

实测参考（URnetwork 免费档西班牙出口 `2.139.240.72`）：AS3352 Telefonica 家宽、Scamalytics 欺诈分 1/100、`Residential Proxy = Yes`（被识别为住宅代理池 IP，这是住宅代理的共性）、Spamhaus 命中 127.0.0.3 属 PBL（家宽动态段，正常）。

### 第 5 步：审计（必做）

```bash
python scripts/bb_audit.py "127.0.0.1:<CDP端口>"
```

CDP 端口从 `/browser/open` 返回的 `data.http` 里取。脚本用 **Playwright `connect_over_cdp`** 接管窗口，绕开原生 WebSocket 的 403 origin 限制。

输出 7 项 PASS/FAIL：

1. 出口 IP 非本地 IP
2. WebRTC 无额外公网 IP 泄露
3. 时区与 IP 归属一致 ← **最容易 FAIL 的一项**
4. Canvas 已伪装
5. WebGL 已伪装
6. Audio 指纹存在
7. `navigator.webdriver` 为假

### 第 6 步：扩展注入阻断（可选）

如果系统里装了迅雷等会在**每个新 profile 自动注入**的扩展，加启动参数：

```
--disable-extensions-except=<扩展目录>
--disable-component-extensions-with-background-pages
```

---

## 踩坑清单

| 坑 | 症状 | 解法 |
|---|---|---|
| bash 启动 GUI | 静默退出，ExitCode 0 | `Start-Process explorer.exe -ArgumentList` |
| `chrome_versions` 空 | 内核更新失败 | `bb_core.py fetch <ver>` |
| 内核目录层级 | exe 找不到 | `bb_core.py layout` |
| `/browser/update` 改指纹 | 字段回弹原值 | 换 `/browser/update/partial` |
| 时区不跟随 IP | Asia/Shanghai 泄露 | 显式锁 `isIpCreateTimeZone: False` |
| CDP 403 | `Rejected an incoming WebSocket connection` | 用 Playwright `connect_over_cdp` |
| `reg.exe` / `cmd /c` | 被安全策略拦截 | 走文件系统 / Python `subprocess` |
| 字体暴露中文系统 | 出现 `SimSun` `Microsoft YaHei` | `fontType: '1'` 开伪装 |
| 内核版本与 UA 不一致 | 内核 148 / UA 写 147 | 正常现象，指纹 `version` 独立于内核 |

## 免费额度现实预期

- URnetwork 免费档（HTTPS 托管代理）**30 GiB/天**；SOCKS5/WireGuard 与"仅限住宅出口"要 UR Pro（$5/月 或 $40/年）
- 免费档能拿到住宅 IP，但**不保证地区、不保证稳定、不保证一直是住宅**（实测同一代理在 Oracle 机房 / Nunsys / Telefonica 之间漂）
- BitBrowser 免费版：**10 个窗口**（=10 个独立设备指纹）、每天打开 50 次、每天最多新建 20 个；付费 50/100/200 窗口（¥50/¥75/¥125 每月）
- 出口 IP 是共享的，纯净度看运气，建议用 `bb_audit.py` + `bb_ip_purity.py` 每次开窗前都跑一遍

## 验收标准

```
[PASS] 出口 IP 非中国大陆本地 IP
[PASS] WebRTC 无额外公网 IP 泄露
[PASS] 时区与 IP 归属一致
[PASS] Canvas 已伪装
[PASS] WebGL 已伪装
[PASS] Audio 指纹存在
[PASS] navigator.webdriver 为假
```

7/7 才算环境干净。
