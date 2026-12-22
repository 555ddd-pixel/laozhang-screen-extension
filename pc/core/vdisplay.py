# -*- coding: utf-8 -*-
"""虚拟显示器 / 扩展屏管理（Windows）。

作用：把平板当“真正的第二块桌面”（扩展屏）而不是主屏复制。
- 检测系统里是否有虚拟显示器适配器（Virtual Display Driver / VDD by MTT）
- 没有时自动安装内置驱动（pc/drivers/vdd -> C:\\VirtualDisplayDriver，SetupAPI 根枚举安装，需要管理员）
- 一键切换 Windows 显示模式（DisplaySwitch /extend 等）并定位扩展屏
- 把 VDD 刷新率切到较高档（默认 120Hz），让自动帧率能跟随平板刷新率上限
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

from .capture import list_monitors, is_virtual_monitor

VDD_INSTALL_DIR = Path(r"C:\VirtualDisplayDriver")
VDD_HWID = r"Root\MttVDD"
DRIVER_FILES = ("MttVDD.inf", "MttVDD.dll", "MttVDD.cat", "vdd_settings.xml")
MODE_NAMES = {"extend": "扩展", "clone": "复制", "internal": "仅电脑屏幕", "external": "仅第二屏幕"}
_INSTALL_LOCK = threading.RLock()


def driver_source_dir() -> Path:
    """驱动文件目录：打包后在 sys._MEIPASS/drivers/vdd，源码在 pc/drivers/vdd。"""
    base = getattr(sys, "_MEIPASS", None)
    if base:
        p = Path(base) / "drivers" / "vdd"
        if p.is_dir():
            return p
    return Path(__file__).resolve().parent.parent / "drivers" / "vdd"


def is_admin() -> bool:
    if sys.platform != "win32":
        return False
    try:
        import ctypes
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def _shell_execute_runas(exe: str, params: str, cwd: str) -> int:
    """调用 ShellExecuteW(..., "runas", ...) 请求 UAC 提权，返回 ShellExecute 返回码（>32 成功）。"""
    try:
        import ctypes
        from ctypes import wintypes

        fn = ctypes.WinDLL("shell32", use_last_error=True).ShellExecuteW
        fn.restype = ctypes.c_void_p
        fn.argtypes = [wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.LPCWSTR,
                       wintypes.LPCWSTR, ctypes.c_int]
        r = fn(None, "runas", exe, params, cwd, 1)  # SW_SHOWNORMAL
        return int(r or 0)
    except Exception:
        return 0


def request_elevation(args: list[str], entry: str | None = None) -> tuple[bool, int]:
    """请求 UAC 管理员权限并重新启动当前程序。

    - 打包后（exe）：直接以 sys.executable 重新启动，参数原样透传
    - 源码运行：以当前 Python 解释器重新执行 entry（默认 pc/app.py）
    返回 (是否已拉起提权后的新进程, ShellExecute 返回码)；返回码 <= 32 表示失败
    （常见 5 = 用户取消 / 拒绝）。新进程应已拿到管理员令牌，旧进程应尽快退出。
    """
    if sys.platform != "win32":
        return False, 0
    exe = sys.executable
    if getattr(sys, "frozen", False):
        cmd_args = list(args)
    else:
        script = entry or str(Path(__file__).resolve().parent.parent / "app.py")
        cmd_args = [script] + list(args)
    params = subprocess.list2cmdline(cmd_args)
    code = _shell_execute_runas(exe, params, os.getcwd())
    return code > 32, code


# ------------------------------------------------------------------ 适配器枚举
def _enum_adapters() -> list[dict]:
    """枚举显示适配器（含未接入桌面的）：name/desc/id/flags/active。"""
    out: list[dict] = []
    if sys.platform != "win32":
        return out
    try:
        import ctypes
        from .capture import _win_structs

        DISPLAY_DEVICEW, _ = _win_structs()
        u = ctypes.windll.user32
        i = 0
        while True:
            dd = DISPLAY_DEVICEW()
            dd.cb = ctypes.sizeof(DISPLAY_DEVICEW)
            if not u.EnumDisplayDevicesW(None, i, ctypes.byref(dd), 0):
                break
            out.append({
                "index": i, "name": dd.DeviceName, "desc": dd.DeviceString,
                "id": dd.DeviceID, "flags": int(dd.StateFlags),
                "active": bool(dd.StateFlags & 0x1),  # ATTACHED_TO_DESKTOP
            })
            i += 1
    except Exception:
        pass
    return out


def vdd_present() -> bool:
    """系统是否已装虚拟显示器驱动（VDD by MTT，无论当前是否激活）。"""
    for a in _enum_adapters():
        s = (a["desc"] + " " + a["id"]).lower()
        if "virtual display driver" in s or "mttvdd" in s:
            return True
    return False


def vdd_active_device() -> str | None:
    """已接入桌面的 VDD 适配器设备名（如 \\\\.\\DISPLAY18）。"""
    for a in _enum_adapters():
        s = (a["desc"] + " " + a["id"]).lower()
        if a["active"] and ("virtual display driver" in s or "mttvdd" in s):
            return a["name"]
    return None


# ------------------------------------------------------------------ 显示器拓扑
def _safe_monitors() -> list[dict]:
    try:
        return list_monitors()
    except Exception:
        return []


def extended_index(mons: list[dict] | None = None) -> int | None:
    """返回扩展屏（非主屏）在 mss 列表里的索引；没有则返回 None。"""
    mons = _safe_monitors() if mons is None else mons
    for i, m in enumerate(mons):
        if i == 0:
            continue
        if not m.get("is_primary"):
            return i
    return None


def primary_index(mons: list[dict] | None = None) -> int | None:
    mons = _safe_monitors() if mons is None else mons
    for i, m in enumerate(mons):
        if i == 0:
            continue
        if m.get("is_primary"):
            return i
    return 1 if len(mons) > 1 else None


def switch_mode(mode: str) -> bool:
    """调用 Windows DisplaySwitch 切换显示模式。"""
    if sys.platform != "win32" or mode not in MODE_NAMES:
        return False
    try:
        subprocess.Popen(["DisplaySwitch.exe", "/" + mode], close_fds=True)
        return True
    except Exception:
        return False


def _wait_extended(timeout: float = 4.0) -> int | None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        idx = extended_index(_safe_monitors())
        if idx is not None:
            return idx
        time.sleep(0.35)
    return None


# ------------------------------------------------------------------ 刷新率
def set_virtual_refresh(prefer_hz: int = 120) -> int:
    """把 VDD 虚拟屏切到不高于 prefer_hz 的最高刷新率（保持当前分辨率），返回最终 Hz。"""
    if sys.platform != "win32":
        return 0
    dev = vdd_active_device()
    if not dev:
        return 0
    try:
        import ctypes
        from .capture import _win_structs

        _, DEVMODEW = _win_structs()
        u = ctypes.windll.user32
        cur = DEVMODEW()
        cur.dmSize = ctypes.sizeof(DEVMODEW)
        if not u.EnumDisplaySettingsW(dev, -1, ctypes.byref(cur)):
            return 0
        cur_hz = int(cur.dmDisplayFrequency)
        if cur_hz >= prefer_hz:
            return cur_hz
        best = None
        best_hz = 0
        n = 0
        while True:
            dm = DEVMODEW()
            dm.dmSize = ctypes.sizeof(DEVMODEW)
            if not u.EnumDisplaySettingsW(dev, n, ctypes.byref(dm)):
                break
            if (int(dm.dmPelsWidth) == int(cur.dmPelsWidth) and int(dm.dmPelsHeight) == int(cur.dmPelsHeight)
                    and int(dm.dmBitsPerPel) == int(cur.dmBitsPerPel)):
                hz = int(dm.dmDisplayFrequency)
                if cur_hz < hz <= prefer_hz and hz > best_hz:
                    best, best_hz = dm, hz
            n += 1
        if best is None:
            return cur_hz
        CDS_UPDATEREGISTRY = 0x00000001
        r = u.ChangeDisplaySettingsExW(dev, ctypes.byref(best), None, CDS_UPDATEREGISTRY, None)
        if r == 0:  # DISP_CHANGE_SUCCESSFUL
            return best_hz
        # 部分环境只允许临时切换
        r = u.ChangeDisplaySettingsExW(dev, ctypes.byref(best), None, 0, None)
        return best_hz if r == 0 else cur_hz
    except Exception:
        return 0


# ------------------------------------------------------------------ 驱动安装
def _copy_driver(dest: Path = VDD_INSTALL_DIR) -> tuple[bool, str]:
    src = driver_source_dir()
    missing = [f for f in DRIVER_FILES if not (src / f).is_file()]
    if missing:
        return False, f"驱动文件缺失：{', '.join(missing)}（目录 {src}）"
    try:
        dest.mkdir(parents=True, exist_ok=True)
        for f in DRIVER_FILES:
            s, d = src / f, dest / f
            if not d.exists() or s.stat().st_size != d.stat().st_size or s.read_bytes() != d.read_bytes():
                shutil.copy2(s, d)
        return True, str(dest)
    except Exception as e:  # noqa: BLE001
        return False, f"复制驱动文件失败：{e}"


def install_vdd() -> tuple[bool, str]:
    """安装并启用 VDD 虚拟显示器（需管理员）。返回 (ok, message)。"""
    if sys.platform != "win32":
        return False, "仅 Windows 支持"
    with _INSTALL_LOCK:
        if vdd_present():
            return True, "虚拟显示器驱动已安装"
        if not is_admin():
            return False, "需要以管理员身份运行本程序才能安装虚拟显示器驱动（请退出后右键「以管理员身份运行」）"
        ok, msg = _copy_driver()
        if not ok:
            return False, msg
        inf = str(VDD_INSTALL_DIR / "MttVDD.inf")
        err = _setupapi_root_install(inf, VDD_HWID)
        if err:
            return False, err
        # 等适配器出现（低配机器首次加载可能较慢，放宽到 12 秒）
        deadline = time.time() + 12.0
        while time.time() < deadline:
            if vdd_present():
                return True, "虚拟显示器驱动安装成功"
            time.sleep(0.4)
        return (True, "驱动已提交安装") if vdd_present() else (False, "驱动安装后未检测到虚拟显示器适配器")


def driver_status() -> dict:
    """当前权限 / 驱动状态（启动日志与诊断用）。"""
    if sys.platform != "win32":
        return {"supported": False, "admin": False, "present": False, "active": None}
    return {"supported": True, "admin": is_admin(), "present": vdd_present(), "active": vdd_active_device()}


def ensure_driver() -> dict:
    """确保虚拟显示器驱动可用：已安装直接返回；未安装则自动释放并安装内置驱动（需要管理员）。"""
    res = {"ok": False, "already": False, "installed": False, "message": ""}
    if sys.platform != "win32":
        res["message"] = "仅 Windows 支持虚拟显示器驱动"
        return res
    with _INSTALL_LOCK:
        if vdd_present():
            res.update(ok=True, already=True, message="虚拟显示器驱动已就绪")
            return res
        ok, msg = install_vdd()
        res.update(ok=bool(ok), installed=bool(ok), message=msg)
        return res


def _setupapi_root_install(inf_path: str, hwid: str) -> str | None:
    """用 SetupAPI 安装根枚举设备（等价 devcon install <inf> Root\\MttVDD）。成功返回 None，失败返回错误信息。"""
    try:
        import ctypes
        from ctypes import wintypes as wt

        setupapi = ctypes.WinDLL("setupapi", use_last_error=True)
        newdev = ctypes.WinDLL("newdev", use_last_error=True)

        class GUID(ctypes.Structure):
            _fields_ = [("Data1", wt.DWORD), ("Data2", wt.WORD), ("Data3", wt.WORD), ("Data4", ctypes.c_ubyte * 8)]

        class SP_DEVINFO_DATA(ctypes.Structure):
            _fields_ = [("cbSize", wt.DWORD), ("ClassGuid", GUID), ("DevInst", wt.DWORD), ("Reserved", ctypes.c_void_p)]

        GUID_DEVCLASS_DISPLAY = GUID(0x4D36E968, 0xE325, 0x11CE,
                                     (ctypes.c_ubyte * 8)(0xBF, 0xC1, 0x08, 0x00, 0x2B, 0xE1, 0x03, 0x18))
        DICD_GENERATE_ID = 0x1
        SPDRP_HARDWAREID = 0x1
        DIF_REGISTERDEVICE = 0x19
        INSTALLFLAG_FORCE = 0x1
        SPOST_PATH = 0x1

        setupapi.SetupDiCreateDeviceInfoList.restype = ctypes.c_void_p
        setupapi.SetupDiCreateDeviceInfoList.argtypes = [ctypes.POINTER(GUID), wt.HWND]
        setupapi.SetupDiCreateDeviceInfoW.restype = wt.BOOL
        setupapi.SetupDiCreateDeviceInfoW.argtypes = [ctypes.c_void_p, wt.LPCWSTR, ctypes.POINTER(GUID),
                                                      wt.LPCWSTR, wt.HWND, wt.DWORD, ctypes.POINTER(SP_DEVINFO_DATA)]
        setupapi.SetupDiSetDeviceRegistryPropertyW.restype = wt.BOOL
        setupapi.SetupDiSetDeviceRegistryPropertyW.argtypes = [ctypes.c_void_p, ctypes.POINTER(SP_DEVINFO_DATA),
                                                               wt.DWORD, ctypes.c_void_p, wt.DWORD]
        setupapi.SetupDiCallClassInstaller.restype = wt.BOOL
        setupapi.SetupDiCallClassInstaller.argtypes = [wt.DWORD, ctypes.c_void_p, ctypes.POINTER(SP_DEVINFO_DATA)]
        setupapi.SetupDiDestroyDeviceInfoList.argtypes = [ctypes.c_void_p]
        setupapi.SetupCopyOEMInfW.restype = wt.BOOL
        setupapi.SetupCopyOEMInfW.argtypes = [wt.LPCWSTR, wt.LPCWSTR, wt.DWORD, wt.DWORD, wt.LPWSTR, wt.DWORD,
                                              ctypes.POINTER(wt.DWORD), ctypes.c_void_p]
        newdev.UpdateDriverForPlugAndPlayDevicesW.restype = wt.BOOL
        newdev.UpdateDriverForPlugAndPlayDevicesW.argtypes = [wt.HWND, wt.LPCWSTR, wt.LPCWSTR, wt.DWORD,
                                                              ctypes.POINTER(wt.BOOL)]

        # 1) 把驱动包收进 DriverStore
        copied = setupapi.SetupCopyOEMInfW(inf_path, None, SPOST_PATH, 0, None, 0, None, None)
        copy_err = ctypes.get_last_error() if not copied else 0

        # 2) 创建根枚举设备并写入硬件 ID
        hdev = setupapi.SetupDiCreateDeviceInfoList(ctypes.byref(GUID_DEVCLASS_DISPLAY), None)
        if not hdev:
            return f"SetupDiCreateDeviceInfoList 失败（winerr={ctypes.get_last_error()}）"
        err = None
        try:
            did = SP_DEVINFO_DATA()
            did.cbSize = ctypes.sizeof(SP_DEVINFO_DATA)
            if not setupapi.SetupDiCreateDeviceInfoW(hdev, "MttVDD", ctypes.byref(GUID_DEVCLASS_DISPLAY),
                                                     None, None, DICD_GENERATE_ID, ctypes.byref(did)):
                err = f"SetupDiCreateDeviceInfo 失败（winerr={ctypes.get_last_error()}）"
            else:
                raw = hwid.encode("utf-16-le") + b"\x00\x00\x00\x00"
                buf = ctypes.create_string_buffer(raw, len(raw))
                if not setupapi.SetupDiSetDeviceRegistryPropertyW(hdev, ctypes.byref(did), SPDRP_HARDWAREID,
                                                                  ctypes.cast(buf, ctypes.c_void_p), len(raw)):
                    err = f"写入 HardwareID 失败（winerr={ctypes.get_last_error()}）"
                elif not setupapi.SetupDiCallClassInstaller(DIF_REGISTERDEVICE, hdev, ctypes.byref(did)):
                    err = f"注册设备失败（winerr={ctypes.get_last_error()}）"
                else:
                    reboot = wt.BOOL(0)
                    if not newdev.UpdateDriverForPlugAndPlayDevicesW(None, hwid, inf_path, INSTALLFLAG_FORCE,
                                                                     ctypes.byref(reboot)):
                        err = f"安装驱动失败（winerr={ctypes.get_last_error()}）"
        finally:
            setupapi.SetupDiDestroyDeviceInfoList(hdev)
        if err:
            return err + (f"；复制 INF 也失败 winerr={copy_err}" if copy_err else "")
        return None
    except Exception as e:  # noqa: BLE001
        return f"SetupAPI 调用异常：{e}"


# ------------------------------------------------------------------ 对外主流程
def set_display_mode(mode: str, prefer_hz: int = 120) -> dict:
    """切换显示模式。mode=extend 时自动保证虚拟显示器存在并启用，返回扩展屏索引。"""
    mode = (mode or "").strip().lower()
    res: dict = {"ok": False, "mode": mode, "installed": False, "message": ""}
    if sys.platform != "win32":
        res["message"] = "仅 Windows 支持切换显示模式"
        return res
    if mode not in MODE_NAMES:
        res["message"] = "mode 只能是 extend / clone / internal / external"
        return res

    if mode == "extend":
        mons = _safe_monitors()
        idx = extended_index(mons)
        if idx is None:
            # 先直接尝试扩展（外接屏已插好只是处于复制/仅电脑模式的情况）
            if not switch_mode("extend"):
                res["message"] = "无法调用系统显示切换（DisplaySwitch.exe 缺失或被组策略禁用）"
                return res
            idx = _wait_extended(3.0)
        if idx is None:
            if not vdd_present():
                ens = ensure_driver()
                res["installed"] = bool(ens.get("installed"))
                res["installMessage"] = ens.get("message", "")
                if not ens.get("ok"):
                    res["message"] = ens.get("message") or "虚拟显示器驱动安装失败"
                    return res
            if not switch_mode("extend"):
                res["message"] = "无法调用系统显示切换（DisplaySwitch.exe 缺失或被组策略禁用）"
                return res
            idx = _wait_extended(12.0)
        if idx is None:
            res["message"] = "未能启用扩展屏：系统没有出现第二块显示器（虚拟显示器驱动可能被禁用，请在设备管理器检查“显示适配器”）"
            return res
        mons = _safe_monitors()
        hz = 0
        try:
            if idx < len(mons) and is_virtual_monitor(mons[idx]):
                hz = set_virtual_refresh(prefer_hz)
                time.sleep(0.5)
                mons = _safe_monitors()
                idx = extended_index(mons) if extended_index(mons) is not None else idx
        except Exception:
            pass
        res.update(ok=True, extendedIndex=idx, monitors=mons, refreshHz=hz, message="已切换为扩展屏")
        return res

    # 非扩展模式
    switch_mode(mode)
    time.sleep(1.3)
    mons = _safe_monitors()
    res.update(ok=True, monitors=mons, message=f"已切换为「{MODE_NAMES[mode]}」")
    return res
