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

退出码：`0=READY` 可继续 / `1=NEED_SETUP` 先修 FAIL 或关键 WARN / `2=BLOCKED` **拿不到可用代理，必须停下问用户**。

「关键 WARN」= `出口性质`（疑似机房 IP）与 `Chrome 内核`（内核未就绪）—— 这两项能跑但结论不可信，所以不给 READY。其余 WARN 不阻止 READY。
> 注：`playwright` 缺失属于 FAIL 而非 WARN —— 第 5 步审计是必做项，没它跑不了。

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
  bb_common.py     公共模块（API 调用/代理解析/出口探测/地区参数表）—— 其它脚本都依赖它
  bb_preflight.py  环境预检（依赖/BitBrowser/内核/代理连通性+出口性质），★ 别的机器上先跑这个
  bb_core.py       内核修复（下载/解压/布局/登记数据库）★ 新装 BitBrowser 必跑
  bb_env.py        窗口管理（check/list/create/clone/lock/update/probe/detect）
  bb_audit.py      7 项指纹与 IP 一致性审计（Playwright CDP 接管，出 PASS/FAIL 报告）
  bb_ip_purity.py  IP 纯净度画像（ASN/类型/风险分/DNSBL/出口稳定性）
  bb_font_test.py  字体伪装有效性对照测试
  ur_bitbrowser.py 简版代理→窗口脚本（probe / apply / list / check，不写指纹）
```

Python 依赖：`pip install playwright py7zr`（Playwright 只用 `connect_over_cdp`，**不需要**下载浏览器内核）

其它依赖：**curl**（出口探测统一走 curl，对 https/socks5 行为一致；Windows 10+ 自带）。
`bb_core.py fetch` 会优先找 aria2c（`ARIA2C` 环境变量 → PATH → 常见安装位置），找不到则自动回退流式下载。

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
python scripts/bb_core.py fetch 148       # 下载+解压+布局+登记，一步到位（自动在线探测可用 patch 号）
python scripts/bb_core.py fetch 148 win148.26.12   # 指定版本，跳过探测
python scripts/bb_core.py layout          # 只修目录层级
python scripts/bb_core.py register 148 148.0.7778.289   # 只登记数据库
```

> `fetch` **不再依赖写死的 patch 号**：它会从当前月份往回做 24 个月的 HEAD 探测，命中哪个就下哪个（实测 148 当前可用包是 `win148.26.12.7z`，138 MB）。想跳过探测就直接给第二个参数。

**改完必须完全退出 BitBrowser 再启动**，否则内存里的旧判定不刷新。

### 第 2 步：拿到 URnetwork 代理 URL

在 `ur.io` 创建 hosted proxy 后拿到形如：

```
https://<长令牌>.by-<地区>-edge-<n>.bringyour.com:<端口>
socks5h://<长令牌>:x@<主机>:<端口>        # 仅 UR Pro
```

（`by-<地区>-edge-<n>` 的具体值由 URnetwork 分配给你，每次创建可能不同，以 ur.io 页面显示为准。）

拿到后先验一条（不通过就别往下走）：

```bash
python scripts/bb_preflight.py --proxy "<代理URL>"
```

> 这台机器拿不到 URnetwork 代理（没账号/没登录/额度用完/出口是机房）时，按上面「⚠️ 动手前必读」里的表格处理：**停下问用户，或换代理，不要硬跑**。

#### 换边缘入口（edge）拿不同的出口 IP

URnetwork 托管代理主机名里的 `by-…-edge-<n>` 是边缘入口编号，**同一个令牌换 `n` 就可能换到另一个出口池**（出口按连接粘性分配：短时间关窗/开窗 IP 不变，换 edge 才会变）。

本机实测参考（同一令牌，2026-12-27，仅作原理示例，具体可用编号因账号/地区而异）：

| edge | 结果 |
|---|---|
| edge-4 | ✅ 西班牙：Vodafone `47.62.220.103` / DIGI `86.127.235.11`（住宅） |
| edge-7 | ✅ 西班牙：Hostkey `82.47.41.147`（机房，Scamalytics 0 分）/ Avatel-Nunsys `91.235.49.159`（住宅） |
| edge-3 | ⚠️ 德国柏林 `45.3.44.50`（地区不符，别拿来配西班牙指纹） |
| edge-1/2/5/6/8 | ❌ 解析/连接失败 |

多窗口要**不同出口 IP** 时：换 edge 后用 `bb_env.py update --id <窗口ID> --proxy "<新URL>"` 或 `bb_env.py clone --proxy "<新URL>"`，再开窗复测。**同一 edge 给多个窗口可能撞同一个出口 IP**——多账号场景必须确认每个窗口出口不同。

### 第 3 步：建窗口并绑定代理

```bash
python scripts/bb_env.py create \
    --name "UR-Residential-ES" \
    --proxy "https://<令牌>.by-<地区>-edge-<n>.bringyour.com:<端口>" \
    --core 148 \
    --profile nvidia-3050 \
    --region ES
```

> 主机名里的 `by-<地区>-edge-<n>` 由 URnetwork 分配，**每个人、每个地区都不一样**，不要照抄本文示例中的具体值；以你从 `ur.io/app/proxies` 复制到的 URL 为准。

参数说明：

| 参数 | 作用 | 不给会怎样 |
|---|---|---|
| `--proxy` | 代理 URL | 必填 |
| `--core` | 内核主版本号（如 `148`） | 用客户端默认内核 |
| `--profile` | 设备指纹模板：`nvidia-3050` / `intel-iris` / `amd-6600` | 默认 `nvidia-3050` |
| `--region` | 地区：`ES` `US-EAST` `US-WEST` `GB` `DE` `FR` `JP` `SG` | **按出口 IP 自动推断**；推不出就只建窗不锁时区 |
| `--force` | 出口验证失败时仍建窗 | 默认中止（返回码 2） |

底层调用 **`POST /browser/add`**（不是 `/browser/update`！），关键字段：

```json
{
  "proxyMethod": 2,
  "proxyType": "https",
  "host": "...", "port": 7125,
  "coreVersion": "148",
  "browserFingerPrint": {
    "webRTC": "3",
    "fontType": "1",
    "hardwareConcurrency": 8,
    "deviceMemory": 8,
    "totalDiskSpace": 476943,
    "webGLManufacturer": "Google Inc. (NVIDIA)",
    "webGLRender": "ANGLE (NVIDIA, NVIDIA GeForce RTX 3050 Ti Laptop GPU ...)",
    "webgpu": {"vendor": "nvidia", "architecture": "ampere"},
    "resolution": "1920 x 1080"
  }
}
```

> ⚠️ **`browserFingerPrint: {}` 传空对象不会「由服务端随机生成一套自洽指纹」**，那是个错误认知，会导致建出裸窗口。必须显式给一套自洽的设备参数 —— `bb_env.py` 的 `DEVICE_PROFILES` 已经内置三套匹配好的组合。

### 第 4 步：锁定地区指纹（关键，否则时区对不上）

`isIpCreateTimeZone: true` 看起来省事，但它依赖打开瞬间的 IP 探测结果，**实测经常来不及，浏览器仍用本机时区**。

必须显式锁定。**用 `lock` 子命令，不要手写 `python -c` 拼 JSON**（引号/缩进极易出错，且没有回读校验）：

```bash
python scripts/bb_env.py lock --id <窗口ID> --region ES
python scripts/bb_env.py lock --id <窗口ID>              # 不指定地区：按该窗口代理的出口自动推断
python scripts/bb_env.py lock --id <窗口ID> --region ES --winter   # 强制用冬令时偏移
```

它做三件事：

1. 拼出该地区的 `timeZone` / `timeZoneOffset` / `languages` / `displayLanguages`
2. 连同 `webRTC: "3"`、`fontType: "1"` 一起 `POST /browser/update/partial`
3. **回读校验**：把接口返回 success 后重新拉 `/browser/detail`，逐字段核对是否真的写进去了

> ⚠️ **接口选择非常重要**
> - `/browser/update`（全量）：`browserFingerPrint` 里的改动**会被静默丢弃**，回弹成原值。它还要求 `proxyMethod` 等全量字段，否则报「请传入 proxyMethod」。
> - `/browser/update/partial`：参数是 `{ids: [...], ...}`，**只有这个能真正写入指纹字段**。
> - `/browser/proxy/update`：只改代理，不动指纹。
> - `/browser/add`：**新建**窗口，设备级字段只能在这一步写。

常用地区对照（`bb_common.REGIONS` 里已内置，可直接 `--region` 取用）：

| `--region` | timeZone | 偏移（夏令/冬令） | languages |
|---|---|---|---|
| `ES` | `Europe/Madrid` | `-120` / `-60` | `es-ES,es,en` |
| `US-EAST` | `America/New_York` | `240` / `300` | `en-US,en` |
| `US-WEST` | `America/Los_Angeles` | `420` / `480` | `en-US,en` |
| `GB` | `Europe/London` | `-60` / `0` | `en-GB,en` |
| `DE` | `Europe/Berlin` | `-120` / `-60` | `de-DE,de,en` |
| `FR` | `Europe/Paris` | `-120` / `-60` | `fr-FR,fr,en` |
| `JP` | `Asia/Tokyo` | `-540` | `ja-JP,ja,en` |
| `SG` | `Asia/Singapore` | `-480` | `en-SG,en,zh` |

> `timeZoneOffset` 单位是**分钟**，符号与 `Date.getTimezoneOffset()` 一致（UTC+1 写作 `-60`）。
> 脚本默认按「4–10 月为夏令时」粗判；需要精确控制就加 `--winter`。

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

- ✅ 能伪装，且**建窗时指定才生效**：`POST /browser/add`，`browserFingerPrint` 里带上即可
- ❌ **事后改不动**：`/browser/update/partial` 只白名单少数字段（时区/语言/webRTC/fontType/name…），传设备字段返回 `success` 但**静默不写**；`/browser/modify`、`/browser/update` 同样无效
- ⚠️ `POST /browser/fingerprint/random {browserId}` **会立刻把随机指纹写进该窗口**（不是"只返回样本"），会把已调好的 4核/8G/3050Ti 换成 28核/4G/RX6700XT 这种**自相矛盾的组合** → 别乱调，要随机就重新建窗
- 建窗时给一套**自洽**的设备参数：CPU 核数、内存、显卡、显存、磁盘容量要互相匹配

`bb_env.py` 内置三套已验证自洽的组合，用 `--profile` 选：

| `--profile` | CPU/内存/磁盘 | 显卡 |
|---|---|---|
| `nvidia-3050`（默认） | 8 核 / 8 GB / 476 GB | RTX 3050 Ti Laptop（ANGLE NVIDIA） |
| `intel-iris` | 8 核 / 16 GB / 476 GB | Iris Xe Graphics（ANGLE Intel） |
| `amd-6600` | 12 核 / 16 GB / 953 GB | RX 6600（ANGLE AMD） |

> 真机 `totalDiskSpace` 实测值约 `4256555008`（约 406 GB），单位是字节；模板里填的 476943 是 MB 量级口径，若某版本校验单位不同，以 `bb_audit.py` 采集到的值为准再调整。

#### 多窗口 / 批量开环境：用 `clone` 克隆模板

要第二个、第三个窗口（每个账号一套独立设备 ID）时，**不要重新随机**（容易出矛盾组合），而是复制一个已调好的窗口当模板、只换标识与噪声种子：

```bash
python scripts/bb_env.py clone --from <源窗口ID> --name "ES-02" \
    --profile amd-6600 --region ES
python scripts/bb_env.py clone --from <源窗口ID> --name "ES-03" \
    --cpu 16 --region ES --proxy "https://<令牌>.by-<地区>-edge-<n>.bringyour.com:<端口>"
```

`clone` 做的事：读源窗口完整 `browserFingerPrint` → 换 `computerName` / `macAddr` / `hostIP` → 换 `canvasValue` / `audioContextValue` / `webGLValue` / `clientRectNoiseValue` 噪声种子 → 可选换 `--profile` / `--cpu` / `--mem` / `--region` / `--proxy` → `POST /browser/add`。

> **噪声种子**：`canvasValue` / `audioContextValue` / `webGLValue` / `clientRectNoiseValue` 决定每个会话的固定噪声，**不同窗口必须不同**（`clone` 已自动换新）。`canvas` / `webGL` / `audioContext` 字段本身不构成伪装开关，见下方踩坑清单。
>
> **跨窗口唯一性手工核对**：`bb_audit.py` 只检查单窗口「Canvas 已伪装」，要确认两个窗口指纹不同，用 `getImageData` 像素哈希对比（**别只看 `toDataURL()` 长度**，两个窗口 `toDataURL()` 可能完全一样）：
>
> ```js
> const c=document.createElement('canvas'); c.width=200;c.height=40;
> const x=c.getContext('2d'); x.textBaseline='top'; x.font='14px Arial';
> x.fillStyle='#123456'; x.fillText('fp-check',2,2);
> let h=0x811c9dc5; const d=x.getImageData(0,0,200,40).data;
> for(let i=0;i<d.length;i++){h^=d[i];h=(h*0x01000193)>>>0;}
> console.log(h.toString(16));
> ```

### 第 4.6 步：IP 纯净度画像

```bash
python scripts/bb_ip_purity.py "127.0.0.1:<CDP端口>"
```

在浏览器窗口内发起，确保走同一条代理出口。看四项：归属/ASN（是否住宅 ISP）、类型标记（hosting/proxy）、风险评分（proxycheck / ipapi.is / **Scamalytics 欺诈分**）、DNSBL。

> 全部走 **HTTPS** 接口。旧版用 `http://ip-api.com`（明文），响应可能被出口侧或本地运营商篡改，已移除。
> Spamhaus 命中 `127.0.0.3`/`127.0.0.4` 属 PBL（家宽动态段），脚本会标注「正常」，不算污点。
> ipapi.is 未鉴权调用返回**精简版**（无 `is_datacenter` 等判定字段），脚本会明确提示「字段不可用」而不是报假结论。
> **ipinfo.io 有 CDN 缓存**，偶发显示旧出口 IP；与 `bb_audit.py` 的 ipify 交叉结果不一致时以 ipify 为准。

实测参考（URnetwork 免费档西班牙出口）：
- `2.139.240.72`：AS3352 Telefonica 家宽、proxycheck 风险分 1/100、`is_proxy = true`（住宅代理池共性）、Spamhaus 127.0.0.3 属 PBL
- `47.62.220.103`：AS12430 Vodafone 家宽；`86.127.235.11`：AS57269 DIGI 家宽
- `82.47.41.147`：AS57043 Hostkey B.V. 机房，但 **Scamalytics 0/100 Low Risk** —— 机房 IP 也可能有很低的欺诈分，按「纯正度」而非「是否住宅」判断时要看风险分

### 第 5 步：审计（必做）

```bash
python scripts/bb_audit.py "127.0.0.1:<CDP端口>"
```

CDP 端口从 `/browser/open` 返回的 `data.http` 里取（**用 `http` 不要用 `ws`**）。脚本用 **Playwright `connect_over_cdp`** 接管窗口，绕开原生 WebSocket 的 403 origin 限制，并复用窗口**已有的** context（新建 context 会得到不同指纹，结论失真）。

```bash
python scripts/bb_env.py detect --id <窗口ID>        # 顺便打印 CDP 端点和下一步命令
```

输出 7 项 PASS/FAIL，**每项都是实质比对，不是「有值就算过」**：

| # | 检查项 | 判定口径 |
|---|---|---|
| 1 | 出口 IP 非本机真实 IP | 与本机**直连**出口 IP 比对，相同则 FAIL（代理没生效） |
| 2 | WebRTC 无额外公网 IP 泄露 | candidate 里的公网 IP 只能等于代理出口，多一个就 FAIL；额外 IP 等于本机真实 IP 时额外警告 |
| 3 | 时区与 IP 归属一致 | `Intl` 时区 == 出口 IP 的 ipinfo 时区 |
| 4 | Canvas 已伪装 | 与**原生 Chromium 基准**比对，输出必须不同（BitBrowser 噪音每会话固定，「两次渲染不同」是无效判据） |
| 5 | WebGL 已伪装 | 必须拿得到 `UNMASKED_RENDERER`（拿不到说明伪装层没接管）；显卡名打印出来供人工核对 |
| 6 | Audio 指纹存在 | 采集成功且值非空 |
| 7 | `navigator.webdriver` 为假 | — |

拿不到对照数据时记 **SKIP**（不计入分母，也不记成 PASS）。

> ⚠️ **计数口径**：脚本打印的 `x/y PASS` 里 **y 是「能判定的项数」**（SKIP 已被排除）。
> 所以 `6/6 PASS` **不等于**环境干净 —— 有 SKIP 说明有一项根本没验证过。
> 交付结论的唯一判据见文末「验收标准」：必须 **7 项全部 PASS、零 SKIP**。

> 第 1 项需要访问 ipinfo，离线/无网环境加 `--no-local` 跳过该项对照（会记 SKIP）。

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
| 写死的内核 patch 号 | `fetch` 下 404（实测 148 实际是 `win148.26.12`） | 已改为在线 HEAD 探测；也可手动给第二个参数 |
| `/browser/update` 改指纹 | 字段回弹原值 | 换 `/browser/update/partial`（已封装为 `bb_env.py lock`） |
| `browserFingerPrint: {}` | 建出裸窗口，没有任何伪装 | 必须显式给自洽设备字段（`--profile`） |
| `--core` 参数不存在 | argparse 报 unrecognized arguments | 已修（旧版文档写了但代码没实现） |
| `isIpCreateWebRTC: 1` | 静默泄露真实公网 IP | 用 `3`；`create`/`lock` 已默认写 3 |
| 时区不跟随 IP | Asia/Shanghai 泄露 | `bb_env.py lock --id <ID> --region <地区>` |
| CDP 403 | `Rejected an incoming WebSocket connection` | 用 Playwright `connect_over_cdp` |
| 审计误报 PASS | 出口/Canvas/WebGL 三项「有值就算过」 | 已修为实质比对 + 本机 IP 对照 + 原生基准 |
| 字体测试跑不动 | 硬编码 `C:\Users\Administrator\...` + 缺失的 `sysfonts.json` | 已修：白名单从本机 db.sqlite 读，失败自动降级 |
| 出口探测卡 40 秒 | urllib 对 https 代理支持差 | 统一改用 curl（`bb_common.probe_proxy`） |
| `reg.exe` / `cmd /c` | 被安全策略拦截 | 走文件系统 / Python `subprocess` |
| 字体暴露中文系统 | 出现 `SimSun` `Microsoft YaHei` | `fontType: '1'` 开伪装 |
| `fontType=1` 了还暴露中文字体 | 审计仍报 `SimSun` `Microsoft YaHei` | 实测存在：`fontType=1` 不等于全量白名单过滤。如实告知用户「中文字体泄漏，与目标地区用户画像不符」，不要声称字体已完全伪装 |
| 用「两次渲染 hash 不同」判断 Canvas | 同一窗口两次渲染必然相同 → 误报 FAIL | BitBrowser 的 Canvas 噪音是**每会话固定种子**。正确判据：与**原生 Chromium 基准**比对（`bb_audit.py` 已改为子进程采集基准） |
| 以为 `canvas=0` 就是伪装关闭 | 字段值 0/1 与噪音有无不相关 | 实测两个窗口 `canvas` 分别取 0 和 1，**都注入了噪音**（输出长度 1746 / 1718，均 ≠ 原生 1710）。这个字段不代表开关，别据此改配置 |
| ipapi.is 说「倾向家宽」 | 其实 `is_datacenter` 是 `null` | 未鉴权调用返回**精简版**（响应含 `docs` 键），没有判定字段。已改为明确提示「字段不可用」 |
| proxycheck 在页面内 `Failed to fetch` | 该接口不给 CORS 头 | 改为主机侧 curl 直连查询（查的是 IP 归属数据，不是测出口连通性） |
| `document.fonts.check` 全 True | 名单外字体也被判「可用」 | 该通道在伪装环境下**无判别力**，只作为附注，结论以宽度法为准 |
| 内核版本与 UA 不一致 | 内核 148 / UA 写 147 | 正常现象，指纹 `version` 独立于内核 |
| 多窗口撞出口 IP | 两个窗口出口都是同一个 IP | 出口按连接粘性分配；换 edge 入口（`bb_env.py update --proxy`）或等出口轮换，开窗前必复测 |
| ipinfo.io 显示旧 IP | ipinfo 说 A，ipify 说 B | ipinfo 有 CDN 缓存；以 ipify / icanhazip 交叉结果为准 |
| 两窗口 `toDataURL()` 相同 | 以为指纹没独立 | 用 `getImageData` 像素哈希对比（见第 4.5 步 JS 片段） |

## 免费额度现实预期

- URnetwork 免费档（HTTPS 托管代理）**30 GiB/天**；SOCKS5/WireGuard 与"仅限住宅出口"要 UR Pro（$5/月 或 $40/年）
- 免费档能拿到住宅 IP，但**不保证地区、不保证稳定、不保证一直是住宅**（实测同一代理在 Oracle 机房 / Nunsys / Telefonica 之间漂）
- BitBrowser 免费版：**10 个窗口**（=10 个独立设备指纹）、每天打开 50 次、每天最多新建 20 个；付费 50/100/200 窗口（¥50/¥75/¥125 每月）
- 出口 IP 是共享的，纯净度看运气，建议用 `bb_audit.py` + `bb_ip_purity.py` 每次开窗前都跑一遍

## 验收标准

```
[PASS] 出口 IP 非本机真实 IP          （与直连出口不同）
[PASS] WebRTC 无额外公网 IP 泄露       （candidate 公网 IP 只有代理出口）
[PASS] 时区与 IP 归属一致
[PASS] Canvas 已伪装                  （与原生 Chromium 基准不同）
[PASS] WebGL 已伪装                   （拿得到 unmasked renderer）
[PASS] Audio 指纹存在
[PASS] navigator.webdriver 为假
```

**判定标准：7 项全部 PASS 且零 SKIP，才算环境干净。**

| 脚本输出 | 能否声称「环境已伪装干净」 |
|---|---|
| `7/7 PASS`，无 SKIP | ✅ 可以 |
| `6/6 PASS`（有 1 项 SKIP） | ❌ 不可以 —— 那一项没验证 |
| 任何一项 FAIL | ❌ 不可以 |
| 有 SKIP 且有 FAIL | ❌ 不可以 |

**任何 FAIL 或 SKIP，都不能在交付说明里写「环境已伪装干净」**，必须写明哪一项没通过/没验证。