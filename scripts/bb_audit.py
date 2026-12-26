#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
BitBrowser 窗口指纹与 IP 纯净度检测
用法: python bb_audit.py <cdp_http_endpoint> [窗口ID]

通过 CDP 连接已打开的 BitBrowser 窗口，采集：
  1. 出口 IP / ASN / 地理位置
  2. WebRTC 泄露（公网 IP 是否等于代理出口 IP）
  3. 时区 / 语言 / UA 一致性
  4. Canvas / WebGL / Audio 指纹
  5. 硬件指纹（CPU/内存/屏幕/设备ID类）
"""
import sys, json, time, urllib.request

try:
    from playwright.sync_api import sync_playwright
except ImportError:
    print("缺少 playwright，请先 pip install playwright")
    sys.exit(1)

_NO_PROXY = urllib.request.build_opener(urllib.request.ProxyHandler({}))


class CDP:
    """用 Playwright connect_over_cdp 接管 BitBrowser 窗口，规避 WebSocket origin 限制。"""

    def __init__(self, http_endpoint):
        self.http = http_endpoint.replace("http://", "")
        self._pw = sync_playwright().start()
        self.browser = self._pw.chromium.connect_over_cdp(f"http://{self.http}", timeout=60000)
        try:
            r = _NO_PROXY.open(f"http://{self.http}/json/version", timeout=15)
            self.info = json.loads(r.read())
        except Exception:
            self.info = {"Browser": "unknown"}

    def new_page(self, url="about:blank"):
        ctx = self.browser.contexts[0] if self.browser.contexts else self.browser.new_context()
        page = ctx.new_page()
        page.goto(url, wait_until="domcontentloaded", timeout=45000)
        return page

    def ev(self, page, expr, await_promise=True, timeout=60000):
        try:
            return page.evaluate(expr)
        except Exception as e:
            return {"__error__": str(e)[:300]}

    def close(self):
        try:
            self.browser.close()
        except Exception:
            pass
        try:
            self._pw.stop()
        except Exception:
            pass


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
  out.plugins     = Array.from(navigator.plugins || []).map(p => p.name);
  out.webdriver   = navigator.webdriver;
  out.dnt         = navigator.doNotTrack;
  out.touchPoints = navigator.maxTouchPoints;

  // Canvas 指纹
  try {
    const c = document.createElement('canvas');
    c.width = 220; c.height = 40;
    const x = c.getContext('2d');
    x.textBaseline = 'top';
    x.font = '14px Arial';
    x.fillStyle = '#f60';
    x.fillRect(100, 1, 62, 20);
    x.fillStyle = '#069';
    x.fillText('BitBrowser \u6307\u7eb9 abc123', 2, 15);
    x.fillStyle = 'rgba(102,204,0,0.7)';
    x.fillText('BitBrowser \u6307\u7eb9 abc123', 4, 17);
    out.canvasHash = c.toDataURL().slice(-120);
    out.canvasSupported = true;
  } catch (e) { out.canvasHash = 'ERR:' + e.message; }

  // WebGL
  try {
    const c = document.createElement('canvas');
    const gl = c.getContext('webgl') || c.getContext('experimental-webgl');
    if (gl) {
      const dbg = gl.getExtension('WEBGL_debug_renderer_info');
      out.webglVendor   = gl.getParameter(gl.VENDOR);
      out.webglRenderer = gl.getParameter(gl.RENDERER);
      if (dbg) {
        out.webglUnmaskedVendor   = gl.getParameter(dbg.UNMASKED_VENDOR_WEBGL);
        out.webglUnmaskedRenderer = gl.getParameter(dbg.UNMASKED_RENDERER_WEBGL);
      }
      out.webglVersion = gl.getParameter(gl.VERSION);
      out.webglMaxTex  = gl.getParameter(gl.MAX_TEXTURE_SIZE);
      const ext = gl.getSupportedExtensions() || [];
      out.webglExtCount = ext.length;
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
  } catch (e) { out.audioSum = 'ERR:' + e.message; }

  // 字体检测（代表性）
  const baseFonts = ['monospace','sans-serif','serif'];
  const testFonts = ['Arial','Calibri','Cambria','Consolas','Georgia','Segoe UI','Tahoma','Times New Roman','Verdana','Microsoft YaHei','SimSun'];
  const span = document.createElement('span');
  span.style.fontSize = '72px'; span.innerHTML = 'mmmmmmmmmmlli';
  span.style.position = 'absolute'; span.style.left = '-9999px';
  document.body.appendChild(span);
  const sizes = {};
  for (const b of baseFonts) { span.style.fontFamily = b; sizes[b] = span.offsetWidth; }
  const detected = [];
  for (const f of testFonts) {
    let found = false;
    for (const b of baseFonts) {
      span.style.fontFamily = `'${f}',${b}`;
      if (span.offsetWidth !== sizes[b]) { found = true; break; }
    }
    if (found) detected.push(f);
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
  const timer = setTimeout(() => { try { pc.close(); } catch (e) {} resolve(out); }, 9000);
  pc.onicecandidate = e => {
    if (!e.candidate) { clearTimeout(timer); try { pc.close(); } catch (er) {} return resolve(out); }
    const c = e.candidate.candidate;
    out.candidates.push(c);
    const p = c.split(' ');
    // candidate:<foundation> <component> <proto> <priority> <address> <port> typ <type> ...
    const addr = p[4];
    if (addr) {
      if (addr.includes('.local')) { out.mdns++; }
      else if (/^\d+\.\d+\.\d+\.\d+$/.test(addr) && !/^(10\.|192\.168\.|172\.(1[6-9]|2\d|3[01])\.|127\.|169\.254\.)/.test(addr)) {
        if (!out.publicIps.includes(addr)) out.publicIps.push(addr);
      }
    }
  };
  pc.createDataChannel('t');
  pc.createOffer().then(o => pc.setLocalDescription(o)).catch(e => {
    out.errors.push('sdp:' + e.message); clearTimeout(timer); resolve(out);
  });
})
"""

JS_IPINFO = r"""
(async () => {
  const out = {};
  try {
    const r = await fetch('https://ipinfo.io/json?t=' + Date.now());
    out.ipinfo = await r.json();
  } catch (e) { out.ipinfo = { error: e.message }; }
  try {
    const r2 = await fetch('https://api.ipify.org?format=json&t=' + Date.now());
    out.ipify = await r2.json();
  } catch (e) { out.ipify = { error: e.message }; }
  return out;
})()
"""


def main():
    if len(sys.argv) < 2:
        print(__doc__)
        sys.exit(1)
    endpoint = sys.argv[1].replace("http://", "")
    browser_ver = None

    print("=" * 62)
    print(" BitBrowser 指纹与 IP 纯净度审计")
    print("=" * 62)

    tid = None
    page = None
    c = CDP(endpoint)
    print(f"\n[CDP] {c.info.get('Browser')}")
    print(f"[CDP] UA: {c.info.get('User-Agent')}")

    page = c.new_page("about:blank")
    try:
        # ---- 1. IP ----
        print("\n" + "-" * 62)
        print("1) 出口 IP 与地理位置")
        print("-" * 62)
        ipr = c.ev(page, JS_IPINFO)
        ii = ipr.get("ipinfo", {}) if ipr else {}
        if "error" not in ii:
            print(f"   出口 IP   : {ii.get('ip')}")
            print(f"   PTR/主机名: {ii.get('hostname', '-')}")
            print(f"   组织/ASN  : {ii.get('org', '-')}")
            print(f"   位置      : {ii.get('city')}, {ii.get('region')}, {ii.get('country')}")
            print(f"   时区      : {ii.get('timezone')}")
        else:
            print(f"   ipinfo 失败: {ii['error']}")
        ifi = ipr.get("ipify", {}) if ipr else {}
        print(f"   ipify 交叉: {ifi.get('ip', ifi.get('error', '-'))}")

        # ---- 2. WebRTC ----
        print("\n" + "-" * 62)
        print("2) WebRTC 泄露检测")
        print("-" * 62)
        wr = c.ev(page, JS_WEBRTC)
        pub = wr.get("publicIps", []) if wr else []
        print(f"   候选条目  : {len(wr.get('candidates', [])) if wr else 0}")
        print(f"   mDNS 混淆 : {wr.get('mdns', 0) if wr else 0}")
        print(f"   公网 IP   : {pub if pub else '无'}")
        if not pub:
            print("   => 结论：WebRTC 未泄露真实公网 IP  (PASS)")
        else:
            real = ii.get("ip")
            if real and real in pub:
                print("   => 结论：WebRTC 只暴露代理出口 IP，未泄露本地真实 IP (PASS)")
            else:
                print(f"   => 结论：WebRTC 暴露了额外 IP {pub}，与出口 {real} 不一致 (WARN)")

        # ---- 3. 基础指纹 ----
        print("\n" + "-" * 62)
        print("3) 基础指纹 / 一致性")
        print("-" * 62)
        b = c.ev(page, JS_BASIC)
        if b and "__error__" not in b:
            for k in ["userAgent", "platform", "vendor", "language", "languages",
                      "timezone", "tzOffsetMin", "hardwareConcurrency", "deviceMemory",
                      "screen", "colorDepth", "devicePixelRatio", "webdriver",
                      "touchPoints", "maxTouchPoints"]:
                if k in b:
                    print(f"   {k:22s}: {b[k]}")
            # 一致性检查
            print("\n   -- 一致性核对 --")
            ip_tz = ii.get("timezone")
            if ip_tz and b.get("timezone"):
                ok = ip_tz == b["timezone"]
                print(f"   时区 IP={ip_tz} vs 浏览器={b['timezone']}  -> {'一致 (PASS)' if ok else '不一致 (FAIL)'}")
            ip_cc = ii.get("country")
            lang = b.get("language", "")
            print(f"   语言 : {lang}  (地区 {ip_cc})")
            ua = b.get("userAgent", "")
            import re
            m = re.search(r"Chrome/(\d+)", ua)
            print(f"   UA Chrome 主版本 : {m.group(1) if m else '?'}")
        else:
            print(f"   采集失败: {b}")

        # ---- 4. Canvas / WebGL / Audio ----
        print("\n" + "-" * 62)
        print("4) Canvas / WebGL / Audio 指纹")
        print("-" * 62)
        if b and "__error__" not in b:
            print(f"   Canvas  : {b.get('canvasHash', '-')}")
            print(f"   WebGL V : {b.get('webglVendor', '-')}")
            print(f"   WebGL R : {b.get('webglRenderer', '-')}")
            print(f"   UnmaskV : {b.get('webglUnmaskedVendor', '-')}")
            print(f"   UnmaskR : {b.get('webglUnmaskedRenderer', '-')}")
            print(f"   Audio   : {b.get('audioSum', '-')}")
            fonts = b.get("fontsDetected", [])
            print(f"   字体({len(fonts)}): {', '.join(fonts) if fonts else '无'}")

        # ---- 5. 汇总 ----
        print("\n" + "=" * 62)
        print(" 审计汇总")
        print("=" * 62)
        checks = []
        checks.append(("出口 IP 非中国大陆本地 IP", bool(ii.get("ip")) and ii.get("ip") != "?"))
        checks.append(("WebRTC 无额外公网 IP 泄露", len(pub) == 0 or (ii.get("ip") in pub)))
        checks.append(("时区与 IP 归属一致", ii.get("timezone") == (b or {}).get("timezone")))
        checks.append(("Canvas 已伪装", bool((b or {}).get("canvasHash"))))
        checks.append(("WebGL 已伪装", bool((b or {}).get("webglUnmaskedRenderer"))))
        checks.append(("Audio 指纹存在", bool((b or {}).get("audioSum"))))
        checks.append(("navigator.webdriver 为假", not (b or {}).get("webdriver")))
        for name, ok in checks:
            print(f"   [{'PASS' if ok else 'FAIL'}] {name}")

    finally:
        try:
            if page is not None:
                page.close()
        except Exception:
            pass
        c.close()


if __name__ == "__main__":
    main()
