#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
BitBrowser 内核修复工具（bb_core.py）

背景：BitBrowser 全新安装后，"内核更新失败，请重新启动客户端再打开" 的根因有两个：
  1. 本地 SQLite 表 chrome_versions 为空 → 检测函数 kc(ver) 返回 null，
     客户端误判本地无内核，转去在线下载，而 update.bitbrowser.cn 对 axios 请求返回 400。
  2. 内核目录层级错位：正确结构是
       <userData>/Chrome-bin/<chrome>/<fullVersion>/BitBrowser.exe
     而直接解压 7z 得到的是 <userData>/Chrome-bin/<chrome>/<fullVersion>/ + 外层 exe。

本工具做三件事：
  register  把内核版本写入 chrome_versions 表
  layout    修正 Chrome-bin 目录层级（把外层 exe 移进版本子目录）
  fetch     下载并安装指定版本内核（多线程 + 自动解压 + 登记 + 布局）

用法：
  python bb_core.py status                      # 查看已装内核与数据库记录
  python bb_core.py fetch 140                   # 下载安装 140 内核
  python bb_core.py register 148 148.0.7778.289 # 手动登记
  python bb_core.py layout                      # 修正所有目录层级
"""
import sys
import os
import json
import time
import shutil
import sqlite3
import struct
import subprocess
import urllib.request

USER_DATA = os.path.expandvars(r"%APPDATA%\BitBrowser")
CHROME_BIN = os.path.join(USER_DATA, "Chrome-bin")
DB_PATH = os.path.join(USER_DATA, "db.sqlite")
# 两个 CDN 前缀都试：{num} 是内核主版本，{ver} 是完整构建号（win148.26.18）
CDN_LIST = [
    "https://update.bitbrowser.cn/bit-update/chrome-{num}/win{num}.{patch}.7z",
    "https://update.bitbrowser.cn/bit-update/chrome-{num}/{ver}.7z",
]

# 离线兜底表：仅在「在线探测全部失败」时使用。
# ⚠️ patch 号会随官方发版变化，表里过期是常态 —— 正常情况走在线探测（resolve_url）。
KNOWN = {
    "148": "win148.26.12",
}

PY = sys.executable


def find_aria2():
    """自动定位 aria2c：环境变量 → PATH → 常见安装位置。找不到返回 None（回退单线程）。"""
    env = os.environ.get("ARIA2C")
    if env and os.path.isfile(env):
        return env
    hit = shutil.which("aria2c")
    if hit:
        return hit
    roots = [
        os.environ.get("LOCALAPPDATA", ""),
        os.environ.get("USERPROFILE", ""),
        os.environ.get("ProgramFiles", ""),
        os.environ.get("ProgramFiles(x86)", ""),
        os.environ.get("SystemDrive", "C:") + "\\",
    ]
    rels = [
        r"Programs\aria2\aria2c.exe",
        r"aria2\aria2c.exe",
        r"scoop\apps\aria2\current\aria2c.exe",
        r"chocolatey\bin\aria2c.exe",
        r"Downloads\aria2\aria2c.exe",
    ]
    for root in filter(None, roots):
        for rel in rels:
            p = os.path.join(root, rel)
            if os.path.isfile(p):
                return p
    return None


def log(msg):
    print(msg, flush=True)


# ---------------- 数据库 ----------------

def db_register(chrome, version):
    """向 chrome_versions 表登记内核。BitBrowser 靠这张表判定本地内核是否可用。"""
    conn = sqlite3.connect(DB_PATH, timeout=15)
    try:
        conn.execute(
            "insert into chrome_versions(chrome,version) values(?,?) "
            "on conflict(chrome) do update set version=excluded.version",
            (chrome, version),
        )
        conn.commit()
    finally:
        conn.close()


def db_list():
    conn = sqlite3.connect(DB_PATH, timeout=15)
    try:
        return list(conn.execute("select id,chrome,version from chrome_versions"))
    finally:
        conn.close()


# ---------------- 目录布局 ----------------

def fix_layout():
    """把 Chrome-bin/<ver>/ 外层散落的文件移进 <ver>/<fullVersion>/ 子目录。

    BitBrowser 期望的 exe 路径：Chrome-bin/<chrome>/<fullVersion>/BitBrowser.exe
    """
    if not os.path.isdir(CHROME_BIN):
        log(f"目录不存在: {CHROME_BIN}")
        return []
    fixed = []
    for ver in sorted(os.listdir(CHROME_BIN)):
        vdir = os.path.join(CHROME_BIN, ver)
        if not os.path.isdir(vdir):
            continue
        # 找版本子目录（形如 148.0.7778.289）
        subs = [d for d in os.listdir(vdir)
                if os.path.isdir(os.path.join(vdir, d)) and d.count(".") >= 3]
        if not subs:
            log(f"  [{ver}] 无版本子目录，跳过")
            continue
        inner = os.path.join(vdir, subs[0])
        if os.path.exists(os.path.join(inner, "BitBrowser.exe")):
            log(f"  [{ver}] 布局已正确 ({subs[0]})")
            continue
        moved = []
        for name in os.listdir(vdir):
            src = os.path.join(vdir, name)
            dst = os.path.join(inner, name)
            if src == inner or os.path.exists(dst):
                continue
            shutil.move(src, dst)
            moved.append(name)
        ok = os.path.exists(os.path.join(inner, "BitBrowser.exe"))
        log(f"  [{ver}] 移动 {len(moved)} 项 -> {'OK' if ok else '仍缺 exe'}")
        if ok:
            fixed.append(ver)
    return fixed


def detect_full_version(ver):
    """从已解压目录推断完整版本号，如 148 -> 148.0.7778.289"""
    vdir = os.path.join(CHROME_BIN, ver)
    if not os.path.isdir(vdir):
        return None
    for d in os.listdir(vdir):
        p = os.path.join(vdir, d)
        if os.path.isdir(p) and d.count(".") >= 3 and d.startswith(ver + "."):
            return d
    return None


# ---------------- 下载与解压 ----------------

def _head_ok(url):
    """HEAD 探测 URL 是否可下载，返回 (ok, 文件字节数或 -1)。"""
    try:
        req = urllib.request.Request(url, method="HEAD",
                                     headers={"User-Agent": "bb-core/2.0"})
        with urllib.request.urlopen(req, timeout=20) as r:
            if r.status != 200:
                return False, -1
            cl = r.headers.get("Content-Length")
            return True, int(cl) if cl else -1
    except Exception:
        return False, -1


def resolve_url(ver, patch=None):
    """解析出真正可下载的 CDN 地址。

    顺序：显式 --patch → KNOWN 表 → 在线探测当前可用 patch 号。
    写死的 patch 号会过期，所以在线探测优先于 KNOWN 表（KNOWN 仅作离线兜底）。
    """
    candidates = []
    if patch:
        num = patch.replace("win", "").split(".")[0]
        tail = patch.split(".", 1)[1] if "." in patch else patch
        for tpl in CDN_LIST:
            candidates.append(tpl.format(num=num, patch=tail, ver=patch))
    else:
        # 在线探测：从当前月份往回找 24 个月
        now = time.localtime()
        y, m = now.tm_year, now.tm_mon
        for _ in range(24):
            p = f"win{ver}.{str(y)[2:]}.{m}"
            for tpl in CDN_LIST:
                candidates.append(tpl.format(num=ver, patch=m, ver=p))
            m -= 1
            if m == 0:
                m = 12
                y -= 1
        if ver in KNOWN:                       # 离线兜底
            p = KNOWN[ver]
            num = p.replace("win", "").split(".")[0]
            tail = p.split(".", 1)[1] if "." in p else p
            for tpl in CDN_LIST:
                candidates.append(tpl.format(num=num, patch=tail, ver=p))

    log(f"探测可用下载地址（共 {len(candidates)} 个候选）...")
    for url in candidates:
        ok, size = _head_ok(url)
        if ok:
            log(f"  ✅ 命中 {url}" + (f"  ({size/1048576:.0f} MB)" if size > 0 else ""))
            return url, size
    raise RuntimeError(
        f"没有找到内核 {ver} 的可下载地址。\n"
        f"  可能是：① 版本号不存在（跑 `python bb_core.py status` 看已装版本）"
        f" ② 官方 CDN 地址格式已变（更新 CDN_LIST）"
        f" ③ 显式指定：`python bb_core.py fetch {ver} win{ver}.26.15`")


def download(ver, patch=None):
    url, expect = resolve_url(ver, patch)
    out_dir = os.path.join(os.environ.get("TEMP", "."), "_bbcore")
    os.makedirs(out_dir, exist_ok=True)
    name = url.rsplit("/", 1)[-1]
    out = os.path.join(out_dir, name)

    aria2 = find_aria2()
    log(f"下载 {url}")
    if aria2:
        log(f"  下载器: aria2c ({aria2})，16 线程")
        cmd = [aria2, "-x16", "-s16", "-k1M", "-c",
               "-d", out_dir, "-o", name, url,
               "--summary-interval=0", "--console-log-level=warn"]
        try:
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=1800)
            if r.returncode != 0 or not os.path.exists(out):
                raise RuntimeError(f"aria2c 失败 (rc={r.returncode}): {r.stderr[-400:]}")
        except subprocess.TimeoutExpired:
            raise RuntimeError("aria2c 下载超时 (>30min)")
    else:
        log("  下载器: urllib（未找到 aria2c，建议装 aria2 提速；"
            "或设环境变量 ARIA2C 指向 aria2c.exe）")
        _urllib_download(url, out)

    size = os.path.getsize(out)
    if expect > 0 and size < expect * 0.95:
        raise RuntimeError(f"下载不完整: {size}/{expect} 字节，删掉 {out} 重试")
    log(f"下载完成 {size/1048576:.1f} MB -> {out}")
    return out, name.rsplit(".7z", 1)[0]


def _urllib_download(url, out):
    """流式下载（带进度），替代已弃用的 urlretrieve。"""
    req = urllib.request.Request(url, headers={"User-Agent": "bb-core/2.0"})
    with urllib.request.urlopen(req, timeout=120) as r, open(out, "wb") as f:
        total = int(r.headers.get("Content-Length") or 0)
        got, last = 0, 0
        while True:
            chunk = r.read(1 << 20)
            if not chunk:
                break
            f.write(chunk)
            got += len(chunk)
            pct = (got * 100 // total) if total else 0
            if pct >= last + 10:
                last = pct
                log(f"  {pct}%  {got/1048576:.0f} MB" + (f" / {total/1048576:.0f} MB" if total else ""))


def extract(archive, ver):
    try:
        import py7zr
    except ImportError:
        raise RuntimeError("缺少 py7zr：pip install py7zr")

    dst = os.path.join(CHROME_BIN, ver)
    if os.path.isdir(dst) and os.listdir(dst):
        full = detect_full_version(ver)
        if full and os.path.isfile(os.path.join(dst, full, "BitBrowser.exe")):
            log(f"{ver} 内核已存在且完整 ({full})，跳过解压。要重装请先手动删除 {dst}")
            return dst
    os.makedirs(dst, exist_ok=True)
    log(f"解压到 {dst}")
    t = time.time()
    try:
        with py7zr.SevenZipFile(archive) as z:
            z.extractall(path=dst)
    except Exception as e:
        raise RuntimeError(f"解压失败（压缩包可能损坏）: {e}\n  删除 {archive} 后重试")
    n = sum(len(f) for _, _, f in os.walk(dst))
    log(f"解压完成 {n} 个文件，耗时 {time.time()-t:.1f}s")
    return dst


def install(ver, patch=None):
    """完整流程：下载 -> 解压 -> 修正布局 -> 登记数据库"""
    if not ver.isdigit():
        raise ValueError(f"内核版本应为纯数字主版本号，如 148（收到 {ver!r}）")
    archive, _tag = download(ver, patch)
    extract(archive, ver)
    full = detect_full_version(ver)
    if not full:
        raise RuntimeError(f"解压后未找到版本子目录，请检查 {os.path.join(CHROME_BIN, ver)}")
    fix_layout()
    db_register(ver, full)
    log(f"安装完成：chrome={ver} version={full}")
    log("下一步：重启 BitBrowser（必须完全退出再启动），否则内存中的旧判定不会刷新")
    return full


# ---------------- 状态 ----------------

def status():
    log("=" * 60)
    log(" BitBrowser 内核状态")
    log("=" * 60)
    log(f"userData : {USER_DATA}")
    log(f"Chrome-bin: {os.path.isdir(CHROME_BIN)}")

    try:
        rows = db_list()
    except Exception as e:
        log(f"\n[数据库 chrome_versions] 读取失败: {e}")
        log("  → 数据库不存在或客户端未初始化；先启动一次 BitBrowser 让它建库")
        return ["数据库不可读"]
    log(f"\n[数据库 chrome_versions] {len(rows)} 条记录")
    for r in rows:
        log(f"  id={r[0]}  chrome={r[1]}  version={r[2]}")

    log("\n[磁盘目录]")
    vers = sorted(os.listdir(CHROME_BIN)) if os.path.isdir(CHROME_BIN) else []
    if not vers:
        log(f"  (无，或目录不存在: {CHROME_BIN})")
    for ver in vers:
        vdir = os.path.join(CHROME_BIN, ver)
        if not os.path.isdir(vdir) or not os.listdir(vdir):
            continue
        full = detect_full_version(ver)
        exe = os.path.join(vdir, full, "BitBrowser.exe") if full else None
        ok = bool(exe) and os.path.exists(exe)
        reg = any(r[1] == ver for r in rows)
        log(f"  {ver:4s} full={full or '?':16s} exe={'OK' if ok else 'MISS':4s} db={'OK' if reg else 'MISS'}")

    # 交叉校验
    log("\n[校验]")
    problems = []
    for ver in vers:
        vdir = os.path.join(CHROME_BIN, ver)
        if not os.path.isdir(vdir):
            continue
        # 空目录是 BitBrowser 自动预建的槽位，不算问题
        if not os.listdir(vdir):
            continue
        full = detect_full_version(ver)
        exe = os.path.join(CHROME_BIN, ver, full or "", "BitBrowser.exe")
        if not os.path.exists(exe):
            problems.append(f"{ver}: exe 路径缺失 -> 跑 `python bb_core.py layout`")
        if not any(r[1] == ver for r in rows):
            problems.append(f"{ver}: 数据库未登记 -> 跑 `python bb_core.py register {ver} {full or '<full>'}`")
    if problems:
        for p in problems:
            log(f"  [FAIL] {p}")
    else:
        log("  [PASS] 所有已装内核均可用")
    return problems


def main():
    args = sys.argv[1:]
    if not args or args[0] in ("-h", "--help", "help"):
        print(__doc__)
        return

    cmd = args[0]
    try:
        if cmd == "status":
            problems = status()
            sys.exit(1 if problems else 0)
        elif cmd == "layout":
            fixed = fix_layout()
            log(f"共修正 {len(fixed)} 个版本" if fixed else "无需修正")
        elif cmd == "register":
            if len(args) < 3:
                print("用法: bb_core.py register <chrome> <fullVersion>")
                sys.exit(1)
            db_register(args[1], args[2])
            log(f"已登记 chrome={args[1]} version={args[2]}")
        elif cmd == "fetch":
            if len(args) < 2:
                print("用法: bb_core.py fetch <ver> [win<ver>.<yy>.<mm>]")
                print("  例: fetch 148              # 自动在线探测可用 patch 号")
                print("      fetch 148 win148.26.18 # 指定版本，跳过探测")
                sys.exit(1)
            patch = args[2] if len(args) > 2 else None
            install(args[1], patch)
        else:
            print(f"未知命令: {cmd}")
            print(__doc__)
            sys.exit(1)
    except (RuntimeError, ValueError) as e:
        log(f"\n❌ {e}")
        sys.exit(1)
    except KeyboardInterrupt:
        log("\n已中断")
        sys.exit(130)


if __name__ == "__main__":
    main()
