#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
URnetwork / 住宅代理 -> 比特浏览器(BitBrowser) 简版配置工具

与 bb_env.py 的关系：
  本脚本是「只换代理、不管指纹」的轻量版，适合批量给已有窗口换出口。
  要建带自洽指纹的新窗口、要锁时区语言，请用 bb_env.py（本脚本不会写指纹）。

用法:
  python ur_bitbrowser.py probe  --proxy "<url>"                   验证代理连通性与出口 IP
  python ur_bitbrowser.py apply  --proxy "<url>" [--browser-id ID]  写入代理（不给 ID 则新建）
  python ur_bitbrowser.py list                                     列出已有 BitBrowser 窗口
  python ur_bitbrowser.py check                                    检查 BitBrowser Local API

支持的代理格式:
  https://<token>.<host>:<port>          URnetwork 托管代理（令牌在主机名首段）
  socks5h://<user>:<pass>@<host>:<port>  SOCKS5（UR Pro / 其它）
  https://user:pass@host:port            普通商业住宅代理
"""
import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import bb_common as C


def build_payload(info, name, remark, existing_id=""):
    """⚠️ 新建走 /browser/add，改已有走 /browser/proxy/update。

    旧版一律调 /browser/update（全量），既会静默丢弃 browserFingerPrint，
    又要求传全量字段，是「改不动指纹」这个坑的直接来源。
    """
    if existing_id:
        return "/browser/proxy/update", {
            "ids": [existing_id], "proxyMethod": 2,
            "proxyType": info["proxyType"], "host": info["host"], "port": info["port"],
            "proxyUserName": info.get("proxyUserName", ""),
            "proxyPassword": info.get("proxyPassword", ""),
        }
    return "/browser/add", {
        "name": name, "remark": remark, "proxyMethod": 2,
        "proxyType": info["proxyType"], "host": info["host"], "port": info["port"],
        "proxyUserName": info.get("proxyUserName", ""),
        "proxyPassword": info.get("proxyPassword", ""),
        "ipCheckService": "ip-api",
        # 注意：这里只给安全 webRTC，设备级指纹请用 bb_env.py create
        "browserFingerPrint": {"webRTC": "3", "fontType": "1"},
    }


def cmd_probe(a):
    info = C.parse_proxy(a.proxy)
    print(f"[1/2] 解析代理: type={info['proxyType']} host={info['host']} port={info['port']}")
    print(f"      来源: {C.mask_url(a.proxy)}")
    print("[2/2] 正在通过代理检测出口 IP ...")
    r = C.probe_proxy(C.proxy_to_url(info))
    if not r["ok"]:
        print(f"      ❌ 探测失败: {r.get('error')}")
        return 1
    print(f"      ✅ 出口 IP: {r['ip']}")
    print(f"      地区: {r['country']} {r['city']}  网络: {r.get('org') or '-'}")
    print(f"      时区: {r.get('timezone') or '-'}")
    if C.is_cloud_org(r.get("org", "")):
        print("      ⚠️ 疑似机房/云厂商出口 → 住宅属性不成立")
    return 0


def cmd_check(_a):
    r = C.check_api()
    if r["ok"]:
        print(f"✅ BitBrowser Local API 可用: {C.BB_API}（窗口 {r['count']} 个）")
        return 0
    print(f"❌ BitBrowser Local API 不可用: {r['error']}")
    return 1


def cmd_list(_a):
    try:
        data = C.bb_call("/browser/list", {"page": 0, "pageSize": 100})
    except Exception as e:
        print(f"❌ {e}")
        return 1
    rows = (data.get("data") or {}).get("list") or []
    if not rows:
        print("(没有浏览器窗口)")
        return 0
    print(f"{'ID':<34} {'名称':<24} {'代理':<30} {'出口IP'}")
    for row in rows:
        proxy = f"{row.get('proxyType', '-')}://{row.get('host', '')}:{row.get('port', '')}"
        print(f"{row.get('id', ''):<34} {str(row.get('name', ''))[:22]:<24} "
              f"{proxy[:28]:<30} {row.get('lastIp') or '-'}")
    return 0


def cmd_apply(a):
    info = C.parse_proxy(a.proxy)
    name = a.name or f"{info['proxyType'].upper()}-{info['host'].split('.')[0][:8]}"
    remark = f"{info['proxyType']} 代理 | {C.mask_url(a.proxy)}"

    print(f"[1/3] 解析代理: {info['proxyType']}://{info['host']}:{info['port']}")

    print("[2/3] 验证出口 IP ...")
    pr = C.probe_proxy(C.proxy_to_url(info))
    if pr["ok"]:
        print(f"      ✅ 出口 {pr['ip']} ({pr.get('country')} {pr.get('city')})")
        remark += f" | 出口 {pr['ip']}"
    else:
        print(f"      ⚠️ 探测失败: {pr.get('error')}")
        if not a.force:
            print("      ✋ 已中止（加 --force 可强行写入，但该代理未经验证）")
            return 2

    path, payload = build_payload(info, name, remark, a.browser_id)
    print(f"[3/3] 写入 BitBrowser ({path}) ...")
    try:
        data = C.bb_call(path, payload)
    except Exception as e:
        print(f"      ❌ {e}")
        return 1
    if not data.get("success"):
        print(f"      ❌ 失败: {data.get('msg')}")
        return 1
    wid = (data.get("data") or {}).get("id", a.browser_id)
    print(f"      ✅ 已保存: {name}")
    print(f"      ID: {wid}")
    if pr.get("ok"):
        print(f"\n⚠️ 换了代理，出口地区可能已变。锁时区请跑：")
        print(f"   python bb_env.py lock --id {wid}")
    return 0


def main():
    ap = argparse.ArgumentParser(description="住宅代理 -> 比特浏览器 简版配置工具")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("probe", help="验证代理连通性与出口 IP")
    p.add_argument("--proxy", required=True)
    p.set_defaults(func=cmd_probe)

    p = sub.add_parser("apply", help="把代理写入比特浏览器窗口")
    p.add_argument("--proxy", required=True)
    p.add_argument("--name", default="")
    p.add_argument("--browser-id", default="", help="已有窗口 ID，不传则新建")
    p.add_argument("--force", action="store_true", help="出口验证失败时仍写入")
    p.set_defaults(func=cmd_apply)

    sub.add_parser("check", help="检查 BitBrowser Local API").set_defaults(func=cmd_check)
    sub.add_parser("list", help="列出浏览器窗口").set_defaults(func=cmd_list)

    a = ap.parse_args()
    sys.exit(a.func(a))


if __name__ == "__main__":
    main()
