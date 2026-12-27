#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
IP 纯净度 / 风险画像检测（在指纹浏览器窗口内发起，确保走同一条代理出口）

用法:
  python bb_ip_purity.py <cdp_http_endpoint>

采集维度:
  A. 出口 IP + 归属（ipinfo）
  B. 类型标记: 家庭宽带 / 机房(hosting) / 代理(proxy) / 移动网络(mobile)
  C. 风险评分: proxycheck.io / ipapi.is / scamalytics
  D. 黑名单: DNSBL（本地解析，不经浏览器）
  E. 稳定性: 连续 3 次取出口 IP，看是否漂移

注意：全部走 HTTPS 接口。旧版用 http://ip-api.com（明文），
      响应可能被出口侧或本地运营商篡改，不能作为判定依据。
"""
import argparse
import json
import os
import re
import socket
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

try:
    from playwright.sync_api import sync_playwright
except ImportError:
    print("缺少 playwright，请先 pip install playwright")
    sys.exit(1)

DNSBL_ZONES = {
    "zen.spamhaus.org": "Spamhaus ZEN",
    "bl.spamcop.net": "SpamCop",
    "b.barracudacentral.org": "Barracuda",
    "all.s5h.net": "s5h.net",
    "dnsbl-1.uceprotect.net": "UCEPROTECT L1",
}

# Spamhaus PBL：家宽动态段命中属正常，不算黑名单污点
SPAMHAUS_PBL = {"127.0.0.3", "127.0.0.4", "127.0.0.10", "127.0.0.11"}


def js_fetch(page, url, timeout=20000):
    """在页面上下文里 fetch（自带窗口的代理与 UA），返回解析后的文本。"""
    script = """
    async (url) => {
      try {
        const r = await fetch(url, {cache:'no-store'});
        const t = await r.text();
        return {ok:true, status:r.status, text:t.slice(0, 8000)};
      } catch(e) { return {ok:false, err:String(e).slice(0,200)}; }
    }"""
    try:
        return page.evaluate(script, url)
    except Exception as e:
        return {"ok": False, "err": str(e)[:200]}


def jget(page, url):
    """fetch + JSON 解析，失败返回 (None, 原因)。"""
    r = js_fetch(page, url)
    if not r.get("ok"):
        return None, r.get("err", "fetch 失败")
    try:
        return json.loads(r["text"]), None
    except json.JSONDecodeError:
        return None, f"非 JSON: {r['text'][:120]}"


def host_json(url, timeout=30):
    """主机侧直连取 JSON（用于不给 CORS 头的接口，如 proxycheck.io）。

    注意：这里查的是「某个 IP 的归属/风险数据」，不是测出口连通性，
    所以不需要走浏览器代理。
    """
    try:
        import bb_common as C
        d, err = C.curl_direct_json(url, timeout=timeout)
        return d, err
    except Exception as e:
        return None, f"{type(e).__name__}: {e}"[:200]


def dnsbl_lookup(ip):
    """本地做 DNSBL 查询（不依赖浏览器）。"""
    if not re.match(r"^\d+\.\d+\.\d+\.\d+$", ip or ""):
        return {}
    rev = ".".join(reversed(ip.split(".")))
    out = {}
    for z, name in DNSBL_ZONES.items():
        try:
            res = socket.gethostbyname(f"{rev}.{z}")
            out[name] = f"LISTED -> {res}" + ("（PBL 家宽段，正常）" if res in SPAMHAUS_PBL else "")
        except socket.gaierror:
            out[name] = "clean"
        except Exception as e:
            out[name] = f"err:{type(e).__name__}"
    return out


def main():
    ap = argparse.ArgumentParser(
        description="IP 纯净度 / 风险画像检测（在 BitBrowser 窗口内发起，确保走同一条代理出口）")
    ap.add_argument("endpoint", nargs="?",
                    help="CDP HTTP 端点，如 127.0.0.1:63197（来自 /browser/open 的 data.http）")
    a = ap.parse_args()
    if not a.endpoint:
        ap.print_help()
        return 1

    ep = a.endpoint.replace("ws://", "http://").replace("wss://", "https://")
    ep = ep.split("/")[0] if "://" in ep else ep
    ep = ep.replace("http://", "").replace("https://", "").strip("/")

    pw = sync_playwright().start()
    page = None
    browser = None
    try:
        browser = pw.chromium.connect_over_cdp(f"http://{ep}", timeout=60000)
        if not browser.contexts:
            print("❌ CDP 连上了但没有 browser context，端点可能给错")
            return 1
        page = browser.contexts[0].new_page()
        # 必须先落到一个真实 https 页面：about:blank 的 origin 是 opaque，
        # 跨域 fetch 会被拦（Chrome 对 opaque origin 的 CORS 处理更严），
        # 下面所有 jget() 都会失败。ipinfo.io 本身就是第一个要查的接口，用它当落脚页。
        try:
            page.goto("https://ipinfo.io/json", wait_until="domcontentloaded", timeout=45000)
        except Exception as e:
            print(f"⚠️ 落脚页加载失败（{str(e)[:120]}），继续尝试直接 fetch")

        print("=" * 62)
        print(" IP 纯净度 / 风险画像")
        print("=" * 62)

        # ---- A. 基础归属 ----
        ipinfo, err = jget(page, "https://ipinfo.io/json")
        if not ipinfo:
            print(f"\n[A] ipinfo 失败: {err}")
            return 1
        ip = (ipinfo.get("ip") or "").split(",")[0].strip()
        print(f"\n[A] 出口 IP: {ip}")
        print(f"    Org     : {ipinfo.get('org', '-')}")
        print(f"    Geo     : {ipinfo.get('city', '-')}, {ipinfo.get('region', '-')}, {ipinfo.get('country', '-')}")
        print(f"    Timezone: {ipinfo.get('timezone', '-')}")
        print("    ⚠️ ipinfo.io 有 CDN 缓存，偶发显示旧出口 IP；"
              "与 bb_audit.py 的 ipify 交叉结果不一致时以 ipify 为准")

        # ---- B. 类型标记 ----
        print("\n[B] 类型标记 (ipapi.is)")
        d, err = jget(page, f"https://api.ipapi.is/?q={ip}")
        if d and isinstance(d, dict):
            asn = d.get("asn")
            # ipapi.is 的 asn 在不同响应形态下可能是 dict，也可能直接是字符串
            if isinstance(asn, dict):
                asn_txt = f"{asn.get('asn', '')} {asn.get('org', '')} (type={asn.get('type', '-')})"
            else:
                asn_txt = str(asn or "-")
            print(f"    ASN     : {asn_txt.strip()}")
            if "docs" in d or d.get("is_datacenter") is None:
                # 未鉴权调用返回精简版，没有判定字段 —— 不能据此得出「是家宽」的结论
                print("    ⚠️ 该响应不含 is_datacenter / is_proxy 判定字段（免费精简版）")
                print("       无法判定机房/代理属性；要看这些标记需 ipapi.is 的 API key。")
                print("       这里只能给出 ASN 组织名，请结合 bb_preflight.py 的出口性质自行判断。")
            else:
                print(f"    datacenter={d.get('is_datacenter')}  proxy={d.get('is_proxy')}  "
                      f"vpn={d.get('is_vpn')}  tor={d.get('is_tor')}")
                print(f"    abuser={d.get('is_abuser')}  crawler={d.get('is_crawler')}")
                if d.get("is_datacenter"):
                    print("    => 判定 : 机房/数据中心 ❌ 住宅属性不成立")
                elif d.get("is_proxy") or d.get("is_vpn"):
                    print("    => 判定 : 被识别为代理/VPN（住宅代理池的共性，风险中等）")
                else:
                    print("    => 判定 : 未见机房/代理标记，倾向家宽 ✅")
        else:
            print(f"    FAIL {err or '响应格式异常'}")

        # ---- C. 风险评分 ----
        print("\n[C] 风险评分")
        # proxycheck.io 不给 CORS 头，浏览器内 fetch 会被拦（Failed to fetch）。
        # 查的是 IP 归属（不是出口连通性），主机侧直连查即可。
        d, err = host_json(f"https://proxycheck.io/v2/{ip}?vpn=1&asn=1&risk=1&port=1")
        if d and isinstance(d, dict):
            node = d.get(ip)
            node = node if isinstance(node, dict) else {}
            if not node:
                print(f"    proxycheck: 无该 IP 的记录（status={d.get('status')}）")
            else:
                print(f"    proxycheck: proxy={node.get('proxy')} type={node.get('type')} "
                      f"risk={node.get('risk')} port={node.get('port')}")
        else:
            print(f"    proxycheck 失败: {err or '响应格式异常'}")

        d, err = jget(page, f"https://api.ipapi.is/?q={ip}")
        if d and isinstance(d, dict):
            abuse = d.get("abuse") if isinstance(d.get("abuse"), dict) else {}
            comp = d.get("company") if isinstance(d.get("company"), dict) else {}
            score = abuse.get("score")
            comp_name = comp.get("name") or d.get("company")
            if not isinstance(comp_name, str):
                comp_name = "-"
            print(f"    ipapi.is  : abuse_score="
                  f"{score if score is not None else '不可用（精简版无此字段）'}  "
                  f"company={comp_name}")
        else:
            print(f"    ipapi.is 失败: {err or '响应格式异常'}")

        # Scamalytics 欺诈分（页面直读，CORS 不允许 fetch）
        try:
            page.goto(f"https://scamalytics.com/ip/{ip}", wait_until="domcontentloaded", timeout=45000)
            page.wait_for_timeout(1800)
            st = page.evaluate("document.body.innerText") or ""
            m = re.search(r"Fraud Score:\s*(\d+)", st)
            risk = re.search(r"(Low|Medium|High)\s*Risk", st, re.I)
            if m:
                print(f"    scamalytics: Fraud Score = {m.group(1)}/100 | "
                      f"风险等级 = {risk.group(0) if risk else '-'}")
            else:
                print("    scamalytics: 未取到分数（页面改版或被拦截）")
        except Exception as e:
            print(f"    scamalytics 失败: {str(e)[:120]}")

        # ---- D. DNSBL ----
        print("\n[D] 黑名单 (DNSBL，本地解析)")
        bl = dnsbl_lookup(ip)
        if not bl:
            print("    跳过（IP 格式异常）")
        for k, v in bl.items():
            print(f"    {k:18s}: {v}")

        # ---- E. 稳定性 ----
        print("\n[E] 出口稳定性（3 次采样，间隔 3s）")
        ips = [ip]
        for _ in range(2):
            time.sleep(3)
            d, _e = jget(page, "https://api.ipify.org?format=json")
            ips.append((d or {}).get("ip", "?"))
        print("    采样:", " -> ".join(ips))
        print("    结论:", "出口 IP 稳定（同一出口）" if len(set(ips)) == 1 else "出口 IP 发生漂移")
        return 0
    finally:
        try:
            if page is not None:
                page.close()
        except Exception:
            pass
        try:
            if browser is not None:
                browser.close()
        except Exception:
            pass
        try:
            pw.stop()
        except Exception:
            pass


if __name__ == "__main__":
    sys.exit(main())
