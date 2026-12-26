#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
BitBrowser 指纹浏览器 + URnetwork 住宅代理 环境配置工具

架构:
  指纹层  BitBrowser   —— Canvas/WebGL/Audio/字体 全维度伪造, 一环境一指纹一 cookie
  出口层  URnetwork    —— 托管 SOCKS5/HTTPS 代理, 可指定国家城市, UR Pro 可限定住宅出口
  桥接层  本脚本        —— 把会变的出口 IP 变成固定代理配置, 写入 BitBrowser 窗口

用法:
  python bb_env.py check                            检查 BitBrowser API 是否可用
  python bb_env.py list                             列出已有窗口
  python bb_env.py create --proxy "<url>" --name 名  新建窗口并绑定代理
  python bb_env.py update --id <窗口ID> --proxy "<url>"  给已有窗口换代理
  python bb_env.py probe  --proxy "<url>"           直接验证代理出口 IP
  python bb_env.py detect --id <窗口ID>             启动窗口并检测指纹泄漏
"""

import argparse
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

BB_API = os.environ.get("BITBROWSER_API", "http://127.0.0.1:54345")
BB_TOKEN = os.environ.get("BITBROWSER_TOKEN", "")
IP_CHECK = "https://api.bringyour.com/my-ip-info"
IP_FALLBACK = "https://ipinfo.io/json"

# BitBrowser 本地 API 必须绕过系统代理(v2rayN 等), 否则会被劫持
_NO_PROXY = urllib.request.build_opener(urllib.request.ProxyHandler({}))


# ------------------------------------------------------------------ 代理解析
def parse_proxy(url: str) -> dict:
    """URnetwork 代理 URL -> BitBrowser 代理字段。

    HTTPS: https://<token>.<host>:<port>        (所有套餐)
    SOCKS5: socks5h://<token>:x@<host>:<port>   (UR Pro)
    """
    url = (url or "").strip()
    if not url:
        raise ValueError("代理 URL 为空")

    if url.startswith(("socks5h://", "socks5://")):
        p = urllib.parse.urlsplit(url)
        token = urllib.parse.unquote(p.username or "")
        pwd = urllib.parse.unquote(p.password or "")
        if not token:
            raise ValueError("SOCKS5 URL 缺少令牌, 格式: socks5h://<token>:x@<host>:<port>")
        return {"proxyType": "socks5", "host": p.hostname or "", "port": int(p.port or 0),
                "proxyUserName": token, "proxyPassword": pwd or "x"}

    if url.startswith(("https://", "http://")):
        p = urllib.parse.urlsplit(url)
        host = p.hostname or ""
        token = host.split(".")[0]
        if len(token) < 8:
            raise ValueError("HTTPS URL 主机名首段不像令牌, 格式: https://<token>.<host>:<port>")
        # BitBrowser 支持 https 类型; 令牌在主机名里, 无需用户名密码
        return {"proxyType": "https", "host": host, "port": int(p.port or 443),
                "proxyUserName": "", "proxyPassword": ""}

    raise ValueError(f"不支持的协议: {url[:24]}")


def mask(url: str) -> str:
    if url.startswith("socks5"):
        return re.sub(r"//([^:]+):", "//***:", url)
    return re.sub(r"//([^.]{4})[^.]*\.", r"//\1***.", url)


# ------------------------------------------------------------------ BitBrowser API
def bb_call(path: str, payload=None, timeout=30) -> dict:
    url = f"{BB_API}{path}"
    headers = {"Content-Type": "application/json"}
    if BB_TOKEN:
        headers["x-api-key"] = BB_TOKEN
    body = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(url, data=body, headers=headers,
                                 method="POST" if body else "GET")
    try:
        with _NO_PROXY.open(req, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8", "replace"))
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", "replace")[:300]
        raise RuntimeError(f"HTTP {e.code}: {detail}") from e
    except urllib.error.URLError as e:
        raise RuntimeError(
            f"连不上 BitBrowser Local API ({BB_API})。请确认:\n"
            f"  1) 客户端已启动(窗口标题 BitBrowser | Antidetect Browser)\n"
            f"  2) 系统设置 -> Local API 已开启\n"
            f"  原始错误: {e.reason}") from e


def check_api() -> dict:
    try:
        data = bb_call("/browser/list", {"page": 0, "pageSize": 1})
        if not data.get("success"):
            return {"ok": False, "error": data.get("msg", "未知错误"), "hint": "需要在客户端登录并开启 Local API 鉴权"}
        return {"ok": True, "count": (data.get("data") or {}).get("totalNum", 0)}
    except Exception as e:
        return {"ok": False, "error": str(e)}


# ------------------------------------------------------------------ 代理探测
def probe_proxy(info: dict) -> dict:
    """经代理查出口 IP(urllib 对 https 代理支持有限, 主要用 SOCKS5/直连验证)。"""
    out = {"ok": False}
    host, port = info["host"], info["port"]
    if info["proxyType"] == "socks5":
        u = urllib.parse.quote(info["proxyUserName"], safe="")
        p = urllib.parse.quote(info["proxyPassword"], safe="")
        proxy_url = f"socks5h://{u}:{p}@{host}:{port}"
        opener = urllib.request.build_opener(
            urllib.request.ProxyHandler({"http": proxy_url, "https": proxy_url}))
    else:
        out["error"] = "HTTPS 代理无法用 urllib 直接验证, 请在 BitBrowser 窗口内检测"
        return out

    for url, tag in ((IP_CHECK, "bringyour"), (IP_FALLBACK, "ipinfo")):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "bb-env/1.0"})
            with opener.open(req, timeout=40) as r:
                d = json.loads(r.read().decode("utf-8", "replace"))
            info_block = d.get("info") or d
            loc = info_block.get("location") or {}
            out.update({"ok": True, "ip": info_block.get("ip", ""),
                        "country": loc.get("country_name") or info_block.get("country", ""),
                        "city": loc.get("city") or info_block.get("city", ""),
                        "network": loc.get("network_name") or info_block.get("org", ""),
                        "source": tag})
            return out
        except Exception as e:
            out["error"] = f"{type(e).__name__}: {e}"
    return out


# ------------------------------------------------------------------ 窗口载荷
def window_payload(info: dict, name: str, remark: str, win_id: str = "") -> dict:
    p = {
        "name": name,
        "remark": remark,
        "proxyMethod": 2,  # 2 = 自定义代理
        "proxyType": info["proxyType"],
        "host": info["host"],
        "port": info["port"],
        "proxyUserName": info.get("proxyUserName", ""),
        "proxyPassword": info.get("proxyPassword", ""),
        "ipCheckService": "ip-api",
        # 空对象 -> BitBrowser 自动生成一套完整且自洽的随机指纹
        "browserFingerPrint": {},
        # 让时区/语言跟随代理 IP 所在地区, 避免 UA 与 IP 不一致被识破
        "isIpCreateTimeZone": True,
        "isIpCreateLanguage": True,
        "isIpCreateDisplayLanguage": True,
        "isIpCreatePosition": True,
        "isIpCreateAccuracy": True,
        "isIpCreateWebRTC": 1,  # 1 = 替换 WebRTC 出口为代理 IP
        "isIpCreateCanvas": 1,
        "isIpCreateWebGL": 1,
        "isIpCreateAudio": 1,
        "isIpCreateFont": 1,
    }
    if win_id:
        p["id"] = win_id
    return p


# ------------------------------------------------------------------ CLI
def cmd_check(_):
    r = check_api()
    if r["ok"]:
        print(f"✅ BitBrowser Local API 可用 ({BB_API}), 已有窗口 {r['count']} 个")
        return 0
    print(f"❌ API 不可用: {r.get('error')}")
    if r.get("hint"):
        print(f"   {r['hint']}")
    return 1


def cmd_list(_):
    try:
        d = bb_call("/browser/list", {"page": 0, "pageSize": 100})
    except Exception as e:
        print(f"❌ {e}")
        return 1
    if not d.get("success"):
        print(f"❌ {d.get('msg')}")
        return 1
    rows = (d.get("data") or {}).get("list") or []
    if not rows:
        print("(还没有浏览器窗口)")
        return 0
    print(f"{'窗口ID':<34} {'名称':<20} {'代理':<26} {'出口IP'}")
    for r in rows:
        px = f"{r.get('proxyType','-')}://{r.get('host','')}:{r.get('port','')}"
        print(f"{r.get('id',''):<34} {str(r.get('name',''))[:18]:<20} {px[:24]:<26} {r.get('lastIp','-')}")
    return 0


def cmd_create(a):
    info = parse_proxy(a.proxy)
    name = a.name or f"UR-{info['proxyType'].upper()}-{info['host'].split('.')[0][:6]}"
    print(f"[1/3] 代理: {info['proxyType']}://{info['host']}:{info['port']}  ({mask(a.proxy)})")

    print("[2/3] 验证出口 ...")
    pr = probe_proxy(info)
    remark = f"URnetwork {info['proxyType']} | {mask(a.proxy)}"
    if pr["ok"]:
        print(f"      ✅ 出口 {pr['ip']}  {pr['country']} {pr['city']}  {pr.get('network') or ''}")
        remark += f" | 出口 {pr['ip']}"
    else:
        print(f"      ⚠️ {pr.get('error')} (继续创建)")

    print("[3/3] 写入 BitBrowser ...")
    try:
        d = bb_call("/browser/update", window_payload(info, name, remark))
    except Exception as e:
        print(f"      ❌ {e}")
        return 1
    if not d.get("success"):
        print(f"      ❌ {d.get('msg')}")
        return 1
    wid = (d.get("data") or {}).get("id", "")
    print(f"      ✅ 窗口已创建: {name}")
    print(f"      窗口ID: {wid}")
    return 0


def cmd_update(a):
    info = parse_proxy(a.proxy)
    payload = {"ids": [a.id], "proxyMethod": 2, "proxyType": info["proxyType"],
               "host": info["host"], "port": info["port"],
               "proxyUserName": info.get("proxyUserName", ""),
               "proxyPassword": info.get("proxyPassword", "")}
    try:
        d = bb_call("/browser/proxy/update", payload)
    except Exception as e:
        print(f"❌ {e}")
        return 1
    print(("✅ 代理已更新" if d.get("success") else f"❌ {d.get('msg')}"))
    return 0 if d.get("success") else 1


def cmd_probe(a):
    info = parse_proxy(a.proxy)
    print(f"代理: {info['proxyType']}://{info['host']}:{info['port']}")
    r = probe_proxy(info)
    if r["ok"]:
        print(f"✅ 出口 IP: {r['ip']}")
        print(f"   地区: {r['country']} {r['city']}")
        print(f"   网络: {r.get('network') or '-'}")
        return 0
    print(f"❌ {r.get('error')}")
    return 1


def cmd_detect(a):
    """启动窗口, 在页面内检测 WebRTC 泄漏与出口 IP 一致性。"""
    try:
        d = bb_call("/browser/open", {"id": a.id})
    except Exception as e:
        print(f"❌ {e}")
        return 1
    if not d.get("success"):
        print(f"❌ 打开失败: {d.get('msg')}")
        return 1
    ws_url = (d.get("data") or {}).get("ws", "")
    print(f"✅ 窗口已启动")
    print(f"   CDP: {ws_url}")
    print("   请在窗口内打开 https://browserleaks.com/webrtc 与 https://ipinfo.io 人工核对:")
    print("   · WebRTC 显示的 IP 必须等于代理出口 IP")
    print("   · 时区/语言必须与出口地区一致")
    return 0


def main():
    ap = argparse.ArgumentParser(description="BitBrowser + URnetwork 环境配置")
    sub = ap.add_subparsers(dest="cmd", required=True)

    sub.add_parser("check").set_defaults(func=cmd_check)
    sub.add_parser("list").set_defaults(func=cmd_list)

    c = sub.add_parser("create")
    c.add_argument("--proxy", required=True)
    c.add_argument("--name", default="")
    c.set_defaults(func=cmd_create)

    u = sub.add_parser("update")
    u.add_argument("--id", required=True)
    u.add_argument("--proxy", required=True)
    u.set_defaults(func=cmd_update)

    p = sub.add_parser("probe")
    p.add_argument("--proxy", required=True)
    p.set_defaults(func=cmd_probe)

    dt = sub.add_parser("detect")
    dt.add_argument("--id", required=True)
    dt.set_defaults(func=cmd_detect)

    args = ap.parse_args()
    sys.exit(args.func(args))


if __name__ == "__main__":
    main()
