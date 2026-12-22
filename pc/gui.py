# -*- coding: utf-8 -*-
"""电脑端图形界面（tkinter，标准库自带）。"""
from __future__ import annotations

import os
import subprocess
import sys
import threading
import time
import tkinter as tk
from pathlib import Path
from tkinter import ttk

from PIL import Image, ImageTk

from core import adb_bridge, netutil, vdisplay
from core.capture import list_monitors, is_virtual_monitor

FONT = "Microsoft YaHei UI"


def _asset_path(name: str) -> str:
    """打包后资源在 sys._MEIPASS，源码运行时在 pc/assets。"""
    base = getattr(sys, "_MEIPASS", None)
    root = Path(base) if base else Path(__file__).resolve().parent
    return str(root / "assets" / name)

BG = "#f5f6f8"
CARD = "#ffffff"
FG = "#1c1f23"
SUB = "#6b7280"
ACCENT = "#2563eb"
OK = "#16a34a"
WARN = "#d97706"
ERR = "#dc2626"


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
        self._img_cache: dict[str, ImageTk.PhotoImage] = {}

        root.title("老张的屏幕拓展工具")
        root.configure(bg=BG)
        root.resizable(True, True)
        ico = _asset_path("icon.ico")
        if os.path.exists(ico):
            try:
                root.iconbitmap(default=ico)
            except Exception:
                pass
        self._center_window(940, 716)
        root.minsize(920, 700)

        self._build_styles()
        self._build_ui()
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
                self.lbl_usb.configure(text="未检测到 adb：USB 连接需安装 Android platform-tools（WiFi 不受影响）")
        except Exception:
            pass

    # ------------------------------------------------------------ 样式
    def _build_styles(self):
        style = ttk.Style()
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass
        style.configure(".", background=BG, foreground=FG, font=(FONT, 10))
        style.configure("TFrame", background=BG)
        style.configure("Card.TFrame", background=CARD)
        style.configure("TLabel", background=BG, foreground=FG, font=(FONT, 10))
        style.configure("Sub.TLabel", background=BG, foreground=SUB, font=(FONT, 9))
        style.configure("Title.TLabel", background=BG, foreground=FG, font=(FONT, 15, "bold"))
        style.configure("CardTitle.TLabel", background=CARD, foreground=FG, font=(FONT, 10, "bold"))
        style.configure("CardSub.TLabel", background=CARD, foreground=SUB, font=(FONT, 9))

        style.configure("TButton", font=(FONT, 9), padding=(10, 6), background="#eef1f5",
                        foreground=FG, bordercolor="#d5dae1", focuscolor="#eef1f5", relief="flat")
        style.map("TButton",
                  background=[("disabled", "#eef1f5"), ("pressed", "#dfe5ed"), ("active", "#e4e9f0")],
                  foreground=[("disabled", "#9aa3af")])
        style.configure("Accent.TButton", font=(FONT, 10, "bold"), padding=(12, 8),
                        background=ACCENT, foreground="#ffffff", bordercolor=ACCENT,
                        focuscolor=ACCENT, relief="flat")
        style.map("Accent.TButton",
                  background=[("disabled", "#a8c3f7"), ("pressed", "#1e40af"), ("active", "#1d4ed8")],
                  foreground=[("disabled", "#ffffff")])

        style.configure("Card.TCheckbutton", background=CARD, foreground=FG, font=(FONT, 9),
                        focuscolor=CARD, indicatorcolor="#ffffff",
                        indicatorbackground="#ffffff")
        style.map("Card.TCheckbutton",
                  background=[("active", CARD)],
                  foreground=[("active", FG)])

        style.configure("TCombobox", font=(FONT, 9), padding=6, arrowsize=14,
                        fieldbackground="#ffffff", background="#ffffff",
                        foreground=FG, bordercolor="#d5dae1", arrowcolor="#4b5563",
                        lightcolor="#ffffff", darkcolor="#ffffff")
        style.map("TCombobox",
                  fieldbackground=[("readonly", "#ffffff"), ("disabled", "#f1f3f5")],
                  foreground=[("readonly", FG), ("disabled", "#9aa3af")],
                  selectbackground=[("readonly", "#ffffff")],
                  selectforeground=[("readonly", FG)],
                  background=[("readonly", "#ffffff"), ("active", "#ffffff")],
                  bordercolor=[("focus", ACCENT), ("active", "#b9c2cf")],
                  arrowcolor=[("active", ACCENT)])

        self.root.option_add("*TCombobox*Listbox.font", (FONT, 9))
        self.root.option_add("*TCombobox*Listbox.background", "#ffffff")
        self.root.option_add("*TCombobox*Listbox.foreground", FG)
        self.root.option_add("*TCombobox*Listbox.selectBackground", ACCENT)
        self.root.option_add("*TCombobox*Listbox.selectForeground", "#ffffff")

    # ------------------------------------------------------------ 界面
    def _build_ui(self):
        root = self.root

        header = ttk.Frame(root, padding=(18, 14, 18, 6))
        header.pack(fill="x")
        ttk.Label(header, text="老张的屏幕拓展工具", style="Title.TLabel").pack(side="left")
        self.lbl_head = ttk.Label(header, text="", style="Sub.TLabel")
        self.lbl_head.pack(side="right", pady=(6, 0))

        body = ttk.Frame(root, padding=(18, 6, 18, 6))
        body.pack(fill="both", expand=True)
        body.columnconfigure(0, weight=0)
        body.columnconfigure(1, weight=1)
        body.rowconfigure(0, weight=1)

        # ---------------- 左：二维码卡片 ----------------
        left = tk.Frame(body, bg=CARD, highlightthickness=1, highlightbackground="#e5e7eb", bd=0)
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 14))

        tk.Label(left, text="手机扫码连接", bg=CARD, fg=FG, font=("Microsoft YaHei UI", 11, "bold")).pack(pady=(16, 2))
        tk.Label(left, text="WiFi：手机与电脑连同一个网络", bg=CARD, fg=SUB, font=("Microsoft YaHei UI", 8)).pack()

        self.lbl_qr = tk.Label(left, bg="white", bd=0)
        self.lbl_qr.pack(padx=18, pady=10)

        self.lbl_url = tk.Label(left, text="", bg=CARD, fg=ACCENT, font=("Consolas", 10, "bold"), cursor="hand2")
        self.lbl_url.pack(padx=10)
        self.lbl_url.bind("<Button-1>", lambda e: self._copy_url())

        self.lbl_token = tk.Label(left, text="", bg=CARD, fg=SUB, font=("Consolas", 9))
        self.lbl_token.pack(pady=(2, 0))

        row = tk.Frame(left, bg=CARD)
        row.pack(pady=(8, 4))
        tk.Label(row, text="网络地址", bg=CARD, fg=SUB, font=("Microsoft YaHei UI", 9)).pack(side="left", padx=(0, 6))
        self.cmb_ip = ttk.Combobox(row, state="readonly", width=16, font=("Consolas", 9))
        self.cmb_ip.pack(side="left")
        self.cmb_ip.bind("<<ComboboxSelected>>", self._on_ip_change)
        self._fill_ips()

        self.var_disc = tk.BooleanVar(value=bool(self.state.discovery_enabled))
        self.chk_disc = ttk.Checkbutton(left, text="同一局域网自动发现并连接（免扫码）", variable=self.var_disc,
                                        command=self._on_disc_toggle, style="Card.TCheckbutton")
        self.chk_disc.pack(anchor="w", padx=18, pady=(6, 0))

        # USB 区块
        usb_box = tk.Frame(left, bg="#f8fafc", highlightthickness=1, highlightbackground="#e5e7eb")
        usb_box.pack(fill="x", padx=14, pady=(8, 14))
        tk.Label(usb_box, text="USB 有线连接（Android）", bg="#f8fafc", fg=FG, font=("Microsoft YaHei UI", 9, "bold")).pack(anchor="w", padx=10, pady=(8, 0))
        self.lbl_usb = tk.Label(usb_box, text="未建立 USB 隧道", bg="#f8fafc", fg=SUB, font=("Microsoft YaHei UI", 8),
                                wraplength=260, justify="left")
        self.lbl_usb.pack(anchor="w", padx=10, pady=(2, 4))
        self.btn_usb = ttk.Button(usb_box, text="建立 USB 隧道（adb reverse）", command=self._on_usb, style="Accent.TButton")
        self.btn_usb.pack(fill="x", padx=10, pady=(0, 10))

        # ---------------- 右：设置 + 状态 ----------------
        right = ttk.Frame(body)
        right.grid(row=0, column=1, sticky="nsew")
        right.columnconfigure(0, weight=1)
        right.rowconfigure(0, weight=1)

        card = tk.Frame(right, bg=CARD, highlightthickness=1, highlightbackground="#e5e7eb")
        card.grid(row=0, column=0, sticky="nsew")
        card.columnconfigure(1, weight=1)

        tk.Label(card, text="画面与性能", bg=CARD, fg=FG, font=("Microsoft YaHei UI", 11, "bold")).grid(
            row=0, column=0, columnspan=2, sticky="w", padx=16, pady=(14, 8))

        def label(text, r):
            tk.Label(card, text=text, bg=CARD, fg=SUB, font=("Microsoft YaHei UI", 9)).grid(
                row=r, column=0, sticky="w", padx=(16, 10), pady=6)

        label("采集屏幕", 1)
        self.cmb_mon = ttk.Combobox(card, state="readonly", font=("Microsoft YaHei UI", 9))
        self.cmb_mon.grid(row=1, column=1, sticky="ew", padx=(0, 16), pady=6)
        self._fill_monitors()
        self.cmb_mon.bind("<<ComboboxSelected>>", self._on_monitor_change)

        label("输出宽度", 2)
        self.cmb_w = ttk.Combobox(card, state="readonly", font=("Microsoft YaHei UI", 9),
                                  values=["854 (省流量)", "1024", "1280 (推荐)", "1600", "1920 (高清)", "2560"])
        self.cmb_w.current(2)
        self.cmb_w.grid(row=2, column=1, sticky="ew", padx=(0, 16), pady=6)
        self.cmb_w.bind("<<ComboboxSelected>>", self._on_width_change)

        label("帧率 FPS", 3)
        self.cmb_fps = ttk.Combobox(card, state="readonly", font=("Microsoft YaHei UI", 9),
                                    values=["自动（跟随设备上限）", "30", "45", "60", "90", "120", "144"])
        cur_fps = self.state.params.fps
        if cur_fps and cur_fps > 0:
            vals = list(self.cmb_fps["values"])
            self.cmb_fps.current(vals.index(str(cur_fps)) if str(cur_fps) in vals else 1)
        else:
            self.cmb_fps.current(0)
        self.cmb_fps.grid(row=3, column=1, sticky="ew", padx=(0, 16), pady=6)
        self.cmb_fps.bind("<<ComboboxSelected>>", self._on_fps_change)

        label("画质", 4)
        qrow = tk.Frame(card, bg=CARD)
        qrow.grid(row=4, column=1, sticky="ew", padx=(0, 16), pady=6)
        qrow.columnconfigure(0, weight=1)
        self.var_q = tk.IntVar(value=self.state.params.quality)
        self.scale_q = tk.Scale(qrow, from_=20, to=95, orient="horizontal", variable=self.var_q,
                                showvalue=True, bg=CARD, highlightthickness=0, troughcolor="#e5e7eb",
                                activebackground=ACCENT, length=220, command=self._on_quality_change)
        self.scale_q.grid(row=0, column=0, sticky="ew")
        self.lbl_q_hint = tk.Label(qrow, text="均衡", bg=CARD, fg=SUB, font=("Microsoft YaHei UI", 8), width=6)
        self.lbl_q_hint.grid(row=0, column=1, padx=(4, 0))

        self.var_auto = tk.BooleanVar(value=True)
        self.chk_auto = ttk.Checkbutton(card, text="自动画质（网络卡顿时自动降画质）", variable=self.var_auto,
                                        command=self._on_auto_change, style="Card.TCheckbutton")
        self.chk_auto.grid(row=5, column=0, columnspan=2, sticky="w", padx=16, pady=(2, 6))

        self.var_input = tk.BooleanVar(value=True)
        self.chk_input = ttk.Checkbutton(card, text="允许手机触控 / 键盘反向控制电脑", variable=self.var_input,
                                         command=self._on_input_toggle, style="Card.TCheckbutton")
        self.chk_input.grid(row=6, column=0, columnspan=2, sticky="w", padx=16, pady=(0, 2))

        # 扩展屏提示 + 快捷入口
        disp_row = tk.Frame(card, bg=CARD)
        disp_row.grid(row=7, column=0, columnspan=2, sticky="w", padx=16, pady=(0, 10))
        self.lbl_disp = tk.Label(disp_row, text="", bg=CARD, fg=SUB, font=("Microsoft YaHei UI", 8),
                                 justify="left")
        self.lbl_disp.pack(side="left")
        self.lbl_disp_link = tk.Label(disp_row, text=" 打开显示设置", bg=CARD, fg=ACCENT,
                                      font=("Microsoft YaHei UI", 8), cursor="hand2")
        self.lbl_disp_link.pack(side="left")
        self.lbl_disp_link.bind("<Button-1>", lambda e: self._open_display_settings())
        self.lbl_ext_link = tk.Label(disp_row, text="", bg=CARD, fg=ACCENT,
                                     font=("Microsoft YaHei UI", 8), cursor="hand2")
        self.lbl_ext_link.pack(side="left")
        self.lbl_ext_link.bind("<Button-1>", lambda e: self._extend_mode())
        self._update_display_hint()

        # 实时状态卡片
        stat = tk.Frame(right, bg=CARD, highlightthickness=1, highlightbackground="#e5e7eb")
        stat.grid(row=1, column=0, sticky="ew", pady=(12, 0))
        stat.columnconfigure((0, 1, 2), weight=1)
        tk.Label(stat, text="实时状态", bg=CARD, fg=FG, font=("Microsoft YaHei UI", 11, "bold")).grid(
            row=0, column=0, columnspan=3, sticky="w", padx=16, pady=(12, 4))

        self.stat_labels: dict[str, tk.Label] = {}
        items = [("clients", "在线设备"), ("fps", "采集帧率"), ("target", "目标帧率"),
                 ("res", "画面尺寸"), ("encode", "编码耗时"), ("traffic", "发送帧率")]
        for i, (key, title) in enumerate(items):
            box = tk.Frame(stat, bg="#f8fafc", highlightthickness=1, highlightbackground="#eef0f3")
            r, c = 1 + i // 3, i % 3
            box.grid(row=r, column=c, sticky="ew", padx=(12 if c == 0 else 4, 12 if c == 2 else 4), pady=4)
            tk.Label(box, text=title, bg="#f8fafc", fg=SUB, font=("Microsoft YaHei UI", 8)).pack(anchor="w", padx=8, pady=(6, 0))
            v = tk.Label(box, text="-", bg="#f8fafc", fg=FG, font=("Consolas", 12, "bold"))
            v.pack(anchor="w", padx=8, pady=(0, 6))
            self.stat_labels[key] = v

        # 底部提示
        foot = ttk.Frame(root, padding=(18, 4, 18, 10))
        foot.pack(fill="x")
        self.lbl_foot = ttk.Label(foot, text="提示：手机与电脑需在同一局域网；USB 连接请先在手机上开启「USB 调试」并允许本机。", style="Sub.TLabel")
        self.lbl_foot.pack(side="left")

        self._last_bytes = 0
        self._last_bytes_t = 0.0
        self._kbps = 0.0
        self._last_sent_total = 0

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
        self._monitors = mons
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
                self.lbl_disp.configure(text="当前仅 1 块显示器 → 正在镜像主屏。点右侧「一键开启扩展屏」自动装虚拟显示器并切为扩展屏")
                self.lbl_ext_link.configure(text=" 一键开启扩展屏")
            else:
                has_ext = any(not m.get("is_primary") for m in mons[1:])
                if cur_obj is not None and not cur_obj.get("is_primary"):
                    what = "虚拟显示器" if cur_obj.get("virtual") else "外接屏"
                    self.lbl_disp.configure(text=f"扩展屏已启用（{what}）→ 平板显示独立第二桌面，不再复制主屏")
                    self.lbl_ext_link.configure(text=" 切为扩展模式")
                elif has_ext:
                    self.lbl_disp.configure(text=f"已检测到 {real} 块显示器：在「采集屏幕」选「扩展屏」即可投第二桌面")
                    self.lbl_ext_link.configure(text=" 切为扩展模式")
                else:
                    self.lbl_disp.configure(text=f"已检测到 {real} 块显示器，但当前处于复制模式")
                    self.lbl_ext_link.configure(text=" 切为扩展模式")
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
        if getattr(self, "_ext_busy", False):
            return
        self._ext_busy = True
        self.lbl_ext_link.configure(text=" 正在开启扩展屏…")
        self.lbl_foot.configure(text="正在准备扩展屏（首次会自动安装虚拟显示器驱动，需要几秒钟）…")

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
                if idx is not None and 0 <= idx < len(self.cmb_mon["values"]):
                    self.cmb_mon.current(idx)
                msg = "已开启扩展屏：平板将显示独立的第二桌面（不再复制主屏）"
                if res.get("installed"):
                    msg = "已安装虚拟显示器并开启扩展屏：平板将显示独立的第二桌面"
                if res.get("refreshHz"):
                    msg += f"（虚拟屏 {res['refreshHz']}Hz）"
                self.lbl_foot.configure(text=msg)
            else:
                self.lbl_foot.configure(text="开启扩展屏失败：" + str(res.get("message") or "未知错误"))
                self._update_display_hint()
        except Exception:
            pass

    # ------------------------------------------------------------ 事件
    def _refresh_qr(self):
        url = self.state.wifi_url()
        try:
            pil = render_qr_pil(url, 300)
            self._qr_photo = ImageTk.PhotoImage(pil)
            self.lbl_qr.configure(image=self._qr_photo)
        except Exception as e:  # noqa: BLE001
            self.lbl_qr.configure(image="", text=f"二维码生成失败\n{e}")
        self.lbl_url.configure(text=url)
        self.lbl_token.configure(text=f"连接口令 {self.state.token}   端口 {self.state.port}")
        if self.state.usb_url:
            self._show_usb_qr()

    def _show_usb_qr(self):
        # USB 二维码用独立小窗口展示，避免撑破主窗口布局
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
        win.configure(bg=CARD)
        win.resizable(False, False)
        try:
            ico = _asset_path("icon.ico")
            if os.path.exists(ico):
                win.iconbitmap(default=ico)
        except Exception:
            pass
        tk.Label(win, text="USB 隧道已建立", bg=CARD, fg=FG, font=(FONT, 12, "bold")).pack(padx=22, pady=(16, 2))
        tk.Label(win, text="手机开启 USB 调试并插线后，扫描下方二维码", bg=CARD, fg=SUB,
                 font=(FONT, 9)).pack(padx=22)
        self._lbl_usb_qr = tk.Label(win, image=self._usb_photo, bg="white")
        self._lbl_usb_qr.pack(padx=22, pady=10)
        self._lbl_usb_url = tk.Label(win, text=self.state.usb_url, bg=CARD, fg=ACCENT,
                                     font=("Consolas", 9))
        self._lbl_usb_url.pack(padx=14)
        tk.Label(win, text=f"或在手机端手动输入 127.0.0.1:{self.state.port}", bg=CARD, fg=SUB,
                 font=(FONT, 9)).pack(padx=22, pady=(4, 14))
        win.update_idletasks()
        self.root.update_idletasks()
        rw = self.root.winfo_width() if self.root.winfo_width() > 1 else 940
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
            self.lbl_foot.configure(text="已复制连接地址到剪贴板")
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
        on = bool(self.var_disc.get())
        self.server.set_discovery(enabled=on, auto_pair=on)
        self.lbl_foot.configure(text=("已开启同一局域网自动发现：手机 App 打开后会自动列出本机"
                                      if on else "已关闭局域网自动发现（仍可扫码或手输地址连接）"))

    def _on_quality_change(self, _v=None):
        q = int(self.var_q.get())
        self.server.update_params(quality=q)
        if q < 45:
            hint = "省流"
        elif q < 65:
            hint = "流畅"
        elif q < 82:
            hint = "均衡"
        else:
            hint = "高清"
        try:
            self.lbl_q_hint.configure(text=hint)
        except Exception:
            pass

    def _on_auto_change(self):
        self.server.update_params(auto_quality=bool(self.var_auto.get()))

    def _on_input_toggle(self):
        self.server.set_input_enabled(bool(self.var_input.get()))

    def _on_usb(self):
        if self._usb_busy:
            return
        self._usb_busy = True
        self.btn_usb.configure(state="disabled", text="正在检测设备…")
        self.lbl_usb.configure(text="正在执行 adb reverse …", fg=WARN)

        def work():
            res = adb_bridge.setup_reverse(self.state.port)
            self.root.after(0, lambda: self._on_usb_done(res))

        threading.Thread(target=work, daemon=True).start()

    def _on_usb_done(self, res: dict):
        self._usb_busy = False
        self.btn_usb.configure(state="normal", text="重新建立 USB 隧道（adb reverse）")
        self.state.usb_status = res
        if res.get("ok"):
            self.state.usb_url = self.state.usb_url_str()
            self.lbl_usb.configure(text=res.get("message", "USB 隧道已建立"), fg=OK)
            self._show_usb_qr()
            self.lbl_foot.configure(text="USB 隧道已建立：手机插线后扫描左侧 USB 二维码，或地址栏填 127.0.0.1:%d" % self.state.port)
        else:
            self.state.usb_url = None
            self.lbl_usb.configure(text=res.get("message", "USB 隧道建立失败"), fg=ERR)

    # ------------------------------------------------------------ 定时刷新
    def _tick(self):
        try:
            st = self.state
            n = len(st.clients)
            self.lbl_head.configure(text=f"在线设备 {n}   端口 {st.port}   口令 {st.token}")
            self.stat_labels["clients"].configure(text=str(n))

            prod = st.producer
            if prod is not None:
                s = prod.stats
                self.stat_labels["fps"].configure(text=f"{s.get('fps', 0):.0f}")
                auto_fps = bool(s.get("auto_fps", True))
                self.stat_labels["target"].configure(
                    text=f"{s.get('target_fps', 0):.0f}" + (" 自动" if auto_fps else " 固定"))
                self.stat_labels["res"].configure(text=f"{s.get('width', 0)}x{s.get('height', 0)}")
                self.stat_labels["encode"].configure(text=f"{s.get('encode_ms', 0):.1f}ms")
                sent_total = sum(c.sent for c in st.clients) if st.clients else 0
                now = time.time()
                if self._last_bytes_t and now > self._last_bytes_t:
                    dt = now - self._last_bytes_t
                    d = max(0, sent_total - self._last_sent_total)
                    self._kbps = d / dt  # 每秒成功发出的帧数
                self._last_sent_total = sent_total
                self._last_bytes_t = now
                self.stat_labels["traffic"].configure(text=f"{self._kbps:.0f} fps")
            else:
                self.stat_labels["fps"].configure(text="-")
        except Exception:
            pass
        if self.root.winfo_exists():
            self.root.after(700, self._tick)

    def _on_close(self):
        try:
            had_usb = bool(self.state.usb_url)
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
