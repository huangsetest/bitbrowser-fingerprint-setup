#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
BitBrowser 指纹浏览器 + 住宅代理 环境配置工具

架构:
  指纹层  BitBrowser   —— Canvas/WebGL/Audio/字体 全维度伪造, 一环境一指纹一 cookie
  出口层  住宅代理     —— 托管 HTTPS/SOCKS5 代理, 出口 IP 随地区变化
  桥接层  本脚本        —— 把代理配置 + 自洽设备指纹写入 BitBrowser 窗口, 并锁死地区指纹

用法:
  python bb_env.py check                                  检查 BitBrowser API 是否可用
  python bb_env.py list                                   列出已有窗口
  python bb_env.py create --proxy "<url>" [--name 名]      新建窗口（含自洽设备指纹）
  python bb_env.py clone --from <源窗口ID> [--name 名]      克隆已有窗口指纹，换一套新设备标识建新窗
  python bb_env.py lock  --id <窗口ID> [--region ES]       锁定地区指纹（时区/语言/webRTC/字体）
  python bb_env.py update --id <窗口ID> --proxy "<url>"    给已有窗口换代理
  python bb_env.py probe --proxy "<url>"                  直接验证代理出口 IP
  python bb_env.py detect --id <窗口ID>                    启动窗口并打印 CDP 端点

关键接口选择（实测，改错会导致配置静默失效）:
  新建窗口  POST /browser/add              指纹与设备字段在这里写才生效
  改地区指纹 POST /browser/update/partial   只有它真正写 timeZone/languages/webRTC/fontType
  换代理    POST /browser/proxy/update      只动代理，不碰指纹
  ❌ 不要用 /browser/update（全量）改指纹：browserFingerPrint 改动会被静默丢弃
"""
import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import bb_common as C

# webRTC 取值（BitBrowser 客户端 this.WebRTC 映射，实测）
#   0 = HostIP(本机)          1 = 不处理，STUN 直连 → 泄露真实公网 IP
#   2 = 彻底关闭 WebRTC        3 = disable_non_proxied_udp，只允许走代理 UDP ✅
WEBRTC_SAFE = 3
WEBRTC_MEANING = {
    "0": "HostIP=本机 hostIP（直接暴露本机 IP）",
    "1": "不处理走系统，STUN 直连会泄露真实公网 IP",
    "2": "彻底关闭 WebRTC（部分站点会识别出被禁用）",
    "3": "disable_non_proxied_udp + webRtcRemoteIp='-'（推荐）",
}

# 自洽的设备指纹模板：CPU / 内存 / 显卡 / 显存 / 磁盘容量互相匹配。
# 设备级字段只有建窗时能写，建完改不动（/browser/update/partial 不在白名单）。
DEVICE_PROFILES = {
    "nvidia-3050": {
        "hardwareConcurrency": 8,
        "deviceMemory": 8,
        "totalDiskSpace": 476943,
        "webGLManufacturer": "Google Inc. (NVIDIA)",
        "webGLRender": ("ANGLE (NVIDIA, NVIDIA GeForce RTX 3050 Ti Laptop GPU "
                        "Direct3D11 vs_5_0 ps_5_0, D3D11-31.0.15.1659)"),
        "webgpu": {"vendor": "nvidia", "architecture": "ampere"},
        "resolution": "1920 x 1080",
    },
    "intel-iris": {
        "hardwareConcurrency": 8,
        "deviceMemory": 16,
        "totalDiskSpace": 476943,
        "webGLManufacturer": "Google Inc. (Intel)",
        "webGLRender": ("ANGLE (Intel, Intel(R) Iris(R) Xe Graphics "
                        "Direct3D11 vs_5_0 ps_5_0, D3D11-31.0.101.4502)"),
        "webgpu": {"vendor": "intel", "architecture": "gen-12lp"},
        "resolution": "1920 x 1080",
    },
    "amd-6600": {
        "hardwareConcurrency": 12,
        "deviceMemory": 16,
        "totalDiskSpace": 953674,
        "webGLManufacturer": "Google Inc. (AMD)",
        "webGLRender": ("ANGLE (AMD, AMD Radeon RX 6600 "
                        "Direct3D11 vs_5_0 ps_5_0, D3D11-31.0.21916.2002)"),
        "webgpu": {"vendor": "amd", "architecture": "rdna-2"},
        "resolution": "1920 x 1080",
    },
}


# ---------------------------------------------------------------- 载荷构造
# 说明：browserFingerPrint 里的 canvas / webGL / audioContext 字段
# 实测不代表「伪装开关」——本机窗口取 0 和取 1 都注入了噪音（两次渲染长度不同、
# 且都与原生 Chromium 不同）。因此这里不强行写入这些字段，避免基于错误理解改配置。
# 是否真的伪装成功，以 bb_audit.py 与原生基准的比对结果为准。


def device_fingerprint(profile: str = "nvidia-3050") -> dict:
    if profile not in DEVICE_PROFILES:
        raise ValueError(f"未知设备模板 {profile}，可选: {', '.join(DEVICE_PROFILES)}")
    return dict(DEVICE_PROFILES[profile])


def add_payload(info: dict, name: str, remark: str, core: str = "",
                profile: str = "nvidia-3050", region: str = "") -> dict:
    """构造 POST /browser/add 的载荷。

    ⚠️ browserFingerPrint 必须带具体字段，传 {} 不会「自动生成自洽指纹」。
    """
    fp = device_fingerprint(profile)
    # 建窗即设安全 webRTC，避免默认 1 泄露真实公网 IP
    fp["webRTC"] = str(WEBRTC_SAFE)
    fp["fontType"] = "1"
    if region:
        fp.update(C.region_params(region))

    p = {
        "name": name,
        "remark": remark,
        "proxyMethod": 2,                       # 2 = 自定义代理
        "proxyType": info["proxyType"],
        "host": info["host"],
        "port": info["port"],
        "proxyUserName": info.get("proxyUserName", ""),
        "proxyPassword": info.get("proxyPassword", ""),
        "ipCheckService": "ip-api",
        "browserFingerPrint": fp,
    }
    if core:
        p["coreVersion"] = str(core)
        p["browserFingerPrint"]["coreVersion"] = str(core)
    return p


def lock_payload(window_id: str, region: str, is_summer=None) -> dict:
    """构造 POST /browser/update/partial 的载荷：锁死地区指纹 + 安全 webRTC。"""
    body = {"ids": [window_id]}
    body.update(C.region_params(region, is_summer))
    body.update({"webRTC": str(WEBRTC_SAFE), "fontType": "1"})
    return body


# ---------------------------------------------------------------- 子命令
def cmd_check(_):
    r = C.check_api()
    if r["ok"]:
        C.log(f"✅ BitBrowser Local API 可用 ({C.BB_API})，已有窗口 {r['count']} 个")
        return 0
    C.log(f"❌ API 不可用: {r.get('error')}")
    if r.get("hint"):
        C.log(f"   {r['hint']}")
    C.log("   GUI 启动坑：从 bash/PowerShell 直接启动会静默退出（ExitCode 0），"
          "要用 Start-Process explorer.exe -ArgumentList '\"<exe路径>\"'")
    return 1


def cmd_list(_):
    try:
        d = C.bb_call("/browser/list", {"page": 0, "pageSize": 100})
    except Exception as e:
        C.log(f"❌ {e}")
        return 1
    if not d.get("success"):
        C.log(f"❌ {d.get('msg')}")
        return 1
    rows = (d.get("data") or {}).get("list") or []
    if not rows:
        C.log("(还没有浏览器窗口)")
        return 0
    C.log(f"{'窗口ID':<34} {'名称':<20} {'代理':<26} {'出口IP':<16} {'时区':<16} RTC")
    for r in rows:
        px = f"{r.get('proxyType', '-')}://{r.get('host', '')}:{r.get('port', '')}"
        C.log(f"{r.get('id', ''):<34} {str(r.get('name', ''))[:18]:<20} "
              f"{px[:24]:<26} {str(r.get('lastIp') or '-'):<16} "
              f"{str(r.get('lastCountry') or '-'):<16} {r.get('proxyMethod', '-')}")
    C.log("\n注：时区等指纹字段要用 bb_env.py lock / bb_audit.py 验证，"
          "列表接口不一定返回。")
    return 0


def cmd_create(a):
    info = C.parse_proxy(a.proxy)
    name = a.name or f"{info['proxyType'].upper()}-{info['host'].split('.')[0][:8]}"
    C.log(f"[1/4] 代理: {info['proxyType']}://{info['host']}:{info['port']}  ({C.mask_url(a.proxy)})")

    C.log("[2/4] 验证出口 ...")
    pr = C.probe_proxy(C.proxy_to_url(info))
    region = a.region
    remark = f"{info['proxyType']} | {C.mask_url(a.proxy)}"
    if pr["ok"]:
        C.log(f"      ✅ 出口 {pr['ip']}  {pr['country']} {pr['city']}  {pr.get('org') or ''}")
        remark += f" | 出口 {pr['ip']}"
        if C.is_cloud_org(pr.get("org", "")):
            C.log("      ⚠️ 疑似机房/云厂商出口 → 住宅属性不成立，交付说明里必须写清")
        if not region:
            region = C.region_for_country(pr.get("country", ""), pr.get("timezone", ""))
    else:
        C.log(f"      ⚠️ {pr.get('error')}")
        C.log("      ⚠️ 出口未验证。建议先跑 bb_preflight.py，确认后再建窗")
        if not a.force:
            C.log("      ✋ 已中止（要强行建窗加 --force，但交付时不能声称环境已伪装干净）")
            return 2

    C.log(f"[3/4] 构造载荷：设备模板={a.profile} 内核={a.core or '自动'} 地区={region or '不锁定'}")
    payload = add_payload(info, name, remark, core=a.core, profile=a.profile, region=region or "")
    C.log(f"      webRTC={WEBRTC_SAFE} fontType=1 cores={payload['browserFingerPrint']['hardwareConcurrency']} "
          f"mem={payload['browserFingerPrint']['deviceMemory']}GB")

    C.log("[4/4] 写入 BitBrowser (POST /browser/add) ...")
    try:
        d = C.bb_call("/browser/add", payload)
    except Exception as e:
        C.log(f"      ❌ {e}")
        return 1
    if not d.get("success"):
        C.log(f"      ❌ {d.get('msg')}")
        return 1
    wid = (d.get("data") or {}).get("id", "")
    C.log(f"      ✅ 窗口已创建: {name}")
    C.log(f"      窗口ID: {wid}")

    if region:
        C.log(f"\n[+] 建窗时已写入地区指纹 {region}。仍建议跑 lock 复核（建窗接口的指纹写入偶有被默认值覆盖）：")
        C.log(f"    python bb_env.py lock --id {wid} --region {region}")
    else:
        C.log("\n⚠️ 未确定地区 → 没有写时区。请先跑 bb_env.py lock --id <ID> --region <地区>，"
              "否则浏览器会沿用本机时区（Asia/Shanghai），必然被风控识别")
    return 0


def cmd_lock(a):
    """锁定地区指纹 —— 替代 SKILL.md 里手写的 python -c 拼接。"""
    if a.region and a.region not in C.REGIONS:
        C.log(f"❌ 未知地区 {a.region}，可选: {', '.join(C.REGIONS)}")
        return 1

    region = a.region
    if not region:
        # 未指定：从窗口已保存的代理出口推断
        detail = C.window_detail(a.id)
        info = C.proxy_from_window(detail)
        if not info:
            C.log("❌ 窗口里没有代理，无法推断地区；请用 --region 指定")
            return 1
        pr = C.probe_proxy(C.proxy_to_url(info))
        if not pr["ok"]:
            C.log(f"❌ 探测出口失败: {pr.get('error')}；请用 --region 指定")
            return 1
        region = C.region_for_country(pr.get("country", ""), pr.get("timezone", ""))
        if not region:
            C.log(f"❌ 出口国家 {pr.get('country')} 不在对照表内，请用 --region 指定")
            C.log(f"   可选: {', '.join(C.REGIONS)}")
            return 1
        C.log(f"   由出口 {pr['ip']} ({pr.get('country')}/{pr.get('timezone')}) 推断地区 = {region}")

    body = lock_payload(a.id, region, a.winter if a.winter else None)
    C.log(f"[1/2] 地区 {region}: tz={body['timeZone']} offset={body['timeZoneOffset']} "
          f"lang={body['languages']} webRTC={body['webRTC']} fontType={body['fontType']}")

    C.log("[2/2] 写入 BitBrowser (POST /browser/update/partial) ...")
    try:
        d = C.bb_call("/browser/update/partial", body)
    except Exception as e:
        C.log(f"      ❌ {e}")
        return 1
    if not d.get("success"):
        C.log(f"      ❌ {d.get('msg')}")
        return 1
    C.log("      ✅ 已写入（接口返回 success）")

    # 回读校验：partial 接口历史上出现过「返回 success 但没写进去」
    C.log("\n[回读校验]")
    fp = (C.window_detail(a.id).get("browserFingerPrint") or {})
    checks = [("timeZone", body["timeZone"]), ("timeZoneOffset", body["timeZoneOffset"]),
              ("languages", body["languages"]), ("webRTC", body["webRTC"]),
              ("fontType", body["fontType"])]
    bad = []
    for k, want in checks:
        got = fp.get(k)
        ok = str(got) == str(want)
        C.log(f"  [{'PASS' if ok else 'FAIL'}] {k:16s} 期望={want}  实际={got}")
        if not ok:
            bad.append(k)
    if bad:
        C.log(f"\n❌ 以下字段没写进去: {bad}")
        C.log("   可能原因：窗口ID 错误 / 客户端版本不认这些字段 / 窗口正在运行（先关窗再改）")
        return 1
    C.log("\n✅ 地区指纹已锁定。开窗跑 bb_audit.py 做最终验证")
    return 0


def cmd_clone(a):
    """克隆已有窗口的完整指纹，换一套新设备标识 + 新噪声种子，POST /browser/add 建新窗。

    设备级字段只有建窗时能写，所以多窗口要独立设备 ID 必须走「模板 + 改标识」。
    """
    import random, string
    try:
        src = C.window_detail(a.from_id)
    except Exception as e:
        C.log(f"❌ 读取源窗口失败: {e}")
        return 1
    if not src:
        C.log(f"❌ 找不到源窗口 {a.from_id}")
        return 1
    fp = dict(src.get("browserFingerPrint") or {})
    for k in ("id", "seq", "browserId", "createdBy", "createdTime"):
        fp.pop(k, None)
    if not fp:
        C.log("❌ 源窗口没有指纹字段，无法克隆")
        return 1

    rnd = random.Random()
    def _s(n=8):
        return "".join(rnd.choice(string.ascii_uppercase + string.digits) for _ in range(n))

    # 全新设备标识（与源窗口不同）
    fp["computerName"] = "DESKTOP-" + _s(7)
    fp["macAddr"] = ":".join(f"{rnd.randint(0, 255):02X}" for _ in range(6)).replace(":", "-")
    fp["hostIP"] = f"192.168.{rnd.randint(1, 20)}.{rnd.randint(2, 250)}"
    # 全新噪声种子（Canvas/WebGL/Audio/ClientRect 与源窗口不同）
    fp["canvasValue"] = str(rnd.randint(100000, 999999))
    fp["audioContextValue"] = str(rnd.randint(10, 99))
    fp["webGLValue"] = str(rnd.randint(100000, 999999))
    fp["clientRectNoiseValue"] = rnd.randint(10000, 40000)

    # 可选：套用自洽设备模板 / 覆盖 CPU 内存 / 换地区
    if a.profile:
        fp.update(device_fingerprint(a.profile))
    if a.cpu:
        fp["hardwareConcurrency"] = str(a.cpu)
    if a.mem:
        fp["deviceMemory"] = str(a.mem)
    if a.region:
        if a.region not in C.REGIONS:
            C.log(f"❌ 未知地区 {a.region}，可选: {', '.join(C.REGIONS)}")
            return 1
        fp.update(C.region_params(a.region))
    fp["webRTC"] = str(WEBRTC_SAFE)
    fp["fontType"] = "1"

    # 代理：默认沿用源窗口；--proxy 可换（如换 UR edge 入口拿不同出口 IP）
    if a.proxy:
        info = C.parse_proxy(a.proxy)
        proxy_url = a.proxy
    else:
        info = C.proxy_from_window(src)
        if not info:
            C.log("❌ 源窗口没有代理；请用 --proxy 指定")
            return 1
        proxy_url = C.proxy_to_url(info)

    payload = {
        "name": a.name or (str(src.get("name") or "window") + "-copy"),
        "remark": a.remark or f"clone of {a.from_id[:8]}",
        "proxyMethod": 2,
        "proxyType": info["proxyType"],
        "host": info["host"],
        "port": info["port"],
        "proxyUserName": info.get("proxyUserName", ""),
        "proxyPassword": info.get("proxyPassword", ""),
        "ipCheckService": src.get("ipCheckService", "DB-IP"),
        "browserFingerPrint": fp,
    }
    try:
        d = C.bb_call("/browser/add", payload)
    except Exception as e:
        C.log(f"❌ 建窗失败: {e}")
        return 1
    if not d.get("success"):
        C.log(f"❌ 建窗失败: {d.get('msg')}")
        return 1
    wid = (d.get("data") or {}).get("id", "")
    C.log(f"✅ 新窗口已创建: {payload['name']}")
    C.log(f"   窗口ID : {wid}")
    C.log(f"   代理   : {C.mask_url(proxy_url)}")
    C.log(f"   设备   : {fp['computerName']} / {fp['macAddr']} / CPU {fp.get('hardwareConcurrency')} 核 / "
          f"{fp.get('deviceMemory')}GB / {str(fp.get('webGLRender', ''))[:64]}")
    C.log(f"   种子   : canvas={fp['canvasValue']} audio={fp['audioContextValue']} webgl={fp['webGLValue']}")
    C.log("   后续   : python bb_env.py detect --id <窗口ID>  然后跑 bb_audit.py / bb_ip_purity.py 验证")
    return 0


def cmd_update(a):
    info = C.parse_proxy(a.proxy)
    payload = {"ids": [a.id], "proxyMethod": 2, "proxyType": info["proxyType"],
               "host": info["host"], "port": info["port"],
               "proxyUserName": info.get("proxyUserName", ""),
               "proxyPassword": info.get("proxyPassword", "")}
    try:
        d = C.bb_call("/browser/proxy/update", payload)
    except Exception as e:
        C.log(f"❌ {e}")
        return 1
    if not d.get("success"):
        C.log(f"❌ {d.get('msg')}")
        return 1
    C.log("✅ 代理已更新（注意：新出口的地区可能变了，需要重跑 lock 重新锁时区）")
    return 0


def cmd_probe(a):
    info = C.parse_proxy(a.proxy)
    C.log(f"代理: {info['proxyType']}://{info['host']}:{info['port']}  ({C.mask_url(a.proxy)})")
    r = C.probe_proxy(C.proxy_to_url(info))
    if not r["ok"]:
        C.log(f"❌ {r.get('error')}")
        return 1
    C.log(f"✅ 出口 IP: {r['ip']}")
    C.log(f"   地区: {r['country']} {r['region']} {r['city']}")
    C.log(f"   网络: {r.get('org') or '-'}")
    C.log(f"   时区: {r.get('timezone') or '-'}")
    region = C.region_for_country(r.get("country", ""), r.get("timezone", ""))
    C.log(f"   建议地区参数: {region or '（不在对照表，请手动 --region）'}")
    if C.is_cloud_org(r.get("org", "")):
        C.log("   ⚠️ 疑似机房/云厂商出口 → 住宅属性不成立")
    return 0


def cmd_detect(a):
    try:
        d = C.bb_call("/browser/open", {"id": a.id})
    except Exception as e:
        C.log(f"❌ {e}")
        return 1
    if not d.get("success"):
        C.log(f"❌ 打开失败: {d.get('msg')}")
        return 1
    data = d.get("data") or {}
    C.log("✅ 窗口已启动")
    C.log(f"   CDP HTTP : {data.get('http', '-')}")
    C.log(f"   CDP WS   : {data.get('ws', '-')}")
    if data.get("http"):
        C.log(f"\n下一步（用 CDP HTTP 端点，不要用 ws）：")
        C.log(f"   python bb_audit.py \"{data.get('http')}\"")
        C.log(f"   python bb_ip_purity.py \"{data.get('http')}\"")
    return 0


def main():
    ap = argparse.ArgumentParser(description="BitBrowser + 住宅代理 环境配置")
    sub = ap.add_subparsers(dest="cmd", required=True)

    sub.add_parser("check").set_defaults(func=cmd_check)
    sub.add_parser("list").set_defaults(func=cmd_list)

    c = sub.add_parser("create", help="新建窗口（含自洽设备指纹）")
    c.add_argument("--proxy", required=True)
    c.add_argument("--name", default="")
    c.add_argument("--core", default="", help="内核主版本号，如 148（留空则用客户端默认）")
    c.add_argument("--profile", default="nvidia-3050",
                   choices=list(DEVICE_PROFILES), help="设备指纹模板")
    c.add_argument("--region", default="",
                   help=f"地区: {', '.join(C.REGIONS)}（留空则按出口 IP 自动推断）")
    c.add_argument("--force", action="store_true", help="出口验证失败时仍建窗")
    c.set_defaults(func=cmd_create)

    cl = sub.add_parser("clone", help="克隆已有窗口指纹，换一套新设备标识建新窗")
    cl.add_argument("--from", dest="from_id", required=True, help="源窗口ID")
    cl.add_argument("--name", default="")
    cl.add_argument("--remark", default="")
    cl.add_argument("--proxy", default="", help="可选：换一条代理（如换 UR edge 入口）")
    cl.add_argument("--profile", default="", choices=list(DEVICE_PROFILES),
                    help="可选：套用自洽设备模板（不传则沿用源窗口硬件参数）")
    cl.add_argument("--cpu", type=int, default=0, help="可选：CPU 核数覆盖")
    cl.add_argument("--mem", type=int, default=0, help="可选：内存 GB 覆盖")
    cl.add_argument("--region", default="",
                    help=f"可选：地区 {', '.join(C.REGIONS)}（不传则沿用源窗口时区/语言）")
    cl.set_defaults(func=cmd_clone)

    lk = sub.add_parser("lock", help="锁定地区指纹（时区/语言/webRTC/字体）")
    lk.add_argument("--id", required=True)
    lk.add_argument("--region", default="", help=f"地区: {', '.join(C.REGIONS)}（留空按出口推断）")
    lk.add_argument("--winter", action="store_true", help="强制使用冬令时偏移")
    lk.set_defaults(func=cmd_lock)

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

    a = ap.parse_args()
    sys.exit(a.func(a))


if __name__ == "__main__":
    main()
