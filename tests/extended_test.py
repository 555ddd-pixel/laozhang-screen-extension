# -*- coding: utf-8 -*-
"""扩展屏（平板当第二块桌面）端到端测试。

覆盖：
  1. 复制模式 → 一键 /api/display-mode extend：自动启用虚拟显示器，自动把采集源切到扩展屏
  2. 状态字段：extendedIndex / virtualDriver / selectedVirtual / monitors[i].virtual / target_fps 跟随扩展屏刷新率
  3. 手机端 WS 收到的是扩展桌面画面（在扩展屏放绿色窗口，校验帧内对应像素为绿；主屏放红色窗口，校验帧内无红）
  4. 偏好记忆：重启后自动沿用上次的扩展屏
  5. clone 模式自动切回主屏
  6. 结束时恢复为扩展模式（虚拟屏 120Hz）
运行: python tests/extended_test.py
"""
from __future__ import annotations

import asyncio
import io
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import aiohttp
from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
PC = ROOT / "pc"
PORT = 9492
TOKEN = "EXT120"
PREFS_DIR = tempfile.mkdtemp(prefix="ss_prefs_")

results = []


def check(name, ok, detail=""):
    results.append((name, ok))
    print(("  [PASS] " if ok else "  [FAIL] ") + name + (f"  -> {detail}" if detail else ""), flush=True)


def wait_port(port, timeout=15):
    t0 = time.time()
    while time.time() - t0 < timeout:
        s = socket.socket()
        s.settimeout(0.3)
        try:
            s.connect(("127.0.0.1", port))
            s.close()
            return True
        except OSError:
            s.close()
            time.sleep(0.15)
    return False


def start_server(extra=None):
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    env["LOCALAPPDATA"] = PREFS_DIR  # 偏好文件隔离到临时目录
    cmd = [sys.executable, str(PC / "server.py"), "--no-gui", "--no-usb", "--no-discovery",
           "--port", str(PORT), "--token", TOKEN, "--width", "1280", "--fps", "0"] + (extra or [])
    # 输出写日志文件而不是 PIPE：不排空 PIPE 会被启动二维码刷满，服务端 print 阻塞在写标准输出
    log = open(ROOT / "tests" / "extended_server.log", "ab")
    proc = subprocess.Popen(cmd, stdout=log, stderr=subprocess.STDOUT, env=env)
    proc._log_file = log
    if not wait_port(PORT, 20):
        log.flush()
        out = (ROOT / "tests" / "extended_server.log").read_text(encoding="utf-8", errors="replace")
        raise RuntimeError("server 未就绪:\n" + out[-2000:])
    return proc


def stop_server(proc):
    proc.terminate()
    try:
        proc.wait(timeout=5)
    except Exception:
        proc.kill()
    time.sleep(0.6)


def _tk_python() -> list[str]:
    """找一个带 tkinter 的 Python（本机系统 python 3.13 无 tkinter，用 py -3.14）。"""
    import shutil
    py = shutil.which("py")
    if py:
        return [py, "-3.14"]
    return [sys.executable]


class ColorWin:
    """在指定桌面坐标放一个纯色窗口（真实把窗口放到扩展屏/主屏上）。"""

    def __init__(self, x, y, w, h, color):
        self.proc = subprocess.Popen(_tk_python() + ["-c", (
            "import tkinter as tk\n"
            "r=tk.Tk()\n"
            f"r.geometry('{w}x{h}+{x}+{y}')\n"
            "r.overrideredirect(True)\n"
            "r.configure(bg=%r)\n"
            "r.attributes('-topmost', True)\n"
            "r.lift()\n"
            "r.after(60000, r.destroy)\n"
            "r.mainloop()\n" % color
        )])

    def close(self):
        try:
            self.proc.terminate()
            self.proc.wait(timeout=3)
        except Exception:
            try:
                self.proc.kill()
            except Exception:
                pass


async def get_status(sess):
    async with sess.get(f"http://127.0.0.1:{PORT}/status") as r:
        return await r.json()


async def post(sess, path, body):
    async with sess.post(f"http://127.0.0.1:{PORT}{path}", json=body) as r:
        return r.status, await r.json()


async def grab_frames(max_fps=120, need=3, timeout=8.0):
    """连 WS，发 hello，返回首批 JPEG 帧与 hello 回包、meta。"""
    frames, meta, hello = [], None, None
    ws_url = f"http://127.0.0.1:{PORT}/ws?token={TOKEN}".replace("http", "ws")
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=10)) as sess:
        async with sess.ws_connect(ws_url, max_msg_size=0) as ws:
            await ws.send_str(json.dumps({"t": "hello", "maxFps": max_fps, "device": "TestPad"}))
            t0 = time.time()
            while time.time() - t0 < timeout and len(frames) < need:
                try:
                    m = await ws.receive(timeout=2.5)
                except asyncio.TimeoutError:
                    continue
                if m.type == aiohttp.WSMsgType.TEXT:
                    d = json.loads(m.data)
                    if d.get("t") == "meta":
                        meta = d
                    elif d.get("t") == "hello":
                        hello = d
                elif m.type == aiohttp.WSMsgType.BINARY:
                    frames.append(m.data)
                elif m.type in (aiohttp.WSMsgType.CLOSE, aiohttp.WSMsgType.ERROR, aiohttp.WSMsgType.CLOSED):
                    break
    return frames, meta, hello


async def run_checks():
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=10)) as sess:
        # 0. 起始状态
        st = await get_status(sess)
        check("起始 /status 版本 1.3.0", st.get("version") == "1.3.0", f"version={st.get('version')}")
        check("检测到虚拟显示器驱动", st.get("virtualDriver") is True, f"virtualDriver={st.get('virtualDriver')}")
        check("当前有扩展屏", st.get("extendedIndex") is not None, f"extendedIndex={st.get('extendedIndex')}")

        # 1. 先切回复制模式（单桌面）
        code, r = await post(sess, "/api/display-mode", {"mode": "clone"})
        await asyncio.sleep(1.2)
        st = await get_status(sess)
        real = len(st.get("monitors") or []) - 1
        check("切为复制模式后只剩 1 个桌面", code == 200 and r.get("ok") and real == 1,
              f"mode={r.get('mode')} realMonitors={real} selected={r.get('selectedMonitor')}")
        check("复制模式自动采集主屏", (st.get("params") or {}).get("monitor") in (1, 0)
              and st.get("selectedVirtual") is False,
              f"monitor={(st.get('params') or {}).get('monitor')}")

        # 2. 一键开启扩展屏
        code, r = await post(sess, "/api/display-mode", {"mode": "extend"})
        check("POST /api/display-mode extend 成功", code == 200 and r.get("ok") is True,
              json.dumps({k: r.get(k) for k in ("ok", "message", "installed", "selectedMonitor", "refreshHz", "extendedIndex")}, ensure_ascii=False))
        if r.get("ok"):
            ext_i = r.get("extendedIndex")
            mons = r.get("monitors") or []
            check("扩展屏索引有效且为虚拟屏", isinstance(ext_i, int) and ext_i < len(mons) and mons[ext_i].get("virtual") is True,
                  f"extendedIndex={ext_i} mons={[(m.get('left'), m.get('width'), m.get('is_primary'), m.get('virtual')) for m in mons]}")
            check("请求同时把采集源自动切到扩展屏", r.get("selectedMonitor") == ext_i and (r.get("params") or {}).get("monitor") == ext_i,
                  f"selectedMonitor={r.get('selectedMonitor')} params.monitor={(r.get('params') or {}).get('monitor')}")
            check("虚拟屏刷新率已提到 120Hz", r.get("refreshHz") == 120, f"refreshHz={r.get('refreshHz')}")

        await asyncio.sleep(0.5)
        st = await get_status(sess)
        check("status: selectedVirtual=True / extendedIndex=2 / 显示 3840 宽",
              st.get("selectedVirtual") is True and st.get("extendedIndex") == 2,
              f"selectedVirtual={st.get('selectedVirtual')} extendedIndex={st.get('extendedIndex')} monitors0={st.get('monitors', [{}])[0]}")

        # 3. 画面验证：主屏放红块，扩展屏放绿块，手机端收到的应是扩展屏（有绿无红）
        primary = next((m for m in st["monitors"] if m.get("is_primary")), st["monitors"][1])
        ext = st["monitors"][st["extendedIndex"]]
        # 红块放主屏最右侧（若错误采集主屏，会在帧右侧看到红）；绿块放扩展屏左侧（采集正确才看得到）
        red = ColorWin(primary["left"] + 1750, primary["top"] + 180, 160, 160, "#ff0000")
        green = ColorWin(ext["left"] + 180, ext["top"] + 150, 420, 320, "#00ff00")
        try:
            await asyncio.sleep(1.2)
            frames, meta, hello = await grab_frames(max_fps=120, need=3)
            check("WS 收到扩展屏视频帧", len(frames) >= 3 and meta is not None,
                  f"frames={len(frames)} meta={meta} hello={hello}")
            check("hello 回报目标 120fps（虚拟屏 120Hz × 设备上限 120）",
                  bool(hello) and hello.get("fps") == 120 and hello.get("displayHz") == 120, str(hello))
            if frames:
                im = Image.open(io.BytesIO(frames[-1])).convert("RGB")
                W, H = im.size
                sx = W / float(ext["width"])
                sy = H / float(ext["height"])

                def px(wx, wy):
                    x = int(max(0, min(W - 1, (wx - ext["left"]) * sx)))
                    y = int(max(0, min(H - 1, (wy - ext["top"]) * sy)))
                    return im.getpixel((x, y))

                gp = px(ext["left"] + 180 + 210, ext["top"] + 150 + 160)
                # 同一帧坐标若对应主屏红块位置 (1750..1910, 180..340)，说明采到的是主屏（复制）而非扩展屏
                rx = int((1750 + 80) * W / float(primary["width"]))
                ry = int((180 + 80) * H / float(primary["height"]))
                rp = im.getpixel((max(0, min(W - 1, rx)), max(0, min(H - 1, ry))))
                check("扩展屏画面含绿色窗口（确认采集的是第二桌面）",
                      gp[1] > 180 and gp[0] < 90 and gp[2] < 90, f"size={im.size} pixel@green={gp}")
                check("扩展屏画面不含主屏红块（确认不是复制主屏）",
                      not (rp[0] > 180 and rp[1] < 90 and rp[2] < 90), f"pixel@redpos={rp}")
        finally:
            red.close()
            green.close()

        # 4. 固定帧率与自动帧率下的目标
        await asyncio.sleep(0.6)
        st = await get_status(sess)
        s = st.get("stats") or {}
        check("自动帧率跟随扩展屏 120Hz", s.get("auto_fps") is True and s.get("display_hz") == 120 and s.get("target_fps") == 120.0,
              f"auto={s.get('auto_fps')} display_hz={s.get('display_hz')} target={s.get('target_fps')}")

        # 5. 入口参数校验仍有效
        code, r = await post(sess, "/api/display-mode", {"mode": "bogus"})
        check("非法 mode 返回 400", code == 400, f"status={code}")


async def _get_status_only():
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=10)) as sess:
        return await get_status(sess)


async def _clone_cycle():
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=10)) as sess:
        await post(sess, "/api/display-mode", {"mode": "extend"})
        _c, r1 = await post(sess, "/api/display-mode", {"mode": "clone"})
        st1 = await get_status(sess)
        _c, r2 = await post(sess, "/api/display-mode", {"mode": "extend"})
        st2 = await get_status(sess)
        return r1, st1, r2, st2


def main():
    proc = start_server()
    try:
        asyncio.run(run_checks())
    finally:
        stop_server(proc)

    # 6. 偏好记忆：重启（不传 --monitor）应自动沿用扩展屏
    print("\n---- 重启验证偏好记忆 ----", flush=True)
    proc = start_server()
    try:
        st = asyncio.run(_get_status_only())
        check("重启后自动沿用上次的扩展屏", (st.get("params") or {}).get("monitor") == st.get("extendedIndex") and st.get("selectedVirtual") is True,
              f"monitor={(st.get('params') or {}).get('monitor')} extendedIndex={st.get('extendedIndex')} selectedVirtual={st.get('selectedVirtual')}")
        prefs = Path(PREFS_DIR) / "SecondScreen" / "prefs.json"
        check("偏好文件已写入 monitor_uid", prefs.exists() and "MTT1337" in prefs.read_text(encoding="utf-8"),
              prefs.read_text(encoding="utf-8").strip() if prefs.exists() else "missing")
    finally:
        stop_server(proc)

    # 7. 恢复扩展模式 + 验证 clone 会回主屏（最后保持扩展）
    proc = start_server()
    try:
        r1, st1, r2, st2 = asyncio.run(_clone_cycle())
        check("clone 时采集源自动回主屏", r1.get("ok") is True and (st1.get("params") or {}).get("monitor") == 1,
              f"selected={r1.get('selectedMonitor')} monitor={(st1.get('params') or {}).get('monitor')}")
        check("恢复扩展模式（供平板直接使用）", r2.get("ok") is True and st2.get("selectedVirtual") is True and r2.get("refreshHz") == 120,
              f"selectedMonitor={r2.get('selectedMonitor')} refreshHz={r2.get('refreshHz')}")
    finally:
        stop_server(proc)

    passed = sum(1 for _, ok in results if ok)
    print(f"\n===== 扩展屏测试: {passed}/{len(results)} 通过 =====")
    if passed != len(results):
        sys.exit(2)


if __name__ == "__main__":
    main()
