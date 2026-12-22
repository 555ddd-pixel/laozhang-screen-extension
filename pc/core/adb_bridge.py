# -*- coding: utf-8 -*-
"""
USB 有线连接支持：通过 adb reverse 把手机上的 127.0.0.1:port 反向映射到电脑的 port。
这样手机插着 USB 线（开启 USB 调试）时，App / 浏览器访问 127.0.0.1:port 即可走线缆，
不需要同一局域网，延迟也更稳。

iPhone 没有 adb，走「USB 共享网络」（个人热点用 USB 连接）后会出现一个网卡，
效果等同于有线，直接用 WiFi 的方式连接即可。
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys

_CANDIDATES = [
    "adb",
    "adb.exe",
    os.path.expandvars(r"%LOCALAPPDATA%\Android\Sdk\platform-tools\adb.exe"),
    os.path.expandvars(r"%ANDROID_HOME%\platform-tools\adb.exe"),
    os.path.expandvars(r"%ANDROID_SDK_ROOT%\platform-tools\adb.exe"),
    r"C:\Program Files\Android\platform-tools\adb.exe",
    "/usr/local/bin/adb",
    "/usr/bin/adb",
    os.path.expanduser("~/Library/Android/sdk/platform-tools/adb"),
]


def _bundled_adb() -> str | None:
    """打包后的 exe 自带 adb（PyInstaller 解包目录 adb/），优先使用。"""
    base = getattr(sys, "_MEIPASS", None)
    if not base:
        return None
    name = "adb.exe" if os.name == "nt" else "adb"
    p = os.path.join(base, "adb", name)
    return p if os.path.exists(p) else None


def find_adb() -> str | None:
    bundled = _bundled_adb()
    if bundled:
        return bundled
    for c in _CANDIDATES:
        if not c:
            continue
        p = shutil.which(c) if os.sep not in c and "/" not in c else (c if os.path.exists(c) else None)
        if p:
            return p
    return None


def _run(adb: str, args: list[str], timeout: float = 6.0) -> tuple[int, str]:
    try:
        flags = 0
        if sys.platform == "win32":
            flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        cp = subprocess.run([adb] + args, capture_output=True, text=True, timeout=timeout, creationflags=flags)
        out = (cp.stdout or "") + (cp.stderr or "")
        return cp.returncode, out.strip()
    except subprocess.TimeoutExpired:
        return 124, "adb 命令超时"
    except Exception as e:  # noqa: BLE001
        return 1, f"adb 执行失败: {e}"


def list_devices(adb: str) -> list[str]:
    rc, out = _run(adb, ["devices"])
    if rc != 0:
        return []
    serials = []
    for line in out.splitlines()[1:]:
        line = line.strip()
        if not line or line.startswith("*"):
            continue
        parts = re.split(r"\s+", line)
        if len(parts) >= 2 and parts[1] == "device":
            serials.append(parts[0])
    return serials


def setup_reverse(port: int) -> dict:
    """对所有 USB 已授权设备执行 adb reverse tcp:port tcp:port。"""
    adb = find_adb()
    if not adb:
        return {"ok": False, "adb": None, "devices": [], "message": "未找到 adb。安装 Android SDK platform-tools 后重试；或改用 WiFi 扫码连接。"}
    devices = list_devices(adb)
    if not devices:
        return {"ok": False, "adb": adb, "devices": [], "message": "未检测到已授权的 USB 设备。请用数据线连接手机并开启「USB 调试」，手机上点允许后重试。"}
    ok_devices, errors = [], []
    for serial in devices:
        rc, out = _run(adb, ["-s", serial, "reverse", f"tcp:{port}", f"tcp:{port}"])
        if rc == 0:
            ok_devices.append(serial)
        else:
            errors.append(f"{serial}: {out or '失败'}")
    if ok_devices:
        return {
            "ok": True, "adb": adb, "devices": ok_devices,
            "message": f"USB 隧道已建立（{len(ok_devices)} 台设备）。手机端地址填 127.0.0.1:{port} 或扫 USB 二维码。",
        }
    return {"ok": False, "adb": adb, "devices": [], "message": "adb reverse 失败：" + "; ".join(errors)}


def teardown_reverse(port: int):
    adb = find_adb()
    if not adb:
        return
    for serial in list_devices(adb):
        _run(adb, ["-s", serial, "reverse", "--remove", f"tcp:{port}"])
