#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
bitbrowser-fingerprint-setup 公共模块

集中放「所有脚本都要用、以前各自抄了一遍」的东西：
  - BitBrowser Local API 调用（bb_call / check_api），强制绕过系统代理
  - 代理解析（parse_proxy）与令牌掩码（mask_url）
  - 出口 IP 探测（probe_proxy）：统一用 curl，对 HTTPS / SOCKS5 行为一致
  - 机房 ASN 关键词表（is_cloud_org）
  - 地区 → 时区/语言/偏移对照表（REGIONS / region_for_country）

注意：本模块不依赖第三方库，只用标准库 + 系统 curl。
"""
import json
import os
import re
import shutil
import subprocess
import urllib.error
import urllib.parse
import urllib.request

# ---------------------------------------------------------------- 常量

BB_API = os.environ.get("BITBROWSER_API", "http://127.0.0.1:54345").rstrip("/")
BB_TOKEN = os.environ.get("BITBROWSER_TOKEN", "")

IPINFO_URL = "https://ipinfo.io/json"

# 判定「机房 / 云厂商」的 ASN 组织名关键词（小写匹配）。
# ⚠️ 这张表只能覆盖常见名，是「宁可误报也别漏报」的口径：
#   漏报 = 把机房当住宅放行（结论危险），误报 = 多提示一句（成本很低）。
#   实测教训：AS8560 IONOS SE 是德国最大主机商之一，早期版本漏了它，
#   预检会把 IONOS 出口判成「非典型机房 ASN」并给出 READY。
CLOUD_HINTS = (
    # 三大云 + 国内云
    "amazon", "aws", "google", "microsoft", "azure", "oracle", "alibaba", "aliyun",
    "tencent", "huawei cloud", "baidu cloud", "ucloud", "kingsoft cloud",
    # 海外 VPS / 独立主机商
    "digitalocean", "linode", "vultr", "hetzner", "ovh", "contabo", "scaleway",
    "upcloud", "leaseweb", "choopa", "m247", "datacamp", "cdn77", "ionos",
    "1&1", "strato", "hostinger", "godaddy", "bluehost", "dreamhost", "rackspace",
    "equinix", "interxion", "colt", "gcore", "servers.com", "psychz", "quadranet",
    "hostwinds", "kamatera", "cherry servers", "flokinet", "worldstream",
    "serverius", "netcup", "time4vps", "aeza", "melbicom", "zenlayer",
    # CDN / 大流量边缘
    "cloudflare", "fastly", "akamai", "stackpath", "bunny",
    # 泛化词
    "hosting", "datacenter", "data center", "colocation", "vps", "cloud",
    "dedicated", "server farm", "idc",
)

# 地区 → 指纹参数。offset 单位分钟，符号同 Date.getTimezoneOffset()（UTC+1 => -60）
# summer / winter 分开列，由 region_offsets() 按是否夏令时选择。
REGIONS = {
    "ES": {"tz": "Europe/Madrid", "lang": "es-ES,es,en", "display": "es-ES",
           "summer": -120, "winter": -60},
    "US-EAST": {"tz": "America/New_York", "lang": "en-US,en", "display": "en-US",
                "summer": 240, "winter": 300},
    "US-WEST": {"tz": "America/Los_Angeles", "lang": "en-US,en", "display": "en-US",
                "summer": 420, "winter": 480},
    "GB": {"tz": "Europe/London", "lang": "en-GB,en", "display": "en-GB",
           "summer": -60, "winter": 0},
    "DE": {"tz": "Europe/Berlin", "lang": "de-DE,de,en", "display": "de-DE",
           "summer": -120, "winter": -60},
    "FR": {"tz": "Europe/Paris", "lang": "fr-FR,fr,en", "display": "fr-FR",
           "summer": -120, "winter": -60},
    "JP": {"tz": "Asia/Tokyo", "lang": "ja-JP,ja,en", "display": "ja-JP",
           "summer": -540, "winter": -540},
    "SG": {"tz": "Asia/Singapore", "lang": "en-SG,en,zh", "display": "en-SG",
           "summer": -480, "winter": -480},
}

# ipinfo 的 country code → REGIONS 的 key（同一时区的国家落到同一套参数）
_COUNTRY_TO_REGION = {
    "ES": "ES", "GB": "GB", "UK": "GB", "DE": "DE", "FR": "FR",
    "JP": "JP", "SG": "SG",
}

# tz 名 → REGIONS key，便于「只给时区」的场景反查
_TZ_TO_REGION = {v["tz"]: k for k, v in REGIONS.items()}

_NO_PROXY = urllib.request.build_opener(urllib.request.ProxyHandler({}))


# ---------------------------------------------------------------- 通用小工具

def log(msg):
    print(msg, flush=True)


def mask_url(url: str) -> str:
    """日志里隐藏令牌。

    socks5h://<token>:<pass>@host:port -> socks5h://***:***@host:port
    https://<token>.host:port          -> https://abcd***.host:port
    """
    url = (url or "").strip()
    if url.startswith("socks"):
        url = re.sub(r"//([^:@/]+)(:[^@/]*)?@", "//***:***@", url)
        return url
    return re.sub(r"//([^./]{4})[^./]*\.", r"//\1***.", url)


def find_curl() -> str:
    """定位 curl 可执行文件（Windows 自带 curl.exe，PATH 里一般能找到）。"""
    for name in (("curl.exe", "curl") if os.name == "nt" else ("curl",)):
        p = shutil.which(name)
        if p:
            return p
    raise RuntimeError("找不到 curl，请先安装 curl 并加入 PATH")


def curl_json(proxy: str, url: str, timeout: int = 35) -> tuple:
    """用 curl 走代理取 JSON。返回 (dict|None, err|None)。

    用 curl 而不是 urllib：urllib 对 https:// 代理（CONNECT 隧道 + 非标准认证）
    支持很差，而且失败时会卡满超时；curl 对 http/https/socks5 行为一致。
    """
    cmd = [find_curl(), "-s", "-x", proxy, "--max-time", str(timeout),
           "-A", "bb-fingerprint/2.0", url]
    try:
        r = subprocess.run(cmd, capture_output=True, timeout=timeout + 15)
    except subprocess.TimeoutExpired:
        return None, f"curl 超时 (>{timeout}s)"
    txt = r.stdout.decode("utf-8", "replace").strip()
    if not txt:
        err = r.stderr.decode("utf-8", "replace").strip()[:200]
        return None, f"空响应 (curl rc={r.returncode}) {err}"
    try:
        return json.loads(txt), None
    except json.JSONDecodeError:
        return None, f"非 JSON 响应: {txt[:160]}"


def curl_direct_json(url: str, timeout: int = 20) -> tuple:
    """不走代理直连取 JSON（用于对照「本机真实出口 IP」）。"""
    cmd = [find_curl(), "-s", "--max-time", str(timeout),
           "-A", "bb-fingerprint/2.0", url]
    try:
        r = subprocess.run(cmd, capture_output=True, timeout=timeout + 10)
    except subprocess.TimeoutExpired:
        return None, "curl 超时"
    txt = r.stdout.decode("utf-8", "replace").strip()
    if not txt:
        return None, f"空响应 (rc={r.returncode})"
    try:
        return json.loads(txt), None
    except json.JSONDecodeError:
        return None, f"非 JSON: {txt[:120]}"


# ---------------------------------------------------------------- 代理解析

def parse_proxy(url: str) -> dict:
    """代理 URL -> BitBrowser 代理字段。

    HTTPS:  https://<token>.<host>:<port>         令牌在主机名首段（URnetwork 托管代理）
    SOCKS5: socks5h://<user>:<pass>@<host>:<port> 令牌在用户名
    通用:   http://user:pass@host:port            普通商业代理，带账号密码
    """
    url = (url or "").strip()
    if not url:
        raise ValueError("代理 URL 为空")

    if url.startswith(("socks5h://", "socks5://")):
        p = urllib.parse.urlsplit(url)
        if not p.hostname or not p.port:
            raise ValueError("SOCKS5 URL 缺少主机或端口，格式: socks5h://user:pass@host:port")
        return {"proxyType": "socks5", "host": p.hostname, "port": int(p.port),
                "proxyUserName": urllib.parse.unquote(p.username or ""),
                "proxyPassword": urllib.parse.unquote(p.password or "") or "x"}

    if url.startswith(("https://", "http://")):
        p = urllib.parse.urlsplit(url)
        host = p.hostname or ""
        if not host:
            raise ValueError("代理 URL 缺少主机名")
        user = urllib.parse.unquote(p.username or "")
        pwd = urllib.parse.unquote(p.password or "")
        # 带账号密码的是普通商业代理
        if user:
            return {"proxyType": "http" if url.startswith("http://") else "https",
                    "host": host, "port": int(p.port or 443),
                    "proxyUserName": user, "proxyPassword": pwd}
        # 无账号：按 URnetwork 约定，令牌 = 主机名第一段
        token = host.split(".")[0]
        if len(token) < 8:
            raise ValueError(
                "主机名首段不像令牌。URnetwork 托管代理格式: https://<token>.<host>:<port>；"
                "其它商业代理请写成 https://user:pass@host:port")
        return {"proxyType": "https", "host": host, "port": int(p.port or 443),
                "proxyUserName": "", "proxyPassword": ""}

    raise ValueError(f"不支持的代理协议: {url[:24]}")


def proxy_to_url(info: dict) -> str:
    """把 BitBrowser 代理字段还原成可交给 curl 的 URL。"""
    t, host, port = info["proxyType"], info["host"], info["port"]
    user = info.get("proxyUserName") or ""
    pwd = info.get("proxyPassword") or ""
    if t == "socks5":
        auth = f"{urllib.parse.quote(user, safe='')}:{urllib.parse.quote(pwd, safe='')}@" if user else ""
        return f"socks5h://{auth}{host}:{port}"
    auth = f"{urllib.parse.quote(user, safe='')}:{urllib.parse.quote(pwd, safe='')}@" if user else ""
    scheme = "http" if t == "http" else "https"
    return f"{scheme}://{auth}{host}:{port}"


def proxy_from_window(detail: dict) -> dict | None:
    """从 /browser/detail 的返回里还原代理字段。"""
    if not detail or not detail.get("host"):
        return None
    t = detail.get("proxyType") or "https"
    info = {"proxyType": "socks5" if str(t).lower().startswith("socks") else t,
            "host": detail["host"], "port": int(detail.get("port") or (443 if t != "socks5" else 1080)),
            "proxyUserName": detail.get("proxyUserName") or "",
            "proxyPassword": detail.get("proxyPassword") or ""}
    # URnetwork HTTPS 代理令牌在主机名里，用户名密码为空是正常的
    return info


# ---------------------------------------------------------------- 出口探测

def probe_proxy(proxy_url: str, timeout: int = 35) -> dict:
    """经代理取出口 IP 画像。

    返回 {ok, ip, country, region, city, org, timezone, raw} 或 {ok:False, error}
    """
    d, err = curl_json(proxy_url, IPINFO_URL, timeout=timeout)
    if err:
        return {"ok": False, "error": err}
    ip = (d.get("ip") or "").split(",")[0].strip()
    if not ip:
        return {"ok": False, "error": f"响应里没有 ip 字段: {str(d)[:160]}"}
    return {"ok": True, "ip": ip, "country": d.get("country", ""),
            "region": d.get("region", ""), "city": d.get("city", ""),
            "org": d.get("org", ""), "timezone": d.get("timezone", ""), "raw": d}


def local_public_ip(timeout: int = 20) -> dict:
    """本机直连出口 IP（不走代理），用于审计时判断「出口是否等于本地真实 IP」。"""
    d, err = curl_direct_json(IPINFO_URL, timeout=timeout)
    if err:
        return {"ok": False, "error": err}
    return {"ok": True, "ip": (d.get("ip") or "").split(",")[0].strip(),
            "country": d.get("country", ""), "org": d.get("org", "")}


def is_cloud_org(org: str) -> bool:
    low = (org or "").lower()
    return any(k in low for k in CLOUD_HINTS)


# ---------------------------------------------------------------- 地区参数

def region_offsets(region_key: str, is_summer: bool | None = None) -> int:
    """取该地区的 timeZoneOffset（分钟）。is_summer=None 时按当前月份粗判。"""
    import datetime
    r = REGIONS[region_key]
    if is_summer is None:
        # 北半球 4-10 月视为夏令时（够用，不做精确切换规则）
        is_summer = 4 <= datetime.date.today().month <= 10
    return r["summer"] if is_summer else r["winter"]


def region_for_country(country: str, ip_timezone: str = "") -> str | None:
    """根据出口国家码 / ipinfo 时区推断 REGIONS 的 key，推不出返回 None。"""
    cc = (country or "").upper()
    if cc in _COUNTRY_TO_REGION:
        return _COUNTRY_TO_REGION[cc]
    if cc == "US":
        # 美国按 ipinfo 时区细分东西部
        if ip_timezone in ("America/Los_Angeles", "America/Denver", "America/Phoenix"):
            return "US-WEST"
        return "US-EAST"
    if ip_timezone in _TZ_TO_REGION:
        return _TZ_TO_REGION[ip_timezone]
    return None


def region_params(region_key: str, is_summer: bool | None = None) -> dict:
    """生成 /browser/update/partial 要写的地区指纹字段。"""
    r = REGIONS[region_key]
    return {
        "isIpCreateTimeZone": False,
        "timeZone": r["tz"],
        "timeZoneOffset": region_offsets(region_key, is_summer),
        "isIpCreateLanguage": False,
        "languages": r["lang"],
        "isIpCreateDisplayLanguage": False,
        "displayLanguages": r["display"],
    }


# ---------------------------------------------------------------- BitBrowser API

def bb_call(path: str, payload=None, timeout: int = 30) -> dict:
    """调用 BitBrowser Local API。强制绕过系统代理（v2rayN 等会劫持 127.0.0.1 请求）。"""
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
            f"  1) 客户端已启动（窗口标题 BitBrowser | Antidetect Browser）\n"
            f"  2) 系统设置 → Local API 已开启\n"
            f"  原始错误: {e.reason}") from e
    except json.JSONDecodeError as e:
        raise RuntimeError(f"BitBrowser 返回的不是 JSON: {e}") from e


def check_api() -> dict:
    """探测 API 可用性。返回 {ok, count} 或 {ok:False, error, hint}。"""
    try:
        data = bb_call("/browser/list", {"page": 0, "pageSize": 1})
        if not data.get("success"):
            return {"ok": False, "error": data.get("msg", "未知错误"),
                    "hint": "需要在客户端登录并开启 Local API 鉴权"}
        return {"ok": True, "count": (data.get("data") or {}).get("totalNum", 0)}
    except Exception as e:
        return {"ok": False, "error": str(e)}


def window_detail(window_id: str) -> dict:
    """取窗口详情；失败返回 {}。"""
    try:
        return bb_call("/browser/detail", {"id": window_id}).get("data") or {}
    except Exception:
        return {}
