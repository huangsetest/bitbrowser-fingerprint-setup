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
CDN = "https://update.bitbrowser.cn/bit-update/chrome-{num}/win{num}.{patch}.7z"

# 已知可用版本（2026-12 实测）
KNOWN = {
    "158": "win158.26.14",
    "156": "win156.26.15",
    "154": "win154.26.17",
    "148": "win148.26.18",
    "144": "win144.26.15",
    "140": "win140.26.15",
    "136": "win136.26.14",
    "130": "win130.26.13",
}

ARIA2 = r"C:\Users\Administrator\Downloads\aria2\aria2-1.37.0-win-64bit-build1\aria2c.exe"
PY = sys.executable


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

def download(ver, patch=None):
    patch = patch or KNOWN.get(ver)
    if not patch:
        raise ValueError(f"未知版本 {ver}，请用 --patch 指定，例如 win140.26.15")
    num = patch.replace("win", "").split(".")[0]
    url = CDN.format(num=num, patch=patch.split(".", 1)[1])
    out_dir = os.path.join(os.environ.get("TEMP", "."), "_bbcore")
    os.makedirs(out_dir, exist_ok=True)
    out = os.path.join(out_dir, f"{patch}.7z")

    log(f"下载 {url}")
    if os.path.exists(ARIA2):
        cmd = [ARIA2, "-x16", "-s16", "-k1M", "-c",
               "-d", out_dir, "-o", f"{patch}.7z", url,
               "--summary-interval=0", "--console-log-level=warn"]
    else:
        log("aria2c 未找到，回退单线程下载（慢）")
        urllib.request.urlretrieve(url, out)

    if os.path.exists(ARIA2):
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=900)
        if r.returncode != 0 or not os.path.exists(out):
            raise RuntimeError(f"下载失败: {r.stderr[-400:]}")
    size = os.path.getsize(out)
    log(f"下载完成 {size/1048576:.1f} MB -> {out}")
    return out, patch


def extract(archive, ver):
    try:
        import py7zr
    except ImportError:
        raise RuntimeError("缺少 py7zr：pip install py7zr")

    dst = os.path.join(CHROME_BIN, ver)
    os.makedirs(dst, exist_ok=True)
    log(f"解压到 {dst}")
    t = time.time()
    with py7zr.SevenZipFile(archive) as z:
        z.extractall(path=dst)
    n = sum(len(f) for _, _, f in os.walk(dst))
    log(f"解压完成 {n} 个文件，耗时 {time.time()-t:.1f}s")
    return dst


def install(ver, patch=None):
    """完整流程：下载 -> 解压 -> 修正布局 -> 登记数据库"""
    archive, patch = download(ver, patch)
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
    log(f"Chrome-bin: {os.path.exists(CHROME_BIN)}")

    rows = db_list()
    log(f"\n[数据库 chrome_versions] {len(rows)} 条记录")
    for r in rows:
        log(f"  id={r[0]}  chrome={r[1]}  version={r[2]}")

    log("\n[磁盘目录]")
    if os.path.isdir(CHROME_BIN):
        for ver in sorted(os.listdir(CHROME_BIN)):
            vdir = os.path.join(CHROME_BIN, ver)
            if not os.path.isdir(vdir) or not os.listdir(vdir):
                continue
            full = detect_full_version(ver)
            exe = os.path.join(vdir, full, "BitBrowser.exe") if full else None
            ok = exe and os.path.exists(exe)
            reg = any(r[1] == ver for r in rows)
            log(f"  {ver:4s} full={full or '?':16s} exe={'OK' if ok else 'MISS':4s} db={'OK' if reg else 'MISS'}")

    # 交叉校验
    log("\n[校验]")
    problems = []
    for ver in sorted(os.listdir(CHROME_BIN)) if os.path.isdir(CHROME_BIN) else []:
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
    if cmd == "status":
        problems = status()
        sys.exit(1 if problems else 0)
    elif cmd == "layout":
        fix_layout()
    elif cmd == "register":
        if len(args) < 3:
            print("用法: bb_core.py register <chrome> <fullVersion>")
            sys.exit(1)
        db_register(args[1], args[2])
        log(f"已登记 chrome={args[1]} version={args[2]}")
    elif cmd == "fetch":
        if len(args) < 2:
            print("用法: bb_core.py fetch <ver> [patch]，例：fetch 140")
            sys.exit(1)
        patch = args[2] if len(args) > 2 else None
        install(args[1], patch)
    else:
        print(f"未知命令: {cmd}")
        print(__doc__)
        sys.exit(1)


if __name__ == "__main__":
    main()
