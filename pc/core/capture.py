# -*- coding: utf-8 -*-
"""
屏幕采集 + JPEG 编码（双线程流水线）。

  [抓屏线程]  grab -> RGB 图像  ──单槽位(最新帧覆盖)──>  [编码线程]  缩放 -> JPEG -> on_frame

- 默认后端 mss（GDI BitBlt，全平台可用）
- 可选后端 dxcam（DXGI Desktop Duplication，Windows 上更快），装了才启用
- 整数倍缩放走 Image.reduce（极快）；其余走 BOX 面积平均（比 BILINEAR 快约 30%，屏幕文字清晰）
- 单槽位 + 覆盖语义：编码跟不上时自动丢旧帧，延迟不累积
"""
from __future__ import annotations

import io
import sys
import threading
import time
from dataclasses import dataclass

import mss
from PIL import Image

from . import cursor as win_cursor

# Windows 默认计时器粒度 15.6ms，会让帧率限速严重偏低；提到 1ms
if sys.platform == "win32":
    try:
        import ctypes

        ctypes.windll.winmm.timeBeginPeriod(1)
    except Exception:
        pass


_WIN_STRUCTS = None


def _win_structs():
    """缓存 Windows 显示相关结构体（DISPLAY_DEVICEW / DEVMODEW）。"""
    global _WIN_STRUCTS
    if _WIN_STRUCTS is None and sys.platform == "win32":
        import ctypes
        from ctypes import wintypes

        class DEVMODEW(ctypes.Structure):
            _fields_ = [
                ("dmDeviceName", wintypes.WCHAR * 32),
                ("dmSpecVersion", wintypes.WORD),
                ("dmDriverVersion", wintypes.WORD),
                ("dmSize", wintypes.WORD),
                ("dmDriverExtra", wintypes.WORD),
                ("dmFields", wintypes.DWORD),
                ("dmPositionX", ctypes.c_long),
                ("dmPositionY", ctypes.c_long),
                ("dmDisplayOrientation", wintypes.DWORD),
                ("dmDisplayFixedOutput", wintypes.DWORD),
                ("dmColor", ctypes.c_short),
                ("dmDuplex", ctypes.c_short),
                ("dmYResolution", ctypes.c_short),
                ("dmTTOption", ctypes.c_short),
                ("dmCollate", ctypes.c_short),
                ("dmFormName", wintypes.WCHAR * 32),
                ("dmLogPixels", wintypes.WORD),
                ("dmBitsPerPel", wintypes.DWORD),
                ("dmPelsWidth", wintypes.DWORD),
                ("dmPelsHeight", wintypes.DWORD),
                ("dmDisplayFlags", wintypes.DWORD),
                ("dmDisplayFrequency", wintypes.DWORD),
                ("dmICMMethod", wintypes.DWORD),
                ("dmICMIntent", wintypes.DWORD),
                ("dmMediaType", wintypes.DWORD),
                ("dmDitherType", wintypes.DWORD),
                ("dmReserved1", wintypes.DWORD),
                ("dmReserved2", wintypes.DWORD),
                ("dmPanningWidth", wintypes.DWORD),
                ("dmPanningHeight", wintypes.DWORD),
            ]

        class DISPLAY_DEVICEW(ctypes.Structure):
            _fields_ = [
                ("cb", wintypes.DWORD),
                ("DeviceName", wintypes.WCHAR * 32),
                ("DeviceString", wintypes.WCHAR * 128),
                ("StateFlags", wintypes.DWORD),
                ("DeviceID", wintypes.WCHAR * 128),
                ("DeviceKey", wintypes.WCHAR * 128),
            ]

        _WIN_STRUCTS = (DISPLAY_DEVICEW, DEVMODEW)
    return _WIN_STRUCTS


def display_modes() -> list[dict]:
    """列出所有已接入桌面的显示器：设备名、桌面坐标、分辨率、刷新率。"""
    out: list[dict] = []
    if sys.platform != "win32":
        return out
    try:
        import ctypes

        DISPLAY_DEVICEW, DEVMODEW = _win_structs()
        u = ctypes.windll.user32
        i = 0
        while True:
            dd = DISPLAY_DEVICEW()
            dd.cb = ctypes.sizeof(DISPLAY_DEVICEW)
            if not u.EnumDisplayDevicesW(None, i, ctypes.byref(dd), 0):
                break
            if dd.StateFlags & 0x1:  # DISPLAY_DEVICE_ATTACHED_TO_DESKTOP
                dm = DEVMODEW()
                dm.dmSize = ctypes.sizeof(DEVMODEW)
                if u.EnumDisplaySettingsW(dd.DeviceName, -1, ctypes.byref(dm)):
                    out.append({
                        "device": dd.DeviceName,
                        "name": dd.DeviceString,
                        "left": int(dm.dmPositionX), "top": int(dm.dmPositionY),
                        "width": int(dm.dmPelsWidth), "height": int(dm.dmPelsHeight),
                        "hz": int(dm.dmDisplayFrequency),
                    })
            i += 1
    except Exception:
        pass
    return out


def display_refresh_rate(rect=None) -> int:
    """刷新率（Hz）。传 rect=(left, top, w, h) 返回该位置显示器的刷新率（扩展屏可能是 60/120Hz），否则返回主屏。"""
    if sys.platform == "win32":
        try:
            import ctypes

            if rect is not None and len(rect) >= 2:
                for m in display_modes():
                    if m["left"] == int(rect[0]) and m["top"] == int(rect[1]) and m["hz"] > 1:
                        return max(30, min(240, m["hz"]))
            # 主屏（复用原逻辑：EnumDisplaySettingsW(None, ENUM_CURRENT_SETTINGS)）
            _, DEVMODEW = _win_structs()
            dm = DEVMODEW()
            dm.dmSize = ctypes.sizeof(DEVMODEW)
            if ctypes.windll.user32.EnumDisplaySettingsW(None, -1, ctypes.byref(dm)):
                hz = int(dm.dmDisplayFrequency)
                if hz > 1:
                    return max(30, min(240, hz))
        except Exception:
            pass
    return 60


def is_virtual_monitor(m: dict) -> bool:
    """是否虚拟显示器（VDD by MTT / ToDesk / 向日葵等）。"""
    uid = str(m.get("unique_id") or "").lower()
    name = str(m.get("name") or "").lower()
    return any(k in uid or k in name for k in ("mtt1337", "vdd", "tdidd", "orayidd", "virtual display"))


def _precise_wait(stop_event: threading.Event, seconds: float):
    """精确等待：大段用 Event.wait，末尾 1~2ms 用短等待收尾，避免 Windows 睡眠粒度拖慢帧率。"""
    if seconds <= 0:
        return
    deadline = time.perf_counter() + seconds
    while True:
        rem = deadline - time.perf_counter()
        if rem <= 0.0015 or stop_event.is_set():
            return
        stop_event.wait(rem - 0.001)
        if stop_event.is_set():
            return


def new_mss():
    """兼容新旧版本 mss：新版推荐 mss.MSS()，旧版只有 mss.mss()。"""
    cls = getattr(mss, "MSS", None)
    try:
        return cls() if cls is not None else mss.mss()
    except TypeError:
        return mss.mss()


@dataclass
class CaptureParams:
    monitor: int = 1           # 0=全部屏幕, 1=主屏, 2... 其余屏幕
    width: int = 1280          # 输出宽度上限（0 = 原始分辨率）
    quality: int = 70          # JPEG 质量 20~95
    fps: int = 0               # 0=自动（跟随屏幕刷新率与接入设备上限）；>0 为固定帧率上限
    auto_quality: bool = True  # 拥塞时自动降画质


def list_monitors() -> list[dict]:
    sct = new_mss()
    try:
        out = []
        for m in sct.monitors:
            d = dict(m)
            d["virtual"] = is_virtual_monitor(d) if d.get("unique_id") else False
            out.append(d)
        return out
    finally:
        try:
            sct.close()
        except Exception:
            pass


class _MssSource:
    name = "mss"

    def __init__(self):
        self._sct = new_mss()

    def grab(self, monitor_index: int):
        mons = self._sct.monitors
        mon = mons[monitor_index] if 0 <= monitor_index < len(mons) else (mons[1] if len(mons) > 1 else mons[0])
        raw = self._sct.grab(mon)
        img = Image.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX")
        rect = (mon["left"], mon["top"], mon["width"], mon["height"])
        return img, rect

    def close(self):
        try:
            self._sct.close()
        except Exception:
            pass


class _DxgiSource:
    """DXGI Desktop Duplication，可选加速。仅支持单块屏幕（monitor>=1）。"""
    name = "dxgi"

    def __init__(self):
        self._cameras: dict[int, object] = {}

    def _camera(self, idx: int):
        cam = self._cameras.get(idx)
        if cam is None:
            import dxcam  # 延迟导入，没装就走不到这个分支
            cam = dxcam.create(output_idx=idx, output_color="RGB")
            if cam is None:
                raise RuntimeError("dxcam.create 返回 None")
            self._cameras[idx] = cam
        return cam

    def grab(self, monitor_index: int):
        import numpy as np
        idx = max(0, monitor_index - 1)
        cam = self._camera(idx)
        frame = cam.grab()
        if frame is None:
            # 画面没变化：DXGI 返回 None，不重复编码，稍等即可
            time.sleep(0.004)
            return None, None
        arr = np.asarray(frame)
        if arr.ndim == 3 and arr.shape[2] > 3:
            arr = arr[:, :, :3]
        img = Image.fromarray(np.ascontiguousarray(arr))
        if img.mode != "RGB":
            img = img.convert("RGB")
        return img, None

    def close(self):
        for cam in self._cameras.values():
            try:
                cam.release()
            except Exception:
                pass
        self._cameras.clear()


class FrameProducer:
    """对外接口与线程版一致：start() / stop() / update_params() / get_params() / stats / notify_drop()。"""

    def __init__(self, params: CaptureParams, on_frame, has_clients, on_params_changed=None, prefer_dxgi: bool = True):
        self._params = params
        self._params_lock = threading.Lock()
        self._on_frame = on_frame
        self._has_clients = has_clients
        self._on_params_changed = on_params_changed

        self._stop = threading.Event()
        self._cond = threading.Condition()
        self._slot = None          # (img, rect, grab_ms)
        self._overwrite_drops = 0
        self._send_drops = 0

        self._grab_thread = threading.Thread(target=self._grab_loop, name="frame-grab", daemon=True)
        self._enc_thread = threading.Thread(target=self._encode_loop, name="frame-encode", daemon=True)
        self._started = False

        # 自动帧率：屏幕刷新率 与 接入设备上报的最高刷新率 取较小值
        self._display_hz = display_refresh_rate()
        self._client_max_fps = 0

        self.stats = {
            "fps": 0.0, "encode_ms": 0.0, "grab_ms": 0.0, "width": 0, "height": 0,
            "quality": 0, "monitor_rect": (0, 0, 1920, 1080), "backend": "mss", "dropped": 0,
            "target_fps": float(self._display_hz), "display_hz": self._display_hz,
            "client_max_fps": 0, "auto_fps": True,
        }
        self._last_rect = None

    # ---------------- 自动帧率 ----------------
    def set_client_cap(self, fps: int):
        """接入设备通过 hello 上报的刷新率上限（0 = 未知/清除）。"""
        try:
            v = int(fps)
        except (TypeError, ValueError):
            v = 0
        self._client_max_fps = max(0, min(240, v))
        self.stats["client_max_fps"] = self._client_max_fps
        self._sync_target_stats()

    def _sync_target_stats(self, p: "CaptureParams | None" = None):
        """立即把目标帧率/是否自动同步到 stats（不依赖采集循环，空闲时状态也准确）。"""
        try:
            p = p or self.get_params()
            self.stats["target_fps"] = round(self.target_fps(p), 1)
            self.stats["auto_fps"] = not (p.fps and p.fps > 0)
        except Exception:
            pass

    def refresh_display_hz(self, rect=None):
        hz = display_refresh_rate(rect)
        if hz != self._display_hz:
            self._display_hz = hz
        self.stats["display_hz"] = self._display_hz
        self._sync_target_stats()

    def target_fps(self, p: "CaptureParams | None" = None) -> float:
        p = p or self.get_params()
        if p.fps and p.fps > 0:
            return float(p.fps)
        hz = self._display_hz if self._display_hz > 0 else 60
        cap = self._client_max_fps
        return float(min(hz, cap) if cap > 0 else hz)

    # ---------------- 公共接口 ----------------
    def start(self):
        if self._started:
            return
        self._started = True
        self._grab_thread.start()
        self._enc_thread.start()

    def stop(self):
        self._stop.set()
        with self._cond:
            self._cond.notify_all()

    def update_params(self, **kw):
        with self._params_lock:
            for k, v in kw.items():
                if hasattr(self._params, k) and v is not None:
                    setattr(self._params, k, v)
        if "monitor" in kw:
            # 切换采集显示器后立即按其位置读取刷新率，避免 hello/status 在首帧前还报主屏刷新率
            try:
                mons = list_monitors()
                p = self.get_params()
                if 0 <= p.monitor < len(mons):
                    m = mons[p.monitor]
                    self.refresh_display_hz((m["left"], m["top"], m["width"], m["height"]))
            except Exception:
                pass
        self._sync_target_stats()

    def get_params(self) -> CaptureParams:
        with self._params_lock:
            return CaptureParams(**vars(self._params))

    def notify_drop(self):
        """发送端拥塞丢帧时由网络层调用，用于触发自动降画质。"""
        self._send_drops += 1

    # ---------------- 抓屏线程 ----------------
    def _open_source(self):
        p = self.get_params()
        if p.monitor >= 1:
            try:
                src = _DxgiSource()
                src.grab(p.monitor)  # 预热，失败立刻抛出
                return src
            except Exception:
                pass
        return _MssSource()

    def _grab_loop(self):
        source = None
        while not self._stop.is_set():
            if not self._has_clients():
                time.sleep(0.03)
                continue
            p = self.get_params()
            # 后端需要切换（例如 monitor=0 只能用 mss）
            if source is None or (isinstance(source, _DxgiSource) and p.monitor == 0):
                if source is not None:
                    source.close()
                try:
                    source = self._open_source()
                except Exception:
                    source = None
                    time.sleep(0.2)
                    continue
                self.stats["backend"] = source.name
            self.stats["backend"] = source.name

            t0 = time.perf_counter()
            try:
                img, rect = source.grab(p.monitor)
            except Exception:
                time.sleep(0.05)
                try:
                    source.close()
                except Exception:
                    pass
                source = None
                continue
            grab_ms = (time.perf_counter() - t0) * 1000.0
            if img is None:
                continue
            if rect is None:
                # DXGI 后端没有坐标系信息，用 mss 校准一次
                try:
                    mms = new_mss()
                    mons = mms.monitors
                    m = mons[p.monitor] if p.monitor < len(mons) else mons[1]
                    rect = (m["left"], m["top"], m["width"], m["height"])
                    mms.close()
                except Exception:
                    rect = (0, 0, img.size[0], img.size[1])
            # 抓屏结果不含系统光标层：把当前鼠标光标叠到画面上（落在该显示器内才画）
            try:
                win_cursor.overlay(img, rect)
            except Exception:
                pass
            self.stats["grab_ms"] = round(grab_ms, 2)

            with self._cond:
                if self._slot is not None:
                    self._overwrite_drops += 1
                self._slot = (img, rect, grab_ms)
                self._cond.notify()

            self.refresh_display_hz(rect)
            target_fps = self.target_fps(p)
            self.stats["target_fps"] = round(target_fps, 1)
            self.stats["auto_fps"] = not (p.fps and p.fps > 0)
            budget = 1.0 / max(1.0, target_fps)
            spent = time.perf_counter() - t0
            if spent < budget:
                _precise_wait(self._stop, budget - spent)

        if source is not None:
            source.close()

    # ---------------- 编码线程 ----------------
    def _encode_loop(self):
        win_frames = 0
        win_t0 = time.perf_counter()
        eff_q = None
        squash_until = 0.0
        while True:
            with self._cond:
                while self._slot is None and not self._stop.is_set():
                    self._cond.wait(0.2)
                if self._slot is None and self._stop.is_set():
                    break
                img, rect, grab_ms = self._slot
                self._slot = None

            p = self.get_params()
            t0 = time.perf_counter()

            # 自动画质：若发送或流水线有丢帧 -> 压到低画质 1.5 秒，否则缓慢回升
            if eff_q is None:
                eff_q = p.quality
            if p.auto_quality:
                if time.perf_counter() < squash_until:
                    eff_q = max(30, p.quality - 22)
                else:
                    eff_q = eff_q + (p.quality - eff_q) * 0.35
                    if eff_q > p.quality:
                        eff_q = p.quality
            else:
                eff_q = p.quality

            w, h = img.size
            target_w = int(p.width or 0)
            if target_w and w > target_w:
                k = w // target_w
                if k >= 2 and abs(w / k - target_w) <= max(2, target_w * 0.03):
                    out = img.reduce(k)                       # 整数倍：极快
                else:
                    nh = max(2, int(round(h * target_w / w)))
                    out = img.resize((target_w, nh), Image.Resampling.BOX)
            else:
                out = img
            ow, oh = out.size

            q = int(max(20, min(95, eff_q)))
            buf = io.BytesIO()
            out.save(buf, format="JPEG", quality=q, subsampling=0 if q >= 90 else 2, optimize=False)
            data = buf.getvalue()
            encode_ms = (time.perf_counter() - t0) * 1000.0

            if rect != self._last_rect:
                self._last_rect = rect
                self.stats["monitor_rect"] = rect
                if self._on_params_changed:
                    try:
                        self._on_params_changed(rect, ow, oh)
                    except Exception:
                        pass

            self.stats.update(
                encode_ms=round(encode_ms, 2),
                width=ow, height=oh, quality=q, grab_ms=round(grab_ms, 2),
            )
            try:
                self._on_frame(data, ow, oh, encode_ms)
            except Exception:
                pass

            win_frames += 1
            now = time.perf_counter()
            if now - win_t0 >= 1.0:
                self.stats["fps"] = round(win_frames / (now - win_t0), 1)
                send_drops = self._send_drops
                overwrite_drops = self._overwrite_drops
                self._send_drops = 0
                self._overwrite_drops = 0
                self.stats["dropped"] = send_drops + overwrite_drops
                # 只有网络发送端跟不上（客户端积压）才降画质；
                # 自动帧率下采集端比编码端快造成的覆盖丢帧是正常现象，不算拥塞。
                if p.auto_quality and send_drops > max(2, win_frames * 0.2):
                    squash_until = now + 1.5
                win_frames = 0
                win_t0 = now
