#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
URnetwork 代理 -> 比特浏览器(BitBrowser) 配置工具

支持两种 URnetwork 托管代理:
  - HTTPS 代理(所有套餐): https://<token>.<host>:<port>
  - SOCKS5 代理(UR Pro):   socks5h://<token>:x@<host>:<port>

用法:
  python ur_bitbrowser.py probe  --proxy "<url>"            验证代理连通性与出口 IP
  python ur_bitbrowser.py apply  --proxy "<url>" [--name 名称] [--browser-id ID]
  python ur_bitbrowser.py list                             列出已有 BitBrowser 窗口
  python ur_bitbrowser.py check                            检查 BitBrowser Local API 是否可用
"""

import argparse
import json
import os
import re
import sys
import urllib.parse
import urllib.request

BITBROWSER_API = os.environ.get("BITBROWSER_API", "http://127.0.0.1:54345")
BITBROWSER_TOKEN = os.environ.get("BITBROWSER_TOKEN", "")
IP_CHECK_URL = "https://api.bringyour.com/my-ip-info"
FALLBACK_IP_URL = "https://ipinfo.io/json"

# 本地 API 必须绕过系统代理(v2rayN 等),否则会被劫持到 10808
_NO_PROXY_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


# ---------------------------------------------------------------- 代理 URL 解析
def parse_proxy_url(url: str) -> dict:
    """把 URnetwork 代理 URL 解析成 BitBrowser 需要的字段。

    返回 dict, 键: proxyType / host / port / proxyUserName / proxyPassword
    """
    url = url.strip()
    if not url:
        raise ValueError("代理 URL 为空")

    if url.startswith("socks5h://") or url.startswith("socks5://"):
        parsed = urllib.parse.urlsplit(url)
        token = urllib.parse.unquote(parsed.username or "")
        password = urllib.parse.unquote(parsed.password or "")
        if not token:
            raise ValueError("SOCKS5 URL 缺少令牌用户名, 格式应为 socks5h://<token>:x@<host>:<port>")
        return {
            "proxyType": "socks5",
            "host": parsed.hostname or "",
            "port": int(parsed.port or 0),
            "proxyUserName": token,
            # URnetwork 不校验密码, 但部分客户端必须同时提供才发送用户名
            "proxyPassword": password or "x",
        }

    if url.startswith("https://") or url.startswith("http://"):
        parsed = urllib.parse.urlsplit(url)
        host = parsed.hostname or ""
        port = int(parsed.port or 443)
        # URnetwork HTTPS 代理: 令牌是主机名的第一段
        token = host.split(".")[0]
        if not token or len(token) < 8:
            raise ValueError(
                "HTTPS URL 的主机名首段不像令牌。正确格式: https://<token>.<host>:<port>"
            )
        return {
            "proxyType": "https",
            "host": host,
            "port": port,
            "proxyUserName": "",
            "proxyPassword": "",
        }

    raise ValueError(f"不认识的代理协议: {url[:20]}...")


def build_proxy_handler(info: dict):
    """为 urllib 构造带认证的代理 handler, 用于 probe。"""
    proxy_type = info["proxyType"]
    host, port = info["host"], info["port"]
    if proxy_type == "socks5":
        user = urllib.parse.quote(info["proxyUserName"], safe="")
        pwd = urllib.parse.quote(info["proxyPassword"], safe="")
        proxy_url = f"socks5h://{user}:{pwd}@{host}:{port}"
    else:
        proxy_url = f"https://{host}:{port}"
    return urllib.request.ProxyHandler({"http": proxy_url, "https": proxy_url})


# ---------------------------------------------------------------- 代理探测
def probe_proxy(info: dict) -> dict:
    """走代理请求 IP 检测接口, 返回出口 IP 与归属信息。"""
    opener = urllib.request.build_opener(build_proxy_handler(info))
    result = {"ok": False}

    try:
        req = urllib.request.Request(IP_CHECK_URL, headers={"User-Agent": "ur-bitbrowser/1.0"})
        with opener.open(req, timeout=40) as resp:
            data = json.loads(resp.read().decode("utf-8", "replace"))
        result.update({"ok": True, "raw": data})
        info_block = data.get("info") or data
        result["ip"] = info_block.get("ip") or info_block.get("client_ip") or ""
        loc = info_block.get("location") or {}
        result["country"] = loc.get("country_name") or loc.get("country") or info_block.get("country") or ""
        result["city"] = loc.get("city") or info_block.get("city") or ""
        result["network"] = loc.get("network_name") or ""
        result["source"] = IP_CHECK_URL
    except Exception as exc:  # 主接口失败时回落到 ipinfo
        result["error"] = f"{type(exc).__name__}: {exc}"
        try:
            req = urllib.request.Request(FALLBACK_IP_URL, headers={"User-Agent": "ur-bitbrowser/1.0"})
            with opener.open(req, timeout=40) as resp:
                data = json.loads(resp.read().decode("utf-8", "replace"))
            result.update(
                {
                    "ok": True,
                    "ip": data.get("ip", ""),
                    "country": data.get("country", ""),
                    "city": data.get("city", ""),
                    "network": data.get("org", ""),
                    "source": FALLBACK_IP_URL,
                }
            )
        except Exception as exc2:
            result["error"] = f"{result['error']} | fallback {type(exc2).__name__}: {exc2}"
    return result


# ---------------------------------------------------------------- BitBrowser API
def bitbrowser_call(path: str, payload=None, timeout=30) -> dict:
    url = f"{BITBROWSER_API}{path}"
    headers = {"Content-Type": "application/json"}
    if BITBROWSER_TOKEN:
        headers["x-api-key"] = BITBROWSER_TOKEN
    body = None if payload is None else json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=body, headers=headers, method="POST" if body else "GET")
    try:
        with _NO_PROXY_OPENER.open(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8", "replace"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")[:400]
        raise RuntimeError(f"BitBrowser API HTTP {exc.code}: {detail}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(
            f"连不上 BitBrowser Local API ({BITBROWSER_API})。"
            f"请确认客户端已启动、且系统设置->Local API 已开启。原始错误: {exc.reason}"
        ) from exc


def check_bitbrowser() -> dict:
    for path in ("/browser/list", "/health"):
        try:
            data = bitbrowser_call(path, {"page": 0, "pageSize": 1} if path == "/browser/list" else None)
            return {"ok": True, "endpoint": path, "sample": data}
        except Exception as exc:
            last = str(exc)
    return {"ok": False, "error": last}


def build_window_payload(info: dict, name: str, remark: str, existing_id: str = "") -> dict:
    payload = {
        "name": name,
        "remark": remark,
        "proxyMethod": 2,  # 2 = 自定义代理
        "proxyType": info["proxyType"],
        "host": info["host"],
        "port": info["port"],
        "proxyUserName": info.get("proxyUserName", ""),
        "proxyPassword": info.get("proxyPassword", ""),
        "ipCheckService": "ip-api",
        "browserFingerPrint": {},
    }
    if existing_id:
        payload["id"] = existing_id
    return payload


# ---------------------------------------------------------------- CLI
def mask_url(url: str) -> str:
    """日志里隐藏令牌。"""
    if url.startswith("socks5"):
        return re.sub(r"//([^:]+):", "//***:", url)
    return re.sub(r"//([^.]{4})[^.]*\.", r"//\1***.", url)


def cmd_probe(args):
    info = parse_proxy_url(args.proxy)
    print(f"[1/2] 解析代理: type={info['proxyType']} host={info['host']} port={info['port']}")
    print(f"      来源: {mask_url(args.proxy)}")
    print("[2/2] 正在通过代理检测出口 IP ...")
    result = probe_proxy(info)
    if result["ok"]:
        print(f"      ✅ 出口 IP: {result.get('ip')}")
        print(f"      地区: {result.get('country')} {result.get('city')}  网络: {result.get('network') or '-'}")
        print(f"      数据来源: {result.get('source')}")
        return 0
    print(f"      ❌ 探测失败: {result.get('error')}")
    return 1


def cmd_check(_args):
    result = check_bitbrowser()
    if result["ok"]:
        print(f"✅ BitBrowser Local API 可用: {BITBROWSER_API}{result['endpoint']}")
        return 0
    print(f"❌ BitBrowser Local API 不可用: {result['error']}")
    return 1


def cmd_list(_args):
    data = bitbrowser_call("/browser/list", {"page": 0, "pageSize": 100})
    rows = (data.get("data") or {}).get("list") or []
    if not rows:
        print("(没有浏览器窗口)")
        return 0
    print(f"{'ID':<34} {'名称':<24} {'代理':<30} {'出口IP'}")
    for row in rows:
        proxy = f"{row.get('proxyType','-')}://{row.get('host','')}:{row.get('port','')}"
        print(f"{row.get('id',''):<34} {str(row.get('name',''))[:22]:<24} {proxy[:28]:<30} {row.get('lastIp','-')}")
    return 0


def cmd_apply(args):
    info = parse_proxy_url(args.proxy)
    name = args.name or f"UR-{info['proxyType'].upper()}-{info['host'].split('.')[0][:8]}"
    remark = f"URnetwork {info['proxyType']} 代理 | {mask_url(args.proxy)}"

    print(f"[1/3] 解析代理: {info['proxyType']}://{info['host']}:{info['port']}")

    print("[2/3] 验证出口 IP ...")
    probe = probe_proxy(info)
    if probe["ok"]:
        print(f"      ✅ 出口 {probe.get('ip')} ({probe.get('country')} {probe.get('city')})")
        remark += f" | 出口 {probe.get('ip')}"
    else:
        print(f"      ⚠️ 探测失败(继续配置): {probe.get('error')}")

    print("[3/3] 写入 BitBrowser ...")
    payload = build_window_payload_for_apply(info, name, remark, args.browser_id)
    data = bitbrowser_call("/browser/update", payload)
    if not data.get("success"):
        print(f"      ❌ 失败: {data}")
        return 1
    win_id = (data.get("data") or {}).get("id", "")
    print(f"      ✅ 窗口已保存: {name}")
    print(f"      ID: {win_id}")
    return 0


def build_window_payload_for_apply(info, name, remark, existing_id):
    return build_window_payload(info, name, remark, existing_id or "")


def main():
    parser = argparse.ArgumentParser(description="URnetwork 代理 -> 比特浏览器配置工具")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_probe = sub.add_parser("probe", help="验证代理连通性与出口 IP")
    p_probe.add_argument("--proxy", required=True)
    p_probe.set_defaults(func=cmd_probe)

    p_apply = sub.add_parser("apply", help="把代理写入比特浏览器窗口")
    p_apply.add_argument("--proxy", required=True)
    p_apply.add_argument("--name", default="")
    p_apply.add_argument("--browser-id", default="", help="已有窗口 ID, 不传则新建")
    p_apply.set_defaults(func=cmd_apply)

    p_check = sub.add_parser("check", help="检查 BitBrowser Local API")
    p_check.set_defaults(func=cmd_check)

    p_list = sub.add_parser("list", help="列出浏览器窗口")
    p_list.set_defaults(func=cmd_list)

    args = parser.parse_args()
    sys.exit(args.func(args))


if __name__ == "__main__":
    main()
