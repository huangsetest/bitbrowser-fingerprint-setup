#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
bitbrowser-fingerprint-setup 环境预检（换机器 / 别的 Agent 调用前先跑）

目的：动手之前先判断「这台机器现在能不能跑通这套流程」，把卡点直接说清楚，
      不要在不满足条件的机器上硬跑、更不要伪造一个代理出来。

用法:
  python bb_preflight.py                                # 只查本机环境
  python bb_preflight.py --proxy "<https://token.host:port>"   # 顺带测这条代理出口
  python bb_preflight.py --window <窗口ID>               # 用已有窗口里保存的代理来测
  python bb_preflight.py --json                         # 机器可读输出

退出码:
  0 = READY       环境与代理都满足，可继续
  1 = NEED_SETUP  有 FAIL 或关键 WARN 需要先修（依赖缺失 / 内核未就绪 / 出口疑似机房）
  2 = BLOCKED     拿不到可用代理，必须停下来问用户
"""
import argparse
import importlib.util
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import bb_common as C

# 这些 WARN 会阻止 READY（属于「能跑但结论不可信」的类别）
BLOCKING_WARNS = ("出口性质", "Chrome 内核")


def has(mod):
    return importlib.util.find_spec(mod) is not None


def core_status():
    """直接查内核就绪情况，返回 (ok, detail, hint)。

    不复用 bb_core.status() 的打印输出（它没有返回值语义），
    改为自己看数据库记录 + exe 路径，判断更可靠。
    """
    try:
        import bb_core
    except Exception as e:
        return None, f"无法导入 bb_core: {str(e)[:120]}", ""
    try:
        rows = bb_core.db_list()          # [(id, chrome, version), ...]
    except Exception as e:
        return False, f"读 chrome_versions 失败: {str(e)[:120]}", \
            "数据库可能不存在或客户端未初始化；先启动一次 BitBrowser"

    bin_dir = bb_core.CHROME_BIN
    if not os.path.isdir(bin_dir):
        return False, f"内核目录不存在: {bin_dir}", "跑 `python bb_core.py fetch <ver>`"

    problems = []
    ok_vers = []
    for ver in sorted(os.listdir(bin_dir)):
        vdir = os.path.join(bin_dir, ver)
        if not os.path.isdir(vdir) or not os.listdir(vdir):
            continue                      # 空目录是客户端预建槽位，不算问题
        full = bb_core.detect_full_version(ver)
        exe = os.path.join(vdir, full or "", "BitBrowser.exe")
        has_exe = os.path.isfile(exe)
        registered = any(r[1] == ver for r in rows)
        if has_exe and registered:
            ok_vers.append(ver)
        else:
            problems.append(f"{ver}: exe={'OK' if has_exe else 'MISS'} db={'OK' if registered else 'MISS'}")

    if not ok_vers:
        detail = "数据库 chrome_versions 为空" if not rows else "; ".join(problems)
        return False, detail, ("python bb_core.py fetch <ver>   # 下载+解压+布局+登记；"
                               "已解压只缺目录层级则 python bb_core.py layout")
    detail = f"可用内核: {', '.join(ok_vers)}"
    if problems:
        detail += f"（另有异常槽位: {'; '.join(problems)}）"
    return True, detail, ""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--proxy", default="")
    ap.add_argument("--window", default="")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()

    rows = []

    def add(level, item, detail, hint=""):
        rows.append({"level": level, "item": item, "detail": detail, "hint": hint})

    # ---------- 1. Python 依赖 ----------
    # blocker=True 的依赖缺失时记 FAIL（第 5 步审计是必做项，没有 playwright 就跑不了）；
    # 非 blocker 记 WARN（不影响主流程）。
    for mod, need, blocker in (("playwright", "审计/字体测试/IP纯净度需要", True),
                               ("py7zr", "内核下载解压需要", False)):
        if has(mod):
            add("PASS", f"python 模块 {mod}", "已安装")
        elif blocker:
            add("FAIL", f"python 模块 {mod}", "未安装（第 5 步审计无法执行）",
                f"pip install {mod}   # {need}")
        else:
            add("WARN", f"python 模块 {mod}", "未安装（只在修内核时需要）",
                f"pip install {mod}   # {need}")

    # ---------- 2. curl ----------
    try:
        add("PASS", "curl", C.find_curl())
    except Exception as e:
        add("FAIL", "curl", str(e)[:120], "代理出口探测依赖 curl，请先安装")

    # ---------- 3. BitBrowser Local API ----------
    api = C.check_api()
    if api.get("ok"):
        add("PASS", "BitBrowser Local API", f"可用，已有窗口 {api.get('count', 0)} 个")
    else:
        add("FAIL", "BitBrowser Local API", str(api.get("error", ""))[:160],
            "需本机已装 BitBrowser 并登录；客户端「系统设置 → Local API」开启；"
            "GUI 要用 explorer.exe 启动（直接启动会静默退出）")

    # ---------- 4. 内核就绪 ----------
    ok, detail, hint = core_status()
    if ok is True:
        add("PASS", "Chrome 内核", detail)
    elif ok is False:
        add("FAIL", "Chrome 内核", detail, hint)
    else:
        add("WARN", "Chrome 内核", detail, hint)

    # ---------- 5. 代理出口 ----------
    proxy_url = a.proxy.strip()
    if not proxy_url and a.window:
        d = C.window_detail(a.window)
        info = C.proxy_from_window(d)
        if info:
            proxy_url = C.proxy_to_url(info)
            add("PASS", "读取窗口代理", f"窗口 {a.window} 已存代理（{info['proxyType']}://{info['host']}:{info['port']}）")
        else:
            add("WARN", "读取窗口代理", f"窗口 {a.window} 里没有代理配置",
                "该窗口走的是直连，不能用来验证出口；换一个窗口或直接给 --proxy")

    verdict = None
    if not proxy_url:
        verdict = "BLOCKED"
        add("FAIL", "代理出口", "未提供代理",
            "必须由用户提供一条可用代理 URL（住宅代理 或 商业代理）；"
            "不要自行猜测令牌、不要用公共免费代理、不要直连本机网络")
    else:
        pr = C.probe_proxy(proxy_url)
        if not pr["ok"]:
            verdict = "BLOCKED"
            add("FAIL", "代理连通性", pr.get("error", "")[:200],
                "代理不可用：令牌失效/流量用尽/本机网络或防火墙拦截。"
                "换一条代理，或让用户重新取 URL")
        else:
            add("PASS", "代理连通性",
                f"{C.mask_url(proxy_url)} → 出口 {pr['ip']} ({pr.get('country')}) {pr.get('org', '')}")
            if C.is_cloud_org(pr.get("org", "")):
                add("WARN", "出口性质", f"疑似机房/云厂商: {pr.get('org')}",
                    "住宅伪装效果会打折；免费档出口不保证住宅，可多试几次或换代理")
            else:
                add("PASS", "出口性质",
                    f"非典型机房 ASN: {pr.get('org')}（建议再跑 bb_ip_purity.py 看风险分）")
            region = C.region_for_country(pr.get("country", ""), pr.get("timezone", ""))
            if region:
                add("PASS", "地区指纹参数", f"出口时区 {pr.get('timezone')} → 建议 --region {region}")
            else:
                add("WARN", "地区指纹参数",
                    f"出口国家 {pr.get('country')} / 时区 {pr.get('timezone')} 不在内置对照表",
                    f"建窗时用 --region 手动指定，可选: {', '.join(C.REGIONS)}")

    # ---------- 结论 ----------
    if verdict is None:
        fails = [r["item"] for r in rows if r["level"] == "FAIL"]
        block_warn = [r["item"] for r in rows
                      if r["level"] == "WARN" and r["item"] in BLOCKING_WARNS]
        if fails or block_warn:
            verdict = "NEED_SETUP"
        else:
            verdict = "READY"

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
            print(" 结论: NEED_SETUP —— 先修上面 FAIL / 关键 WARN 项，再继续")
        else:
            print(" 结论: BLOCKED —— 拿不到可用代理，必须停下来向用户要代理 URL，不要硬跑")
        print("=" * 66)
    return {"READY": 0, "NEED_SETUP": 1, "BLOCKED": 2}[verdict]


if __name__ == "__main__":
    sys.exit(main())
