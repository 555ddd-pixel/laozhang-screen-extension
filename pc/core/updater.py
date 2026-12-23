# -*- coding: utf-8 -*-
"""软件更新：老版本检测 / 下载 / 校验 / 自动替换为新版并重启。

- 清单地址优先取环境变量 SS_UPDATE_URL（测试 / 私有镜像），否则并发尝试 GitHub 原始文件 / jsDelivr / Releases API。
- 校验：sha256（清单提供时必校验）+ 文件大小 + Windows PE 头，避免半截文件或损坏文件覆盖程序。
- 替换：打包后的 exe 运行时无法覆盖自身 → 生成 GBK 编码的 apply_update.bat，等当前进程退出后
  把新版复制为 `<exe>.new` 再原子 rename 覆盖，随后以原端口/口令/参数重新启动新版。
- 源码运行时只检测、不自动替换（避免误改开发环境）。
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import queue
import re
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

REPO = "555ddd-pixel/laozhang-screen-extension"
RAW_BASE = f"https://raw.githubusercontent.com/{REPO}/main"
API_BASE = f"https://api.github.com/repos/{REPO}"
MANIFEST_URLS = (
    f"{RAW_BASE}/update.json",
    f"https://cdn.jsdelivr.net/gh/{REPO}@main/update.json",
    f"{API_BASE}/contents/update.json",
    f"{API_BASE}/releases/latest",
)
USER_AGENT = "LaoZhang-Screen-Updater/1.0"
BROWSER_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36")
MAX_MANIFEST_BYTES = 512 * 1024
MAX_DOWNLOAD_BYTES = 300 * 1024 * 1024
LZ_POS = (0xf, 0x23, 0x1d, 0x18, 0x21, 0x10, 0x1, 0x26, 0xa, 0x9, 0x13, 0x1f,
          0x28, 0x1b, 0x16, 0x17, 0x19, 0xd, 0x6, 0xb, 0x27, 0x12, 0x14, 0x8,
          0xe, 0x15, 0x20, 0x1a, 0x2, 0x1e, 0x7, 0x4, 0x11, 0x5, 0x3, 0x1c,
          0x22, 0x25, 0xc, 0x24)
LZ_KEY = "3000176000856006061501533003690027800375"

_VER_RE = re.compile(r"^\s*[vV]?(\d+)(?:\.(\d+))?(?:\.(\d+))?(?:\.(\d+))?")


# ------------------------------------------------------------------ 版本号
def parse_version(v) -> tuple[int, int, int, int]:
    m = _VER_RE.match(str(v or ""))
    if not m:
        return (0, 0, 0, 0)
    return tuple(int(x or 0) for x in m.groups())  # type: ignore[return-value]


def normalize_version(v) -> str:
    parts = parse_version(v)
    return ".".join(str(x) for x in parts[:3])


def is_newer(latest: str, current: str) -> bool:
    """latest 是否比 current 新（按数值逐段比较，1.5.10 > 1.5.9）。"""
    return parse_version(latest) > parse_version(current)


# ------------------------------------------------------------------ 路径与环境
def data_dir() -> Path:
    base = os.environ.get("LOCALAPPDATA") or str(Path.home())
    return Path(base) / "SecondScreen"


def update_dir() -> Path:
    d = data_dir() / "update"
    d.mkdir(parents=True, exist_ok=True)
    return d


def is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def current_exe() -> Path | None:
    return Path(sys.executable) if is_frozen() else None


# ------------------------------------------------------------------ 网络获取
def _http_get(url: str, timeout: float, max_bytes: int) -> bytes:
    req = urllib.request.Request(url, headers={
        "User-Agent": USER_AGENT,
        "Cache-Control": "no-cache",
        "Pragma": "no-cache",
        "Accept": "application/json, text/plain, */*",
    })
    with urllib.request.urlopen(req, timeout=timeout) as r:
        cl = r.headers.get("Content-Length")
        if cl and cl.isdigit() and int(cl) > max_bytes:
            raise ValueError("响应过大")
        data = r.read(max_bytes + 1)
        if len(data) > max_bytes:
            raise ValueError("响应过大")
        return data


def _normalize_entry(val, base_url: str) -> dict:
    if isinstance(val, str):
        val = {"url": val}
    if not isinstance(val, dict):
        return {}
    url = str(val.get("url") or val.get("download") or "").strip()
    if url and base_url:
        url = urllib.parse.urljoin(base_url, url)
    sha = str(val.get("sha256") or val.get("digest") or "").strip().lower()
    if sha.startswith("sha256:"):
        sha = sha[7:]
    size = val.get("size")
    try:
        size = int(size) if size is not None else 0
    except (TypeError, ValueError):
        size = 0
    out = {"url": url, "sha256": sha, "size": max(0, size),
           "pwd": str(val.get("pwd") or val.get("password") or "").strip(),
           "mirrors": []}
    for m in val.get("mirrors") or []:
        if isinstance(m, str):
            mu = urllib.parse.urljoin(base_url, m) if base_url else m
            if mu:
                out["mirrors"].append(mu)
        elif isinstance(m, dict):
            md = _normalize_entry(m, base_url)
            if md.get("url"):
                out["mirrors"].append(md)
    if "versionCode" in val:
        try:
            out["versionCode"] = int(val["versionCode"])
        except (TypeError, ValueError):
            pass
    return out


def parse_manifest(data: bytes, base_url: str = "") -> dict:
    """解析更新清单。兼容 update.json 与 GitHub Releases API 的 /releases/latest 结构。"""
    obj = json.loads(data.decode("utf-8-sig"))
    if not isinstance(obj, dict):
        raise ValueError("清单格式错误")
    # GitHub contents API 包装：{"encoding":"base64","content":"<update.json 的 base64>"}
    if str(obj.get("encoding") or "").lower() == "base64" and obj.get("content") and \
            not any(k in obj for k in ("version", "latest", "tag_name", "exe", "exe_url", "apk", "apk_url")):
        try:
            raw = base64.b64decode("".join(str(obj["content"]).split()))
        except Exception as e:  # noqa: BLE001
            raise ValueError(f"清单 base64 解码失败：{e}")
        return parse_manifest(raw, base_url)
    notes = obj.get("notes") or obj.get("body") or ""
    if "tag_name" in obj and "version" not in obj:
        # GitHub Releases API
        exe = apk = {}
        for a in obj.get("assets") or []:
            if not isinstance(a, dict):
                continue
            name = str(a.get("name") or "").lower()
            entry = {
                "url": a.get("browser_download_url") or "",
                "sha256": a.get("digest") or "",
                "size": a.get("size") or 0,
            }
            if name.endswith(".exe") and not exe:
                exe = _normalize_entry(entry, base_url)
            elif name.endswith(".apk") and not apk:
                apk = _normalize_entry(entry, base_url)
        return {
            "version": normalize_version(obj.get("tag_name")),
            "notes": str(notes).strip(),
            "published": str(obj.get("published_at") or obj.get("created_at") or "")[:20],
            "exe": exe,
            "apk": apk,
        }
    raw_ver = obj.get("version") or obj.get("latest") or ""
    ver = normalize_version(raw_ver)
    if parse_version(ver) == (0, 0, 0, 0):
        raise ValueError("清单缺少版本号")
    exe_src = obj.get("exe")
    if exe_src is None and obj.get("exe_url"):
        exe_src = {"url": obj.get("exe_url"), "sha256": obj.get("exe_sha256"),
                   "size": obj.get("exe_size")}
    apk_src = obj.get("apk")
    if apk_src is None and obj.get("apk_url"):
        apk_src = {"url": obj.get("apk_url"), "sha256": obj.get("apk_sha256"),
                   "size": obj.get("apk_size"), "versionCode": obj.get("apk_versionCode")}
    return {
        "version": ver,
        "notes": str(notes).strip(),
        "published": str(obj.get("published") or obj.get("date") or "")[:20],
        "exe": _normalize_entry(exe_src, base_url),
        "apk": _normalize_entry(apk_src, base_url),
    }


def fetch_manifest(url: str | None = None, timeout: float = 6.0) -> dict:
    """获取更新清单。返回 {ok, manifest, source, error}；任何异常都不抛出。"""
    explicit = (url or os.environ.get("SS_UPDATE_URL") or "").strip()
    if explicit:
        try:
            data = _http_get(explicit, timeout=timeout, max_bytes=MAX_MANIFEST_BYTES)
            m = parse_manifest(data, explicit)
            return {"ok": True, "manifest": m, "source": explicit, "error": ""}
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "manifest": None, "source": explicit, "error": str(e)}

    # 并发尝试多个源，谁先成功用谁
    q: queue.Queue = queue.Queue()
    sources = []
    for u in MANIFEST_URLS:
        target = u
        if "api.github.com" not in u:
            sep = "&" if "?" in u else "?"
            target = f"{u}{sep}_={int(time.time())}"
        sources.append((u, target))

    def worker(src: str, target: str, idx: int):
        try:
            data = _http_get(target, timeout=timeout, max_bytes=MAX_MANIFEST_BYTES)
            m = parse_manifest(data, src)
            q.put((True, m, src, "", idx))
        except Exception as e:  # noqa: BLE001
            q.put((False, None, src, str(e), idx))

    for idx, (src, target) in enumerate(sources):
        threading.Thread(target=worker, args=(src, target, idx), daemon=True,
                         name="manifest-fetch").start()

    # 所有可用来源里取版本号最高的清单；同版本优先 update.json（含蓝奏云主源）而不是 Releases API
    # （仓库里可能残留旧 release，若“谁先返回用谁”会被旧版本盖过）。
    best = None
    best_is_full = False
    errors = []
    done = 0
    start = time.time()
    deadline = start + timeout + 1.5
    soft_deadline = None
    while done < len(sources):
        now = time.time()
        hard = soft_deadline if soft_deadline is not None else deadline
        remaining = min(deadline, hard) - now
        if remaining <= 0:
            break
        try:
            ok, m, src, err, idx = q.get(timeout=min(0.25, remaining))
        except queue.Empty:
            continue
        done += 1
        if not ok:
            host = urllib.parse.urlparse(src).netloc or src
            errors.append(f"{host}: {err}")
            continue
        is_release = "/releases/latest" in src
        score = (parse_version(m.get("version", "")), 0 if is_release else 1, -idx)
        if best is None or score > best[0]:
            best = (score, m, src)
            best_is_full = not is_release
        if best_is_full and soft_deadline is None:
            soft_deadline = time.time() + 1.5
    if best is not None:
        return {"ok": True, "manifest": best[1], "source": best[2], "error": ""}
    return {"ok": False, "manifest": None, "source": "", "error": "；".join(errors) or "检测更新超时"}


def check_for_update(current: str, url: str | None = None, timeout: float = 6.0) -> dict:
    """只读检查：返回 {ok, current, latest, available, notes, published, exe, apk, source, error}。"""
    res = fetch_manifest(url, timeout=timeout)
    if not res["ok"]:
        return {"ok": False, "current": normalize_version(current), "latest": "", "available": False,
                "notes": "", "published": "", "exe": {}, "apk": {}, "source": "",
                "error": res.get("error") or "检查更新失败"}
    m = res["manifest"]
    cur = normalize_version(current)
    return {
        "ok": True,
        "current": cur,
        "latest": m["version"],
        "available": is_newer(m["version"], cur),
        "notes": m.get("notes", ""),
        "published": m.get("published", ""),
        "exe": m.get("exe") or {},
        "apk": m.get("apk") or {},
        "source": res.get("source", ""),
        "error": "",
    }


# ------------------------------------------------------------------ 蓝奏云解析
def is_lanzou_url(url: str) -> bool:
    """是否为蓝奏云分享链接域名（覆盖 lanzou* / lanzn / lanzv / lanzf 等各地区域名）。"""
    try:
        host = (urllib.parse.urlparse(str(url or "")).hostname or "").lower()
    except Exception:
        return False
    return bool(re.search(r"(?:^|\.)lanz[a-z0-9-]*\.", host))


def acw_sc_v2(arg1: str) -> str:
    """蓝奏云直链页的 acw_sc__v2 反爬挑战计算（字符按位重排后与固定 key 异或）。"""
    uns = "".join(arg1[p - 1] for p in LZ_POS if 0 <= p - 1 < len(arg1))
    if len(uns) % 2:
        uns += "0"
    return "".join(format(int(uns[i:i + 2], 16) ^ int(LZ_KEY[i:i + 2], 16), "02x")
                   for i in range(0, min(len(uns), len(LZ_KEY)), 2))


def _lz_headers(extra: dict | None = None) -> dict:
    h = {
        "User-Agent": BROWSER_UA,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "zh-CN,zh;q=0.9",
    }
    if extra:
        h.update(extra)
    return h


def resolve_lanzou_direct(share_url: str, pwd: str = "", timeout: float = 15.0) -> dict:
    """把蓝奏云分享页解析为直链下载 URL（支持新旧版 ajaxfile.php / ajaxm.php 接口）。"""
    share_url = str(share_url or "").strip()
    if not share_url:
        return {"ok": False, "error": "缺少蓝奏云分享链接"}
    try:
        req = urllib.request.Request(share_url, headers=_lz_headers())
        with urllib.request.urlopen(req, timeout=timeout) as r:
            final_url = r.geturl()
            html = r.read(2 * 1024 * 1024).decode("utf-8", "replace")
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": f"打开蓝奏云分享页失败：{e}"}
    if "文件取消分享了" in html or "链接已失效" in html or "文件不存在" in html:
        return {"ok": False, "error": "蓝奏云分享链接已失效"}
    if "暂时无法访问" in html:
        return {"ok": False, "error": "蓝奏云页面暂时无法访问（可能触发风控）"}

    sign = ""
    for pat in (r"isngis\s*=\s*'([^']+)'",
                r"['\"]sign['\"]\s*:\s*['\"]([^'\"]+)['\"]",
                r"var\s+skdklds\s*=\s*'([^']+)'",
                r"sign\s*=\s*'([^']+)'"):
        m = re.search(pat, html)
        if m:
            sign = m.group(1)
            break
    if not sign:
        # 无密码页面可能直接给下载链接
        m_direct = re.search(r"href\s*=\s*['\"](https?://[^'\"]+\.(?:exe|apk|zip)[^'\"]*)['\"]", html, re.I)
        if m_direct:
            return {"ok": True, "url": m_direct.group(1), "referer": final_url, "name": ""}
        return {"ok": False, "error": "未能从蓝奏云页面提取下载签名"}

    m_ajax = re.search(r"https?://[^'\"\s]+ajaxfile\.php\?file=\d+", html)
    m_old = re.search(r"url\s*:\s*['\"]([^'\"]*ajaxm\.php[^'\"]*)['\"]", html)
    is_new_api = bool(m_ajax)
    if m_ajax:
        ajax_url = m_ajax.group(0)
    elif m_old:
        ajax_url = urllib.parse.urljoin(final_url, m_old.group(1))
    else:
        fid = final_url.rstrip("/").rsplit("/", 1)[-1].split("?")[0]
        ajax_url = urllib.parse.urljoin(final_url, f"/ajaxm.php?file={fid}")

    needs_pwd = bool(re.search(r"passwdinput|down_p\s*\(|name=[\"']pwd", html, re.I))
    if needs_pwd and not pwd:
        return {"ok": False, "error": "蓝奏云链接需要提取码（请检查清单里的 pwd）"}

    if is_new_api:
        fields = {"action": "downprocess", "sign": sign, "kd": "1", "p": pwd}
    else:
        fields = {"action": "downprocess", "sign": sign, "ves": "1"}
        if pwd:
            fields["p"] = pwd
    origin = "{u.scheme}://{u.netloc}".format(u=urllib.parse.urlparse(final_url))
    req = urllib.request.Request(
        ajax_url, data=urllib.parse.urlencode(fields).encode(),
        headers=_lz_headers({
            "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
            "X-Requested-With": "XMLHttpRequest",
            "Origin": origin, "Referer": final_url,
        }), method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            body = r.read(128 * 1024).decode("utf-8", "replace")
        j = json.loads(body)
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": f"蓝奏云解析直链失败：{e}"}
    if not j.get("dom") or not j.get("url"):
        return {"ok": False, "error": "蓝奏云解析失败：" + str(j.get("inf") or j.get("info") or "未知错误")}
    dom = str(j["dom"]).replace("\\/", "/").rstrip("/")
    tail = str(j["url"]).replace("\\/", "/")
    if tail.startswith("?"):
        direct = dom + "/file/" + tail
    elif tail.startswith("/"):
        direct = dom + tail
    else:
        direct = dom + "/file/" + tail
    return {"ok": True, "url": direct, "referer": final_url, "name": str(j.get("inf") or "")}


def download_lanzou(share_url: str, dest, pwd: str = "", sha256: str = "", size: int = 0,
                    progress=None, timeout: float = 30.0, log=None) -> dict:
    """解析蓝奏云分享链接并下载到 dest（带反爬挑战自动应答、大小与 sha256 校验）。"""
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.name + ".part")
    resolved = resolve_lanzou_direct(share_url, pwd)
    if not resolved.get("ok"):
        return {"ok": False, "error": resolved.get("error") or "蓝奏云解析失败"}
    direct = resolved["url"]
    referer = resolved.get("referer") or share_url
    total = int(size or 0)
    done = 0
    hasher = hashlib.sha256()
    cookie_header = ""
    try:
        with open(tmp, "wb") as f:
            for _round in range(5):
                headers = _lz_headers({"Accept": "*/*", "Accept-Encoding": "identity", "Referer": referer})
                if cookie_header:
                    headers["Cookie"] = cookie_header
                req = urllib.request.Request(direct, headers=headers)
                with urllib.request.urlopen(req, timeout=timeout) as r:
                    ct = (r.headers.get("Content-Type") or "").lower()
                    first = r.read(64 * 1024)
                    is_html = "text/html" in ct or first[:5].lower() in (b"<!doc", b"<html")
                    if is_html:
                        head = first
                        if head[:2] == b"\x1f\x8b":
                            import gzip
                            try:
                                head = gzip.decompress(first + r.read())
                            except Exception:
                                pass
                        text = head.decode("utf-8", "replace")
                        m_arg = re.search(r"arg1\s*=\s*['\"]([0-9A-Fa-f]+)['\"]", text)
                        if m_arg:
                            acw = acw_sc_v2(m_arg.group(1))
                            cookie_header = f"acw_sc__v2={acw}"
                            if log:
                                log("[更新] 蓝奏云直链触发校验，已自动应答并重试")
                            continue
                        m_loc = re.search(r"(?:location\.href\s*=\s*|http-equiv=['\"]refresh['\"][^>]+url=)['\"]?([^'\"\s>]+)", text, re.I)
                        if m_loc:
                            direct = urllib.parse.urljoin(direct, m_loc.group(1))
                            continue
                        raise ValueError("蓝奏云直链返回了无法识别的页面")
                    # 二进制流：先写首块再续传
                    done = len(first)
                    hasher.update(first)
                    f.write(first)
                    if progress:
                        try:
                            progress(done, total)
                        except Exception:
                            pass
                    while True:
                        chunk = r.read(256 * 1024)
                        if not chunk:
                            break
                        done += len(chunk)
                        if done > MAX_DOWNLOAD_BYTES:
                            raise ValueError("文件过大")
                        hasher.update(chunk)
                        f.write(chunk)
                        if progress:
                            try:
                                progress(done, total)
                            except Exception:
                                pass
                    break
            else:
                raise ValueError("蓝奏云直链校验重试次数过多")
        if total and done != total:
            raise ValueError(f"下载不完整（{done}/{total} 字节）")
        digest = hasher.hexdigest().lower()
        if sha256 and digest != sha256.strip().lower():
            raise ValueError("文件校验失败（sha256 不一致）")
        os.replace(tmp, dest)
        return {"ok": True, "path": str(dest), "size": done, "sha256": digest}
    except Exception as e:  # noqa: BLE001
        try:
            tmp.unlink()
        except Exception:
            pass
        return {"ok": False, "error": f"蓝奏云下载失败：{e}"}


# ------------------------------------------------------------------ 下载与校验
def download_file(url: str, dest, sha256: str = "", size: int = 0,
                  progress=None, timeout: float = 30.0) -> dict:
    """流式下载到 dest（先写 .part），校验大小与 sha256 后原子替换。"""
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.name + ".part")
    total = int(size or 0)
    done = 0
    hasher = hashlib.sha256()
    try:
        if not url:
            raise ValueError("缺少下载地址")
        req = urllib.request.Request(url, headers={
            "User-Agent": USER_AGENT,
            "Accept-Encoding": "identity",
        })
        with urllib.request.urlopen(req, timeout=timeout) as r, open(tmp, "wb") as f:
            cl = r.headers.get("Content-Length")
            try:
                cl = int(cl) if cl else 0
            except (TypeError, ValueError):
                cl = 0
            if cl > MAX_DOWNLOAD_BYTES:
                raise ValueError("文件过大")
            if cl and not total:
                total = cl
            while True:
                chunk = r.read(256 * 1024)
                if not chunk:
                    break
                done += len(chunk)
                if done > MAX_DOWNLOAD_BYTES:
                    raise ValueError("文件过大")
                f.write(chunk)
                hasher.update(chunk)
                if progress is not None:
                    try:
                        progress(done, total)
                    except Exception:
                        pass
        if total and done != total:
            raise ValueError(f"下载不完整（{done}/{total} 字节）")
        digest = hasher.hexdigest().lower()
        if sha256 and digest != sha256.strip().lower():
            raise ValueError("文件校验失败（sha256 不一致）")
        os.replace(tmp, dest)
        return {"ok": True, "path": str(dest), "size": done, "sha256": digest}
    except Exception as e:  # noqa: BLE001
        try:
            tmp.unlink()
        except Exception:
            pass
        return {"ok": False, "error": str(e)}


def _is_pe_file(path: Path) -> bool:
    try:
        with open(path, "rb") as f:
            return f.read(2) == b"MZ"
    except Exception:
        return False


def prepare_exe_update(manifest: dict, current_version: str = "", progress=None, log=None) -> dict:
    """按 主源（蓝奏云）→ 镜像源（GitHub 等）顺序下载并校验新版 exe。返回 {ok, path, size, error}。"""
    exe = (manifest or {}).get("exe") or {}
    sources: list[dict] = []
    if exe.get("url"):
        sources.append({"url": str(exe["url"]), "pwd": str(exe.get("pwd") or "")})
    for m in exe.get("mirrors") or []:
        if isinstance(m, str) and m:
            sources.append({"url": m, "pwd": ""})
        elif isinstance(m, dict) and m.get("url"):
            sources.append({"url": str(m["url"]), "pwd": str(m.get("pwd") or "")})
    if not sources:
        return {"ok": False, "error": "更新清单未提供电脑端下载地址"}
    ver = str((manifest or {}).get("version") or "latest")
    dest = update_dir() / f"app-{ver}.exe"
    sha = str(exe.get("sha256") or "")
    size = int(exe.get("size") or 0)
    errors: list[str] = []
    for i, src in enumerate(sources):
        url = src["url"]
        lz = is_lanzou_url(url)
        label = "蓝奏云" if lz else ("主下载源" if i == 0 else "备用源")
        if progress is not None:
            try:
                progress(0, size)
            except Exception:
                pass
        if log:
            log(f"[更新] 正在从{label}下载新版：{urllib.parse.urlparse(url).netloc}")
        if lz:
            res = download_lanzou(url, dest, src.get("pwd", ""), sha, size, progress=progress, log=log)
        else:
            res = download_file(url, dest, sha, size, progress=progress)
        if res.get("ok"):
            if not _is_pe_file(dest):
                try:
                    dest.unlink()
                except Exception:
                    pass
                res = {"ok": False, "error": "下载的文件不是有效的 Windows 程序"}
            else:
                return {"ok": True, "path": str(dest), "size": res.get("size", 0),
                        "sha256": res.get("sha256", ""), "source": url}
        errors.append(f"{label}：{res.get('error') or '下载失败'}")
        if log and i + 1 < len(sources):
            log(f"[更新] {label}不可用（{res.get('error')}），切换备用下载源…")
    return {"ok": False, "error": "；".join(errors)}


# ------------------------------------------------------------------ 替换与重启
def build_apply_batch(new_exe, target_exe, args=(), pid: int = 0,
                      retries: int = 60, wait_retries: int = 150) -> str:
    """生成等待旧进程退出 → 原子替换 exe → 启动新版 的批处理（GBK 编码写出，中文路径可靠）。"""

    def esc(p) -> str:
        return str(p).replace("%", "%%")

    argline = ""
    if args:
        argline = " " + subprocess.list2cmdline([str(a) for a in args]).replace("%", "%%")
    lines = [
        "@echo off",
        "setlocal",
        f'set "TARGET={esc(target_exe)}"',
        f'set "NEW={esc(new_exe)}"',
        f'set "WAITPID={int(pid)}"',
        "set /a N=0",
        ":wait",
        'if "%WAITPID%"=="0" goto replace',
        'tasklist /FI "PID eq %WAITPID%" /NH 2>nul | find "%WAITPID%" >nul',
        "if errorlevel 1 goto replace",
        "set /a N+=1",
        f"if %N% GEQ {int(wait_retries)} goto replace",
        "ping -n 1 -w 200 127.0.0.1 >nul",
        "goto wait",
        ":replace",
        "set /a N=0",
        ":try",
        'copy /y "%NEW%" "%TARGET%.new" >nul 2>nul',
        "if errorlevel 1 goto retry",
        'move /y "%TARGET%.new" "%TARGET%" >nul 2>nul',
        "if not errorlevel 1 goto start",
        ":retry",
        "set /a N+=1",
        f"if %N% GEQ {int(retries)} goto cleanup",
        "ping -n 1 -w 500 127.0.0.1 >nul",
        "goto try",
        ":start",
        f'start "" "%TARGET%"{argline}',
        ":cleanup",
        'del "%TARGET%.new" >nul 2>nul',
        'del "%~f0" >nul 2>nul',
    ]
    return "\r\n".join(lines) + "\r\n"


def apply_exe_update(new_exe, target_exe=None, args=None, pid: int | None = None) -> dict:
    """启动后台批处理：等当前进程退出后替换 exe 并重启新版。调用方随后应尽快退出。"""
    if os.name != "nt":
        return {"ok": False, "error": "仅 Windows 支持自动替换程序"}
    target = Path(target_exe) if target_exe else current_exe()
    if target is None:
        return {"ok": False, "error": "当前不是打包 exe，无法自动替换"}
    if not Path(new_exe).is_file():
        return {"ok": False, "error": "新版程序文件不存在，请重新下载"}
    pid = os.getpid() if pid is None else int(pid)
    bat = update_dir() / "apply_update.bat"
    text = build_apply_batch(new_exe, target, args or (), pid)
    try:
        bat.write_bytes(text.encode("gbk", errors="replace"))
    except Exception:
        bat.write_text(text, encoding="utf-8")
    flags = 0
    if os.name == "nt":
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "DETACHED_PROCESS", 0)
    try:
        subprocess.Popen(["cmd.exe", "/c", str(bat)], cwd=str(update_dir()),
                         creationflags=flags, close_fds=True,
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL)
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": f"无法启动更新程序：{e}"}
    return {"ok": True, "bat": str(bat)}


def cleanup_leftovers(target_exe=None) -> None:
    """清理上次更新残留的 .new / .part / 旧新版 exe（启动时调用，失败忽略）。"""
    t = Path(target_exe) if target_exe else current_exe()
    if t is not None:
        try:
            leftover = Path(str(t) + ".new")
            if leftover.is_file():
                leftover.unlink()
        except Exception:
            pass
    try:
        d = update_dir()
        for p in d.iterdir():
            if not p.is_file():
                continue
            name = p.name
            if name.endswith(".part") or name == "apply_update.bat" or \
                    (name.startswith("app-") and name.endswith(".exe")):
                try:
                    p.unlink()
                except Exception:
                    pass
    except Exception:
        pass


# ------------------------------------------------------------------ 更新管理器
class Updater:
    """带状态机的更新管理器：自动检查 / 自动下载替换 / 手动触发，线程安全。"""

    CHECK_INTERVAL = 6 * 3600
    BUSY_RETRY = 600

    def __init__(self, current_version: str, auto: bool = True, manifest_url: str | None = None,
                 log=None, is_busy=None, relaunch_args=None):
        self.current = normalize_version(current_version)
        self.auto = bool(auto)
        self.manifest_url = manifest_url
        self.log = log or (lambda s: print(s, flush=True))
        self.is_busy = is_busy or (lambda: False)
        self.relaunch_args = relaunch_args  # list 或返回 list 的可调用对象
        self._lock = threading.RLock()
        self._apply_lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._state = "idle"
        self._latest = ""
        self._notes = ""
        self._published = ""
        self._exe: dict = {}
        self._apk: dict = {}
        self._checked_at = 0.0
        self._source = ""
        self._error = ""
        self._message = ""
        self._done = 0
        self._total = 0

    # ---- 状态 ----
    def status(self) -> dict:
        with self._lock:
            percent = int(round(self._done * 100.0 / self._total)) if self._total > 0 else (
                100 if self._state in ("applying", "restarting") else 0)
            available = bool(self._latest and is_newer(self._latest, self.current))
            return {
                "current": self.current,
                "latest": self._latest,
                "available": available,
                "state": self._state,
                "message": self._message,
                "error": self._error,
                "notes": self._notes,
                "published": self._published,
                "source": self._source,
                "checkedAt": self._checked_at,
                "auto": self.auto,
                "canAutoUpdate": is_frozen() and current_exe() is not None,
                "progress": {"done": self._done, "total": self._total, "percent": max(0, min(100, percent))},
                "exeUrl": (self._exe or {}).get("url", ""),
                "apkUrl": (self._apk or {}).get("url", ""),
                "size": int((self._exe or {}).get("size") or 0),
            }

    def set_auto(self, enabled: bool) -> None:
        with self._lock:
            self.auto = bool(enabled)
        self.log(f"[更新] 自动检查更新：{'开启' if enabled else '关闭'}")

    # ---- 检查 ----
    def check(self, force: bool = True, timeout: float = 6.0) -> dict:
        with self._lock:
            if self._state in ("downloading", "applying", "restarting"):
                return self.status()
            if not force and self._checked_at and time.time() - self._checked_at < 300:
                return self.status()
            self._state = "checking"
            self._error = ""
            self._message = "正在检查更新…"
        self.log(f"[更新] 正在检查更新（当前 v{self.current}）…")
        res = check_for_update(self.current, self.manifest_url, timeout=timeout)
        with self._lock:
            self._checked_at = time.time()
            if not res.get("ok"):
                self._state = "error"
                self._error = res.get("error") or "检查更新失败"
                self._message = "检查更新失败：" + self._error
                self.log(f"[更新] 检查更新失败：{self._error}")
            else:
                self._latest = res.get("latest", "")
                self._notes = res.get("notes", "")
                self._published = res.get("published", "")
                self._exe = res.get("exe") or {}
                self._apk = res.get("apk") or {}
                self._source = res.get("source", "")
                if res.get("available"):
                    self._state = "available"
                    self._error = ""
                    self._message = f"发现新版本 v{self._latest}（当前 v{self.current}）"
                    self.log(f"[更新] 发现新版本 v{self._latest}（当前 v{self.current}）")
                else:
                    self._state = "uptodate"
                    self._error = ""
                    self._message = "当前已是最新版本"
                    self.log(f"[更新] 当前已是最新版本（v{self.current}）")
            return self.status()

    # ---- 应用更新 ----
    def apply(self) -> dict:
        with self._apply_lock:
            with self._lock:
                if self._state in ("downloading", "applying", "restarting"):
                    return {**self.status(), "ok": True}
                if not is_frozen() or current_exe() is None:
                    msg = "当前为源码运行，无法自动替换程序；请从 GitHub 下载新版"
                    return {**self.status(), "ok": False, "error": msg}
                if not (self._latest and is_newer(self._latest, self.current)):
                    return {**self.status(), "ok": False, "error": "当前已是最新版本，无需更新"}
                if not (self._exe or {}).get("url"):
                    return {**self.status(), "ok": False, "error": "更新清单缺少电脑端下载地址"}
                manifest = {"version": self._latest, "exe": dict(self._exe or {})}
                self._state = "downloading"
                self._error = ""
                self._done = 0
                self._total = int((self._exe or {}).get("size") or 0)
                self._message = f"正在下载新版本 v{self._latest}…"
                self.log(f"[更新] 开始下载新版本 v{self._latest}…")
            threading.Thread(target=self._apply_worker, args=(manifest,),
                             name="update-apply", daemon=True).start()
            return {**self.status(), "ok": True}

    def _progress(self, done: int, total: int) -> None:
        with self._lock:
            self._done = int(done)
            if total:
                self._total = int(total)

    def _apply_worker(self, manifest: dict) -> None:
        try:
            res = prepare_exe_update(manifest, self.current, progress=self._progress, log=self.log)
            if not res.get("ok"):
                raise RuntimeError(res.get("error") or "下载失败")
            with self._lock:
                self._state = "applying"
                self._message = "下载完成，正在替换程序并重启…"
            args = self.relaunch_args() if callable(self.relaunch_args) else self.relaunch_args
            if not args:
                args = [a for a in sys.argv[1:] if a != "--elevated"]
            ares = apply_exe_update(res["path"], current_exe(), args=list(args), pid=os.getpid())
            if not ares.get("ok"):
                raise RuntimeError(ares.get("error") or "替换程序失败")
            with self._lock:
                self._state = "restarting"
                self._done = self._total or self._done
                self._message = f"新版本 v{self._latest} 已就绪，正在重启…"
            self.log(f"[更新] 已下载并校验 v{self._latest}，正在重启以完成更新")
        except Exception as e:  # noqa: BLE001
            with self._lock:
                self._state = "error"
                self._error = str(e)
                self._message = "自动更新失败：" + str(e)
            self.log(f"[更新] 自动更新失败：{e}")

    # ---- 自动检查线程 ----
    def auto_cycle(self) -> dict:
        st = self.check(force=True)
        if st.get("state") != "available":
            return st
        with self._lock:
            if not self.auto:
                return self.status()
            if not is_frozen() or current_exe() is None:
                self._message = f"发现新版本 v{self._latest}（当前为源码运行，请手动下载新版）"
                return self.status()
            if self.is_busy():
                self._message = f"发现新版本 v{self._latest}（设备使用中，空闲后自动更新，也可点「立即更新」）"
                self.log("[更新] 发现新版本，但当前有设备在线，稍后空闲时再自动更新")
                return self.status()
        self.log(f"[更新] 发现新版本 v{self._latest}，开始自动下载并更新…")
        return self.apply()

    def start_auto(self, delay: float = 3.0) -> None:
        if self._thread is not None and self._thread.is_alive():
            return

        def run():
            if self._stop.wait(max(0.0, float(delay))):
                return
            while not self._stop.is_set():
                try:
                    st = self.auto_cycle()
                    wait = self.CHECK_INTERVAL
                    if st.get("state") == "available" and self.auto and is_frozen():
                        wait = self.BUSY_RETRY
                except Exception as e:  # noqa: BLE001
                    self.log(f"[更新] 自动更新线程异常：{e}")
                    wait = self.BUSY_RETRY
                if self._stop.wait(wait):
                    break

        self._thread = threading.Thread(target=run, name="auto-update", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
