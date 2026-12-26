#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
IP 纯净度 / 风险画像检测（在指纹浏览器窗口内发起，确保走同一条代理出口）
用法: python bb_ip_purity.py <cdp_http_endpoint>

采集维度:
  A. 出口 IP + 归属（ipinfo / ip-api）
  B. 类型标记: 家庭宽带 / 机房(hosting) / 代理(proxy) / 移动网络(mobile)
  C. 风险评分: proxycheck.io risk / scamalytics fraud score / ipapi.is abuse
  D. 黑名单: DNSBL (spamhaus / spamcop / barracuda / s5h)
  E. 稳定性: 连续 3 次取出口 IP，看是否漂移
"""
import sys, json, re, socket, time

try:
    from playwright.sync_api import sync_playwright
except ImportError:
    print("缺少 playwright"); sys.exit(1)


def js_fetch(page, url, timeout=20000):
    """在页面上下文里 fetch，绕过 CORS 限制时自动降级为直接导航。"""
    script = """
    async (url) => {
      try {
        const r = await fetch(url, {cache:'no-store'});
        const t = await r.text();
        return {ok:true, status:r.status, text:t.slice(0, 6000)};
      } catch(e) { return {ok:false, err:String(e).slice(0,200)}; }
    }"""
    try:
        return page.evaluate(script, url)
    except Exception as e:
        return {"ok": False, "err": str(e)[:200]}


def dnsbl_lookup(ip):
    """本地做 DNSBL 查询（不依赖浏览器）"""
    rev = ".".join(reversed(ip.split(".")))
    zones = {
        "zen.spamhaus.org": "Spamhaus ZEN",
        "bl.spamcop.net": "SpamCop",
        "b.barracudacentral.org": "Barracuda",
        "all.s5h.net": "s5h.net",
        "dnsbl-1.uceprotect.net": "UCEPROTECT L1",
    }
    out = {}
    for z, name in zones.items():
        try:
            res = socket.gethostbyname(f"{rev}.{z}")
            out[name] = f"LISTED -> {res}"
        except socket.gaierror:
            out[name] = "clean"
        except Exception as e:
            out[name] = f"err:{type(e).__name__}"
    return out


def main():
    ep = sys.argv[1] if len(sys.argv) > 1 else "127.0.0.1:54332"
    pw = sync_playwright().start()
    browser = pw.chromium.connect_over_cdp(f"http://{ep}", timeout=60000)
    ctx = browser.contexts[0] if browser.contexts else browser.new_context()
    page = ctx.new_page()
    page.goto("https://ipinfo.io/json", wait_until="domcontentloaded", timeout=45000)

    print("=" * 62)
    print(" IP 纯净度 / 风险画像")
    print("=" * 62)

    # ---- A. 基础归属 ----
    r = js_fetch(page, "https://ipinfo.io/json")
    ipinfo = json.loads(r["text"]) if r.get("ok") else {}
    ip = ipinfo.get("ip", "")
    print(f"\n[A] 出口 IP: {ip}")
    print(f"    PTR     : {ipinfo.get('hostname','-')}")
    print(f"    Org     : {ipinfo.get('org','-')}")
    print(f"    Geo     : {ipinfo.get('city','-')}, {ipinfo.get('region','-')}, {ipinfo.get('country','-')}")
    print(f"    Timezone: {ipinfo.get('timezone','-')}")

    # ---- B. 类型标记 ----
    print("\n[B] 类型标记 (ip-api.com)")
    r = js_fetch(page, "http://ip-api.com/json/%s?fields=status,message,country,city,isp,org,as,asname,reverse,mobile,proxy,hosting" % ip)
    if r.get("ok"):
        try:
            d = json.loads(r["text"])
            print(f"    ISP     : {d.get('isp')}")
            print(f"    ASN     : {d.get('as')}")
            print(f"    reverse : {d.get('reverse')}")
            print(f"    mobile  : {d.get('mobile')}   hosting: {d.get('hosting')}   proxy: {d.get('proxy')}")
            kind = "家庭宽带(住宅)" if not d.get("hosting") and not d.get("proxy") else ("机房/数据中心" if d.get("hosting") else "代理/VPN")
            print(f"    => 判定 : {kind}")
        except Exception as e:
            print("    解析失败", r["text"][:200])
    else:
        print("    FAIL", r.get("err"))

    # ---- C. 风险评分 ----
    print("\n[C] 风险评分")
    r = js_fetch(page, "https://proxycheck.io/v2/%s?vpn=1&asn=1&risk=1&port=1" % ip)
    if r.get("ok"):
        try:
            d = json.loads(r["text"])
            node = d.get(ip, {})
            print(f"    proxycheck: proxy={node.get('proxy')} type={node.get('type')} risk={node.get('risk')} port={node.get('port')}")
        except Exception:
            print("    proxycheck raw:", r["text"][:200])

    r = js_fetch(page, "https://api.ipapi.is/?q=%s" % ip)
    if r.get("ok"):
        try:
            d = json.loads(r["text"])
            print(f"    ipapi.is  : is_datacenter={d.get('is_datacenter')} is_proxy={d.get('is_proxy')} "
                  f"is_vpn={d.get('is_vpn')} is_tor={d.get('is_tor')} is_abuser={d.get('is_abuser')} "
                  f"is_crawler={d.get('is_crawler')} abuse_score={d.get('abuse',{}).get('score') if isinstance(d.get('abuse'),dict) else '-'}")
            print(f"                company={d.get('company',{}).get('name')} asn_type={d.get('asn',{}).get('type')}")
        except Exception:
            print("    ipapi.is raw:", r["text"][:200])

    # ---- D. DNSBL ----
    print("\n[D] 黑名单 (DNSBL)")
    for k, v in dnsbl_lookup(ip).items():
        print(f"    {k:18s}: {v}")

    # ---- E. 稳定性 ----
    print("\n[E] 出口稳定性（3 次采样，间隔 3s）")
    ips = [ip]
    for i in range(2):
        time.sleep(3)
        r = js_fetch(page, "https://api.ipify.org?format=json")
        try:
            ips.append(json.loads(r["text"])["ip"])
        except Exception:
            ips.append("?")
    print("    采样:", " -> ".join(ips))
    print("    结论:", "出口 IP 稳定（同一出口）" if len(set(ips)) == 1 else "出口 IP 发生漂移")

    page.close()
    try:
        browser.close()
    except Exception:
        pass
    pw.stop()


if __name__ == "__main__":
    main()
