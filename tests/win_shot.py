# -*- coding: utf-8 -*-
"""抓取桌面窗口截图：python tests/win_shot.py "窗口标题关键字" out.png"""
import ctypes
import sys
import time
from ctypes import wintypes

from PIL import ImageGrab

user32 = ctypes.windll.user32
dwmapi = ctypes.windll.dwmapi
try:
    ctypes.windll.shcore.SetProcessDpiAwareness(2)
except Exception:
    pass

user32.SetProcessDPIAware()


def find_window(keyword: str):
    found = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def cb(hwnd, _lparam):
        if not user32.IsWindowVisible(hwnd):
            return True
        n = user32.GetWindowTextLengthW(hwnd)
        if n <= 0:
            return True
        buf = ctypes.create_unicode_buffer(n + 1)
        user32.GetWindowTextW(hwnd, buf, n + 1)
        if keyword in buf.value:
            found.append((hwnd, buf.value))
        return True

    user32.EnumWindows(cb, 0)
    return found


class RECT(ctypes.Structure):
    _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long),
                ("right", ctypes.c_long), ("bottom", ctypes.c_long)]


def main():
    keyword, out = sys.argv[1], sys.argv[2]
    wins = find_window(keyword)
    if not wins:
        print("window not found:", keyword)
        sys.exit(2)
    hwnd, title = wins[0]
    user32.ShowWindow(hwnd, 9)  # SW_RESTORE
    user32.SetForegroundWindow(hwnd)
    time.sleep(0.6)
    # 用 DWM 扩展边框（不含 Win10/11 阴影外的不可见边）
    rc = RECT()
    dwmapi.DwmGetWindowAttribute(wintypes.HWND(hwnd), 9, ctypes.byref(rc), ctypes.sizeof(rc))
    if rc.right <= rc.left:
        user32.GetWindowRect(hwnd, ctypes.byref(rc))
    img = ImageGrab.grab(bbox=(rc.left, rc.top, rc.right, rc.bottom))
    img.save(out)
    print(f"title={title!r} hwnd={hwnd} rect=({rc.left},{rc.top},{rc.right},{rc.bottom}) size={img.size} -> {out}")


if __name__ == "__main__":
    main()
