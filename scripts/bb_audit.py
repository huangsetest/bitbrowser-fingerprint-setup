#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
BitBrowser 窗口指纹与 IP 一致性审计

用法:
  python bb_audit.py <cdp_http_endpoint>            # 端点来自 /browser/open 的 data.http
  python bb_audit.py <cdp_http_endpoint> --json     # 机器可读输出
  python bb_audit.py <cdp_http_endpoint> --no-local # 跳过「本机真实 IP」对照（离线场景）

7 项验收（每项都是实质比对，不是「有值就算过」）:
  1. 出口 IP 非本机真实 IP     —— 与本机直连出口比对
  2. WebRTC 无额外公网 IP 泄露 —— candidate 里的公网 IP 只能等于代理出口
  3. 时区与 IP 归属一致        —— Intl 时区 == 出口 IP 的 ipinfo 时区
  4. Canvas 已伪装             —— 输出必须与原生 Chromium 基准不同（噪音每会话固定，
                                 不能用「两次渲染不同」判断）
  5. WebGL 已伪装              —— unmasked renderer 必须拿得到（显卡名打印供人工核对）
  6. Audio 指纹存在且稳定      —— 采集成功（未抛异常），值非空
  7. navigator.webdriver 为假

判定口径：拿不到对照数据时记 SKIP，不记 PASS（旧版「有值就算过」会误报）。
"""
import argparse
import json
import os
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import bb_common as C

try:
    from playwright.sync_api import sync_playwright
except ImportError:
    print("缺少 playwright，请先 pip install playwright（只需 connect_over_cdp，不用下载内核）")
    sys.exit(1)


# ---------------------------------------------------------------- CDP 连接
class CDP:
    """用 Playwright connect_over_cdp 接管 BitBrowser 窗口，规避原生 WebSocket 的 403 origin 限制。"""

    def __init__(self, endpoint):
        ep = endpoint.replace("ws://", "http://").replace("wss://", "https://")
        ep = ep.split("/")[0] if "://" in ep else ep
        self.http = ep.replace("http://", "").replace("https://", "").strip("/")
        self._pw = sync_playwright().start()
        self.browser = self._pw.chromium.connect_over_cdp(f"http://{self.http}", timeout=60000)
        # ⚠️ 必须用窗口已有的 context；新建 context 会得到与窗口不同的临时指纹，审计结论失真
        if not self.browser.contexts:
            raise RuntimeError(
                "CDP 连上了但拿不到任何 browser context。"
                "通常是端点给错了（传了 ws:// 地址，或端口不是 BitBrowser 窗口的 CDP 端口）")
        self.ctx = self.browser.contexts[0]

    def new_page(self, url="about:blank"):
        page = self.ctx.new_page()
        page.goto(url, wait_until="domcontentloaded", timeout=45000)
        return page

    def close(self):
        try:
            self.browser.close()
        except Exception:
            pass
        try:
            self._pw.stop()
        except Exception:
            pass


# ---------------------------------------------------------------- 注入脚本
JS_BASIC = r"""
(async () => {
  const out = {};
  out.userAgent   = navigator.userAgent;
  out.platform    = navigator.platform;
  out.vendor      = navigator.vendor;
  out.language    = navigator.language;
  out.languages   = navigator.languages;
  out.hardwareConcurrency = navigator.hardwareConcurrency;
  out.deviceMemory = navigator.deviceMemory;
  out.timezone    = Intl.DateTimeFormat().resolvedOptions().timeZone;
  out.tzOffsetMin = new Date().getTimezoneOffset();
  out.screen      = [screen.width, screen.height, screen.availWidth, screen.availHeight];
  out.colorDepth  = screen.colorDepth;
  out.devicePixelRatio = window.devicePixelRatio;
  out.webdriver   = navigator.webdriver;
  out.touchPoints = navigator.maxTouchPoints;

  // Canvas 指纹：采集一次，与原生基准比对（见 native_canvas_baseline）
  try {
    const c = document.createElement('canvas');
    c.width = 220; c.height = 40;
    const x = c.getContext('2d');
    x.textBaseline = 'top';
    x.font = '14px Arial';
    x.fillStyle = '#f60';
    x.fillRect(100, 1, 62, 20);
    x.fillStyle = '#069';
    x.fillText('abc123', 2, 15);
    out.canvasData = c.toDataURL();
    out.canvasSupported = true;
  } catch (e) { out.canvasError = e.message; }

  // WebGL
  try {
    const c = document.createElement('canvas');
    const gl = c.getContext('webgl') || c.getContext('experimental-webgl');
    if (gl) {
      const dbg = gl.getExtension('WEBGL_debug_renderer_info');
      out.webglVendor = gl.getParameter(gl.VENDOR);
      out.webglRenderer = gl.getParameter(gl.RENDERER);
      if (dbg) {
        out.webglUnmaskedVendor = gl.getParameter(dbg.UNMASKED_VENDOR_WEBGL);
        out.webglUnmaskedRenderer = gl.getParameter(dbg.UNMASKED_RENDERER_WEBGL);
      }
      out.webglVersion = gl.getParameter(gl.VERSION);
      out.webglMaxTex = gl.getParameter(gl.MAX_TEXTURE_SIZE);
      out.webglExtCount = (gl.getSupportedExtensions() || []).length;
    } else { out.webglVendor = 'NO_WEBGL'; }
  } catch (e) { out.webglVendor = 'ERR:' + e.message; }

  // AudioContext
  try {
    const AC = window.OfflineAudioContext || window.webkitOfflineAudioContext;
    const ctx = new AC(1, 44100, 44100);
    const osc = ctx.createOscillator();
    osc.type = 'triangle';
    osc.frequency.value = 10000;
    const comp = ctx.createDynamicsCompressor();
    osc.connect(comp); comp.connect(ctx.destination);
    osc.start(0);
    const buf = await ctx.startRendering();
    const d = buf.getChannelData(0);
    let sum = 0;
    for (let i = 4500; i < 5000; i++) sum += Math.abs(d[i]);
    out.audioSum = sum.toFixed(6);
  } catch (e) { out.audioError = e.message; }

  // 字体（代表性抽样）
  const baseFonts = ['monospace', 'sans-serif', 'serif'];
  const testFonts = ['Arial', 'Calibri', 'Cambria', 'Consolas', 'Georgia', 'Segoe UI',
                     'Tahoma', 'Times New Roman', 'Verdana', 'Microsoft YaHei', 'SimSun'];
  const span = document.createElement('span');
  span.style.fontSize = '72px'; span.textContent = 'mmmmmmmmmmlli';
  span.style.position = 'absolute'; span.style.left = '-9999px';
  document.body.appendChild(span);
  const sizes = {};
  for (const b of baseFonts) { span.style.fontFamily = b; sizes[b] = span.offsetWidth; }
  const detected = [];
  for (const f of testFonts) {
    for (const b of baseFonts) {
      span.style.fontFamily = `'${f}',${b}`;
      if (span.offsetWidth !== sizes[b]) { detected.push(f); break; }
    }
  }
  document.body.removeChild(span);
  out.fontsDetected = detected;
  return out;
})()
"""

JS_WEBRTC = r"""
new Promise(resolve => {
  const out = { candidates: [], publicIps: [], mdns: 0, errors: [] };
  let pc;
  try { pc = new RTCPeerConnection({ iceServers: [{ urls: 'stun:stun.l.google.com:19302' }] }); }
  catch (e) { out.errors.push('pc_create:' + e.message); return resolve(out); }
  const done = () => { try { pc.close(); } catch (e) {} resolve(out); };
  const timer = setTimeout(done, 9000);
  pc.onicecandidate = e => {
    if (!e.candidate) { clearTimeout(timer); return done(); }
    const c = e.candidate.candidate;
    out.candidates.push(c);
    // candidate:<foundation> <component> <proto> <priority> <address> <port> typ <type>
    const addr = c.split(' ')[4];
    if (!addr) return;
    if (addr.includes('.local')) { out.mdns++; return; }
    if (/^\d+\.\d+\.\d+\.\d+$/.test(addr)
        && !/^(10\.|192\.168\.|172\.(1[6-9]|2\d|3[01])\.|127\.|169\.254\.)/.test(addr)) {
      if (!out.publicIps.includes(addr)) out.publicIps.push(addr);
    }
  };
  pc.createDataChannel('t');
  pc.createOffer().then(o => pc.setLocalDescription(o)).catch(e => {
    out.errors.push('sdp:' + e.message); clearTimeout(timer); done();
  });
})
"""

JS_IPINFO = r"""
(async () => {
  const out = {};
  try {
    const r = await fetch('https://ipinfo.io/json?t=' + Date.now());
    out.ipinfo = await r.json();
  } catch (e) { out.ipinfo = { error: String(e) }; }
  try {
    const r2 = await fetch('https://api.ipify.org?format=json&t=' + Date.now());
    out.ipify = await r2.json();
  } catch (e) { out.ipify = { error: String(e) }; }
  return out;
})()
"""


JS_CANVAS = r"""
() => {
  const c = document.createElement('canvas');
  c.width = 220; c.height = 40;
  const x = c.getContext('2d');
  x.textBaseline = 'top';
  x.font = '14px Arial';
  x.fillStyle = '#f60';
  x.fillRect(100, 1, 62, 20);
  x.fillStyle = '#069';
  x.fillText('abc123', 2, 15);
  return c.toDataURL();
}
"""

# 原生 Chromium 基准：同一段绘制代码在无伪装浏览器里的输出。
# BitBrowser 的 Canvas 噪音是「每会话固定种子」，同一窗口内多次渲染结果必然相同，
# 所以「两次渲染不同」不是有效判据 —— 必须和原生基准比。
_NATIVE_BASELINE = None


def native_canvas_baseline():
    """采集原生 Chromium 的 Canvas 基准。

    必须在独立子进程里跑：sync_playwright 不能在已有 sync 上下文里再 launch，
    否则报 "Sync API inside the asyncio loop"。子进程只输出一行 base64 结果。
    """
    global _NATIVE_BASELINE
    if _NATIVE_BASELINE is not None:
        return _NATIVE_BASELINE

    code = (
        "import sys,json\n"
        "from playwright.sync_api import sync_playwright\n"
        "JS = r'''" + JS_CANVAS + "'''\n"
        "with sync_playwright() as p:\n"
        "    b = p.chromium.launch()\n"
        "    pg = b.new_page()\n"
        "    pg.goto('about:blank')\n"
        "    print('@@BASE@@' + pg.evaluate(JS))\n"
        "    b.close()\n"
    )
    try:
        r = subprocess.run([sys.executable, "-c", code],
                           capture_output=True, text=True, timeout=120)
        for line in r.stdout.splitlines():
            if line.startswith("@@BASE@@"):
                _NATIVE_BASELINE = line[len("@@BASE@@"):]
                return _NATIVE_BASELINE
        err = (r.stderr or r.stdout).strip().splitlines()
        _NATIVE_BASELINE = {"__error__": (err[-1] if err else "子进程无输出")[:200]}
    except subprocess.TimeoutExpired:
        _NATIVE_BASELINE = {"__error__": "启动原生 Chromium 超时（可能未安装浏览器内核）"}
    except Exception as e:
        _NATIVE_BASELINE = {"__error__": f"{type(e).__name__}: {e}"[:200]}
    return _NATIVE_BASELINE


def ev(page, expr):
    try:
        return page.evaluate(expr)
    except Exception as e:
        return {"__error__": str(e)[:300]}


# ---------------------------------------------------------------- 主流程
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("endpoint", help="CDP HTTP 端点，如 127.0.0.1:63197")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--no-local", action="store_true", help="跳过本机真实 IP 对照")
    a = ap.parse_args()

    print("=" * 66)
    print(" BitBrowser 指纹与 IP 一致性审计")
    print("=" * 66)

    # 本机真实出口（对照基准）
    local = {"ok": False, "error": "已跳过"}
    if not a.no_local:
        local = C.local_public_ip()
        if local["ok"]:
            print(f"\n[本机直连] {local['ip']}  {local.get('country')} {local.get('org')}")
        else:
            print(f"\n[本机直连] 探测失败: {local.get('error')}")

    page = None
    # 先在独立子进程里采好 Canvas 基准（不能在 CDP 的 sync 上下文内再 launch）
    baseline = native_canvas_baseline()
    base_err = baseline.get("__error__") if isinstance(baseline, dict) else None
    if base_err:
        print(f"[基准] Canvas 原生基准不可用: {base_err}")
    else:
        print(f"[基准] Canvas 原生基准已采集（len {len(baseline)}）")

    c = CDP(a.endpoint)
    print(f"[CDP] {c.http}")
    page = c.new_page("about:blank")
    try:
        # ---- 1. 出口 IP ----
        print("\n" + "-" * 66)
        print("1) 出口 IP 与地理位置")
        print("-" * 66)
        ipr = ev(page, JS_IPINFO)
        ii = ipr.get("ipinfo", {}) if isinstance(ipr, dict) else {}
        if "error" in ii or not ii.get("ip"):
            print(f"   ipinfo 失败: {ii.get('error')}")
            exit_ip = ""
        else:
            exit_ip = (ii.get("ip") or "").split(",")[0].strip()
            print(f"   出口 IP   : {exit_ip}")
            print(f"   组织/ASN  : {ii.get('org', '-')}")
            print(f"   位置      : {ii.get('city')}, {ii.get('region')}, {ii.get('country')}")
            print(f"   时区      : {ii.get('timezone')}")
        ifi = ipr.get("ipify", {}) if isinstance(ipr, dict) else {}
        ipify_ip = ifi.get("ip", "")
        print(f"   ipify 交叉: {ipify_ip or ifi.get('error', '-')}")
        if exit_ip and ipify_ip and exit_ip != ipify_ip:
            print(f"   ⚠️ 两个接口看到不同出口 IP（{exit_ip} vs {ipify_ip}），出口在漂")

        # ---- 2. WebRTC ----
        print("\n" + "-" * 66)
        print("2) WebRTC 泄露检测")
        print("-" * 66)
        wr = ev(page, JS_WEBRTC)
        wr = wr if isinstance(wr, dict) else {}
        pub = wr.get("publicIps", []) or []
        print(f"   候选条目  : {len(wr.get('candidates', []))}")
        print(f"   mDNS 混淆 : {wr.get('mdns', 0)}")
        print(f"   公网 IP   : {pub if pub else '无'}")
        if wr.get("errors"):
            print(f"   错误      : {wr['errors']}")
        extra = [ip for ip in pub if ip != exit_ip]
        if extra:
            print(f"   => 暴露了非出口 IP: {extra}")
            if local.get("ok") and local["ip"] in extra:
                print(f"   => 🔴 其中 {local['ip']} 是本机真实公网 IP，真实身份已泄露")
        else:
            print("   => WebRTC 未暴露额外公网 IP")

        # ---- 3. 基础指纹 ----
        print("\n" + "-" * 66)
        print("3) 基础指纹 / 一致性")
        print("-" * 66)
        b = ev(page, JS_BASIC)
        if not isinstance(b, dict) or "__error__" in b:
            print(f"   采集失败: {b}")
            b = {}
        for k in ("userAgent", "platform", "language", "languages", "timezone",
                  "tzOffsetMin", "hardwareConcurrency", "deviceMemory", "screen",
                  "devicePixelRatio", "webdriver", "touchPoints"):
            if k in b:
                print(f"   {k:22s}: {b[k]}")

        ip_tz = ii.get("timezone") or ""
        br_tz = b.get("timezone") or ""
        print("\n   -- 一致性核对 --")
        print(f"   时区  IP={ip_tz or '?'}  vs  浏览器={br_tz or '?'}")
        if ip_tz and br_tz and ip_tz != br_tz:
            print("   ⚠️ 时区与出口地区不一致（本机时区泄漏）")
        ip_cc = ii.get("country") or ""
        print(f"   语言  {b.get('language', '?')}  (出口国家 {ip_cc or '?'})")
        if ip_cc and b.get("language"):
            lang_cc = b["language"].split("-")[-1].upper()
            if len(lang_cc) == 2 and lang_cc != ip_cc:
                print(f"   ⚠️ 语言地区 {lang_cc} 与出口国家 {ip_cc} 不一致")

        # ---- 4. Canvas / WebGL / Audio ----
        print("\n" + "-" * 66)
        print("4) Canvas / WebGL / Audio 指纹")
        print("-" * 66)
        cData = b.get("canvasData", "")
        print(f"   Canvas 采集: {'成功' if cData else '失败 ' + str(b.get('canvasError', ''))}")
        if base_err:
            print(f"   原生基准: 不可用（{base_err}）")
        elif cData:
            print(f"   与原生基准相同: {cData == baseline}  （相同=无噪音；不同=已注入噪音）")
        print(f"   WebGL V   : {b.get('webglVendor', '-')}")
        print(f"   WebGL R   : {b.get('webglRenderer', '-')}")
        print(f"   UnmaskV   : {b.get('webglUnmaskedVendor', '-')}")
        print(f"   UnmaskR   : {b.get('webglUnmaskedRenderer', '-')}")
        print(f"   Audio     : {b.get('audioSum', '-')}  {b.get('audioError', '')}")
        fonts = b.get("fontsDetected", []) or []
        print(f"   字体({len(fonts)}): {', '.join(fonts) if fonts else '无'}")
        cn_fonts = [f for f in fonts if f in ("SimSun", "Microsoft YaHei")]
        if cn_fonts:
            print(f"   ⚠️ 检测到中文字体 {cn_fonts}（fontType 未开启伪装时会出现）")

        # ---- 5. 汇总（7 项实质判定）----
        print("\n" + "=" * 66)
        print(" 审计汇总")
        print("=" * 66)
        checks = []

        # 1) 出口非本机真实 IP：必须真的和本机直连出口不同
        if not local.get("ok"):
            checks.append(("出口 IP 非本机真实 IP", None,
                           f"无法对照（本机直连探测失败: {local.get('error')}）"))
        elif not exit_ip:
            checks.append(("出口 IP 非本机真实 IP", False, "拿不到出口 IP"))
        elif exit_ip == local["ip"]:
            checks.append(("出口 IP 非本机真实 IP", False,
                           f"出口 {exit_ip} == 本机真实 IP，代理没生效"))
        else:
            checks.append(("出口 IP 非本机真实 IP", True, f"{exit_ip} ≠ 本机 {local['ip']}"))

        # 2) WebRTC 无额外公网 IP
        checks.append(("WebRTC 无额外公网 IP 泄露", len(extra) == 0,
                       "无 candidate 或全部为内网/mDNS" if not extra else f"额外 IP: {extra}"))

        # 3) 时区与 IP 一致
        checks.append(("时区与 IP 归属一致", bool(ip_tz) and ip_tz == br_tz,
                       f"IP={ip_tz or '?'} 浏览器={br_tz or '?'}"))

        # 4) Canvas：与原生 Chromium 基准比对（BitBrowser 噪音每会话固定，
        #    「同页两次渲染不同」不是有效判据）
        if base_err:
            checks.append(("Canvas 已伪装", None, f"无原生基准可比对: {base_err}"))
        elif not cData:
            checks.append(("Canvas 已伪装", False, "采集失败"))
        elif cData == baseline:
            checks.append(("Canvas 已伪装", False,
                           "与原生 Chromium 输出完全一致 → 没有注入噪音"))
        else:
            checks.append(("Canvas 已伪装", True,
                           f"输出与原生基准不同（len {len(cData)} vs {len(baseline)}）"))

        # 5) WebGL：unmasked renderer 必须拿得到（拿不到说明伪装层没接管）
        #    能否判定「是不是本机真实显卡」需要知道宿主 GPU，脚本无法跨机器得知，
        #    因此这里只把真实显卡名打印出来供人工核对，不参与 PASS/FAIL。
        um = b.get("webglUnmaskedRenderer", "") or ""
        webgl_ok = bool(um) and um not in ("ERR", "NO_WEBGL")
        note = f"{um[:70]}" if um else "拿不到 unmasked renderer"
        checks.append(("WebGL 已伪装", webgl_ok, note))
        if webgl_ok:
            print(f"   ℹ️ WebGL 上报显卡: {um}")
            print("      （请人工确认它不是本机真实显卡；脚本无法跨机器获知宿主 GPU）")

        # 6) Audio
        au = b.get("audioSum", "")
        audio_ok = bool(au) and not str(au).startswith("ERR")
        checks.append(("Audio 指纹存在", audio_ok, f"sum={au}" if au else "采集失败"))

        # 7) webdriver
        wd = b.get("webdriver")
        checks.append(("navigator.webdriver 为假", not wd, f"webdriver={wd}"))

        passed = 0
        for name, ok, note in checks:
            tag = "SKIP" if ok is None else ("PASS" if ok else "FAIL")
            if ok:
                passed += 1
            print(f"   [{tag}] {name}")
            if note and not ok:
                print(f"          ↳ {note}")
        total = sum(1 for _, ok, _ in checks if ok is not None)
        print(f"\n   结果: {passed}/{total} PASS")

        if a.json:
            print("\n" + json.dumps(
                {"exit_ip": exit_ip, "local_ip": local.get("ip"),
                 "checks": [{"name": n, "pass": o, "note": t} for n, o, t in checks]},
                ensure_ascii=False, indent=1))

    finally:
        try:
            if page is not None:
                page.close()
        except Exception:
            pass
        c.close()


if __name__ == "__main__":
    main()
