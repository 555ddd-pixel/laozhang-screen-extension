# -*- coding: utf-8 -*-
"""Windows 系统鼠标光标叠加。

mss（BitBlt）/ DXGI 桌面复制抓到的只是桌面画面，不包含硬件光标层（Overlay），
所以手机 / 平板看到的画面里没有电脑鼠标（扩展屏尤其明显）。
本模块：GetCursorInfo 取当前光标句柄、屏幕坐标、是否显示；DrawIconEx 把 HCURSOR
画进 32 位 DIB 转成带透明通道的 PIL 小图并按句柄缓存；overlay(img, rect) 在采集帧
对应位置贴上光标（只贴落在当前采集显示器范围内的帧）。

任何一步失败都静默跳过，不影响正常推流；非 Windows 直接原样返回。
"""
from __future__ import annotations

import ctypes
import sys
import threading
from collections import OrderedDict

from PIL import Image

_IS_WIN = sys.platform == "win32"
_cache: "OrderedDict[int, tuple[Image.Image, int, int]]" = OrderedDict()
_MAX_CACHE = 64
_lock = threading.Lock()

if _IS_WIN:
    from ctypes import wintypes

    _user32 = ctypes.WinDLL("user32", use_last_error=True)
    _gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)

    class _CURSORINFO(ctypes.Structure):
        _fields_ = [
            ("cbSize", wintypes.DWORD),
            ("flags", wintypes.DWORD),
            ("hCursor", wintypes.HANDLE),
            ("ptScreenPos", wintypes.POINT),
        ]

    class _ICONINFO(ctypes.Structure):
        _fields_ = [
            ("fIcon", wintypes.BOOL),
            ("xHotspot", wintypes.DWORD),
            ("yHotspot", wintypes.DWORD),
            ("hbmMask", wintypes.HANDLE),
            ("hbmColor", wintypes.HANDLE),
        ]

    class _BITMAP(ctypes.Structure):
        _fields_ = [
            ("bmType", ctypes.c_long),
            ("bmWidth", ctypes.c_long),
            ("bmHeight", ctypes.c_long),
            ("bmWidthBytes", ctypes.c_long),
            ("bmPlanes", wintypes.WORD),
            ("bmBitsPixel", wintypes.WORD),
            ("bmBits", ctypes.c_void_p),
        ]

    class _BITMAPINFOHEADER(ctypes.Structure):
        _fields_ = [
            ("biSize", wintypes.DWORD),
            ("biWidth", ctypes.c_long),
            ("biHeight", ctypes.c_long),
            ("biPlanes", wintypes.WORD),
            ("biBitCount", wintypes.WORD),
            ("biCompression", wintypes.DWORD),
            ("biSizeImage", wintypes.DWORD),
            ("biXPelsPerMeter", ctypes.c_long),
            ("biYPelsPerMeter", ctypes.c_long),
            ("biClrUsed", wintypes.DWORD),
            ("biClrImportant", wintypes.DWORD),
        ]

    _user32.GetCursorInfo.argtypes = [ctypes.POINTER(_CURSORINFO)]
    _user32.GetCursorInfo.restype = wintypes.BOOL
    _user32.GetIconInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(_ICONINFO)]
    _user32.GetIconInfo.restype = wintypes.BOOL
    _user32.DrawIconEx.argtypes = [wintypes.HDC, ctypes.c_int, ctypes.c_int, wintypes.HANDLE,
                                   ctypes.c_int, ctypes.c_int, wintypes.UINT, wintypes.HANDLE, wintypes.UINT]
    _user32.DrawIconEx.restype = wintypes.BOOL
    _user32.GetDC.argtypes = [wintypes.HWND]
    _user32.GetDC.restype = wintypes.HDC
    _user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
    _user32.ReleaseDC.restype = ctypes.c_int
    _user32.GetSystemMetrics.argtypes = [ctypes.c_int]
    _user32.GetSystemMetrics.restype = ctypes.c_int

    _gdi32.CreateCompatibleDC.argtypes = [wintypes.HDC]
    _gdi32.CreateCompatibleDC.restype = wintypes.HDC
    _gdi32.CreateDIBSection.argtypes = [wintypes.HDC, ctypes.POINTER(_BITMAPINFOHEADER), wintypes.UINT,
                                        ctypes.POINTER(ctypes.c_void_p), wintypes.HANDLE, wintypes.DWORD]
    _gdi32.CreateDIBSection.restype = wintypes.HANDLE
    _gdi32.SelectObject.argtypes = [wintypes.HDC, wintypes.HANDLE]
    _gdi32.SelectObject.restype = wintypes.HANDLE
    _gdi32.DeleteObject.argtypes = [wintypes.HANDLE]
    _gdi32.DeleteObject.restype = wintypes.BOOL
    _gdi32.DeleteDC.argtypes = [wintypes.HDC]
    _gdi32.DeleteDC.restype = wintypes.BOOL
    _gdi32.GetObjectW.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p]
    _gdi32.GetObjectW.restype = ctypes.c_int
    _gdi32.GdiFlush.restype = wintypes.BOOL

    _SM_CXCURSOR = 13
    _SM_CYCURSOR = 14
    _CURSOR_SHOWING = 0x0001
    _DI_NORMAL = 0x0003
    _BI_RGB = 0


def _snapshot() -> tuple[int, int, int] | None:
    """(光标屏幕 x, 光标屏幕 y, HCURSOR)；不可见 / 获取失败返回 None。"""
    if not _IS_WIN:
        return None
    try:
        ci = _CURSORINFO()
        ci.cbSize = ctypes.sizeof(_CURSORINFO)
        if not _user32.GetCursorInfo(ctypes.byref(ci)):
            return None
        if not (int(ci.flags) & _CURSOR_SHOWING):
            return None
        h = int(ctypes.cast(ci.hCursor, ctypes.c_void_p).value or 0)
        return int(ci.ptScreenPos.x), int(ci.ptScreenPos.y), h
    except Exception:
        return None


def _load_cursor(hcursor: int) -> tuple[Image.Image, int, int] | None:
    """把 HCURSOR 画到 32 位 DIB，返回 (RGBA 小图, 热点x, 热点y)。"""
    if not _IS_WIN or not hcursor:
        return None
    ii = _ICONINFO()
    if not _user32.GetIconInfo(wintypes.HANDLE(hcursor), ctypes.byref(ii)):
        return None
    screen_dc = None
    mem_dc = None
    hbmp = None
    old = None
    try:
        w = h = 0
        bm = _BITMAP()
        if ii.hbmColor and _gdi32.GetObjectW(ii.hbmColor, ctypes.sizeof(bm), ctypes.byref(bm)):
            w, h = int(bm.bmWidth), int(abs(bm.bmHeight))
        if (w <= 0 or h <= 0) and ii.hbmMask and _gdi32.GetObjectW(ii.hbmMask, ctypes.sizeof(bm), ctypes.byref(bm)):
            w, h = int(bm.bmWidth), int(abs(bm.bmHeight) // 2)
        if w <= 0 or h <= 0:
            w = int(_user32.GetSystemMetrics(_SM_CXCURSOR)) or 32
            h = int(_user32.GetSystemMetrics(_SM_CYCURSOR)) or 32
        if w > 256 or h > 256:
            return None
        mono = not bool(ii.hbmColor)

        bmi = _BITMAPINFOHEADER()
        bmi.biSize = ctypes.sizeof(_BITMAPINFOHEADER)
        bmi.biWidth = w
        bmi.biHeight = -h  # top-down
        bmi.biPlanes = 1
        bmi.biBitCount = 32
        bmi.biCompression = _BI_RGB
        screen_dc = _user32.GetDC(None)
        mem_dc = _gdi32.CreateCompatibleDC(screen_dc)
        bits = ctypes.c_void_p()
        hbmp = _gdi32.CreateDIBSection(mem_dc, ctypes.byref(bmi), 0, ctypes.byref(bits), None, 0)
        if not mem_dc or not hbmp or not bits.value:
            return None
        old = _gdi32.SelectObject(mem_dc, hbmp)
        ctypes.memset(bits, 0, w * h * 4)
        if mono:
            # 单色光标没有 alpha：先铺品红底，画完把品红当透明（黑/白像素保留）
            arr = (ctypes.c_uint32 * (w * h)).from_address(bits.value)
            for i in range(w * h):
                arr[i] = 0x00FF00FF  # 内存 B,G,R,A = FF,00,FF,00
        if not _user32.DrawIconEx(mem_dc, 0, 0, wintypes.HANDLE(hcursor), w, h, 0, None, _DI_NORMAL):
            return None
        _gdi32.GdiFlush()
        raw = ctypes.string_at(bits.value, w * h * 4)
        img = Image.frombuffer("RGBA", (w, h), raw, "raw", "BGRA", 0, 1).copy()

        px = img.load()
        if mono:
            for y in range(h):
                for x in range(w):
                    r, g, b, _a = px[x, y]
                    if r > 200 and g < 60 and b > 200:
                        px[x, y] = (0, 0, 0, 0)
                    else:
                        px[x, y] = (r, g, b, 255)
        else:
            if img.getchannel("A").getextrema()[1] == 0:
                # 个别旧式光标 DrawIconEx 不写入 alpha：按非黑像素给不透明
                for y in range(h):
                    for x in range(w):
                        r, g, b, _a = px[x, y]
                        px[x, y] = (r, g, b, 255 if (r or g or b) else 0)
        return img, int(ii.xHotspot), int(ii.yHotspot)
    except Exception:
        return None
    finally:
        try:
            if old and mem_dc:
                _gdi32.SelectObject(mem_dc, old)
            if hbmp:
                _gdi32.DeleteObject(hbmp)
            if mem_dc:
                _gdi32.DeleteDC(mem_dc)
            if screen_dc:
                _user32.ReleaseDC(None, screen_dc)
            if ii.hbmMask:
                _gdi32.DeleteObject(ii.hbmMask)
            if ii.hbmColor:
                _gdi32.DeleteObject(ii.hbmColor)
        except Exception:
            pass


def _get_cursor(hcursor: int) -> tuple[Image.Image, int, int] | None:
    with _lock:
        cur = _cache.get(hcursor)
        if cur is not None:
            _cache.move_to_end(hcursor)
            return cur
    cur = _load_cursor(hcursor)
    if cur is None:
        return None
    with _lock:
        _cache[hcursor] = cur
        while len(_cache) > _MAX_CACHE:
            _cache.popitem(last=False)
    return cur


def _paste_clipped(base: Image.Image, top_img: Image.Image, x: int, y: int) -> None:
    """按 alpha 把 top_img 贴到 base 的 (x, y)，允许坐标为负 / 超出边界。"""
    bw, bh = base.size
    cw, ch = top_img.size
    sx0, sy0 = max(0, -x), max(0, -y)
    sx1, sy1 = min(cw, bw - x), min(ch, bh - y)
    if sx1 <= sx0 or sy1 <= sy0:
        return
    piece = top_img.crop((sx0, sy0, sx1, sy1))
    base.paste(piece, (x + sx0, y + sy0), piece)


def overlay(img: Image.Image, rect) -> Image.Image:
    """在当前采集帧上叠加系统鼠标光标（光标落在该显示器范围内才画）。失败静默跳过。"""
    if not _IS_WIN or img is None or not rect:
        return img
    try:
        snap = _snapshot()
        if snap is None:
            return img
        cx, cy, hcursor = snap
        if not hcursor:
            return img
        left, top, width, height = (int(v) for v in rect[:4])
        if width <= 0 or height <= 0:
            return img
        if not (left <= cx < left + width and top <= cy < top + height):
            return img
        cur = _get_cursor(hcursor)
        if cur is None:
            return img
        cimg, hx, hy = cur
        iw, ih = img.size
        # 采集帧尺寸与显示器逻辑尺寸通常一致；不一致时按比例换算位置 / 光标大小
        sx = iw / float(width)
        sy = ih / float(height)
        px = int(round((cx - left) * sx)) - int(round(hx * sx))
        py = int(round((cy - top) * sy)) - int(round(hy * sy))
        if abs(sx - 1.0) > 1e-3 or abs(sy - 1.0) > 1e-3:
            cw, ch = max(1, int(round(cimg.width * sx))), max(1, int(round(cimg.height * sy)))
            if (cw, ch) != cimg.size:
                cimg = cimg.resize((cw, ch), Image.Resampling.BILINEAR)
        _paste_clipped(img, cimg, px, py)
    except Exception:
        pass
    return img


def clear_cache() -> None:
    with _lock:
        _cache.clear()
