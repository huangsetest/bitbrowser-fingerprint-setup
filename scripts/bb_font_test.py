#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
字体伪装有效性对照测试

原理:
  - BitBrowser 白名单内字体（客户端允许暴露的）→ 窗口内应能被检测到
  - 本机已安装但不在白名单的字体           → 伪装生效时应检测不到

判定:
  [PASS] 名单内全部可检测  且  名单外全部被拦截
  [FAIL] 名单外全部可检测  → 等同未伪装
  [WARN] 结果混合，需人工判断（常见于名单外字体恰好也被系统回退命中）

用法:
  python bb_font_test.py <cdp_http_endpoint>
  python bb_font_test.py <cdp_http_endpoint> --allow "Arial,Georgia,Tahoma"  # 手动给白名单
  python bb_font_test.py <cdp_http_endpoint> --allow-source db|builtin      # 指定来源
                                                    # （window 未实现，会降级到 db 并提示）

白名单来源（按优先级）:
  1. --allow 直接给逗号分隔列表
  2. 本机 BitBrowser db.sqlite 的 cache_data_for_server 表（FontNames_Windows）
     —— 表名/字段名随客户端版本可能变化，读不到时自动降级，不会崩
  3. 都没有 → 用内置保守列表，并在输出里标注「白名单来源=内置」
"""
import argparse
import json
import os
import sqlite3
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

try:
    from playwright.sync_api import sync_playwright
except ImportError:
    print("缺少 playwright，请先 pip install playwright")
    sys.exit(1)

# 名单内字体：几乎所有 Windows 机器都有、BitBrowser 允许暴露
FALLBACK_ALLOW = [
    "Arial", "Calibri", "Cambria", "Consolas", "Courier New", "Georgia",
    "Impact", "Lucida Console", "Segoe UI", "Tahoma", "Times New Roman",
    "Trebuchet MS", "Verdana",
]

# 名单外候选：Windows 自带但不属于常见白名单，特征明显
OUT_CANDIDATES = [
    "Algerian", "Bauhaus 93", "Blackadder ITC", "Bodoni MT",
    "Bernard MT Condensed", "Agency FB", "Baskerville Old Face",
    "Berlin Sans FB", "Goudy Old Style", "Old English Text MT",
]

JS_FONT_TEST = r"""
(fontList) => {
  const base = ['monospace', 'sans-serif', 'serif'];
  const span = document.createElement('span');
  span.style.cssText = 'position:absolute;left:-9999px;top:-9999px;font-size:72px;white-space:nowrap;';
  span.textContent = 'mmmmmmmmmmlli';
  document.body.appendChild(span);

  const baseW = {};
  for (const b of base) { span.style.fontFamily = b; baseW[b] = span.offsetWidth; }

  const res = {};
  for (const f of fontList) {
    let hit = false;
    for (const b of base) {
      span.style.fontFamily = `'${f}',${b}`;
      if (span.offsetWidth !== baseW[b]) { hit = true; break; }
    }
    res[f] = hit;
  }
  document.body.removeChild(span);

  const checkRes = {};
  for (const f of fontList) {
    try { checkRes[f] = document.fonts.check(`12px "${f}"`); } catch (e) { checkRes[f] = null; }
  }
  return { width: res, check: checkRes };
}
"""


def load_allow_from_db():
    """从本机 BitBrowser 数据库读字体白名单。读不到返回 (set(), 原因)。"""
    db = os.path.join(os.path.expandvars(r"%APPDATA%\BitBrowser"), "db.sqlite")
    if not os.path.isfile(db):
        return set(), f"数据库不存在: {db}"
    try:
        conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=10)
        try:
            # 不假设表名/字段名，先看这张表有没有
            tbls = {r[0] for r in conn.execute(
                "select name from sqlite_master where type='table'")}
            if "cache_data_for_server" not in tbls:
                return set(), "表 cache_data_for_server 不存在（客户端版本不同）"
            row = conn.execute(
                "select data_value from cache_data_for_server "
                "where data_key='FontNames_Windows'").fetchone()
        finally:
            conn.close()
    except sqlite3.Error as e:
        return set(), f"读库失败: {e}"

    if not row or not row[0]:
        return set(), "FontNames_Windows 记录为空（客户端可能还没缓存过）"
    try:
        d = json.loads(row[0])
    except json.JSONDecodeError:
        return set(), "FontNames_Windows 内容不是 JSON"
    allow = set()
    for items in (d.values() if isinstance(d, dict) else [d]):
        if not isinstance(items, list):
            continue
        for f in items:
            for p in str(f).split(";"):
                p = p.strip()
                if p:
                    allow.add(p)
    return allow, "" if allow else "解析后白名单为空"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("endpoint", help="CDP HTTP 端点，如 127.0.0.1:63197")
    ap.add_argument("--allow", default="", help="逗号分隔的白名单，覆盖自动读取")
    ap.add_argument("--allow-source", choices=["db", "window", "builtin"], default="",
                    help="白名单来源: db=本机 db.sqlite / window=从窗口内读 / builtin=内置保守列表")
    a = ap.parse_args()

    # ---- 白名单 ----
    if a.allow:
        allow = {x.strip() for x in a.allow.split(",") if x.strip()}
        src = "--allow 手动指定"
    elif a.allow_source == "builtin":
        allow = set(FALLBACK_ALLOW)
        src = "内置保守列表（--allow-source builtin）"
    elif a.allow_source == "window":
        # 窗口内读白名单需要连上 CDP 再执行 JS，代价高且客户端未暴露该数据源；
        # 这里不假装支持，明确降级到 db 并说明。
        allow, why = load_allow_from_db()
        if allow:
            src = f"本机 db.sqlite（--allow-source window 未实现，已降级；{len(allow)} 项）"
        else:
            allow = set(FALLBACK_ALLOW)
            src = f"内置保守列表（--allow-source window 未实现且 db 读取失败: {why}）"
    else:
        allow, why = load_allow_from_db()
        if allow:
            src = f"本机 db.sqlite（{len(allow)} 项）"
        else:
            allow = set(FALLBACK_ALLOW)
            src = f"内置保守列表（自动读取失败: {why}）"
    print(f"白名单来源: {src}")

    in_sample = [f for f in FALLBACK_ALLOW if f in allow][:8] or sorted(allow)[:8]
    out_sample = [f for f in OUT_CANDIDATES if f not in allow][:8]
    if not in_sample or not out_sample:
        print("❌ 样本不足（白名单内或名单外为空），无法做对照测试")
        return 1
    test = in_sample + out_sample
    print(f"名单内样本: {in_sample}")
    print(f"名单外样本: {out_sample}")

    ep = a.endpoint.replace("ws://", "http://").replace("wss://", "https://")
    ep = ep.split("/")[0] if "://" in ep else ep
    ep = ep.replace("http://", "").replace("https://", "").strip("/")

    pw = sync_playwright().start()
    try:
        browser = pw.chromium.connect_over_cdp(f"http://{ep}", timeout=60000)
        if not browser.contexts:
            print("❌ CDP 连上了但没有 browser context，端点可能给错")
            return 1
        ctx = browser.contexts[0]
        page = ctx.new_page()
        try:
            page.goto("about:blank")
            r = page.evaluate(JS_FONT_TEST, test)
        finally:
            try:
                page.close()
            except Exception:
                pass
            try:
                browser.close()
            except Exception:
                pass

        w, ck = r["width"], r["check"]
        print("\n%-30s %-10s %s" % ("字体", "宽度法", "归属"))
        print("-" * 60)
        in_det, out_det = 0, 0
        for f in in_sample:
            print("%-30s %-10s %s" % (f, w.get(f), "名单内"))
            if w.get(f):
                in_det += 1
        print("-" * 60)
        for f in out_sample:
            print("%-30s %-10s %s" % (f, w.get(f), "名单外"))
            if w.get(f):
                out_det += 1
        print("-" * 60)
        print(f"名单内可检测: {in_det}/{len(in_sample)}  (期望: 全部 True)")
        print(f"名单外可检测: {out_det}/{len(out_sample)}  (期望: 全部 False)")

        # document.fonts.check 在伪装环境下对任何字体名都返回 True，
        # 没有判别力，只作为附注打印，不参与结论。
        ck_true = sum(1 for v in ck.values() if v is True)
        print(f"\n附注: document.fonts.check 判定 {ck_true}/{len(ck)} 为 True "
              f"（该通道在伪装环境下无判别力，不作为结论依据）")

        if in_det == len(in_sample) and out_det == 0:
            print("\n[PASS] 字体伪装生效：白名单内可识别，白名单外被拦截")
            return 0
        if out_det == len(out_sample):
            print("\n[FAIL] 字体伪装未生效：名单外字体仍可被识别（等同未伪装）")
            print("       修复：bb_env.py lock --id <窗口ID> --region <地区>  （会写入 fontType=1）")
            return 1
        print("\n[WARN] 结果混合，需人工判断（可能是名单外字体不在本机，或仅部分被拦截）")
        return 0
    finally:
        try:
            pw.stop()
        except Exception:
            pass


if __name__ == "__main__":
    sys.exit(main())
