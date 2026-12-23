# -*- coding: utf-8 -*-
"""
老张的屏幕拓展工具 · 电脑端桌面程序入口（GUI + 服务一体）

- 打包后：dist\\老张的屏幕拓展工具.exe（PyInstaller 单文件、无控制台窗口）
- 源码运行：py -3.14 app.py
"""
from __future__ import annotations

import argparse
import json
import os
import secrets
import sys
import threading
import time
import traceback
from pathlib import Path

VERSION = "1.5.5"

# 源码运行时以 pc/ 为根；PyInstaller 打包后资源/数据在 sys._MEIPASS
_PC_DIR = Path(__file__).resolve().parent
for _p in (str(_PC_DIR), str(_PC_DIR.parent)):
    if _p not in sys.path:
        sys.path.insert(0, _p)


class _Tee:
    """把输出同时写到控制台（若有）和日志文件。"""

    def __init__(self, *streams):
        self._streams = [s for s in streams if s is not None]

    def write(self, data):
        for s in self._streams:
            try:
                s.write(data)
                s.flush()
            except Exception:
                pass
        return len(data)

    def flush(self):
        for s in self._streams:
            try:
                s.flush()
            except Exception:
                pass

    def isatty(self):
        return False


def _setup_logging() -> Path | None:
    """--windowed 打包后没有控制台，把 print/traceback 落到 %LOCALAPPDATA%\\SecondScreen\\app.log。"""
    try:
        base = Path(os.environ.get("LOCALAPPDATA") or Path.home())
        log_dir = base / "SecondScreen"
        log_dir.mkdir(parents=True, exist_ok=True)
        log_path = log_dir / "app.log"
        if log_path.exists() and log_path.stat().st_size > 2 * 1024 * 1024:
            try:
                log_path.unlink()
            except Exception:
                pass
        fh = open(log_path, "a", encoding="utf-8", buffering=1)
        fh.write(f"\n===== {time.strftime('%Y-%m-%d %H:%M:%S')} 启动 老张的屏幕拓展工具 v{VERSION} =====\n")
        sys.stdout = _Tee(sys.stdout, fh)
        sys.stderr = _Tee(sys.stderr, fh)
        return log_path
    except Exception:
        return None


def _fatal(title_msg: str, log_path: Path | None = None):
    text = title_msg + (f"\n\n日志文件：{log_path}" if log_path else "")
    try:
        import tkinter as tk
        from tkinter import messagebox

        r = tk.Tk()
        r.withdraw()
        messagebox.showerror("老张的屏幕拓展工具", text)
        r.destroy()
    except Exception:
        try:
            ctypes_msg = text  # noqa: F841
            import ctypes
            ctypes.windll.user32.MessageBoxW(0, text, "老张的屏幕拓展工具", 0x10)
        except Exception:
            pass


def auto_prepare_driver(log=None) -> dict:
    """启动时后台准备虚拟显示器驱动：已装直接跳过；未装且已提权则自动释放并安装内置驱动。"""
    from core import vdisplay

    log = log or (lambda s: print(s, flush=True))
    try:
        if vdisplay.vdd_present():
            log("[屏幕拓展] 虚拟显示器驱动已就绪（无需安装）")
            return {"ok": True, "already": True, "installed": False, "message": "虚拟显示器驱动已就绪"}
        if not vdisplay.is_admin():
            msg = "未检测到虚拟显示器驱动，且当前不是管理员，无法自动安装（请右键以管理员身份运行）"
            log("[屏幕拓展] " + msg)
            return {"ok": False, "already": False, "installed": False, "message": msg}
        log("[屏幕拓展] 未检测到虚拟显示器驱动，正在自动安装内置驱动…")
        res = vdisplay.ensure_driver()
        if res.get("ok"):
            log("[屏幕拓展] 虚拟显示器驱动自动安装完成：" + str(res.get("message") or ""))
        else:
            log("[屏幕拓展] 虚拟显示器驱动自动安装失败：" + str(res.get("message") or "未知错误"))
        return res
    except Exception as e:  # noqa: BLE001
        log(f"[屏幕拓展] 虚拟显示器驱动自动安装异常：{e}")
        return {"ok": False, "already": False, "installed": False, "message": str(e)}


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    ap = argparse.ArgumentParser(description="老张的屏幕拓展工具 · 电脑端桌面程序")
    ap.add_argument("--port", type=int, default=0, help="监听端口，0=自动从 9471 起选空闲端口")
    ap.add_argument("--token", default="", help="连接口令，默认随机 6 位")
    ap.add_argument("--fps", type=int, default=0, help="帧率上限，0=自动（跟随屏幕与设备刷新率上限）")
    ap.add_argument("--quality", type=int, default=70)
    ap.add_argument("--width", type=int, default=1280)
    ap.add_argument("--monitor", type=int, default=None, help="采集的显示器索引（默认：记住上次选择，否则主屏）")
    ap.add_argument("--no-usb", action="store_true", help="启动时不自动尝试 adb reverse")
    ap.add_argument("--no-discovery", action="store_true", help="关闭同一局域网自动发现")
    ap.add_argument("--elevated", action="store_true", help=argparse.SUPPRESS)
    ap.add_argument("--no-elevate", action="store_true", help=argparse.SUPPRESS)
    ap.add_argument("--no-update", action="store_true", help="启动时不自动检查 / 安装更新")
    ap.add_argument("--check-update", action="store_true", help="只检查更新并输出结果后退出")
    ap.add_argument("--version", action="store_true", help="显示版本号后退出")
    args, _unknown = ap.parse_known_args(argv)
    if args.version:
        print(VERSION)
        return 0
    if args.check_update:
        from core import updater
        st = updater.check_for_update(VERSION)
        print(json.dumps(st, ensure_ascii=False, indent=2), flush=True)
        return 0 if st.get("ok") else 2

    log_path = _setup_logging()
    try:
        from core import adb_bridge, netutil, vdisplay
        from core.capture import CaptureParams
        from server import ScreenServer, load_prefs, resolve_pref_monitor
        import gui
    except Exception as e:  # noqa: BLE001
        traceback.print_exc()
        _fatal(f"程序组件加载失败：{e}", log_path)
        return 1

    # 启动时自动获取 UAC 管理员权限：非管理员且未尝试过 → 弹 UAC 并以管理员令牌重启自己
    if sys.platform == "win32":
        can_try = not (args.elevated or args.no_elevate or os.environ.get("SS_NO_ELEVATE"))
        if can_try and not vdisplay.is_admin():
            ok, code = vdisplay.request_elevation(argv + ["--elevated"], entry=str(Path(__file__).resolve()))
            if ok:
                print("[屏幕拓展] 未以管理员身份运行，已请求 UAC 管理员权限并切换到提权后的新进程", flush=True)
                return 0
            print(f"[屏幕拓展] UAC 提权未完成（返回码 {code}，可能被取消），将以普通权限继续运行；"
                  "扩展屏功能不可用", flush=True)
        if vdisplay.is_admin():
            print("[屏幕拓展] 权限：管理员（可自动安装虚拟显示器驱动、开启扩展屏）", flush=True)
        else:
            print("[屏幕拓展] 权限：普通（无法自动安装虚拟显示器驱动 / 开启扩展屏；请右键以管理员身份运行）", flush=True)

    token = (args.token or "").strip().upper() or "".join(
        secrets.choice("ABCDEFGHJKLMNPQRSTUVWXYZ23456789") for _ in range(6))
    port = args.port or netutil.find_free_port(9471)
    monitor = args.monitor if args.monitor is not None else resolve_pref_monitor()
    params = CaptureParams(monitor=monitor, width=args.width, quality=args.quality, fps=args.fps)

    try:
        want_auto_update = not args.no_update and bool(load_prefs().get("auto_update", True))
        server = ScreenServer(token, port, params, auto_update=want_auto_update)
        server.updater.relaunch_args = ([a for a in argv if a != "--elevated"] +
                                        ["--port", str(port), "--token", token])
        if args.no_discovery:
            server.state.discovery_enabled = False
        server.start()
        if server.start_error:
            raise RuntimeError(f"服务启动失败（端口 {port}）：{server.start_error}")
        server.start_producer()
        server.auto_usb = not args.no_usb
    except Exception as e:  # noqa: BLE001
        traceback.print_exc()
        _fatal(f"启动失败：{e}", log_path)
        return 1

    # 启动后后台自动准备虚拟显示器驱动（已装则秒过；未装则自动释放内置驱动并安装）
    threading.Thread(target=auto_prepare_driver, name="auto-driver", daemon=True).start()

    print(f"[屏幕拓展] 老张的屏幕拓展工具 v{VERSION} 端口={port} 口令={token} 地址={server.state.wifi_url()}", flush=True)
    if log_path:
        print(f"[屏幕拓展] 日志文件: {log_path}", flush=True)
    hz = server.state.display_hz
    if args.fps and args.fps > 0:
        print(f"[屏幕拓展] 帧率: 固定 {args.fps}fps（屏幕 {hz}Hz）", flush=True)
    else:
        print(f"[屏幕拓展] 自动帧率: 自动（屏幕 {hz}Hz / 设备上限取小）", flush=True)
    if server.state.discovery_enabled:
        print("[屏幕拓展] 局域网自动发现: 开启（UDP 9472 + mDNS）", flush=True)
    else:
        print("[屏幕拓展] 局域网自动发现: 关闭", flush=True)
    print(f"[屏幕拓展] 自动检查更新: {'开启（启动后检测新版并自动更新）' if want_auto_update else '关闭'}", flush=True)

    if want_auto_update:
        server.updater.start_auto(delay=2.5)
    try:
        gui.run_gui(server)
    except Exception as e:  # noqa: BLE001
        traceback.print_exc()
        _fatal(f"界面异常退出：{e}", log_path)
        try:
            server.stop()
        except Exception:
            pass
        return 1

    try:
        server.stop()
        if not args.no_usb:
            adb_bridge.teardown_reverse(port)
        print("[屏幕拓展] 已退出", flush=True)
    except Exception:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
