# -*- coding: utf-8 -*-
"""鼠标光标叠加单元/集成测试（Windows）。

覆盖：
  1. GetCursorInfo → 光标句柄/坐标；DrawIconEx 提取 RGBA 光标（含不透明像素）
  2. overlay：光标在采集显示器范围内时叠加像素、范围外不叠加、负坐标裁剪安全
  3. 光标隐藏/获取失败时原样返回
  4. FrameProducer 抓屏循环确实调用了光标叠加
运行: python tests/cursor_test.py
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PC = ROOT / "pc"
if str(PC) not in sys.path:
    sys.path.insert(0, str(PC))

from PIL import Image  # noqa: E402

from core import capture as cap  # noqa: E402
from core import cursor as wc  # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append((name, ok))
    print(("  [PASS] " if ok else "  [FAIL] ") + name + (f"  -> {detail}" if detail else ""), flush=True)


def _diff_count(a: Image.Image, b: Image.Image) -> int:
    if a.size != b.size:
        return -1
    pa, pb = a.load(), b.load()
    n = 0
    for y in range(a.height):
        for x in range(a.width):
            if pa[x, y] != pb[x, y]:
                n += 1
    return n


def test_extract():
    snap = wc._snapshot()
    check("GetCursorInfo 可获取可见光标", snap is not None, str(snap))
    if not snap:
        return
    x, y, h = snap
    cur = wc._get_cursor(h)
    check("光标可提取为 RGBA 小图", cur is not None and cur[0].mode == "RGBA" and cur[0].width >= 8,
          f"size={cur[0].size if cur else None} hotspot={cur[1:] if cur else None}")
    if cur:
        alpha = cur[0].getchannel("A")
        lo, hi = alpha.getextrema()
        opaque = sum(1 for v in alpha.tobytes() if v > 0)
        check("光标含透明通道与不透明像素", lo == 0 and hi == 255 and opaque > 10, f"alpha={lo}..{hi} opaque={opaque}")

    # 固定光标快照，避免测试过程中鼠标移动造成偶然误差
    orig_snap = wc._snapshot
    wc._snapshot = lambda: snap
    try:
        # 落在该显示器范围内 → 叠加
        x0, y0 = max(0, x - 3), max(0, y - 3)
        base = Image.new("RGB", (400, 300), (128, 128, 128))
        before = base.copy()
        wc.overlay(base, (x0, y0, 400, 300))
        check("光标在采集范围内时叠加到画面", _diff_count(base, before) > 5, f"diff={_diff_count(base, before)}")

        # 采集区域不包含光标 → 不叠加
        base2 = Image.new("RGB", (400, 300), (128, 128, 128))
        before2 = base2.copy()
        wc.overlay(base2, (x + 800, y + 800, 400, 300))
        check("光标不在采集范围内时不叠加", _diff_count(base2, before2) == 0, f"diff={_diff_count(base2, before2)}")
    finally:
        wc._snapshot = orig_snap


def test_edges():
    # 光标在画面边缘 / 负坐标：不报错且可见部分被贴上
    cur = None
    snap = wc._snapshot()
    if snap:
        cur = wc._get_cursor(snap[2])
    if cur:
        cimg, hx, hy = cur
        base = Image.new("RGB", (16, 16), (0, 0, 0))
        wc._paste_clipped(base, cimg, -hx, -hy)
        check("光标贴到画面左上边缘（负坐标裁剪）", _diff_count(base, Image.new("RGB", (16, 16), (0, 0, 0))) > 0)
        base2 = Image.new("RGB", (16, 16), (0, 0, 0))
        wc._paste_clipped(base2, cimg, 10, 10)
        check("光标贴到画面右下边缘不越界", _diff_count(base2, Image.new("RGB", (16, 16), (0, 0, 0))) > 0)
    else:
        check("光标边缘裁剪测试（无光标句柄时跳过）", True)

    # 光标隐藏 / 获取失败 → 原样返回
    orig = wc._snapshot
    try:
        wc._snapshot = lambda: None
        img = Image.new("RGB", (64, 64), (50, 60, 70))
        out = wc.overlay(img, (0, 0, 64, 64))
        check("光标不可见时原样返回", out is img and _diff_count(img, Image.new("RGB", (64, 64), (50, 60, 70))) == 0)
    finally:
        wc._snapshot = orig


def test_pipeline_calls_overlay():
    calls = []
    orig = cap.win_cursor.overlay

    def spy(img, rect):
        calls.append(rect)
        return img

    cap.win_cursor.overlay = spy
    fp = None
    try:
        fp = cap.FrameProducer(cap.CaptureParams(monitor=1, width=160, quality=50, fps=10),
                               on_frame=lambda *a: None, has_clients=lambda: True)
        fp.start()
        deadline = time.time() + 5
        while time.time() < deadline and not calls:
            time.sleep(0.05)
    finally:
        if fp is not None:
            fp.stop()
            time.sleep(0.3)
        cap.win_cursor.overlay = orig
    check("FrameProducer 抓屏循环调用了光标叠加", bool(calls), f"rect={calls[:1]}")


def main():
    print(f"平台: {sys.platform}  版本: {__import__('server').VERSION}")
    if sys.platform != "win32":
        print("非 Windows 环境，跳过光标叠加测试")
        return
    test_extract()
    test_edges()
    test_pipeline_calls_overlay()
    passed = sum(1 for _, ok in results if ok)
    print(f"\n===== 光标叠加测试: {passed}/{len(results)} 通过 =====")
    if passed != len(results):
        sys.exit(2)


if __name__ == "__main__":
    main()
