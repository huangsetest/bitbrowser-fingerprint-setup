#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
字体伪装有效性对照测试
原理：
  - 名单内字体（BitBrowser 白名单 210 个）→ 应可被检测到
  - 名单外但本机已装的字体（268 个）→ 若伪装生效应检测不到
  - 用 offsetWidth 对比法 + document.fonts.check 双通道验证
"""
import sys, json, sqlite3, os

from playwright.sync_api import sync_playwright

DB = os.path.expandvars(r"%APPDATA%\BitBrowser\db.sqlite")


def load_allow():
    c = sqlite3.connect(DB)
    d = json.loads(c.execute(
        "select data_value from cache_data_for_server where data_key='FontNames_Windows'"
    ).fetchone()[0])
    c.close()
    allow = set()
    for f in d.get("en-US", []):
        for p in f.split(";"):
            allow.add(p.strip())
    return allow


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

  // document.fonts.check 通道
  const checkRes = {};
  for (const f of fontList) {
    try { checkRes[f] = document.fonts.check(`12px "${f}"`); } catch (e) { checkRes[f] = null; }
  }
  return { width: res, check: checkRes };
}
"""


def main():
    port = sys.argv[1] if len(sys.argv) > 1 else "63197"
    allow = load_allow()
    sysf = json.load(open(r"C:\Users\Administrator\AppData\Local\Temp\sysfonts.json"))
    notin = [f for f in sysf if f not in allow]

    # 抽样：名单内 8 个 + 名单外 8 个（挑特征明显的）
    in_sample = [f for f in ["Arial", "Georgia", "Tahoma", "Verdana",
                             "Times New Roman", "Calibri", "Consolas", "Segoe UI"] if f in allow]
    out_sample = ["Algerian", "Bauhaus 93", "Blackadder ITC", "Bodoni MT",
                  "Bernard MT Condensed", "Agency FB", "Baskerville Old Face", "Berlin Sans FB"]
    out_sample = [f for f in out_sample if f in notin][:8]
    if len(out_sample) < 8:
        out_sample = notin[:8]

    test = in_sample + out_sample
    print(f"名单内样本: {in_sample}")
    print(f"名单外样本: {out_sample}")

    with sync_playwright() as p:
        browser = p.chromium.connect_over_cdp(f"http://127.0.0.1:{port}", timeout=60000)
        ctx = browser.contexts[0] if browser.contexts else browser.new_context()
        page = ctx.new_page()
        page.goto("about:blank")
        r = page.evaluate(JS_FONT_TEST, test)
        w = r["width"]
        ck = r["check"]

        print("\n%-28s %-10s %-10s %s" % ("字体", "宽度法", "fonts.check", "归属"))
        print("-" * 66)
        in_detected = 0
        out_detected = 0
        for f in in_sample:
            print("%-28s %-10s %-10s %s" % (f, w.get(f), ck.get(f), "名单内"))
            if w.get(f): in_detected += 1
        print("-" * 66)
        for f in out_sample:
            print("%-28s %-10s %-10s %s" % (f, w.get(f), ck.get(f), "名单外"))
            if w.get(f): out_detected += 1
        print("-" * 66)
        print(f"名单内可检测: {in_detected}/{len(in_sample)}  (期望: 全部 True)")
        print(f"名单外可检测: {out_detected}/{len(out_sample)}  (期望: 全部 False)")

        page.close()
        browser.close()

    if in_detected == len(in_sample) and out_detected == 0:
        print("\n[PASS] 字体伪装生效：白名单内可识别，白名单外被拦截")
    elif in_detected == len(in_sample) and out_detected == len(out_sample):
        print("\n[FAIL] 字体伪装未生效：名单外字体仍可被识别（等同未伪装）")
    else:
        print("\n[WARN] 结果混合，需进一步判断")


if __name__ == "__main__":
    main()
