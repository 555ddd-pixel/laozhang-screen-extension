# -*- coding: utf-8 -*-
"""
把手机端发来的触控 / 键盘事件注入到 Windows 桌面。

Windows 走 ctypes + SendInput（零依赖、低延迟）；
其他系统尝试 pynput，没有就退化为空操作。
所有注入都由一个独立线程按 FIFO 顺序执行，避免阻塞 asyncio 事件循环。
"""
from __future__ import annotations

import ctypes
import queue
import sys
import threading
import time

IS_WINDOWS = sys.platform == "win32"

if IS_WINDOWS:
    from ctypes import wintypes

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    ULONG_PTR = ctypes.c_ulonglong if ctypes.sizeof(ctypes.c_void_p) == 8 else ctypes.c_ulong

    class MOUSEINPUT(ctypes.Structure):
        _fields_ = (
            ("dx", wintypes.LONG),
            ("dy", wintypes.LONG),
            ("mouseData", wintypes.DWORD),
            ("dwFlags", wintypes.DWORD),
            ("time", wintypes.DWORD),
            ("dwExtraInfo", ULONG_PTR),
        )

    class KEYBDINPUT(ctypes.Structure):
        _fields_ = (
            ("wVk", wintypes.WORD),
            ("wScan", wintypes.WORD),
            ("dwFlags", wintypes.DWORD),
            ("time", wintypes.DWORD),
            ("dwExtraInfo", ULONG_PTR),
        )

    class HARDWAREINPUT(ctypes.Structure):
        _fields_ = (
            ("uMsg", wintypes.DWORD),
            ("wParamL", wintypes.WORD),
            ("wParamH", wintypes.WORD),
        )

    class _INPUTUNION(ctypes.Union):
        _fields_ = (("mi", MOUSEINPUT), ("ki", KEYBDINPUT), ("hi", HARDWAREINPUT))

    class INPUT(ctypes.Structure):
        _anonymous_ = ("u",)
        _fields_ = (("type", wintypes.DWORD), ("u", _INPUTUNION))

    user32.SendInput.argtypes = (wintypes.UINT, ctypes.POINTER(INPUT), ctypes.c_int)
    user32.SendInput.restype = wintypes.UINT
    user32.MapVirtualKeyW.argtypes = (wintypes.UINT, wintypes.UINT)
    user32.MapVirtualKeyW.restype = wintypes.UINT
    user32.GetSystemMetrics.argtypes = (ctypes.c_int,)
    user32.GetSystemMetrics.restype = ctypes.c_int

    INPUT_MOUSE = 0
    INPUT_KEYBOARD = 1

    MOUSEEVENTF_MOVE = 0x0001
    MOUSEEVENTF_LEFTDOWN = 0x0002
    MOUSEEVENTF_LEFTUP = 0x0004
    MOUSEEVENTF_RIGHTDOWN = 0x0008
    MOUSEEVENTF_RIGHTUP = 0x0010
    MOUSEEVENTF_MIDDLEDOWN = 0x0020
    MOUSEEVENTF_MIDDLEUP = 0x0040
    MOUSEEVENTF_WHEEL = 0x0800
    MOUSEEVENTF_HWHEEL = 0x01000
    MOUSEEVENTF_ABSOLUTE = 0x8000
    MOUSEEVENTF_VIRTUALDESK = 0x4000

    KEYEVENTF_KEYUP = 0x0002
    KEYEVENTF_UNICODE = 0x0004
    KEYEVENTF_SCANCODE = 0x0008

    SM_XVIRTUALSCREEN, SM_YVIRTUALSCREEN = 76, 77
    SM_CXVIRTUALSCREEN, SM_CYVIRTUALSCREEN = 78, 79

# 常用按键 -> 虚拟键码
VK = {
    "backspace": 0x08, "tab": 0x09, "enter": 0x0D, "shift": 0x10, "ctrl": 0x11,
    "alt": 0x12, "pause": 0x13, "capslock": 0x14, "esc": 0x1B, "space": 0x20,
    "pageup": 0x21, "pagedown": 0x22, "end": 0x23, "home": 0x24,
    "left": 0x25, "up": 0x26, "right": 0x27, "down": 0x28,
    "insert": 0x2D, "delete": 0x2E, "win": 0x5B, "menu": 0x5D,
    "numlock": 0x90, "scrolllock": 0x91,
    "volumeup": 0xAF, "volumedown": 0xAE, "volumemute": 0xAD,
    "playpause": 0xB3, "nexttrack": 0xB0, "prevtrack": 0xB1,
    "multiply": 0x6A, "add": 0x6B, "subtract": 0x6D, "decimal": 0x6E, "divide": 0x6F,
    "semicolon": 0xBA, "plus": 0xBB, "comma": 0xBC, "minus": 0xBD,
    "period": 0xBE, "slash": 0xBF, "tilde": 0xC0, "bracketleft": 0xDB,
    "backslash": 0xDC, "bracketright": 0xDD, "quote": 0xDE,
}
for _i in range(1, 13):
    VK[f"f{_i}"] = 0x6F + _i


class InputInjector:
    """线程安全的输入注入器。任何系统上都可以实例化（非 Windows 下为降级实现）。"""

    def __init__(self):
        self._q: "queue.Queue[tuple]" = queue.Queue(maxsize=2048)
        self.enabled = True
        # 被采集显示器在虚拟桌面中的矩形（像素）
        self._mon = (0, 0, 1920, 1080)
        self._virt = (0, 0, 1920, 1080)
        self._refresh_metrics()
        self._mods_down: set[int] = set()
        self._thread = threading.Thread(target=self._worker, name="input-injector", daemon=True)
        self._thread.start()

    # ---------- 公共接口（任意线程可调） ----------
    def set_monitor_rect(self, left: int, top: int, width: int, height: int):
        """告诉注入器：归一化坐标 (0..1) 对应桌面上哪块矩形。"""
        self._mon = (int(left), int(top), max(1, int(width)), max(1, int(height)))
        self._refresh_metrics()

    def _refresh_metrics(self):
        if IS_WINDOWS:
            try:
                self._virt = (
                    user32.GetSystemMetrics(SM_XVIRTUALSCREEN),
                    user32.GetSystemMetrics(SM_YVIRTUALSCREEN),
                    max(1, user32.GetSystemMetrics(SM_CXVIRTUALSCREEN)),
                    max(1, user32.GetSystemMetrics(SM_CYVIRTUALSCREEN)),
                )
            except Exception:
                self._virt = (0, 0, 1920, 1080)

    def mouse(self, action: str, x: float = 0.0, y: float = 0.0, button: str = "left", delta: float = 0.0):
        """action: down / up / move / wheel / hwheel / click"""
        self._put(("mouse", action, x, y, button, delta))

    def key(self, action: str, name: str):
        """action: down / up / tap"""
        self._put(("key", action, name))

    def text(self, s: str):
        self._put(("text", s))

    def hotkey(self, name: str, mods: tuple[str, ...] = ("ctrl",)):
        self._put(("hotkey", name, tuple(mods)))

    def release_all(self):
        """客户端断开时，把仍按下的键和鼠标按键全部松开。"""
        self._put(("release_all",))

    def _put(self, item):
        if not self.enabled:
            return
        try:
            self._q.put_nowait(item)
        except queue.Full:
            pass

    # ---------- 工作线程 ----------
    def _worker(self):
        while True:
            item = self._q.get()
            try:
                kind = item[0]
                if kind == "mouse":
                    self._do_mouse(*item[1:])
                elif kind == "key":
                    self._do_key(*item[1:])
                elif kind == "text":
                    self._do_text(item[1])
                elif kind == "hotkey":
                    self._do_hotkey(*item[1:])
                elif kind == "release_all":
                    self._release_all()
            except Exception:
                pass

    # ---------- Windows 实现 ----------
    def _send(self, *inputs):
        if not IS_WINDOWS or not inputs:
            return
        n = len(inputs)
        arr = (INPUT * n)(*inputs)
        user32.SendInput(n, arr, ctypes.sizeof(INPUT))

    def _mouse_input(self, flags: int, dx: int = 0, dy: int = 0, data: int = 0) -> "INPUT":
        inp = INPUT()
        inp.type = INPUT_MOUSE
        inp.mi = MOUSEINPUT(dx, dy, data & 0xFFFFFFFF, flags, 0, 0)
        return inp

    def _key_input(self, vk: int = 0, scan: int = 0, flags: int = 0) -> "INPUT":
        inp = INPUT()
        inp.type = INPUT_KEYBOARD
        inp.ki = KEYBDINPUT(vk, scan, flags, 0, 0)
        return inp

    def _abs_xy(self, nx: float, ny: float) -> tuple[int, int]:
        ml, mt, mw, mh = self._mon
        vl, vt, vw, vh = self._virt
        nx = 0.0 if nx < 0 else (1.0 if nx > 1 else nx)
        ny = 0.0 if ny < 0 else (1.0 if ny > 1 else ny)
        px = ml + nx * (mw - 1)
        py = mt + ny * (mh - 1)
        ax = int(round((px - vl) * 65535 / max(1, vw - 1)))
        ay = int(round((py - vt) * 65535 / max(1, vh - 1)))
        return max(0, min(65535, ax)), max(0, min(65535, ay))

    _BTN = {
        "left": (MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP),
        "right": (MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP),
        "middle": (MOUSEEVENTF_MIDDLEDOWN, MOUSEEVENTF_MIDDLEUP),
    }
    _SCROLL_VK = {"left": 0x01, "right": 0x02, "middle": 0x04}

    def _do_mouse(self, action: str, x: float, y: float, button: str, delta: float):
        if not IS_WINDOWS:
            self._pynput_mouse(action, x, y, button, delta)
            return
        move_flag = MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK
        ax, ay = self._abs_xy(x, y)
        button = button if button in self._BTN else "left"

        if action == "move":
            self._send(self._mouse_input(move_flag, ax, ay))
        elif action == "down":
            down, _ = self._BTN[button]
            self._send(self._mouse_input(move_flag, ax, ay), self._mouse_input(down))
            self._mods_down.add(self._SCROLL_VK[button])
        elif action == "up":
            _, up = self._BTN[button]
            self._send(self._mouse_input(move_flag, ax, ay), self._mouse_input(up))
            self._mods_down.discard(self._SCROLL_VK[button])
        elif action == "click":
            down, up = self._BTN[button]
            self._send(self._mouse_input(move_flag, ax, ay), self._mouse_input(down), self._mouse_input(up))
        elif action == "wheel":
            notches = int(round(delta))
            if notches == 0:
                notches = 1 if delta > 0 else (-1 if delta < 0 else 0)
            # 一次最多 6 格，避免手机端一次滑动滚飞
            notches = max(-6, min(6, notches))
            if notches:
                self._send(self._mouse_input(move_flag, ax, ay), self._mouse_input(MOUSEEVENTF_WHEEL, 0, 0, notches * 120))
        elif action == "hwheel":
            notches = max(-6, min(6, int(round(delta))))
            if notches:
                self._send(self._mouse_input(move_flag, ax, ay), self._mouse_input(MOUSEEVENTF_HWHEEL, 0, 0, notches * 120))

    def _do_key(self, action: str, name: str):
        name = (name or "").lower()
        vk = VK.get(name)
        if vk is None:
            if len(name) == 1:
                vk = ord(name.upper())
            else:
                return
        if not IS_WINDOWS:
            self._pynput_key(action, name)
            return
        scan = user32.MapVirtualKeyW(vk, 0)
        # 扩展键（方向键、Insert/Delete/Home/End/PageUp/PageDown、Win 等）带上扩展位
        extended = vk in (0x21, 0x22, 0x23, 0x24, 0x25, 0x26, 0x27, 0x28, 0x2D, 0x2E, 0x5B, 0x5C, 0x5D, 0x90, 0xAF, 0xAE, 0xAD, 0xB0, 0xB1, 0xB3)
        extra = 0x0001 if extended else 0
        if action in ("down", "tap"):
            self._send(self._key_input(vk, scan, KEYEVENTF_SCANCODE | extra))
            self._mods_down.add(vk)
        if action in ("up", "tap"):
            self._send(self._key_input(vk, scan, KEYEVENTF_SCANCODE | KEYEVENTF_KEYUP | extra))
            self._mods_down.discard(vk)

    def _do_text(self, s: str):
        if not s:
            return
        if not IS_WINDOWS:
            self._pynput_text(s)
            return
        data = s.encode("utf-16-le", errors="ignore")
        inputs = []
        for i in range(0, len(data), 2):
            unit = int.from_bytes(data[i:i + 2], "little")
            inputs.append(self._key_input(0, unit, KEYEVENTF_UNICODE))
            inputs.append(self._key_input(0, unit, KEYEVENTF_UNICODE | KEYEVENTF_KEYUP))
            if len(inputs) >= 64:  # 分批，避免一次 SendInput 过大
                self._send(*inputs)
                inputs = []
        if inputs:
            self._send(*inputs)

    def _do_hotkey(self, name: str, mods: tuple[str, ...]):
        mod_vks = [VK[m] for m in mods if m in VK]
        name = (name or "").lower()
        vk = VK.get(name)
        if vk is None and len(name) == 1:
            vk = ord(name.upper())
        if vk is None:
            return
        if not IS_WINDOWS:
            return
        seq = []
        for mv in mod_vks:
            seq.append(self._key_input(mv, user32.MapVirtualKeyW(mv, 0), KEYEVENTF_SCANCODE))
        scan = user32.MapVirtualKeyW(vk, 0)
        seq.append(self._key_input(vk, scan, KEYEVENTF_SCANCODE))
        seq.append(self._key_input(vk, scan, KEYEVENTF_SCANCODE | KEYEVENTF_KEYUP))
        for mv in reversed(mod_vks):
            seq.append(self._key_input(mv, user32.MapVirtualKeyW(mv, 0), KEYEVENTF_SCANCODE | KEYEVENTF_KEYUP))
        self._send(*seq)

    def _release_all(self):
        if not IS_WINDOWS:
            return
        seq = []
        for vk in list(self._mods_down):
            seq.append(self._key_input(vk, user32.MapVirtualKeyW(vk, 0), KEYEVENTF_SCANCODE | KEYEVENTF_KEYUP))
        self._mods_down.clear()
        if seq:
            self._send(*seq)

    # ---------- 其他系统（可选 pynput 降级） ----------
    _py = None

    def _ensure_pynput(self):
        if self._py is None:
            try:
                from pynput.keyboard import Controller as KC, Key
                from pynput.mouse import Controller as MC, Button
                self._py = (KC(), MC(), Key, Button)
            except Exception:
                self._py = False
        return self._py

    def _pynput_mouse(self, action, x, y, button, delta):
        impl = self._ensure_pynput()
        if not impl:
            return
        _, mc, _, Button = impl
        ml, mt, mw, mh = self._mon
        px, py = int(ml + x * mw), int(mt + y * mh)
        b = {"left": Button.left, "right": Button.right, "middle": Button.middle}.get(button, Button.left)
        if action == "move":
            mc.position = (px, py)
        elif action == "down":
            mc.position = (px, py)
            mc.press(b)
        elif action == "up":
            mc.position = (px, py)
            mc.release(b)
        elif action == "click":
            mc.position = (px, py)
            mc.click(b)
        elif action == "wheel":
            mc.scroll(0, int(round(delta)))

    def _pynput_key(self, action, name):
        impl = self._ensure_pynput()
        if not impl:
            return
        kc, _, Key, _ = impl
        key = getattr(Key, name, None)
        if key is None and len(name) == 1:
            key = name
        if key is None:
            return
        if action in ("down", "tap"):
            kc.press(key)
        if action in ("up", "tap"):
            kc.release(key)

    def _pynput_text(self, s):
        impl = self._ensure_pynput()
        if not impl:
            return
        impl[0].type(s)
