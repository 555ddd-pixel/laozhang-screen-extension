# -*- coding: utf-8 -*-
"""电脑端图形界面（tkinter + Pillow 渲染）。

主界面 = 背景图（默认 preview，可换静态图片 / GIF 动图）+ 半透明内容卡片：
- 背景图完整显示；卡片 / 子面板只是半透明白色玻璃层，默认 55%（顶栏「内容透明」可调，越低背景越清楚）
- 窗口本身始终 100% 不透明；只有内容透明，不会把整个窗口变透明
- 顶栏：标题 / 在线状态 / 内容透明 / 恢复默认 / 更换背景图
"""
from __future__ import annotations

import os
import sys
import threading
import time
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, ttk

from PIL import Image, ImageDraw, ImageFilter, ImageTk

from core import adb_bridge, netutil, vdisplay
from core.capture import list_monitors, is_virtual_monitor
import server as srv

FONT = "Microsoft YaHei UI"
MONO = "Consolas"

TEXT = "#0f172a"      # 主文字（深色，透明白底上清晰）
SUB = "#475569"       # 次要文字
LINK = "#1d4ed8"      # 可点文字
WHITE = "#ffffff"
OK = "#15803d"
WARN = "#b45309"
ERR = "#b91c1c"

GLASS_DEFAULT = 0.55  # 卡片白色蒙版不透明度（越低越透，背景越清楚）
GLASS_MIN = 0.20
GLASS_MAX = 0.90


def _asset_path(name: str) -> str:
    """打包后资源在 sys._MEIPASS，源码运行时在 pc/assets。"""
    base = getattr(sys, "_MEIPASS", None)
    root = Path(base) if base else Path(__file__).resolve().parent
    return str(root / "assets" / name)


class _CanvasText:
    """画布文字代理：像 tk.Label 一样支持 .configure(text=...)。"""

    def __init__(self, canvas: tk.Canvas, item: int):
        self.canvas = canvas
        self.item = item

    def configure(self, text=None, **kw):
        if text is not None:
            self.canvas.itemconfigure(self.item, text=text)


class _Background:
    """窗口背景：静态图片或 GIF / WebP 动图逐帧播放，按画布尺寸居中裁剪铺满。"""

    MAX_FRAMES = 80  # 动图最多播放前 80 帧，避免超大 GIF 占满内存

    def __init__(self, canvas: tk.Canvas):
        self.canvas = canvas
        self.item = canvas.create_image(0, 0, anchor="nw")
        self.frames: list[Image.Image] = []
        self.durations: list[int] = []
        self.photos: list[ImageTk.PhotoImage] = []
        self.size = (0, 0)
        self.idx = 0
        self.animated = False
        self._after = None

    # ---- 解码 ----
    def load(self, path: str) -> bool:
        self._stop_timer()
        self.frames = []
        self.durations = []
        try:
            with Image.open(path) as im:
                n = int(getattr(im, "n_frames", 1) or 1)
                animated = n > 1
                count = min(n, self.MAX_FRAMES) if animated else 1
                for i in range(count):
                    try:
                        im.seek(i)
                    except EOFError:
                        break
                    dur = int(im.info.get("duration", 100) or 100) if animated else 0
                    fr = im.convert("RGB")
                    longest = max(fr.size)
                    if longest > 2400:
                        r = 2400.0 / longest
                        fr = fr.resize((max(1, int(fr.width * r)), max(1, int(fr.height * r))), Image.BILINEAR)
                    self.frames.append(fr)
                    self.durations.append(dur)
        except Exception:
            self.frames = []
            self.durations = []
            return False
        self.animated = len(self.frames) > 1
        self._build()
        return bool(self.frames)

    @staticmethod
    def cover(im: Image.Image, w: int, h: int, resample=Image.BILINEAR) -> Image.Image:
        iw, ih = im.size
        scale = max(w / float(iw), h / float(ih))
        nw, nh = max(w, int(iw * scale + 0.5)), max(h, int(ih * scale + 0.5))
        r = im.resize((nw, nh), resample)
        left = (nw - w) // 2
        top = (nh - h) // 2
        return r.crop((left, top, left + w, top + h))

    def _build(self):
        self._stop_timer()
        self.photos = []
        self.idx = 0
        w, h = self.size
        if not self.frames or w < 2 or h < 2:
            return
        flt = Image.BILINEAR if self.animated else Image.LANCZOS
        for fr in self.frames:
            self.photos.append(ImageTk.PhotoImage(self.cover(fr, w, h, flt)))
        self._show()

    def resize(self, w: int, h: int):
        if (w, h) == self.size:
            return
        self.size = (w, h)
        self._build()

    # ---- 播放 ----
    def _show(self):
        if not self.photos:
            return
        if self.idx >= len(self.photos):
            self.idx = 0
        try:
            self.canvas.itemconfigure(self.item, image=self.photos[self.idx])
        except Exception:
            return
        if len(self.photos) > 1:
            dur = self.durations[self.idx] if self.idx < len(self.durations) else 100
            delay = max(30, min(1000, dur or 100))
            self.idx = (self.idx + 1) % len(self.photos)
            self._after = self.canvas.after(delay, self._show)

    def _stop_timer(self):
        if self._after is not None:
            try:
                self.canvas.after_cancel(self._after)
            except Exception:
                pass
            self._after = None

    def stop(self):
        self._stop_timer()
        self.photos = []
        self.frames = []
        self.durations = []


def render_qr_pil(data: str, size: int = 300) -> Image.Image:
    matrix = netutil.make_qr_matrix(data)
    n = len(matrix)
    box = max(2, size // n)
    dim = n * box
    img = Image.new("RGB", (dim, dim), "white")
    px = img.load()
    for r, row in enumerate(matrix):
        for c, v in enumerate(row):
            if v:
                x0, y0 = c * box, r * box
                for y in range(y0, y0 + box):
                    for x in range(x0, x0 + box):
                        px[x, y] = (0, 0, 0)
    return img


class App:
    # ---- 布局常量 ----
    TOP = 74            # 顶栏下沿
    LEFT_W = 340
    LEFT_H = 544
    QR_SIZE = 232
    RIGHT_H = 330
    STAT_H = 176
    GAP = 12
    SIDEBAR_W = 138     # 左侧功能边栏宽
    SIDEBAR_H = 316

    def __init__(self, root: tk.Tk, server):
        self.root = root
        self.server = server
        self.state = server.state
        self._qr_photo = None
        self._usb_photo = None
        self._usb_win = None
        self._lbl_usb_qr = None
        self._lbl_usb_url = None
        self._usb_busy = False
        self._ext_busy = False

        self._bg_version = None
        self._bg_custom = False
        self._layout_job = None
        self._bg_size_job = None
        self._glass_save_job = None
        self._glass_win = None
        self._wan_win = None
        self._help_win = None
        self._upd_win = None
        self._restarting = False
        self._wan_qr_photo = None
        self._wan_qr_key = ""
        self._slider_drag = False
        self._slider = (0, 0, 0)
        self._slider_hit = None
        self._hits: list = []
        self._nav_hits: list = []
        self._nav_rects: list = []
        self._link_items: set = set()
        self._checks: dict = {}
        self._cursor = ""
        self._mon_sig = None
        self._tick_n = 0
        try:
            self._glass = max(GLASS_MIN, min(GLASS_MAX, float(srv.load_prefs().get("glass_alpha", GLASS_DEFAULT))))
        except Exception:
            self._glass = GLASS_DEFAULT
        self._quality = int(getattr(self.state.params, "quality", 70) or 70)

        root.title("老张的屏幕拓展工具")
        root.configure(bg="#0f172a")
        root.resizable(True, True)
        ico = _asset_path("icon.ico")
        if os.path.exists(ico):
            try:
                root.iconbitmap(default=ico)
            except Exception:
                pass
        self._center_window(1120, 720)
        root.minsize(1100, 690)

        self._build_styles()
        self._build_ui()
        self._init_bg()
        self._refresh_qr()
        self.root.after(500, self._tick)
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        if getattr(server, "auto_usb", False):
            self.root.after(650, self._auto_usb)

    def _center_window(self, w: int, h: int):
        self.root.update_idletasks()
        sw, sh = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        x = max(0, (sw - w) // 2)
        y = max(0, (sh - h) // 2 - 24)
        self.root.geometry(f"{w}x{h}+{x}+{y}")

    def _auto_usb(self):
        try:
            if adb_bridge.find_adb():
                self._on_usb()
            else:
                self._set_usb_msg("未检测到 adb：USB 连接需安装 Android platform-tools（WiFi 不受影响）", SUB)
        except Exception:
            pass

    # ------------------------------------------------------------ 样式
    def _build_styles(self):
        style = ttk.Style()
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass
        style.configure("TCombobox", font=(FONT, 9), padding=5, arrowsize=13,
                        fieldbackground="#ffffff", background="#ffffff", foreground=TEXT,
                        bordercolor="#cbd5e1", lightcolor="#ffffff", darkcolor="#ffffff")
        style.map("TCombobox",
                  fieldbackground=[("readonly", "#ffffff"), ("disabled", "#f1f5f9")],
                  foreground=[("readonly", TEXT), ("disabled", "#94a3b8")],
                  selectbackground=[("readonly", "#ffffff")],
                  selectforeground=[("readonly", TEXT)],
                  bordercolor=[("focus", "#2563eb"), ("active", "#94a3b8")],
                  arrowcolor=[("active", "#2563eb")])
        self.root.option_add("*TCombobox*Listbox.font", (FONT, 9))
        self.root.option_add("*TCombobox*Listbox.background", "#ffffff")
        self.root.option_add("*TCombobox*Listbox.foreground", TEXT)
        self.root.option_add("*TCombobox*Listbox.selectBackground", "#2563eb")
        self.root.option_add("*TCombobox*Listbox.selectForeground", "#ffffff")

    # ------------------------------------------------------------ 基础画布元素
    def _mktext(self, text, x, y, font=None, fill=TEXT, anchor="w", width=None):
        kw = {}
        if width is not None:
            kw["width"] = width
        return self.canvas.create_text(x, y, text=text, font=font or (FONT, 9),
                                       fill=fill, anchor=anchor, **kw)

    def _mklink(self, text, x, y, cb, anchor="w"):
        it = self._mktext(text, x, y, font=(FONT, 9, "underline"), fill=LINK, anchor=anchor)
        self._link_items.add(it)
        self.canvas.tag_bind(it, "<Button-1>", lambda e, f=cb: f())
        return it

    def _make_check(self, key, x, y, label, on, cb):
        c = self.canvas
        box = c.create_rectangle(x, y - 8, x + 16, y + 8, outline="#64748b", width=1.4, fill="#ffffff")
        tick = c.create_line(x + 4, y, x + 7, y + 4, x + 12, y - 4, fill="#ffffff", width=2,
                             capstyle="round", joinstyle="round")
        txt = c.create_text(x + 24, y, text=label, anchor="w", font=(FONT, 9), fill=TEXT)
        self._checks[key] = {"box": box, "tick": tick, "text": txt, "on": bool(on), "cb": cb, "x": x, "y": y}
        self._check_style(key)

        def click(_e, k=key):
            ch = self._checks[k]
            ch["on"] = not ch["on"]
            self._check_style(k)
            ch["cb"]()
            return "break"

        for it in (box, tick, txt):
            c.tag_bind(it, "<Button-1>", click)

    def _check_style(self, key):
        ch = self._checks[key]
        on = ch["on"]
        self.canvas.itemconfigure(ch["box"], fill="#2563eb" if on else "#ffffff",
                                  outline="#2563eb" if on else "#64748b")
        self.canvas.itemconfigure(ch["tick"], state="normal" if on else "hidden")

    def _place_check(self, key, x, y):
        ch = self._checks[key]
        ch["x"], ch["y"] = x, y
        c = self.canvas
        c.coords(ch["box"], x, y - 8, x + 16, y + 8)
        c.coords(ch["tick"], x + 4, y, x + 7, y + 4, x + 12, y - 4)
        c.coords(ch["text"], x + 24, y)

    # ------------------------------------------------------------ 界面
    def _build_ui(self):
        root = self.root
        c = tk.Canvas(root, highlightthickness=0, bd=0, bg="#0f172a")
        self.canvas = c
        c.pack(fill="both", expand=True)

        # 1) 背景图（始终在最底层）2) 半透明玻璃卡片层
        self._bg = _Background(c)
        self._glass_item = c.create_image(0, 0, anchor="nw")
        self._glass_photo = None
        self._panel_rects: list = []
        self._sub_rects: list = []
        self._usb_btn_rect = None
        self._qr_back_rect = None
        self._qr_pos = (0, 0)
        self._L = (0, 0)
        self._R = (0, 0)
        self._S = (0, 0)
        self._RW = 500
        self._w, self._h = 0, 0

        # 二维码图像（浮在玻璃上）
        self.qr_item = c.create_image(0, 0, anchor="nw")

        # ---- 顶栏 ----
        self.t_title = self._mktext("老张的屏幕拓展工具", 26, 36, font=(FONT, 14, "bold"), fill=TEXT)
        self.t_head = self._mktext("", 220, 37, font=(FONT, 9), fill=SUB)
        # 左侧边栏：更换背景图 / 恢复默认 / 内容透明 / 远程访问（竖向排列，独立于顶栏）
        self.t_side_title = self._mktext("功能", 0, 0, font=(FONT, 8), fill=SUB, anchor="center")
        self.t_bg_pick = self._mklink("更换背景图", 0, 36, self._choose_bg, anchor="center")
        self.t_bg_reset = self._mklink("恢复默认背景", 0, 36, self._reset_bg, anchor="center")
        self.t_glass_link = self._mklink("内容透明", 0, 36, self._glass_popup, anchor="center")
        self.t_wan_link = self._mklink("远程访问", 0, 36, self._wan_popup, anchor="center")
        self.t_help_link = self._mklink("使用说明", 0, 36, self._help_popup, anchor="center")
        self.t_upd_link = self._mklink("检查更新", 0, 36, self._update_popup, anchor="center")
        # 侧边栏按钮整块矩形都可点（由 _nav_hits 处理），去掉文字自身的点击绑定避免重复触发
        for _it in (self.t_bg_pick, self.t_bg_reset, self.t_glass_link, self.t_wan_link,
                    self.t_help_link, self.t_upd_link):
            self._link_items.discard(_it)
            c.tag_unbind(_it, "<Button-1>")

        # ---- 左：扫码卡片 ----
        self.t_l_title = self._mktext("手机扫码连接", 0, 0, font=(FONT, 12, "bold"), fill=TEXT, anchor="center")
        self.t_l_sub = self._mktext("WiFi：手机与电脑连同一个网络", 0, 0, font=(FONT, 9), fill=SUB, anchor="center")
        self.t_url = self._mktext("", 0, 0, font=(MONO, 9, "bold"), fill=LINK, anchor="center")
        self._link_items.add(self.t_url)
        c.tag_bind(self.t_url, "<Button-1>", lambda e: self._copy_url())
        self.t_token = self._mktext("", 0, 0, font=(MONO, 9), fill=SUB, anchor="center")
        self.t_addr = self._mktext("网络地址", 0, 0, font=(FONT, 9), fill=SUB)
        self.t_usb_title = self._mktext("USB 有线连接（Android）", 0, 0, font=(FONT, 9, "bold"), fill=TEXT)
        self.t_usb_status = self._mktext("未建立 USB 隧道", 0, 0, font=(FONT, 8), fill=SUB, anchor="nw", width=280)
        self.t_usb_btn = self._mktext("建立 USB 隧道（adb reverse）", 0, 0, font=(FONT, 10, "bold"),
                                      fill=WHITE, anchor="center")

        # 下拉框（原生控件浮在玻璃上）
        self.cmb_ip = ttk.Combobox(c, state="readonly", font=(FONT, 9))
        self.cmb_ip.bind("<<ComboboxSelected>>", self._on_ip_change)
        self.win_ip = c.create_window(0, 0, anchor="nw", window=self.cmb_ip)
        self._fill_ips()

        self._make_check("disc", 40, 40, "同一局域网自动发现并连接（免扫码）",
                         bool(self.state.discovery_enabled), self._on_disc_toggle)

        # ---- 右：设置卡片 ----
        self.t_r_title = self._mktext("画面与性能", 0, 0, font=(FONT, 12, "bold"), fill=TEXT)
        self.t_r_hint = self._mktext("修改后立即生效，无需重连", 0, 0, font=(FONT, 8), fill=SUB, anchor="e")
        self.t_mon_label = self._mktext("采集屏幕", 0, 0, font=(FONT, 9), fill=SUB)
        self.cmb_mon = ttk.Combobox(c, state="readonly", font=(FONT, 9))
        self.cmb_mon.bind("<<ComboboxSelected>>", self._on_monitor_change)
        self.win_mon = c.create_window(0, 0, anchor="nw", window=self.cmb_mon)
        self._fill_monitors()

        self.t_disp = self._mktext("", 0, 0, font=(FONT, 8), fill=SUB)
        self.t_set_link = self._mklink("打开显示设置", 0, 0, self._open_display_settings)
        self.t_ext_link = self._mklink("切为扩展模式", 0, 0, self._extend_mode)

        self.t_w_label = self._mktext("输出宽度", 0, 0, font=(FONT, 9), fill=SUB)
        self.cmb_w = ttk.Combobox(c, state="readonly", font=(FONT, 9),
                                  values=["854 (省流量)", "1024", "1280 (推荐)", "1600", "1920 (高清)", "2560"])
        self.cmb_w.current(2)
        self.cmb_w.bind("<<ComboboxSelected>>", self._on_width_change)
        self.win_w = c.create_window(0, 0, anchor="nw", window=self.cmb_w)

        self.t_fps_label = self._mktext("帧率 FPS", 0, 0, font=(FONT, 9), fill=SUB)
        self.cmb_fps = ttk.Combobox(c, state="readonly", font=(FONT, 9),
                                    values=["自动（跟随设备上限）", "30", "45", "60", "90", "120", "144"])
        cur_fps = getattr(self.state.params, "fps", 0) or 0
        vals = list(self.cmb_fps["values"])
        if cur_fps and str(cur_fps) in vals:
            self.cmb_fps.current(vals.index(str(cur_fps)))
        else:
            self.cmb_fps.current(0)
        self.cmb_fps.bind("<<ComboboxSelected>>", self._on_fps_change)
        self.win_fps = c.create_window(0, 0, anchor="nw", window=self.cmb_fps)

        self.t_q_label = self._mktext("画质", 0, 0, font=(FONT, 9), fill=SUB)
        self.t_qhint = self._mktext(self._quality_hint(self._quality), 0, 0, font=(FONT, 8), fill=SUB, anchor="e")

        # 画质滑块（矢量元素，透明无底色）
        self.sl_trough = c.create_line(0, 0, 1, 0, width=6, fill="#cbd5e1", capstyle="round")
        self.sl_active = c.create_line(0, 0, 1, 0, width=6, fill="#2563eb", capstyle="round")
        self.sl_knob = c.create_oval(0, 0, 1, 1, fill="#ffffff", outline="#2563eb", width=2)

        self._make_check("auto", 40, 40, "自动画质（网络卡顿时自动降画质）",
                         bool(getattr(self.state.params, "auto_quality", True)), self._on_auto_change)
        self._make_check("input", 40, 40, "允许手机触控 / 键盘反向控制电脑", True, self._on_input_toggle)

        # ---- 实时状态 ----
        self.t_s_title = self._mktext("实时状态", 0, 0, font=(FONT, 12, "bold"), fill=TEXT)
        self.stat_items: dict[str, tuple] = {}
        for key, title in (("clients", "在线设备"), ("fps", "采集帧率"), ("target", "目标帧率"),
                           ("res", "画面尺寸"), ("encode", "编码耗时"), ("traffic", "发送帧率")):
            tt = self._mktext(title, 0, 0, font=(FONT, 8), fill=SUB)
            vv = self._mktext("-", 0, 0, font=(MONO, 11, "bold"), fill=TEXT)
            self.stat_items[key] = (tt, vv)

        # ---- 底部提示 ----
        self.t_foot = self._mktext("提示：手机与电脑需在同一局域网；USB 连接请先在手机上开启「USB 调试」并允许本机。",
                                   0, 0, font=(FONT, 9), fill=SUB, anchor="center", width=760)

        # ---- 事件 ----
        c.bind("<Configure>", self._on_canvas_configure)
        c.bind("<Button-1>", self._on_canvas_click)
        c.bind("<B1-Motion>", self._on_canvas_drag)
        c.bind("<ButtonRelease-1>", self._on_canvas_release)
        c.bind("<Motion>", self._on_canvas_motion)

        self._last_bytes = 0
        self._last_bytes_t = 0.0
        self._kbps = 0.0
        self._last_sent_total = 0

    @staticmethod
    def _quality_hint(q: int) -> str:
        if q < 45:
            return "省流"
        if q < 65:
            return "流畅"
        if q < 82:
            return "均衡"
        return "高清"

    # ------------------------------------------------------------ 背景图 / 玻璃层
    def _init_bg(self):
        self.root.update_idletasks()
        w = max(2, self.canvas.winfo_width())
        h = max(2, self.canvas.winfo_height())
        self._bg.size = (w, h)
        self._load_bg(force=True)
        self._layout()

    def _load_bg(self, force: bool = False):
        """读取当前背景（电脑端 / 控制台换了背景后自动跟随）。"""
        try:
            info = srv.bg_info()
            ver = info["version"]
            if not force and ver == self._bg_version:
                return
            self._bg_version = ver
            self._bg_custom = bool(info["custom"])
            path = Path(info["path"])
            if not path.is_file():
                return
            w = max(2, self.canvas.winfo_width())
            h = max(2, self.canvas.winfo_height())
            self._bg.size = (w, h)
            ok = self._bg.load(str(path))
            if ok:
                print(f"[背景] 已加载{'自定义' if self._bg_custom else '默认'}背景：{path.name}"
                      f"{'（动图 ' + str(len(self._bg.frames)) + ' 帧）' if self._bg.animated else ''}", flush=True)
        except Exception as e:  # noqa: BLE001
            print(f"[背景] 加载失败：{e}", flush=True)
        self._update_bg_links()

    def _update_bg_links(self):
        try:
            self.canvas.itemconfigure(self.t_bg_reset, state="normal" if self._bg_custom else "hidden")
            self._render_glass()
        except Exception:
            pass

    def _choose_bg(self):
        """选择本地图片 / 动图作为背景（jpg / png / gif / webp / bmp）。"""
        try:
            path = filedialog.askopenfilename(
                parent=self.root, title="选择背景图（支持 GIF / WebP 动图）",
                filetypes=[("图片 / 动图", "*.jpg *.jpeg *.png *.gif *.webp *.bmp *.apng"),
                           ("所有文件", "*.*")])
        except Exception:
            return
        if not path:
            return
        try:
            data = Path(path).read_bytes()
            srv.save_bg_bytes(data)
        except Exception as e:  # noqa: BLE001
            self._set_foot(f"更换背景失败：{e}")
            return
        self._load_bg(force=True)
        self._set_foot("已更换背景图" + ("（动图播放中）" if self._bg.animated else ""))

    def _reset_bg(self):
        try:
            srv.reset_bg()
        except Exception:
            pass
        self._load_bg(force=True)
        self._set_foot("已恢复默认背景图")

    # ------------------------------------------------------------ 内容透明（玻璃层不透明度）
    def _apply_glass(self, alpha: float, save: bool = True):
        self._glass = max(GLASS_MIN, min(GLASS_MAX, float(alpha)))
        self._render_glass()
        if save:
            try:
                if self._glass_save_job is not None:
                    self.root.after_cancel(self._glass_save_job)
            except Exception:
                pass
            self._glass_save_job = self.root.after(300, self._save_glass)

    def _save_glass(self):
        self._glass_save_job = None
        try:
            prefs = srv.load_prefs()
            prefs["glass_alpha"] = round(self._glass, 2)
            srv.save_prefs(prefs)
        except Exception:
            pass

    def _help_popup(self):
        """使用说明：跟着步骤完成同一 Wi-Fi 扫码连接与异地外网远程访问。"""
        win = self._help_win
        if win is not None and win.winfo_exists():
            win.lift()
            return
        win = tk.Toplevel(self.root)
        self._help_win = win
        win.title("使用说明")
        win.configure(bg="#121722")
        win.resizable(True, True)
        try:
            win.transient(self.root)
        except Exception:
            pass
        ico = _asset_path("icon.ico")
        if os.path.exists(ico):
            try:
                win.iconbitmap(default=ico)
            except Exception:
                pass

        head = tk.Frame(win, bg="#121722")
        head.pack(fill="x", padx=20, pady=(14, 6))
        tk.Label(head, text="使用说明", bg="#121722", fg="#f3f4f6",
                 font=(FONT, 12, "bold")).pack(anchor="w")
        tk.Label(head, text="按步骤操作即可：先同一 Wi-Fi 扫码，再按需开启外网远程访问",
                 bg="#121722", fg="#9ca3af", font=(FONT, 8)).pack(anchor="w", pady=(2, 0))

        btns = tk.Frame(win, bg="#121722")
        btns.pack(side="bottom", fill="x", padx=18, pady=(6, 14))
        body = tk.Frame(win, bg="#121722")
        body.pack(fill="both", expand=True, padx=18, pady=(0, 6))
        txt = tk.Text(body, wrap="word", bg="#0f1624", fg="#e5e7eb", bd=0, relief="flat",
                      highlightthickness=1, highlightbackground="#1f2937", highlightcolor="#1f2937",
                      font=(FONT, 9), padx=14, pady=12, spacing1=2, spacing3=4, cursor="arrow",
                      insertwidth=0, selectbackground="#1e3a5f", height=22)
        sb = ttk.Scrollbar(body, orient="vertical", command=txt.yview)
        txt.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        txt.pack(side="left", fill="both", expand=True)

        txt.tag_configure("h", font=(FONT, 10, "bold"), foreground="#93c5fd", spacing1=10, spacing3=4)
        txt.tag_configure("step", font=(FONT, 9), foreground="#e5e7eb", lmargin1=4, lmargin2=4)
        txt.tag_configure("note", font=(FONT, 8), foreground="#94a3b8", lmargin1=4, lmargin2=4)
        txt.tag_configure("q", font=(FONT, 9, "bold"), foreground="#fbbf24")

        def add(text, tag=None):
            txt.insert("end", text + "\n", tag or "step")

        add("一、同一 Wi-Fi：手机扫码连接电脑", "h")
        add("1. 电脑端保持本窗口运行：顶栏显示连接地址，左侧「手机扫码连接」卡片有二维码，口令在窗口或控制台右上角。")
        add("2. 手机和电脑连同一个 Wi-Fi。")
        add("3. 用手机相机 / 浏览器扫左侧二维码，自动打开手机控制页；也可安装 Android / iOS App，点「扫码连接」扫同一个二维码。")
        add("4. 连接成功：手机显示电脑桌面，直接触控操作鼠标；底部工具栏可调出键盘、右键、Ctrl / Alt / Shift / Esc / Tab / Enter；点「背景」可换手机背景，点「断开」回到连接页。")
        add("提示：控制台「连接手机」页还有 USB 有线连接（Android 开 USB 调试 → 建立 USB 隧道 → 扫 USB 二维码）。", "note")

        add("二、不在同一 Wi-Fi：外网远程控制（异地手机 / 另一台电脑）", "h")
        add("1. 左侧边栏点「远程访问」（或控制台左侧「远程访问」页）。")
        add("2. 接入方式保持「自动」即可（优先 Cloudflare 隧道，免路由器设置）；路由器有公网 IP 且开了 UPnP 也可选「路由器端口映射（UPnP）」。")
        add("3. 点「开启远程访问」，等状态变成「已开启」。首次用 Cloudflare 隧道会自动下载 cloudflared（约 60MB，需联网）。")
        add("4. 手机扫远程访问二维码，或把远程地址（含口令）复制到另一台电脑浏览器打开；App 用「扫码连接」扫远程二维码。")
        add("5. 用完后回到「远程访问」点「关闭远程访问」拆除隧道 / 端口映射。远程地址等同于口令，请勿外传。", "note")

        add("三、控制台：画面与性能 / 背景图 / 实时状态", "h")
        add("点下方「打开控制台」，左侧边栏分页操作：连接手机（扫码 / USB）、画面与性能（采集屏幕、输出宽度、帧率、画质、触控反向、自动发现）、背景图（更换 / 恢复默认）、远程访问、实时状态、使用说明。")

        add("四、常见问题", "h")
        add("扫码打不开 / 一直转圈？", "q")
        add("确认手机与电脑在同一 Wi-Fi；Windows 防火墙弹窗选「允许」放行本程序；控制台「连接手机」页可切换「网络地址」换一个 IP 再扫。")
        add("提示口令错误？", "q")
        add("口令为 6 位字符（不区分大小写），看电脑窗口或控制台右上角；扫码会自动带入。")
        add("画面卡顿 / 模糊？", "q")
        add("控制台「画面与性能」调低输出宽度、帧率或画质；同一 Wi-Fi 下优先 5G 频段。")
        add("断线了？", "q")
        add("手机端自动回到连接页并在后台重连，可点「停止重连」；重新扫码或点「连接」即可恢复。")
        txt.configure(state="disabled")

        def open_console():
            try:
                import webbrowser
                port = getattr(self.state, "port", 9471)
                token = getattr(self.state, "token", "")
                webbrowser.open(f"http://127.0.0.1:{port}/panel?token={token}")
            except Exception:
                pass

        def go_wan():
            try:
                win.destroy()
            except Exception:
                pass
            self._wan_popup()

        for text, cb, primary in (
            ("打开控制台", open_console, True),
            ("去开启远程访问", go_wan, False),
            ("更换背景图", self._choose_bg, False),
            ("关闭", lambda: win.destroy(), False),
        ):
            tk.Button(btns, text=text, command=cb,
                      bg="#2563eb" if primary else "#1f2937",
                      fg="#ffffff" if primary else "#e5e7eb",
                      activebackground="#1d4ed8" if primary else "#374151",
                      activeforeground="#ffffff", relief="flat", bd=0, padx=12, pady=6,
                      font=(FONT, 9, "bold" if primary else "normal"),
                      cursor="hand2").pack(side="left", padx=(0, 8))

        win.update_idletasks()
        ww, wh = 600, 640
        try:
            sw = win.winfo_screenwidth()
            sh = win.winfo_screenheight()
            ww = min(ww, max(420, sw - 60))
            wh = min(wh, max(420, sh - 100))
            rx = self.root.winfo_rootx() + (self.root.winfo_width() - ww) // 2
            ry = self.root.winfo_rooty() + max(20, (self.root.winfo_height() - wh) // 2)
            win.geometry(f"{ww}x{wh}+{max(0, rx)}+{max(0, ry)}")
        except Exception:
            win.geometry("600x640")
        win.protocol("WM_DELETE_WINDOW", win.destroy)

    def _update_popup(self):
        """版本检测与自动更新：检查新版 / 立即更新并重启 / 自动更新开关。"""
        win = self._upd_win
        if win is not None and win.winfo_exists():
            win.lift()
            try:
                self.server.updater.check(False)
            except Exception:
                pass
            return
        win = tk.Toplevel(self.root)
        self._upd_win = win
        win.title("检查更新")
        win.configure(bg="#121722")
        win.resizable(False, False)
        try:
            win.transient(self.root)
        except Exception:
            pass
        ico = _asset_path("icon.ico")
        if os.path.exists(ico):
            try:
                win.iconbitmap(default=ico)
            except Exception:
                pass

        tk.Label(win, text="版本检测与自动更新", bg="#121722", fg="#f3f4f6",
                 font=(FONT, 12, "bold")).pack(anchor="w", padx=20, pady=(16, 2))
        tk.Label(win, text="优先从蓝奏云高速下载（失败自动切换 GitHub 镜像），校验通过后自动替换并重启",
                 bg="#121722", fg="#9ca3af", font=(FONT, 8)).pack(anchor="w", padx=20)

        box = tk.Frame(win, bg="#0f1624", highlightthickness=1, highlightbackground="#1f2937")
        box.pack(fill="x", padx=18, pady=(12, 8))
        lbl_cur = tk.Label(box, text="当前版本：v—", bg="#0f1624", fg="#e5e7eb", font=(FONT, 9), anchor="w")
        lbl_cur.pack(fill="x", padx=14, pady=(10, 2))
        lbl_lat = tk.Label(box, text="最新版本：—", bg="#0f1624", fg="#e5e7eb", font=(FONT, 9), anchor="w")
        lbl_lat.pack(fill="x", padx=14, pady=2)
        lbl_state = tk.Label(box, text="状态：—", bg="#0f1624", fg="#93c5fd", font=(FONT, 9, "bold"), anchor="w")
        lbl_state.pack(fill="x", padx=14, pady=2)
        pb = ttk.Progressbar(box, mode="determinate", maximum=100, length=430)
        pb.pack(fill="x", padx=14, pady=(6, 4))
        lbl_msg = tk.Label(box, text="", bg="#0f1624", fg="#9ca3af", font=(FONT, 8),
                           anchor="w", justify="left", wraplength=430)
        lbl_msg.pack(fill="x", padx=14, pady=(0, 10))

        lbl_notes = tk.Label(win, text="", bg="#121722", fg="#cbd5e1", font=(FONT, 9),
                             anchor="w", justify="left", wraplength=460)
        lbl_notes.pack(fill="x", padx=20, pady=(0, 8))

        auto_var = tk.BooleanVar(value=bool(self.server.updater.status().get("auto", True)))
        chk = tk.Checkbutton(win, text="启动时自动检查并更新为新版", variable=auto_var,
                             bg="#121722", fg="#e5e7eb", activebackground="#121722",
                             activeforeground="#ffffff", selectcolor="#1f2937",
                             highlightthickness=0, bd=0, font=(FONT, 9), anchor="w")
        chk.pack(anchor="w", padx=20, pady=(0, 4))

        def on_auto():
            try:
                self.server.set_auto_update(bool(auto_var.get()))
            except Exception:
                pass

        chk.configure(command=on_auto)

        btns = tk.Frame(win, bg="#121722")
        btns.pack(fill="x", padx=18, pady=(8, 16))
        btn_check = tk.Button(btns, text="检查更新", bg="#1f2937", fg="#e5e7eb",
                              activebackground="#374151", activeforeground="#ffffff",
                              relief="flat", bd=0, padx=12, pady=6, font=(FONT, 9), cursor="hand2")
        btn_apply = tk.Button(btns, text="立即更新并重启", bg="#2563eb", fg="#ffffff",
                              activebackground="#1d4ed8", activeforeground="#ffffff", relief="flat",
                              bd=0, padx=12, pady=6, font=(FONT, 9, "bold"), cursor="hand2")
        btn_close = tk.Button(btns, text="关闭", bg="#1f2937", fg="#e5e7eb",
                              activebackground="#374151", activeforeground="#ffffff",
                              relief="flat", bd=0, padx=12, pady=6, font=(FONT, 9), cursor="hand2")
        btn_check.pack(side="left", padx=(0, 8))
        btn_apply.pack(side="left", padx=(0, 8))
        btn_close.pack(side="right")

        state_text = {"checking": "正在检查更新…", "uptodate": "已是最新版本",
                      "available": "发现新版本", "downloading": "正在下载新版…",
                      "applying": "正在替换程序…", "restarting": "正在重启以完成更新…",
                      "error": "更新失败", "idle": "尚未检查"}

        def refresh():
            if not win.winfo_exists() or self._upd_win is not win:
                return
            try:
                st = self.server.updater.status()
                state = st.get("state") or "idle"
                pct = int((st.get("progress") or {}).get("percent") or 0)
                lbl_cur.configure(text=f"当前版本：v{st.get('current') or '—'}")
                latest = st.get("latest") or ""
                if latest:
                    avail = st.get("available")
                    suffix = "（可更新）" if avail else "（已是最新）"
                    lbl_lat.configure(text=f"最新版本：v{latest} {suffix}")
                else:
                    lbl_lat.configure(text="最新版本：—")
                lbl_state.configure(text="状态：" + state_text.get(state, state))
                pb.configure(value=pct if state in ("downloading", "applying", "restarting") else
                             (100 if state in ("uptodate", "restarting") else 0))
                msg = st.get("message") or ""
                err = st.get("error") or ""
                if state == "error" and err and err not in msg:
                    msg += " " + err
                if not st.get("canAutoUpdate") and st.get("available"):
                    msg = "当前为源码运行，无法自动替换程序；请从 GitHub 下载新版。" + (" " + msg if msg else "")
                lbl_msg.configure(text=msg)
                notes = (st.get("notes") or "").strip()
                lbl_notes.configure(text=("更新说明：" + notes) if notes else "")
                busy = state in ("checking", "downloading", "applying", "restarting")
                btn_check.configure(state="disabled" if busy else "normal")
                can_apply = bool(st.get("available")) and bool(st.get("canAutoUpdate")) and not busy
                btn_apply.configure(state="normal" if can_apply else "disabled",
                                    bg="#2563eb" if can_apply else "#334155")
            except Exception:
                pass
            win.after(250, refresh)

        def do_check():
            try:
                self.server.updater.check(False)
            except Exception:
                pass
            win.after(50, refresh)

        def do_apply():
            try:
                res = self.server.updater.apply()
                if not res.get("ok"):
                    lbl_msg.configure(text=res.get("error") or "无法自动更新")
            except Exception as e:  # noqa: BLE001
                lbl_msg.configure(text=f"无法自动更新：{e}")
            win.after(100, refresh)

        btn_check.configure(command=do_check)
        btn_apply.configure(command=do_apply)
        btn_close.configure(command=win.destroy)

        win.update_idletasks()
        ww, wh = 500, 430
        try:
            rx = self.root.winfo_rootx() + (self.root.winfo_width() - ww) // 2
            ry = self.root.winfo_rooty() + max(20, (self.root.winfo_height() - wh) // 2)
            win.geometry(f"{ww}x{wh}+{max(0, rx)}+{max(0, ry)}")
        except Exception:
            win.geometry(f"{ww}x{wh}")
        win.protocol("WM_DELETE_WINDOW", win.destroy)
        refresh()
        try:
            if not self.server.updater.status().get("checkedAt"):
                import threading as _th
                _th.Thread(target=lambda: self.server.updater.check(False), daemon=True).start()
        except Exception:
            pass

    def _glass_popup(self):
        """内容透明调节：只调卡片 / 面板的半透明度，背景图始终完整显示；窗口不透明。"""
        win = self._glass_win
        if win is not None and win.winfo_exists():
            win.lift()
            return
        win = tk.Toplevel(self.root)
        self._glass_win = win
        win.title("主界面内容透明化")
        win.configure(bg="#121722")
        win.resizable(False, False)
        try:
            win.transient(self.root)
        except Exception:
            pass
        ico = _asset_path("icon.ico")
        if os.path.exists(ico):
            try:
                win.iconbitmap(default=ico)
            except Exception:
                pass

        tk.Label(win, text="主界面内容透明化", bg="#121722", fg="#f3f4f6",
                 font=(FONT, 11, "bold")).pack(padx=20, pady=(14, 2))
        tk.Label(win, text="只让卡片 / 面板半透明，背景图始终完整显示；窗口本身不透明",
                 bg="#121722", fg="#9ca3af", font=(FONT, 8)).pack(padx=20, pady=(0, 8))

        pct_var = tk.IntVar(value=int(round(self._glass * 100)))
        val_lbl = tk.Label(win, text=f"面板不透明度 {pct_var.get()}%（越低背景越清楚）",
                           bg="#121722", fg="#bfdbfe", font=("Consolas", 10, "bold"))
        val_lbl.pack(padx=20, pady=(2, 0))

        def on_move(v=None):
            p = max(int(GLASS_MIN * 100), min(int(GLASS_MAX * 100), int(float(v))))
            val_lbl.configure(text=f"面板不透明度 {p}%（越低背景越清楚）")
            self._apply_glass(p / 100.0)

        scale = tk.Scale(win, from_=int(GLASS_MIN * 100), to=int(GLASS_MAX * 100), orient="horizontal",
                         variable=pct_var, showvalue=False, length=250, resolution=1, command=on_move,
                         bg="#121722", fg="#e5e7eb", troughcolor="#334155", highlightthickness=0,
                         activebackground="#60a5fa", sliderrelief="flat", bd=0)
        scale.pack(padx=20, pady=(2, 6))

        btns = tk.Frame(win, bg="#121722")
        btns.pack(padx=20, pady=(0, 12))
        for text, pct in (("很透 25%", 25), ("半透 40%", 40), ("默认 55%", 55), ("不透明 90%", 90)):
            def pick(p=pct):
                pct_var.set(p)
                on_move(p)
            tk.Button(btns, text=text, command=pick, bg="#1f2937", fg="#e5e7eb", activebackground="#374151",
                      activeforeground="#ffffff", relief="flat", bd=0, padx=6, pady=4,
                      font=(FONT, 8), cursor="hand2").pack(side="left", padx=2)
        tk.Label(win, text="提示：左侧边栏点「内容透明」随时再调；设置会自动记住",
                 bg="#121722", fg="#6b7280", font=(FONT, 8)).pack(padx=20, pady=(0, 12))

        win.update_idletasks()
        try:
            rx = self.root.winfo_rootx() + self.root.winfo_width() - win.winfo_reqwidth() - 10
            ry = self.root.winfo_rooty() + 62
            win.geometry(f"+{max(0, rx)}+{max(0, ry)}")
        except Exception:
            pass

    def _wan_popup(self):
        """外网远程访问：Cloudflare 隧道 / 路由器 UPnP 映射，异地手机或电脑浏览器控制本机。"""
        win = self._wan_win
        if win is not None and win.winfo_exists():
            win.lift()
            return
        win = tk.Toplevel(self.root)
        self._wan_win = win
        win.title("远程访问（外网控制本机）")
        win.configure(bg="#121722")
        win.resizable(False, False)
        try:
            win.transient(self.root)
        except Exception:
            pass
        ico = _asset_path("icon.ico")
        if os.path.exists(ico):
            try:
                win.iconbitmap(default=ico)
            except Exception:
                pass

        tk.Label(win, text="远程访问（外网控制本机）", bg="#121722", fg="#f3f4f6",
                 font=(FONT, 11, "bold")).pack(padx=22, pady=(14, 2), anchor="w")
        tk.Label(win, text="不在同一 Wi-Fi 也能用手机或另一台电脑的浏览器控制本机；开启后接口强制口令校验",
                 bg="#121722", fg="#9ca3af", font=(FONT, 8)).pack(padx=22, anchor="w")

        try:
            cur_mode = self.server.wan.status().get("mode", "auto")
        except Exception:
            cur_mode = "auto"
        mode_var = tk.StringVar(value=cur_mode)
        box = tk.Frame(win, bg="#121722")
        box.pack(padx=22, pady=(10, 4), anchor="w")
        for val, text in (("auto", "自动（优先 Cloudflare 隧道，失败回退 UPnP）"),
                          ("cloudflare", "Cloudflare 隧道（HTTPS，免路由器设置）"),
                          ("upnp", "路由器端口映射（UPnP，需公网 IP）")):
            tk.Radiobutton(box, text=text, value=val, variable=mode_var, bg="#121722", fg="#e5e7eb",
                           selectcolor="#1f2937", activebackground="#121722", activeforeground="#ffffff",
                           font=(FONT, 9), highlightthickness=0, anchor="w").pack(anchor="w")

        msg_lbl = tk.Label(win, text="", bg="#121722", fg="#9ca3af", font=(FONT, 9),
                           wraplength=400, justify="left")
        msg_lbl.pack(padx=22, pady=(6, 4), anchor="w")

        btn = tk.Button(win, text="开启远程访问", bg="#2563eb", fg="#ffffff",
                        activebackground="#1d4ed8", activeforeground="#ffffff", relief="flat", bd=0,
                        padx=14, pady=6, font=(FONT, 9, "bold"), cursor="hand2")
        btn.pack(padx=22, pady=(2, 8), anchor="w")

        url_lbl = tk.Label(win, text="", bg="#121722", fg="#93c5fd", font=(MONO, 8),
                           wraplength=400, justify="left", cursor="hand2")
        url_lbl.pack(padx=22, anchor="w")
        qr_lbl = tk.Label(win, bg="#121722")
        qr_lbl.pack(padx=22, pady=(6, 4))

        tk.Label(win, text="提示：链接含口令，拿到链接即可控制本机，不用时请关闭；首次用 Cloudflare 隧道会自动下载 cloudflared（约 60MB）",
                 bg="#121722", fg="#6b7280", font=(FONT, 8), wraplength=400, justify="left").pack(
            padx=22, pady=(0, 12), anchor="w")

        def copy_url(_e=None):
            try:
                u = self.server.wan.status().get("url") or ""
                if not u:
                    return
                win.clipboard_clear()
                win.clipboard_append(u)
                win.update()
                msg_lbl.configure(text="已复制远程访问地址", fg="#bfdbfe")
            except Exception:
                pass

        url_lbl.bind("<Button-1>", copy_url)

        def toggle():
            st = self.server.wan.status()
            want = not bool(st.get("enabled"))
            try:
                self.server.wan.configure(want, mode_var.get())
            except Exception as e:  # noqa: BLE001
                msg_lbl.configure(text=f"操作失败：{e}", fg="#fca5a5")

        btn.configure(command=toggle)

        def refresh():
            try:
                if not win.winfo_exists():
                    return
                st = self.server.wan.status()
            except Exception:
                return
            busy = bool(st.get("busy"))
            enabled = bool(st.get("enabled"))
            active = bool(st.get("active"))
            btn.configure(text="请稍候…" if busy else ("关闭远程访问" if enabled else "开启远程访问"),
                          state="disabled" if busy else "normal",
                          bg="#475569" if (enabled and not busy) else "#2563eb")
            state_sel = "disabled" if (enabled or busy) else "normal"
            for child in box.winfo_children():
                try:
                    child.configure(state=state_sel)
                except Exception:
                    pass
            if busy:
                text, color = st.get("message") or "正在建立远程访问…", "#fbbf24"
            elif active:
                kind = "Cloudflare 隧道（HTTPS）" if st.get("kind") == "cloudflare" else "路由器端口映射"
                text = "已开启（" + kind + "）"
                if st.get("message"):
                    text += " · " + st["message"]
                color = "#22c55e" if not any(w in (st.get("message") or "") for w in ("注意", "无法")) else "#fbbf24"
            elif st.get("error"):
                text, color = "远程访问未开启：" + st["error"], "#fca5a5"
            else:
                text, color = st.get("message") or "未开启", "#9ca3af"
            msg_lbl.configure(text=text, fg=color)
            url = st.get("url") or ""
            if active and url:
                url_lbl.configure(text=url + "（点击复制）")
                if self._wan_qr_key != url:
                    self._wan_qr_key = url
                    try:
                        im = render_qr_pil(url, 190)
                        ph = ImageTk.PhotoImage(im)
                        self._wan_qr_photo = ph
                        qr_lbl.configure(image=ph, text="")
                    except Exception as e:  # noqa: BLE001
                        qr_lbl.configure(image="", text=f"二维码生成失败：{e}", fg="#9ca3af", font=(FONT, 8))
            else:
                url_lbl.configure(text="")
                if self._wan_qr_key:
                    self._wan_qr_key = ""
                    qr_lbl.configure(image="", text="")
            try:
                win.after(600, refresh)
            except Exception:
                pass

        refresh()
        win.update_idletasks()
        try:
            rx = self.root.winfo_rootx() + self.root.winfo_width() // 2 - win.winfo_reqwidth() // 2
            ry = self.root.winfo_rooty() + 80
            win.geometry(f"+{max(0, rx)}+{max(0, ry)}")
        except Exception:
            pass

    # ------------------------------------------------------------ 布局 & 渲染
    def _on_canvas_configure(self, _e=None):
        w = self.canvas.winfo_width()
        h = self.canvas.winfo_height()
        if w < 50 or h < 50:
            return
        if self._layout_job is not None:
            try:
                self.canvas.after_cancel(self._layout_job)
            except Exception:
                pass
        self._layout_job = self.canvas.after(40, self._layout)
        if self._bg.frames and self._bg.size != (w, h):
            if self._bg_size_job is not None:
                try:
                    self.canvas.after_cancel(self._bg_size_job)
                except Exception:
                    pass
            self._bg_size_job = self.canvas.after(170, lambda: self._apply_bg_size(w, h))

    def _apply_bg_size(self, w: int, h: int):
        self._bg_size_job = None
        if w < 50 or h < 50:
            return
        if not self._bg.frames:
            self._bg.size = (w, h)
            self._load_bg(force=True)
        else:
            self._bg.resize(w, h)

    def _layout(self):
        self._layout_job = None
        c = self.canvas
        w, h = c.winfo_width(), c.winfo_height()
        if w < 50 or h < 50:
            return
        self._w, self._h = w, h
        sbx, ly = 14, self.TOP
        lx = sbx + self.SIDEBAR_W + 12
        rx = lx + self.LEFT_W + self.GAP
        rw = max(300, w - rx - 18)
        ry = ly
        sx, sy = rx, ry + self.RIGHT_H + self.GAP
        self._L = (lx, ly)
        self._R = (rx, ry)
        self._S = (sx, sy)
        self._RW = rw

        # ---- 面板 / 子面板矩形（玻璃覆盖层用）----
        self._panel_rects = [
            (12, 10, w - 12, 60, 14),                                   # 顶栏
            (sbx, ly, sbx + self.SIDEBAR_W, ly + self.SIDEBAR_H, 16),   # 左侧边栏
            (lx, ly, lx + self.LEFT_W, ly + self.LEFT_H, 18),           # 左卡片
            (rx, ry, rx + rw, ry + self.RIGHT_H, 18),                   # 右卡片
            (sx, sy, sx + rw, sy + self.STAT_H, 18),                    # 实时状态
            (18, h - 38, w - 18, h - 10, 12),                           # 底栏
        ]
        qr_x = lx + (self.LEFT_W - self.QR_SIZE) // 2
        qr_y = ly + 64
        self._qr_pos = (qr_x, qr_y)
        self._qr_back_rect = (qr_x - 6, qr_y - 6, qr_x + self.QR_SIZE + 6, qr_y + self.QR_SIZE + 6, 12)
        self._usb_btn_rect = (lx + 28, ly + 484, lx + self.LEFT_W - 28, ly + 520)
        self._sub_rects = [self._qr_back_rect, (lx + 14, ly + 416, lx + self.LEFT_W - 14, ly + 530, 12)]
        col_w = (rw - 40 - 16) // 3
        for i in range(6):
            row, col = divmod(i, 3)
            bx = sx + 20 + col * (col_w + 8)
            by = sy + 46 + row * 62
            self._sub_rects.append((bx, by, bx + col_w, by + 54, 10))

        # ---- 顶栏 ----
        c.coords(self.t_title, 26, 36)
        tb = c.bbox(self.t_title)
        self._head_x = (tb[2] + 16) if tb else 220
        c.coords(self.t_head, self._head_x, 37)

        # ---- 左侧边栏：功能按钮 ----
        sbcx = sbx + self.SIDEBAR_W // 2
        c.coords(self.t_side_title, sbcx, ly + 26)
        self._nav_rects = []
        self._nav_hits = []
        nav_defs = (
            (self.t_bg_pick, self._choose_bg),
            (self.t_bg_reset, self._reset_bg),
            (self.t_glass_link, self._glass_popup),
            (self.t_wan_link, self._wan_popup),
            (self.t_help_link, self._help_popup),
            (self.t_upd_link, self._update_popup),
        )
        for i, (item, cb) in enumerate(nav_defs):
            iy = ly + 68 + i * 44
            c.coords(item, sbcx, iy)
            rect = (sbx + 10, iy - 16, sbx + self.SIDEBAR_W - 10, iy + 16, 10)
            self._nav_rects.append(rect)
            self._nav_hits.append((rect[0], rect[1], rect[2], rect[3], cb, item))

        # ---- 左卡片 ----
        cx = lx + self.LEFT_W // 2
        c.coords(self.t_l_title, cx, ly + 28)
        c.coords(self.t_l_sub, cx, ly + 50)
        c.coords(self.qr_item, qr_x, qr_y)
        c.coords(self.t_url, cx, ly + 316)
        c.coords(self.t_token, cx, ly + 336)
        c.coords(self.t_addr, lx + 22, ly + 366)
        c.coords(self.win_ip, lx + 96, ly + 350)
        c.itemconfigure(self.win_ip, width=self.LEFT_W - 96 - 18)
        self._place_check("disc", lx + 22, ly + 402)
        c.coords(self.t_usb_title, lx + 28, ly + 437)
        c.coords(self.t_usb_status, lx + 28, ly + 447)
        c.itemconfigure(self.t_usb_status, width=self.LEFT_W - 64)
        bx0, by0, bx1, by1 = self._usb_btn_rect
        c.coords(self.t_usb_btn, (bx0 + bx1) // 2, (by0 + by1) // 2)

        # ---- 右卡片 ----
        c.coords(self.t_r_title, rx + 24, ry + 30)
        c.coords(self.t_r_hint, rx + rw - 24, ry + 31)
        c.coords(self.t_mon_label, rx + 24, ry + 72)
        c.coords(self.win_mon, rx + 104, ry + 56)
        c.itemconfigure(self.win_mon, width=rw - 104 - 24)
        self._disp_pos = (rx + 24, ry + 108)
        self._update_display_hint()   # 重新排版提示文字与其后的两个链接
        c.coords(self.t_w_label, rx + 24, ry + 150)
        c.coords(self.win_w, rx + 104, ry + 134)
        c.itemconfigure(self.win_w, width=rw - 104 - 24)
        c.coords(self.t_fps_label, rx + 24, ry + 192)
        c.coords(self.win_fps, rx + 104, ry + 176)
        c.itemconfigure(self.win_fps, width=rw - 104 - 24)
        c.coords(self.t_q_label, rx + 24, ry + 236)
        self._slider = (rx + 104, rx + rw - 78, ry + 236)
        self._slider_hit = (rx + 96, ry + 222, rx + rw - 70, ry + 250)
        self._place_slider()
        c.coords(self.t_qhint, rx + rw - 24, ry + 236)
        self._place_check("auto", rx + 24, ry + 272)
        self._place_check("input", rx + 24, ry + 302)

        # ---- 实时状态 ----
        c.coords(self.t_s_title, sx + 24, sy + 28)
        self._place_stats()

        # ---- 底栏 ----
        c.coords(self.t_foot, w // 2, h - 24)
        c.itemconfigure(self.t_foot, width=w - 80)

        # ---- 点击区域 & 玻璃层 ----
        self._hits = [(bx0, by0, bx1, by1, self._on_usb)]
        self._render_glass()
        if os.environ.get("SS_GUI_DEBUG"):
            print(f"[布局] canvas={w}x{h} left={self._L} right={self._R} stat={self._S} rw={rw} glass={self._glass}", flush=True)

    def _render_glass(self):
        w, h = self._w, self._h
        if w < 50 or h < 50 or not self._panel_rects:
            return
        # 投影层
        shadow = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        sd = ImageDraw.Draw(shadow)
        for x0, y0, x1, y1, r in self._panel_rects:
            sd.rounded_rectangle((x0, y0 + 2, x1, y1 + 2), radius=r, fill=(15, 23, 42, 72))
        shadow = shadow.filter(ImageFilter.GaussianBlur(8))
        img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        img = Image.alpha_composite(img, shadow)
        draw = ImageDraw.Draw(img)

        a = max(10, min(245, int(round(255 * self._glass))))
        # 主面板：半透明白玻璃，背景图完整透出
        for x0, y0, x1, y1, r in self._panel_rects:
            draw.rounded_rectangle((x0, y0, x1, y1), radius=r, fill=(255, 255, 255, a),
                                   outline=(255, 255, 255, min(255, a + 45)), width=1)
        # 子面板（稍实一点用于分区）
        sa = max(10, min(235, int(round(255 * min(0.92, self._glass + 0.16)))))
        for x0, y0, x1, y1, r in self._sub_rects:
            draw.rounded_rectangle((x0, y0, x1, y1), radius=r, fill=(255, 255, 255, sa),
                                   outline=(148, 163, 184, 70), width=1)
        # 侧边栏功能按钮底（隐藏项不画，例如默认背景时的「恢复默认」）
        for (x0, y0, x1, y1, r), it in zip(self._nav_rects,
                                            (self.t_bg_pick, self.t_bg_reset,
                                             self.t_glass_link, self.t_wan_link,
                                             self.t_help_link, self.t_upd_link)):
            try:
                if self.canvas.itemcget(it, "state") == "hidden":
                    continue
            except Exception:
                pass
            draw.rounded_rectangle((x0, y0, x1, y1), radius=r,
                                   fill=(255, 255, 255, min(255, sa + 14)),
                                   outline=(148, 163, 184, 80), width=1)
        # 蓝色主按钮
        if self._usb_btn_rect:
            x0, y0, x1, y1 = self._usb_btn_rect
            draw.rounded_rectangle((x0, y0, x1, y1), radius=10, fill=(37, 99, 235, 242),
                                   outline=(59, 130, 246, 255), width=1)
        try:
            self._glass_photo = ImageTk.PhotoImage(img)
            self.canvas.itemconfigure(self._glass_item, image=self._glass_photo)
        except Exception:
            pass

    def _place_stats(self):
        sx, sy = self._S
        col_w = (self._RW - 40 - 16) // 3
        for i, key in enumerate(("clients", "fps", "target", "res", "encode", "traffic")):
            row, col = divmod(i, 3)
            bx = sx + 20 + col * (col_w + 8)
            by = sy + 46 + row * 62
            tt, vv = self.stat_items[key]
            self.canvas.coords(tt, bx + 10, by + 15)
            self.canvas.coords(vv, bx + 10, by + 37)

    def _place_slider(self):
        x0, x1, y = self._slider
        if x1 <= x0:
            return
        frac = max(0.0, min(1.0, (self._quality - 20) / 75.0))
        kx = x0 + (x1 - x0) * frac
        c = self.canvas
        c.coords(self.sl_trough, x0, y, x1, y)
        c.coords(self.sl_active, x0, y, max(x0 + 0.5, kx), y)
        c.coords(self.sl_knob, kx - 7, y - 7, kx + 7, y + 7)

    def _place_disp_links(self):
        pos = getattr(self, "_disp_pos", None)
        if not pos:
            return
        x, y = pos
        c = self.canvas
        c.coords(self.t_disp, x, y)
        bb = c.bbox(self.t_disp)
        x1 = (bb[2] + 10) if bb else x + 10
        c.coords(self.t_set_link, x1, y)
        bb2 = c.bbox(self.t_set_link)
        x2 = (bb2[2] + 10) if bb2 else x1 + 10
        c.coords(self.t_ext_link, x2, y)

    # ------------------------------------------------------------ 画布交互
    def _hit_target(self, x, y):
        for x0, y0, x1, y1, cb in self._hits:
            if x0 <= x <= x1 and y0 <= y <= y1:
                return cb
        c = self.canvas
        for x0, y0, x1, y1, cb, it in self._nav_hits:
            if x0 <= x <= x1 and y0 <= y <= y1:
                try:
                    if c.itemcget(it, "state") == "hidden":
                        continue
                except Exception:
                    pass
                return cb
        return None

    def _in_hits(self, x, y):
        return self._hit_target(x, y) is not None

    def _in_slider(self, x, y):
        h = self._slider_hit
        if not h:
            return False
        return h[0] <= x <= h[2] and h[1] <= y <= h[3]

    def _on_canvas_click(self, e):
        if self._in_slider(e.x, e.y):
            self._slider_drag = True
            self._slider_set_x(e.x)
            return
        # 文字本身已用 tag_bind 绑定点击（链接/侧边栏文字），避免重复触发
        cur = self.canvas.find_withtag("current")
        if cur and cur[0] in self._link_items:
            return
        cb = self._hit_target(e.x, e.y)
        if cb:
            cb()

    def _on_canvas_drag(self, e):
        if self._slider_drag:
            self._slider_set_x(e.x)

    def _on_canvas_release(self, _e):
        self._slider_drag = False

    def _on_canvas_motion(self, e):
        cur = self.canvas.find_withtag("current")
        over_link = bool(cur) and cur[0] in self._link_items
        over = over_link or self._in_hits(e.x, e.y) or self._in_slider(e.x, e.y)
        want = "hand2" if over else ""
        if want != self._cursor:
            self._cursor = want
            try:
                self.canvas.configure(cursor=want)
            except Exception:
                pass

    def _slider_set_x(self, x):
        x0, x1, _y = self._slider
        if x1 <= x0:
            return
        frac = max(0.0, min(1.0, (x - x0) / float(x1 - x0)))
        q = int(round(20 + frac * 75))
        if q == self._quality:
            return
        self._quality = q
        self._place_slider()
        self._on_quality_change()

    # ------------------------------------------------------------ 数据填充
    def _fill_ips(self):
        ips = self.state.lan_ips or ["127.0.0.1"]
        self.cmb_ip["values"] = ips
        if self.state.current_ip in ips:
            self.cmb_ip.current(ips.index(self.state.current_ip))
        else:
            self.cmb_ip.current(0)
            self.state.current_ip = ips[0]

    def _current_monitor(self) -> int:
        try:
            prod = self.state.producer
            return int(prod.get_params().monitor if prod is not None else self.state.params.monitor)
        except Exception:
            return 1

    def _fill_monitors(self):
        try:
            mons = list_monitors()
        except Exception:
            mons = []
        sig = [(m.get("left"), m.get("top"), m.get("width"), m.get("height"),
                bool(m.get("is_primary")), bool(m.get("virtual"))) for m in mons]
        self._monitors = mons
        if sig == getattr(self, "_mon_sig", None):
            # 显示器拓扑未变：不重置下拉选项（避免打断当前选择），只刷新提示
            self._update_display_hint()
            return
        self._mon_sig = sig
        vals = []
        for i, m in enumerate(mons):
            if i == 0:
                vals.append(f"全部屏幕 ({m['width']}x{m['height']})")
            else:
                tag = "主屏" if m.get("is_primary") else "扩展屏"
                virt = " · 虚拟显示器" if m.get("virtual") else ""
                vals.append(f"屏幕 {i} · {tag}{virt} ({m['width']}x{m['height']})")
        self.cmb_mon["values"] = vals
        cur = self._current_monitor()
        if 0 <= cur < len(vals):
            self.cmb_mon.current(cur)
        elif vals:
            self.cmb_mon.current(1 if len(vals) > 1 else 0)
        self._update_display_hint()

    def _update_display_hint(self):
        """提示当前是镜像还是扩展（mss 的 monitors[0] 是「全部屏幕」合成项）。"""
        try:
            mons = getattr(self, "_monitors", [])
            real = max(0, len(mons) - 1)
            cur = self._current_monitor()
            cur_obj = mons[cur] if 0 < cur < len(mons) else None
            if real <= 1:
                hint = "仅 1 块显示器 → 正在镜像主屏；点右侧可一键开启扩展屏"
                ext = "一键开启扩展屏"
            else:
                has_ext = any(not m.get("is_primary") for m in mons[1:])
                if cur_obj is not None and not cur_obj.get("is_primary"):
                    what = "虚拟显示器" if cur_obj.get("virtual") else "外接屏"
                    hint = f"扩展屏已启用（{what}）→ 平板显示独立第二桌面"
                    ext = "切为扩展模式"
                elif has_ext:
                    hint = f"已检测到 {real} 块显示器：选「扩展屏」即可投第二桌面"
                    ext = "切为扩展模式"
                else:
                    hint = f"已检测到 {real} 块显示器，但当前处于复制模式"
                    ext = "切为扩展模式"
            self.canvas.itemconfigure(self.t_disp, text=hint)
            self.canvas.itemconfigure(self.t_ext_link, text=ext)
            self._place_disp_links()
        except Exception:
            pass

    def _open_display_settings(self):
        try:
            if sys.platform == "win32":
                os.startfile("ms-settings:display")
        except Exception:
            pass

    def _extend_mode(self):
        """一键开启扩展屏：缺虚拟显示器则自动安装驱动，切为扩展模式并自动把采集源切到扩展屏。"""
        if self._ext_busy:
            return
        self._ext_busy = True
        self.canvas.itemconfigure(self.t_ext_link, text="正在开启扩展屏…")
        self._place_disp_links()
        self._set_foot("正在准备扩展屏（首次会自动安装虚拟显示器驱动，需要几秒钟）…")

        def work():
            try:
                res = vdisplay.set_display_mode("extend")
            except Exception as e:  # noqa: BLE001
                res = {"ok": False, "message": str(e)}
            try:
                self.root.after(0, lambda: self._extend_done(res))
            except Exception:
                pass

        threading.Thread(target=work, name="extend-display", daemon=True).start()

    def _extend_done(self, res: dict):
        self._ext_busy = False
        try:
            if res.get("ok"):
                mons = res.get("monitors") or []
                idx = res.get("extendedIndex")
                if idx is not None and 0 <= idx < len(mons):
                    self.server.update_params(monitor=idx)
                    try:
                        m = mons[idx]
                        self.state.injector.set_monitor_rect(m["left"], m["top"], m["width"], m["height"])
                    except Exception:
                        pass
                self._fill_monitors()
                if idx is not None and idx < len(self.cmb_mon["values"]):
                    self.cmb_mon.current(idx)
                msg = "已开启扩展屏：平板将显示独立的第二桌面（不再复制主屏）"
                if res.get("installed"):
                    msg = "已安装虚拟显示器并开启扩展屏：平板将显示独立的第二桌面"
                if res.get("refreshHz"):
                    msg += f"（虚拟屏 {res['refreshHz']}Hz）"
                self._set_foot(msg)
            else:
                self._set_foot("开启扩展屏失败：" + str(res.get("message") or "未知错误"))
                self._update_display_hint()
        except Exception:
            pass

    # ------------------------------------------------------------ 文本设置
    def _set_foot(self, text: str):
        try:
            self.canvas.itemconfigure(self.t_foot, text=text)
        except Exception:
            pass

    def _set_usb_msg(self, text: str, fill: str = SUB):
        try:
            self.canvas.itemconfigure(self.t_usb_status, text=text, fill=fill)
        except Exception:
            pass

    def _set_stat(self, key: str, text: str):
        try:
            self.canvas.itemconfigure(self.stat_items[key][1], text=text)
        except Exception:
            pass

    def _refresh_qr(self):
        url = self.state.wifi_url()
        try:
            pil = render_qr_pil(url, self.QR_SIZE)
            self._qr_photo = ImageTk.PhotoImage(pil)
            self.canvas.itemconfigure(self.qr_item, image=self._qr_photo)
        except Exception as e:  # noqa: BLE001
            self.canvas.itemconfigure(self.qr_item, image="")
            self._set_foot(f"二维码生成失败：{e}")
        self.canvas.itemconfigure(self.t_url, text=url)
        self.canvas.itemconfigure(self.t_token, text=f"连接口令 {self.state.token}   端口 {self.state.port}")
        if self.state.usb_url:
            self._show_usb_qr()

    def _show_usb_qr(self):
        # USB 二维码用独立小窗口展示
        if not self.state.usb_url:
            return
        try:
            pil = render_qr_pil(self.state.usb_url, 220)
            self._usb_photo = ImageTk.PhotoImage(pil)
        except Exception:
            return
        win = self._usb_win
        if win is not None and win.winfo_exists():
            self._lbl_usb_qr.configure(image=self._usb_photo)
            self._lbl_usb_url.configure(text=self.state.usb_url)
            win.lift()
            return
        win = tk.Toplevel(self.root)
        self._usb_win = win
        win.title("USB 扫码连接")
        win.configure(bg="#ffffff")
        win.resizable(False, False)
        try:
            ico = _asset_path("icon.ico")
            if os.path.exists(ico):
                win.iconbitmap(default=ico)
        except Exception:
            pass
        tk.Label(win, text="USB 隧道已建立", bg="#ffffff", fg=TEXT, font=(FONT, 12, "bold")).pack(padx=22, pady=(16, 2))
        tk.Label(win, text="手机开启 USB 调试并插线后，扫描下方二维码", bg="#ffffff", fg=SUB,
                 font=(FONT, 9)).pack(padx=22)
        self._lbl_usb_qr = tk.Label(win, image=self._usb_photo, bg="white")
        self._lbl_usb_qr.pack(padx=22, pady=10)
        self._lbl_usb_url = tk.Label(win, text=self.state.usb_url, bg="#ffffff", fg=LINK,
                                     font=("Consolas", 9))
        self._lbl_usb_url.pack(padx=14)
        tk.Label(win, text=f"或在手机端手动输入 127.0.0.1:{self.state.port}", bg="#ffffff", fg=SUB,
                 font=(FONT, 9)).pack(padx=22, pady=(4, 14))
        win.update_idletasks()
        self.root.update_idletasks()
        rw = self.root.winfo_width() if self.root.winfo_width() > 1 else 960
        rx = self.root.winfo_rootx() + rw + 12
        ry = self.root.winfo_rooty() + 60
        sw, sh = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        ww, wh = win.winfo_reqwidth(), win.winfo_reqheight()
        if rx + ww > sw:
            rx = max(0, self.root.winfo_rootx() - ww - 12)
        ry = max(0, min(ry, sh - wh - 60))
        win.geometry(f"+{rx}+{ry}")

    def _copy_url(self):
        try:
            self.root.clipboard_clear()
            self.root.clipboard_append(self.state.wifi_url())
            self._set_foot("已复制连接地址到剪贴板")
        except Exception:
            pass

    def _on_ip_change(self, _e=None):
        idx = self.cmb_ip.current()
        if 0 <= idx < len(self.state.lan_ips):
            self.state.current_ip = self.state.lan_ips[idx]
            self._refresh_qr()

    def _on_monitor_change(self, _e=None):
        idx = self.cmb_mon.current()
        if idx >= 0:
            self.server.update_params(monitor=idx)
            if idx < len(getattr(self, "_monitors", [])):
                m = self._monitors[idx]
                self.state.injector.set_monitor_rect(m["left"], m["top"], m["width"], m["height"])
            self._update_display_hint()

    def _on_width_change(self, _e=None):
        v = self.cmb_w.get().split()[0]
        try:
            self.server.update_params(width=int(v))
        except ValueError:
            pass

    def _on_fps_change(self, _e=None):
        raw = self.cmb_fps.get().split()[0]
        try:
            fps = 0 if raw.startswith("自动") else int(raw)
        except ValueError:
            fps = 0
        self.server.update_params(fps=fps)

    def _on_disc_toggle(self):
        on = bool(self._checks["disc"]["on"])
        self.server.set_discovery(enabled=on, auto_pair=on)
        self._set_foot("已开启同一局域网自动发现：手机 App 打开后会自动列出本机"
                       if on else "已关闭局域网自动发现（仍可扫码或手输地址连接）")

    def _on_quality_change(self, *_a):
        q = int(self._quality)
        self.server.update_params(quality=q)
        try:
            self.canvas.itemconfigure(self.t_qhint, text=self._quality_hint(q))
        except Exception:
            pass

    def _on_auto_change(self):
        on = bool(self._checks["auto"]["on"])
        self.server.update_params(auto_quality=on)

    def _on_input_toggle(self):
        on = bool(self._checks["input"]["on"])
        self.server.set_input_enabled(on)

    def _on_usb(self):
        if self._usb_busy:
            return
        self._usb_busy = True
        self.canvas.itemconfigure(self.t_usb_btn, text="正在检测设备…")
        self._set_usb_msg("正在执行 adb reverse …", WARN)

        def work():
            res = adb_bridge.setup_reverse(self.state.port)
            self.root.after(0, lambda: self._on_usb_done(res))

        threading.Thread(target=work, daemon=True).start()

    def _on_usb_done(self, res: dict):
        self._usb_busy = False
        self.canvas.itemconfigure(self.t_usb_btn, text="重新建立 USB 隧道（adb reverse）")
        self.state.usb_status = res
        if res.get("ok"):
            self.state.usb_url = self.state.usb_url_str()
            self._set_usb_msg(res.get("message", "USB 隧道已建立"), OK)
            self._show_usb_qr()
            self._set_foot("USB 隧道已建立：手机插线后扫描 USB 二维码，或地址栏填 127.0.0.1:%d" % self.state.port)
        else:
            self.state.usb_url = None
            self._set_usb_msg(res.get("message", "USB 隧道建立失败"), ERR)

    # ------------------------------------------------------------ 定时刷新
    def _tick(self):
        try:
            st = self.state
            n = len(st.clients)
            head = f"在线设备 {n}   端口 {st.port}   口令 {st.token}"
            try:
                upd = self.server.updater.status()
                ustate = upd.get("state")
                if ustate == "restarting":
                    if not self._restarting:
                        self._restarting = True
                        self._set_foot("新版本已就绪，正在重启以完成更新…")
                        self.root.after(250, self._restart_for_update)
                elif upd.get("available") and ustate in ("available", "error"):
                    head += f"   · 新版本 v{upd.get('latest')} 可用（左侧「检查更新」）"
                elif ustate == "downloading":
                    pct = int((upd.get("progress") or {}).get("percent") or 0)
                    head += f"   · 正在自动更新 {pct}%"
            except Exception:
                pass
            self.canvas.itemconfigure(self.t_head, text=head)
            self._set_stat("clients", str(n))

            prod = st.producer
            if prod is not None:
                s = prod.stats
                self._set_stat("fps", f"{s.get('fps', 0):.0f}")
                auto_fps = bool(s.get("auto_fps", True))
                self._set_stat("target", f"{s.get('target_fps', 0):.0f}" + (" 自动" if auto_fps else " 固定"))
                self._set_stat("res", f"{s.get('width', 0)}x{s.get('height', 0)}")
                self._set_stat("encode", f"{s.get('encode_ms', 0):.1f}ms")
                sent_total = sum(c.sent for c in st.clients) if st.clients else 0
                now = time.time()
                if self._last_bytes_t and now > self._last_bytes_t:
                    dt = now - self._last_bytes_t
                    d = max(0, sent_total - self._last_sent_total)
                    self._kbps = d / dt  # 每秒成功发出的帧数
                self._last_sent_total = sent_total
                self._last_bytes_t = now
                self._set_stat("traffic", f"{self._kbps:.0f} fps")
            else:
                self._set_stat("fps", "-")
        except Exception:
            pass
        try:
            # 控制台 / 其他入口换了背景图后，桌面窗口自动同步
            if srv.bg_info()["version"] != self._bg_version:
                self._load_bg()
        except Exception:
            pass
        try:
            # 每 ~4 秒检查一次显示拓扑：后台自动装完虚拟显示器驱动 / 系统切换扩展后自动刷新
            self._tick_n = getattr(self, "_tick_n", 0) + 1
            if self._tick_n % 6 == 0 and not self._ext_busy:
                self._fill_monitors()
        except Exception:
            pass
        if self.root.winfo_exists() and not self._restarting:
            self.root.after(700, self._tick)

    def _restart_for_update(self):
        try:
            self._on_close()
        except Exception:
            pass
        try:
            os._exit(0)
        except Exception:
            pass

    def _on_close(self):
        try:
            had_usb = bool(self.state.usb_url)
            self._bg.stop()
            self.server.stop()
            if had_usb:
                adb_bridge.teardown_reverse(self.state.port)
        except Exception:
            pass
        try:
            self.root.destroy()
        except Exception:
            pass


def run_gui(server):
    root = tk.Tk()
    App(root, server)
    root.mainloop()
