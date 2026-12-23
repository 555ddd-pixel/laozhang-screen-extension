# -*- coding: utf-8 -*-
"""
老张的屏幕拓展工具 · 电脑端服务

- HTTP:  提供手机端页面 (web/) 与二维码/状态接口
- WS:    /ws?token=xxx 二进制帧 = JPEG 画面；文本帧 = 触控/键盘/心跳
- 输入:  手机端事件 -> injector -> SendInput 注入桌面
- 连接:  WiFi(局域网 IP) / 扫码 / USB(adb reverse -> 127.0.0.1)

单独运行:  python server.py [--no-gui] [--port 9471] [--fps 30] [--quality 70]
"""
from __future__ import annotations

import argparse
import asyncio
import collections
import json
import os
import secrets
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

from aiohttp import WSMsgType, web

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from core import adb_bridge, discovery, netutil, updater, vdisplay, wan  # noqa: E402
from core.capture import (CaptureParams, FrameProducer, display_refresh_rate,  # noqa: E402
                          is_virtual_monitor, list_monitors)
from core.injector import InputInjector  # noqa: E402

WEB_DIR = HERE / "web"
VERSION = "1.5.5"

# 背景图：默认用随包自带的 bg_default.jpg；用户可换成自己的图片 / 动图（gif / webp）
DEFAULT_BG = HERE / "assets" / "bg_default.jpg"
BG_MAX_BYTES = 64 * 1024 * 1024


def _custom_bg_file() -> Path:
    base = os.environ.get("LOCALAPPDATA") or str(Path.home())
    return Path(base) / "SecondScreen" / "background"


def _sniff_image_type(data: bytes) -> str | None:
    """按文件头识别图片/动图类型，只接受常见静态与动图格式。"""
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "image/gif"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    if data[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    if data[:2] == b"BM":
        return "image/bmp"
    return None


def bg_info() -> dict:
    """当前背景图：custom=是否用户自定义，version=用于前端刷新的版本号。"""
    custom = _custom_bg_file()
    try:
        if custom.is_file():
            st = custom.stat()
            return {"custom": True, "version": f"c{st.st_mtime_ns}", "path": custom}
    except Exception:
        pass
    try:
        st = DEFAULT_BG.stat()
        ver = f"d{st.st_mtime_ns}"
    except Exception:
        ver = "d0"
    return {"custom": False, "version": ver, "path": DEFAULT_BG}


def bg_public() -> dict:
    info = bg_info()
    return {"custom": info["custom"], "version": info["version"], "url": f"/bg?v={info['version']}"}


def save_bg_bytes(data: bytes) -> dict:
    """保存自定义背景（原子写）；返回最新背景信息。"""
    if not data:
        raise ValueError("空文件")
    if len(data) > BG_MAX_BYTES:
        raise ValueError("文件过大（上限 64MB）")
    if _sniff_image_type(data) is None:
        raise ValueError("不支持的图片格式（支持 jpg / png / gif / webp / bmp）")
    target = _custom_bg_file()
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(target.name + ".tmp")
    tmp.write_bytes(data)
    os.replace(tmp, target)
    return bg_public()


def reset_bg() -> dict:
    target = _custom_bg_file()
    try:
        if target.exists():
            target.unlink()
    except Exception:
        pass
    return bg_public()



# ------------------------------------------------------------------ 本机偏好（记住上次选的显示器）
def _prefs_file() -> Path:
    base = os.environ.get("LOCALAPPDATA") or str(Path.home())
    return Path(base) / "SecondScreen" / "prefs.json"


def load_prefs() -> dict:
    try:
        data = json.loads(_prefs_file().read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def save_prefs(prefs: dict) -> None:
    try:
        f = _prefs_file()
        f.parent.mkdir(parents=True, exist_ok=True)
        tmp = f.with_suffix(".tmp")
        tmp.write_text(json.dumps(prefs, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, f)
    except Exception:
        pass


def resolve_pref_monitor() -> int:
    """启动时选采集显示器：优先上次保存的 unique_id；无偏好时若系统已有扩展屏则直接采集扩展屏（平板=第二桌面）。"""
    try:
        mons = list_monitors()
        uid = str(load_prefs().get("monitor_uid") or "")
        if uid:
            for i, m in enumerate(mons):
                if i > 0 and m.get("unique_id") == uid:
                    return i
        ext = vdisplay.extended_index(mons)
        if ext is not None:
            return ext
    except Exception:
        pass
    return 1


def save_monitor_pref(idx: int) -> None:
    try:
        mons = list_monitors()
        if idx <= 0 or idx >= len(mons):
            return
        uid = mons[idx].get("unique_id")
        if uid:
            prefs = load_prefs()
            prefs["monitor_uid"] = uid
            save_prefs(prefs)
    except Exception:
        pass


class Client:
    __slots__ = ("ws", "event", "addr", "agent", "connected_at", "sent", "max_fps", "device")

    def __init__(self, ws: web.WebSocketResponse, addr: str, agent: str):
        self.ws = ws
        self.event = asyncio.Event()
        self.addr = addr
        self.agent = agent
        self.connected_at = time.time()
        self.sent = 0
        self.max_fps = 0      # 设备 hello 上报的刷新率上限（0 = 未上报）
        self.device = ""      # 设备名（可选）


class AppState:
    def __init__(self, token: str, port: int, params: CaptureParams):
        self.token = token
        self.port = port
        self.params = params
        self.clients: dict[Client, None] = {}
        self.loop: asyncio.AbstractEventLoop | None = None
        self.latest_jpeg: bytes | None = None
        self.latest_seq = 0
        self.frame_size = (params.width, 1280 * 9 // 16)
        self.input_enabled = True
        self.injector = InputInjector()
        self.usb_status: dict = {"ok": False, "message": "未建立 USB 隧道"}
        self.usb_url: str | None = None
        self.lan_ips: list[str] = netutil.get_lan_ips()
        self.current_ip: str = self.lan_ips[0] if self.lan_ips else "127.0.0.1"
        self.producer: FrameProducer | None = None
        self.started_at = time.time()
        self._monitor_rect_set = False
        self.hostname = socket.gethostname()
        self.display_hz = display_refresh_rate()
        self.discovery_enabled = True
        self.auto_pair = True           # 公告里携带口令：同一局域网免扫码连接
        self.client_cap = 0             # 当前在线设备上报的最大刷新率（0 = 未知）
        self.remote_active = False      # 外网远程访问已启用 → 敏感接口强制口令校验
        self.auth_fails: collections.deque = collections.deque()  # 校验失败时间戳（防爆破）
        self.server = None

    def discovery_info(self) -> dict:
        return {
            "name": self.hostname,
            "ver": VERSION,
            "port": self.port,
            "ips": list(self.lan_ips),
            "token": self.token,
            "auto_pair": bool(self.auto_pair),
        }

    # ---- 生产者线程回调（非事件循环线程）----
    def on_frame(self, jpeg: bytes, w: int, h: int, encode_ms: float):
        self.latest_jpeg = jpeg
        self.latest_seq += 1
        self.frame_size = (w, h)
        loop = self.loop
        if loop is None:
            return
        try:
            loop.call_soon_threadsafe(self._wake_clients)
        except RuntimeError:
            pass

    def _wake_clients(self):
        for c in self.clients:
            if c.ws.closed:
                continue
            if c.event.is_set():
                # 上一帧还没发完就来了新帧 -> 计一次丢帧，触发自动降画质
                if self.producer is not None:
                    self.producer.notify_drop()
                continue
            c.event.set()

    def on_monitor_changed(self, rect: tuple, w: int, h: int):
        # 采集线程里调用：同步给注入器
        self.injector.set_monitor_rect(*rect)
        self._monitor_rect_set = True

    # ---- 地址 ----
    def wifi_url(self, ip: str | None = None) -> str:
        return f"http://{ip or self.current_ip}:{self.port}/?token={self.token}"

    def usb_url_str(self) -> str:
        return f"http://127.0.0.1:{self.port}/?token={self.token}"


# ------------------------------------------------------------------ 输入事件
def handle_client_text(state: AppState, msg: dict, client: Client) -> dict | None:
    """处理文本消息，返回需要回给客户端的 dict（如 pong）。"""
    t = msg.get("t")
    if t == "ping":
        return {"t": "pong", "ts": msg.get("ts"), "srv": int(time.time() * 1000)}
    if t == "hello":
        # 客户端连上后上报设备刷新率上限，用于“自动帧率”取 min(屏幕刷新率, 设备上限)
        try:
            mf = int(msg.get("maxFps") or msg.get("hz") or 0)
        except (TypeError, ValueError):
            mf = 0
        client.max_fps = max(0, min(240, mf))
        dev = str(msg.get("device") or msg.get("name") or "")[:48]
        if dev:
            client.device = dev
        srv = state.server
        if srv is not None:
            srv.refresh_client_cap()
        prod = state.producer
        target = round(prod.target_fps()) if prod is not None else 0
        hz = int(prod.stats.get("display_hz", state.display_hz)) if prod is not None else state.display_hz
        return {"t": "hello", "ok": True, "fps": target, "displayHz": hz}
    if not state.input_enabled:
        return None
    inj = state.injector

    if t == "m":
        a = str(msg.get("a", ""))
        try:
            x = float(msg.get("x", 0.0))
            y = float(msg.get("y", 0.0))
            d = float(msg.get("d", 0.0))
        except (TypeError, ValueError):
            return None
        x = 0.0 if x < 0 else (1.0 if x > 1 else x)
        y = 0.0 if y < 0 else (1.0 if y > 1 else y)
        b = str(msg.get("b", "left"))
        if b not in ("left", "right", "middle"):
            b = "left"
        if a in ("down", "up", "move", "click", "wheel", "hwheel"):
            inj.mouse(a, x, y, b, d)
    elif t == "k":
        inj.key(str(msg.get("a", "tap")), str(msg.get("k", "")))
    elif t == "text":
        s = str(msg.get("text", ""))
        if s:
            inj.text(s)
    elif t == "mod":
        inj.key("down" if msg.get("down") else "up", str(msg.get("name", "")))
    elif t == "hot":
        mods = msg.get("mods") or ["ctrl"]
        if isinstance(mods, list):
            inj.hotkey(str(msg.get("k", "")), tuple(str(m) for m in mods))
    elif t == "release":
        inj.release_all()
    return None


# ------------------------------------------------------------------ HTTP / WS
async def index_handler(request: web.Request) -> web.StreamResponse:
    return web.FileResponse(WEB_DIR / "index.html", headers={"Cache-Control": "no-store"})


async def static_handler(request: web.Request) -> web.StreamResponse:
    name = request.match_info["name"]
    if "/" in name or "\\" in name or ".." in name:
        raise web.HTTPNotFound()
    path = WEB_DIR / name
    if not path.is_file():
        raise web.HTTPNotFound()
    return web.FileResponse(path, headers={"Cache-Control": "no-store"})


async def status_handler(request: web.Request) -> web.Response:
    state: AppState = request.app["state"]
    p = state.producer.get_params() if state.producer else state.params
    mons = list_monitors()
    ext_idx = vdisplay.extended_index(mons)
    data = {
        "app": "second-screen",
        "version": VERSION,
        "port": state.port,
        "ips": state.lan_ips,
        "ip": state.current_ip,
        "wifiUrl": state.wifi_url(),
        "usbUrl": state.usb_url,
        "clients": len(state.clients),
        "inputEnabled": state.input_enabled,
        "usb": state.usb_status,
        "frame": {"w": state.frame_size[0], "h": state.frame_size[1]},
        "stats": dict(state.producer.stats) if state.producer else {},
        "params": {"monitor": p.monitor, "width": p.width, "quality": p.quality, "fps": p.fps,
                   "auto_quality": p.auto_quality},
        "monitors": mons,
        "hostname": state.hostname,
        "displayHz": int(state.producer.stats.get("display_hz", state.display_hz)) if state.producer else state.display_hz,
        "extendedIndex": ext_idx,
        "virtualDriver": vdisplay.vdd_present(),
        "selectedVirtual": bool(ext_idx is not None and p.monitor == ext_idx),
        "clientCap": state.client_cap,
        "clientsInfo": [{"device": c.device, "maxFps": c.max_fps} for c in state.clients],
        "bg": bg_public(),
        "discovery": {
            "enabled": bool(state.discovery_enabled),
            "autoPair": bool(state.auto_pair),
            "port": discovery.DISCOVERY_PORT if state.discovery_enabled else 0,
        },
        "remote": state.server.wan.status() if state.server is not None else {},
        "update": state.server.updater.status() if state.server is not None else {},
        "tokenRequired": bool(state.remote_active),
    }
    return web.json_response(data, headers={"Cache-Control": "no-store"})


async def bg_handler(request: web.Request) -> web.StreamResponse:
    """输出当前背景图（自定义优先，否则内置默认图）；gif / webp 原样输出由浏览器/客户端播放。"""
    info = bg_info()
    path: Path = info["path"]
    if not path.is_file():
        raise web.HTTPNotFound()
    ctype = "image/jpeg"
    try:
        with open(path, "rb") as f:
            ctype = _sniff_image_type(f.read(16)) or "image/jpeg"
    except Exception:
        pass
    return web.FileResponse(path, headers={"Cache-Control": "no-store", "Content-Type": ctype})


async def bg_upload_handler(request: web.Request) -> web.Response:
    """上传自定义背景（请求体=图片原始字节）：jpg / png / gif / webp / bmp，gif/webp 可动图。"""
    if request.content_length is not None and request.content_length > BG_MAX_BYTES:
        return web.json_response({"ok": False, "error": "文件过大（上限 64MB）"}, status=413)
    try:
        data = await request.read()
    except Exception as e:  # noqa: BLE001
        return web.json_response({"ok": False, "error": f"读取失败: {e}"}, status=400)
    try:
        pub = save_bg_bytes(data)
    except ValueError as e:
        return web.json_response({"ok": False, "error": str(e)}, status=400)
    except Exception as e:  # noqa: BLE001
        return web.json_response({"ok": False, "error": f"保存失败: {e}"}, status=500)
    print(f"[背景] 已更新自定义背景图（{len(data)} 字节）", flush=True)
    return web.json_response({"ok": True, **pub}, headers={"Cache-Control": "no-store"})


async def bg_delete_handler(request: web.Request) -> web.Response:
    """恢复默认背景图。"""
    pub = reset_bg()
    print("[背景] 已恢复默认背景图", flush=True)
    return web.json_response({"ok": True, **pub}, headers={"Cache-Control": "no-store"})


async def panel_handler(request: web.Request) -> web.StreamResponse:
    return web.FileResponse(WEB_DIR / "panel.html", headers={"Cache-Control": "no-store"})


async def qr_handler(request: web.Request) -> web.Response:
    state: AppState = request.app["state"]
    usb = request.query.get("usb") == "1"
    remote = request.query.get("remote") == "1"
    if remote:
        srv = request.app.get("server")
        rinfo = srv.wan.status() if srv is not None else {}
        if not rinfo.get("active") or not rinfo.get("url"):
            raise web.HTTPNotFound(text="remote access not enabled")
        url = rinfo["url"]
    elif usb:
        if not state.usb_url:
            raise web.HTTPNotFound(text="usb tunnel not established")
        url = state.usb_url
    else:
        ip = request.query.get("ip") or None
        if ip and ip not in state.lan_ips:
            ip = None
        url = state.wifi_url(ip)
    try:
        png = await asyncio.get_running_loop().run_in_executor(None, netutil.make_qr_png, url, 360)
    except Exception as e:  # noqa: BLE001
        raise web.HTTPInternalServerError(text=f"qr failed: {e}")
    return web.Response(body=png, content_type="image/png", headers={"Cache-Control": "no-store"})


@web.middleware
async def auth_middleware(request: web.Request, handler):
    """外网远程访问开启时，除页面/静态资源/背景图外全部要求口令（?token= 或 X-SS-Token）。"""
    state: AppState | None = request.app.get("state")
    if state is not None and state.remote_active:
        path = request.path
        if path in ("/", "/bg") or path.startswith("/static/"):
            return await handler(request)
        token = (request.query.get("token") or request.headers.get("X-SS-Token") or "").strip().upper()
        if not token or not secrets.compare_digest(token, state.token.upper()):
            now = time.time()
            fails = state.auth_fails
            while fails and now - fails[0] > 60.0:
                fails.popleft()
            fails.append(now)
            if len(fails) > 20:
                return web.json_response({"ok": False, "error": "口令尝试过于频繁，请 1 分钟后再试"},
                                         status=429, headers={"Retry-After": "60", "Cache-Control": "no-store"})
            return web.json_response({"ok": False, "error": "需要连接口令"}, status=403,
                                     headers={"Cache-Control": "no-store"})
        state.auth_fails.clear()
    return await handler(request)


async def update_status_handler(request: web.Request) -> web.Response:
    srv: ScreenServer = request.app["server"]
    return web.json_response(srv.updater.status(), headers={"Cache-Control": "no-store"})


async def update_config_handler(request: web.Request) -> web.Response:
    """设置自动更新开关：{auto: bool}。"""
    srv: ScreenServer = request.app["server"]
    try:
        data = await request.json()
    except Exception:
        return web.json_response({"ok": False, "error": "bad json"}, status=400)
    if not isinstance(data, dict) or "auto" not in data:
        return web.json_response({"ok": False, "error": "缺少 auto"}, status=400)
    srv.set_auto_update(bool(data.get("auto")))
    return web.json_response({"ok": True, **srv.updater.status()}, headers={"Cache-Control": "no-store"})


async def update_check_handler(request: web.Request) -> web.Response:
    """立即检查更新（阻塞到网络结果返回，最多约 7 秒）。"""
    srv: ScreenServer = request.app["server"]
    loop = asyncio.get_running_loop()
    st = await loop.run_in_executor(None, srv.updater.check, True)
    return web.json_response({"ok": not bool(st.get("error")), **st}, headers={"Cache-Control": "no-store"})


async def update_apply_handler(request: web.Request) -> web.Response:
    """下载新版并重启替换（后台执行，进度通过 /status.update 轮询）。"""
    srv: ScreenServer = request.app["server"]
    res = srv.updater.apply()
    return web.json_response(res, status=200 if res.get("ok") else 400,
                             headers={"Cache-Control": "no-store"})


async def remote_status_handler(request: web.Request) -> web.Response:
    srv = request.app.get("server")
    return web.json_response(srv.wan.status(), headers={"Cache-Control": "no-store"})


async def remote_config_handler(request: web.Request) -> web.Response:
    """开启 / 关闭外网远程访问：{enabled: bool, mode?: "auto"|"cloudflare"|"upnp"}。"""
    srv: ScreenServer = request.app["server"]
    try:
        data = await request.json()
    except Exception:
        return web.json_response({"ok": False, "error": "bad json"}, status=400)
    if not isinstance(data, dict) or "enabled" not in data:
        return web.json_response({"ok": False, "error": "缺少 enabled"}, status=400)
    mode = data.get("mode")
    try:
        st = srv.wan.configure(bool(data.get("enabled")), mode)
    except ValueError as e:
        return web.json_response({"ok": False, "error": str(e)}, status=400)
    return web.json_response({"ok": True, **st}, headers={"Cache-Control": "no-store"})


async def settings_handler(request: web.Request) -> web.Response:
    """本机控制面板 / 原生窗口共用的设置接口。"""
    state: AppState = request.app["state"]
    server: ScreenServer = request.app["server"]
    try:
        data = await request.json()
    except Exception:
        return web.json_response({"ok": False, "error": "bad json"}, status=400)
    if not isinstance(data, dict):
        return web.json_response({"ok": False, "error": "bad body"}, status=400)

    if "ip" in data and data["ip"] in state.lan_ips:
        state.current_ip = data["ip"]

    kw = {}
    if "monitor" in data:
        try:
            m = int(data["monitor"])
            if 0 <= m < len(list_monitors()):
                kw["monitor"] = m
        except (TypeError, ValueError):
            pass
    if "width" in data:
        try:
            kw["width"] = max(320, min(5120, int(data["width"])))
        except (TypeError, ValueError):
            pass
    if "fps" in data:
        try:
            # 0 = 自动（跟随屏幕刷新率与接入设备上限）
            kw["fps"] = max(0, min(240, int(data["fps"])))
        except (TypeError, ValueError):
            pass
    if "quality" in data:
        try:
            kw["quality"] = max(20, min(95, int(data["quality"])))
        except (TypeError, ValueError):
            pass
    if "auto_quality" in data:
        kw["auto_quality"] = bool(data["auto_quality"])
    if kw:
        server.update_params(**kw)
        if "monitor" in kw:
            try:
                mons = list_monitors()
                mon = mons[kw["monitor"]] if kw["monitor"] < len(mons) else mons[1]
                state.injector.set_monitor_rect(mon["left"], mon["top"], mon["width"], mon["height"])
            except Exception:
                pass
    if "input" in data:
        server.set_input_enabled(bool(data["input"]))
    if "discovery" in data:
        server.set_discovery(enabled=bool(data["discovery"]), auto_pair=bool(data["discovery"]))
    if "auto_pair" in data:
        server.set_discovery(auto_pair=bool(data["auto_pair"]))
    p = state.producer.get_params() if state.producer else state.params
    return web.json_response({"ok": True, "params": vars(p)})


async def display_mode_handler(request: web.Request) -> web.Response:
    """切换 Windows 显示模式：extend（扩展；缺虚拟屏时自动安装驱动）/ clone / internal / external。"""
    state: AppState = request.app["state"]
    server: ScreenServer = request.app["server"]
    if sys.platform != "win32":
        return web.json_response({"ok": False, "error": "仅 Windows 支持切换显示模式"})
    try:
        data = await request.json()
    except Exception:
        data = {}
    mode = str(data.get("mode", "")).strip().lower()
    if mode not in ("extend", "clone", "internal", "external"):
        return web.json_response({"ok": False, "error": "mode 只能是 extend / clone / internal / external"}, status=400)
    loop = asyncio.get_running_loop()
    res = await loop.run_in_executor(None, vdisplay.set_display_mode, mode)
    if not res.get("ok"):
        return web.json_response({
            "ok": False, "error": res.get("message") or "切换失败", "mode": mode,
            "installed": bool(res.get("installed")),
        })
    mons = res.get("monitors") or list_monitors()
    selected = None
    if mode == "extend":
        idx = res.get("extendedIndex")
        if idx is not None and 0 <= idx < len(mons):
            selected = idx
    else:
        # 复制 / 仅电脑 / 仅第二屏：若当前采集的是已消失或非主屏的显示器，切回主屏
        cur = state.producer.get_params().monitor if state.producer else state.params.monitor
        if cur >= len(mons) or (0 < cur < len(mons) and not mons[cur].get("is_primary")):
            selected = vdisplay.primary_index(mons)
    if selected is not None:
        server.update_params(monitor=selected)
        try:
            m = mons[selected]
            state.injector.set_monitor_rect(m["left"], m["top"], m["width"], m["height"])
        except Exception:
            pass
    p = state.producer.get_params() if state.producer else state.params
    return web.json_response({
        "ok": True, "mode": mode, "message": res.get("message", ""),
        "installed": bool(res.get("installed")), "refreshHz": res.get("refreshHz", 0),
        "monitors": mons,
        "selectedMonitor": selected if selected is not None else p.monitor,
        "params": vars(p),
        "extendedIndex": vdisplay.extended_index(mons),
    })


async def usb_handler(request: web.Request) -> web.Response:
    state: AppState = request.app["state"]
    loop = asyncio.get_running_loop()
    res = await loop.run_in_executor(None, adb_bridge.setup_reverse, state.port)
    state.usb_status = res
    state.usb_url = state.usb_url_str() if res.get("ok") else None
    return web.json_response(res)


async def ws_handler(request: web.Request) -> web.StreamResponse:
    state: AppState = request.app["state"]
    token = request.query.get("token", "")
    if not secrets.compare_digest(token, state.token):
        return web.Response(status=403, text="invalid token")

    ws = web.WebSocketResponse(max_msg_size=1 << 20, compress=False, heartbeat=None)
    await ws.prepare(request)
    peer = request.remote or "?"
    agent = (request.headers.get("User-Agent") or "")[:80]
    client = Client(ws, peer, agent)
    state.clients[client] = None
    print(f"[连接] {peer}  {agent}  (在线 {len(state.clients)})", flush=True)

    # 初始 meta
    w, h = state.frame_size
    try:
        await ws.send_str(json.dumps({
            "t": "meta", "w": w, "h": h, "name": "电脑屏幕", "input": state.input_enabled,
            "port": state.port, "ver": VERSION,
        }, ensure_ascii=False))
    except Exception:
        pass

    sender = asyncio.create_task(_send_loop(state, client))
    try:
        async for msg in ws:
            if msg.type == WSMsgType.TEXT:
                try:
                    m = json.loads(msg.data)
                except Exception:
                    continue
                if not isinstance(m, dict):
                    continue
                reply = handle_client_text(state, m, client)
                if reply is not None:
                    try:
                        await ws.send_str(json.dumps(reply))
                    except Exception:
                        pass
            elif msg.type == WSMsgType.ERROR:
                break
    finally:
        sender.cancel()
        state.clients.pop(client, None)
        try:
            srv = request.app.get("server")
            if srv is not None:
                srv.refresh_client_cap()
        except Exception:
            pass
        try:
            state.injector.release_all()
        except Exception:
            pass
        try:
            await ws.close()
        except Exception:
            pass
        print(f"[断开] {peer}  (在线 {len(state.clients)})", flush=True)
    return ws


async def _send_loop(state: AppState, client: Client):
    ws = client.ws
    try:
        while not ws.closed:
            await client.event.wait()
            client.event.clear()
            jpeg = state.latest_jpeg
            if jpeg is None:
                continue
            t0 = time.perf_counter()
            await ws.send_bytes(jpeg)
            client.sent += 1
            if time.perf_counter() - t0 > 1.0:
                # 单帧发送超 1 秒，认为该客户端网络极差，主动断掉
                await ws.close()
                break
    except asyncio.CancelledError:
        raise
    except Exception:
        pass


# ------------------------------------------------------------------ 服务端封装
class ScreenServer:
    def __init__(self, token: str, port: int, params: CaptureParams, ip: str | None = None,
                 auto_update: bool = True):
        self.state = AppState(token, port, params)
        self.state.server = self
        if ip:
            self.state.current_ip = ip
            if ip not in self.state.lan_ips:
                self.state.lan_ips.insert(0, ip)
        self.state.injector.enabled = params is not None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._thread: threading.Thread | None = None
        self._ready = threading.Event()
        self._runner: web.AppRunner | None = None
        self.start_error: BaseException | None = None
        self._producer: FrameProducer | None = None
        self.auto_usb = False  # 桌面入口（app.py）按需打开：界面就绪后自动尝试 adb reverse
        self._stopped = False
        self._discovery = discovery.DiscoveryResponder(self.state.discovery_info)
        self._mdns = discovery.MdnsAdvertiser(self.state.discovery_info)
        self._discovery_started = False
        self.wan = wan.WanManager(
            self.state.port, self.state.token, lambda: self.state.current_ip,
            log=lambda msg: print(msg, flush=True),
            on_active=self._on_wan_active,
        )
        self.updater = updater.Updater(
            VERSION, auto=auto_update, log=lambda msg: print(msg, flush=True),
            is_busy=lambda: len(self.state.clients) > 0,
        )
        try:
            updater.cleanup_leftovers()
        except Exception:
            pass

    def set_auto_update(self, on: bool):
        self.updater.set_auto(bool(on))
        try:
            prefs = load_prefs()
            prefs["auto_update"] = bool(on)
            save_prefs(prefs)
        except Exception:
            pass

    def _on_wan_active(self, active: bool):
        self.state.remote_active = bool(active)
        if not active:
            self.state.auth_fails.clear()
        print(f"[远程] 访问校验：{'已开启（敏感接口需口令）' if active else '已关闭'}", flush=True)

    # ---- 局域网自动发现 ----
    def start_discovery(self):
        if self._discovery_started or not self.state.discovery_enabled:
            return
        self._discovery_started = True
        try:
            self._discovery.start()
        except Exception as e:  # noqa: BLE001
            print(f"[发现] UDP 启动异常：{e}", flush=True)
        try:
            self._mdns.start()
        except Exception as e:  # noqa: BLE001
            print(f"[发现] mDNS 启动异常：{e}", flush=True)

    def set_discovery(self, enabled: bool | None = None, auto_pair: bool | None = None):
        old_pair = self.state.auto_pair
        if enabled is not None:
            self.state.discovery_enabled = bool(enabled)
        if auto_pair is not None:
            self.state.auto_pair = bool(auto_pair)
        if not self.state.discovery_enabled:
            self._discovery.stop()
            self._mdns.stop()
            self._discovery_started = False
            print("[发现] 已关闭局域网自动发现", flush=True)
            return
        if not self._discovery_started:
            self.start_discovery()
        elif self.state.auto_pair != old_pair:
            # mDNS 的 TXT 里带口令，开关变化后重新发布
            self._mdns.stop()
            self._mdns.start()

    def refresh_client_cap(self):
        """按在线设备上报的刷新率计算自动帧率上限（取所有在线设备最大值）。"""
        caps = [c.max_fps for c in self.state.clients if c.max_fps > 0]
        cap = max(caps) if caps else 0
        self.state.client_cap = cap
        if self._producer is not None:
            self._producer.set_client_cap(cap)

    # ---- 生命周期 ----
    def start(self):
        self._thread = threading.Thread(target=self._run_loop, name="http-server", daemon=True)
        self._thread.start()
        self._ready.wait(timeout=8)
        if self.start_error is None and self.state.discovery_enabled:
            self.start_discovery()

    def _run_loop(self):
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        self._loop = loop
        self.state.loop = loop
        try:
            loop.run_until_complete(self._serve())
        except BaseException as e:  # noqa: BLE001
            self.start_error = e
            self._ready.set()
        finally:
            try:
                loop.run_forever()
            except Exception:
                pass

    async def _serve(self):
        app = web.Application(middlewares=[auth_middleware])
        app["state"] = self.state
        app["server"] = self
        app.router.add_get("/", index_handler)
        app.router.add_get("/panel", panel_handler)
        app.router.add_get("/ws", ws_handler)
        app.router.add_get("/status", status_handler)
        app.router.add_get("/qr.png", qr_handler)
        app.router.add_get("/bg", bg_handler)
        app.router.add_post("/api/bg", bg_upload_handler)
        app.router.add_delete("/api/bg", bg_delete_handler)
        app.router.add_post("/api/settings", settings_handler)
        app.router.add_post("/api/usb", usb_handler)
        app.router.add_post("/api/display-mode", display_mode_handler)
        app.router.add_get("/api/remote", remote_status_handler)
        app.router.add_post("/api/remote", remote_config_handler)
        app.router.add_get("/api/update", update_status_handler)
        app.router.add_post("/api/update", update_config_handler)
        app.router.add_post("/api/update/check", update_check_handler)
        app.router.add_post("/api/update/apply", update_apply_handler)
        app.router.add_get("/static/{name}", static_handler)
        runner = web.AppRunner(app, access_log=None)
        await runner.setup()
        site = web.TCPSite(runner, "0.0.0.0", self.state.port)
        await site.start()
        self._runner = runner
        self._ready.set()
        print(f"[HTTP] http://{self.state.current_ip}:{self.state.port}/?token={self.state.token}", flush=True)

    def start_producer(self):
        self._producer = FrameProducer(
            self.state.params,
            on_frame=self.state.on_frame,
            has_clients=lambda: len(self.state.clients) > 0,
            on_params_changed=self.state.on_monitor_changed,
        )
        self.state.producer = self._producer
        try:
            mons = list_monitors()
            idx = self.state.params.monitor
            if not (0 <= idx < len(mons)):
                idx = 1 if len(mons) > 1 else 0
                self.state.params.monitor = idx
            mon = mons[idx]
            rect = (mon["left"], mon["top"], mon["width"], mon["height"])
            self.state.display_hz = display_refresh_rate(rect)
            self._producer.refresh_display_hz(rect)
            self.state.display_hz = int(self._producer.stats.get("display_hz", self.state.display_hz))
            self.refresh_client_cap()
        except Exception:
            pass
        self._producer.start()
        # 先把采集显示器矩形同步给注入器
        try:
            mons = list_monitors()
            mon = mons[self.state.params.monitor] if self.state.params.monitor < len(mons) else mons[1]
            self.state.injector.set_monitor_rect(mon["left"], mon["top"], mon["width"], mon["height"])
        except Exception:
            pass

    def stop(self):
        if self._stopped:
            return
        self._stopped = True
        try:
            self.updater.stop()
        except Exception:
            pass
        try:
            self.wan.stop()
        except Exception:
            pass
        try:
            self._discovery.stop()
            self._mdns.stop()
        except Exception:
            pass
        try:
            if self._producer:
                self._producer.stop()
            loop = self._loop
            if loop and loop.is_running():
                if self._runner is not None:
                    try:
                        asyncio.run_coroutine_threadsafe(self._runner.cleanup(), loop).result(timeout=2)
                    except Exception:
                        pass
                try:
                    loop.call_soon_threadsafe(loop.stop)
                except Exception:
                    pass
        except Exception:
            pass

    # ---- 供 GUI 调用的线程安全方法 ----
    def update_params(self, **kw):
        p = self.state.params
        if self._producer is None:
            for k, v in kw.items():
                if hasattr(p, k) and v is not None:
                    setattr(p, k, v)
        else:
            self._producer.update_params(**kw)
        if "monitor" in kw and kw["monitor"] is not None:
            save_monitor_pref(int(kw["monitor"]))

    def set_input_enabled(self, on: bool):
        self.state.input_enabled = bool(on)
        self.state.injector.enabled = bool(on)
        if not on:
            self.state.injector.release_all()


def print_ascii_qr(matrix: list[list[bool]]):
    # 每个模块用两个字符宽，深色用全块
    for row in matrix:
        print("".join("██" if c else "  " for c in row))


def main():
    for stream in (sys.stdout, sys.stderr):
        try:
            if stream is not None and hasattr(stream, "reconfigure"):
                stream.reconfigure(errors="replace")
        except Exception:
            pass
    ap = argparse.ArgumentParser(description="老张的屏幕拓展工具 · 电脑端服务")
    ap.add_argument("--port", type=int, default=0, help="监听端口，0=自动选择 9471 起")
    ap.add_argument("--token", default="", help="连接口令，默认随机 6 位")
    ap.add_argument("--fps", type=int, default=0, help="帧率上限，0=自动（跟随屏幕与设备刷新率上限）")
    ap.add_argument("--quality", type=int, default=70)
    ap.add_argument("--width", type=int, default=1280)
    ap.add_argument("--monitor", type=int, default=None, help="采集的显示器索引（默认：记住上次选择，否则主屏）")
    ap.add_argument("--no-gui", action="store_true", help="不启动窗口，纯命令行运行")
    ap.add_argument("--open-panel", action="store_true", help="启动后用默认浏览器打开本机控制台")
    ap.add_argument("--no-usb", action="store_true", help="不自动尝试 adb reverse")
    ap.add_argument("--no-discovery", action="store_true", help="关闭同一局域网自动发现")
    ap.add_argument("--no-update", action="store_true", help="启动时不自动检查 / 安装更新")
    args = ap.parse_args()

    token = (args.token or "").strip().upper() or "".join(secrets.choice("ABCDEFGHJKLMNPQRSTUVWXYZ23456789") for _ in range(6))
    port = args.port or netutil.find_free_port(9471)
    monitor = args.monitor if args.monitor is not None else resolve_pref_monitor()
    params = CaptureParams(monitor=monitor, width=args.width, quality=args.quality, fps=args.fps)

    server = ScreenServer(token, port, params, auto_update=not args.no_update)
    server.updater.relaunch_args = ([a for a in sys.argv[1:] if a != "--elevated"] +
                                    ["--port", str(port), "--token", token])
    if args.no_discovery:
        server.state.discovery_enabled = False
    server.start()
    if server.start_error:
        print(f"[错误] 服务启动失败: {server.start_error}", flush=True)
        sys.exit(1)
    server.start_producer()

    if not args.no_usb:
        try:
            res = adb_bridge.setup_reverse(port)
            server.state.usb_status = res
            server.state.usb_url = server.state.usb_url_str() if res.get("ok") else None
            print(f"[USB] {res.get('message')}", flush=True)
        except Exception as e:  # noqa: BLE001
            print(f"[USB] 检测失败: {e}", flush=True)

    st = server.state
    print("=" * 64)
    print(f"  老张的屏幕拓展工具已启动   口令: {token}   端口: {port}")
    print(f"  WiFi 地址: {st.wifi_url()}")
    print(f"  本机控制面板: http://127.0.0.1:{port}/panel?token={token}")
    if st.usb_url:
        print(f"  USB  地址: {st.usb_url}")
    print(f"  自动帧率: {'自动（屏幕 %dHz / 设备上限取小）' % st.display_hz if st.params.fps == 0 else '%d fps' % st.params.fps}")
    print(f"  局域网自动发现: {'开启（UDP %d%s）' % (discovery.DISCOVERY_PORT, ' + mDNS' if server._mdns.running else ' / 无 mDNS') if st.discovery_enabled else '关闭'}")
    print("  用手机相机 / App 扫描下面的二维码，或手动输入上面的地址：")
    print("=" * 64)
    try:
        print_ascii_qr(netutil.make_qr_matrix(st.wifi_url()))
    except Exception as e:  # noqa: BLE001
        print(f"(二维码生成失败: {e})")

    if args.open_panel:
        try:
            import webbrowser

            panel_url = f"http://127.0.0.1:{port}/panel?token={token}"
            threading.Timer(0.8, lambda: webbrowser.open(panel_url)).start()
        except Exception:
            pass

    if args.no_gui:
        try:
            while True:
                if server.updater.status().get("state") == "restarting":
                    print("[更新] 正在重启以完成更新…", flush=True)
                    break
                time.sleep(1)
        except KeyboardInterrupt:
            print("\n退出")
    else:
        try:
            from gui import run_gui
        except Exception as e:  # noqa: BLE001
            print(f"[GUI] 无法加载 tkinter 界面({e})，改用命令行模式", flush=True)
            try:
                while True:
                    time.sleep(1)
            except KeyboardInterrupt:
                pass
        else:
            if not args.no_update:
                server.updater.start_auto(delay=2.5)
            run_gui(server)
            return

    server.stop()
    if not args.no_usb:
        adb_bridge.teardown_reverse(port)


if __name__ == "__main__":
    main()
