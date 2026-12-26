#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
bitbrowser-fingerprint-setup 环境预检（给「别的 Agent / 别的机器」用）

目的：在动手之前先判断「这台机器现在能不能跑通这套流程」，把卡点直接说清楚，
      不要在不满足条件的机器上硬跑、更不要伪造一个代理出来。

用法:
  python bb_preflight.py                              # 只查本机环境
  python bb_preflight.py --proxy "<https://token.host:port>"   # 顺带测这条代理出口
  python bb_preflight.py --window <窗口ID>             # 用已有窗口里保存的代理来测
  python bb_preflight.py --proxy "<url>" --json        # 机器可读输出

退出码: 0=READY(可继续)  1=NEED_SETUP(缺组件/需修复)  2=BLOCKED(拿不到可用代理, 必须停下问用户)
"""
import sys, os, json, re, argparse, subprocess, importlib.util, urllib.parse

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

CLOUD_HINTS = (
    "amazon", "aws", "google", "microsoft", "azure", "oracle", "alibaba", "aliyun", "tencent",
    "digitalocean", "linode", "vultr", "hetzner", "ovh", "contabo", "cloudflare", "fastly",
    "akamai", "scaleway", "upcloud", "leaseweb", "choopa", "m247", "datacamp", "cdn77",
    "hosting", "datacenter", "data center", "server", "vps", "cloud", "colocation",
)


def has(mod):
    return importlib.util.find_spec(mod) is not None


def curl_json(proxy, url, timeout=35):
    """用 curl.exe 走代理取 JSON（urllib 对 https 代理支持差）。"""
    curl = "curl.exe" if os.name == "nt" else "curl"
    cmd = [curl, "-s", "-x", proxy, "--max-time", str(timeout),
           "-A", "bb-preflight/1.0", url]
    try:
        r = subprocess.run(cmd, capture_output=True, timeout=timeout + 10)
        txt = r.stdout.decode("utf-8", "replace").strip()
        if not txt:
            err = r.stderr.decode("utf-8", "replace").strip()[:200]
            return None, f"空响应 (curl rc={r.returncode}) {err}"
        return json.loads(txt), None
    except Exception as e:
        return None, f"{type(e).__name__}: {str(e)[:160]}"


def parse_proxy(url):
    """https://<token>.<host>:<port> 或 socks5h://<user>:<pass>@<host>:<port>"""
    u = urllib.parse.urlparse(url)
    if u.scheme in ("http", "https"):
        return {"type": "https", "host": u.hostname, "port": u.port or 443}
    if u.scheme.startswith("socks"):
        return {"type": "socks5", "host": u.hostname, "port": u.port or 1080}
    return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--proxy", default="")
    ap.add_argument("--window", default="")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()

    rows = []   # (level, item, detail, hint)
    def add(level, item, detail, hint=""):
        rows.append({"level": level, "item": item, "detail": detail, "hint": hint})

    # ---------- 1. Python 依赖 ----------
    for mod, need in (("playwright", "审计/字体测试需要"), ("py7zr", "内核下载解压需要")):
        if has(mod):
            add("PASS", f"python 模块 {mod}", "已安装")
        else:
            add("WARN", f"python 模块 {mod}", "未安装",
                f"pip install {mod}  # {need}")

    # ---------- 2. BitBrowser 客户端 + Local API ----------
    try:
        import bb_env
        api = bb_env.check_api()
    except Exception as e:
        api = {"ok": False, "error": str(e)[:200]}
    if api.get("ok"):
        add("PASS", "BitBrowser Local API", f"可用，已有窗口 {api.get('count', 0)} 个")
    else:
        add("FAIL", "BitBrowser Local API", str(api.get("error", ""))[:160],
            "需本机已装 BitBrowser 并登录；客户端「系统设置 → Local API」开启；"
            "GUI 要用 explorer.exe 启动（直接启动会静默退出）")

    # ---------- 3. 内核就绪 ----------
    try:
        import bb_core
        bb_core.status()
        add("PASS", "Chrome 内核", "见上方 bb_core.status 输出")
    except Exception as e:
        add("WARN", "Chrome 内核", f"检查失败: {str(e)[:120]}",
            "python scripts/bb_core.py status；若为空表/层级错位 → bb_core.py fetch <ver> + layout + register")

    # ---------- 4. 代理出口 ----------
    proxy_url = a.proxy.strip()
    if not proxy_url and a.window:
        try:
            import bb_env
            d = bb_env.bb_call("/browser/detail", {"id": a.window}).get("data") or {}
            if d.get("host"):
                if d.get("proxyType") == "https":
                    proxy_url = f"https://{d['host']}:{d.get('port', 443)}"
                else:
                    u = urllib.parse.quote(d.get("proxyUserName", "") or "")
                    p = urllib.parse.quote(d.get("proxyPassword", "") or "")
                    proxy_url = f"{d.get('proxyType')}://{u}:{p}@{d['host']}:{d.get('port', 1080)}"
        except Exception as e:
            add("WARN", "读取窗口代理", str(e)[:120])

    verdict = "READY"
    if not proxy_url:
        verdict = "BLOCKED"
        add("FAIL", "代理出口", "未提供代理",
            "必须由用户提供一条可用代理 URL（URnetwork 托管代理 或 其它住宅/商业代理）；"
            "不要自行猜测令牌、不要用公共免费代理、不要直连本机网络")
    else:
        p = parse_proxy(proxy_url)
        if not p:
            verdict = "BLOCKED"
            add("FAIL", "代理 URL 格式", "无法解析",
                "应为 https://<token>.<host>:<port>（URnetwork 托管代理）或 socks5h://user:pass@host:port")
        else:
            masked = f"{p['type']}://{p['host'][:18]}…:{p['port']}"
            d1, e1 = curl_json(proxy_url, "https://ipinfo.io/json")
            if e1:
                verdict = "BLOCKED"
                add("FAIL", "代理连通性", f"{masked} → {e1}",
                    "代理不可用：令牌失效/流量用尽/本机网络或防火墙拦截。换一条代理或让用户重新在 ur.io/app/proxies 取 URL")
            else:
                ip = d1.get("ip", "")
                org = d1.get("org", "")
                cc = d1.get("country", "")
                add("PASS", "代理连通性", f"{masked} → 出口 {ip} ({cc}) {org}")
                low = org.lower()
                if any(k in low for k in CLOUD_HINTS):
                    add("WARN", "出口性质", f"疑似机房/云厂商: {org}",
                        "住宅伪装效果会打折；URnetwork 免费档出口不保证住宅，可多试几次或换代理")
                else:
                    add("PASS", "出口性质", f"非典型机房 ASN: {org}（建议再跑 bb_ip_purity.py 看风险分）")

    # ---------- 输出 ----------
    order = {"PASS": 0, "WARN": 1, "FAIL": 2}
    worst = max([order[r["level"]] for r in rows], default=0)
    if worst == 2 and verdict == "READY":
        verdict = "NEED_SETUP"

    if a.json:
        print(json.dumps({"verdict": verdict, "rows": rows}, ensure_ascii=False, indent=1))
    else:
        print("=" * 66)
        print(" bitbrowser-fingerprint-setup 预检")
        print("=" * 66)
        for r in rows:
            print(f"[{r['level']:4s}] {r['item']:22s} {r['detail']}")
            if r["hint"] and r["level"] != "PASS":
                print(f"        ↳ {r['hint']}")
        print("-" * 66)
        if verdict == "READY":
            print(" 结论: READY —— 环境满足，可继续按 SKILL.md 第 3 步往下做")
        elif verdict == "NEED_SETUP":
            print(" 结论: NEED_SETUP —— 先修上面 FAIL/WARN 项，再继续")
        else:
            print(" 结论: BLOCKED —— 拿不到可用代理，必须停下来向用户要代理 URL，不要硬跑")
        print("=" * 66)
    return {"READY": 0, "NEED_SETUP": 1, "BLOCKED": 2}[verdict]


if __name__ == "__main__":
    sys.exit(main())
