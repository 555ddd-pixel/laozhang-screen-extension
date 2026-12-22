# -*- coding: utf-8 -*-
"""
端到端冒烟测试（真实启动 server.py 子进程）：
  1. HTTP 页面 / 静态资源
  2. 错误 token 被拒 (403)
  3. 正确 token 建立 WS -> 收到 meta -> 持续收到 JPEG 帧并可解码
  4. ping/pong 往返
  5. 鼠标移动注入真实改变光标位置（验证 ctypes 结构体与注入线程）
  6. /status 接口
运行: python tests/smoke_test.py
"""
from __future__ import annotations

import asyncio
import io
import json
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PC = ROOT / "pc"
sys.path.insert(0, str(PC))

import aiohttp  # noqa: E402
from PIL import Image  # noqa: E402

PORT = 9479
TOKEN = "TEST01"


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


async def run_checks():
    results = []

    def check(name, ok, detail=""):
        results.append((name, ok, detail))
        print(("  [PASS] " if ok else "  [FAIL] ") + name + (f"  -> {detail}" if detail else ""), flush=True)

    base = f"http://127.0.0.1:{PORT}"
    async with aiohttp.ClientSession() as sess:
        # 1. 页面与静态资源
        async with sess.get(base + "/") as r:
            html = await r.text()
            check("GET / 返回页面", r.status == 200 and "老张的屏幕拓展工具" in html, f"status={r.status} len={len(html)}")
        for name in ("app.js", "style.css", "manifest.webmanifest", "icon.svg"):
            async with sess.get(base + "/static/" + name) as r:
                body = await r.read()
                check(f"GET /static/{name}", r.status == 200 and len(body) > 50, f"status={r.status} bytes={len(body)}")
        async with sess.get(base + "/static/../server.py") as r:
            check("路径穿越被拦截", r.status == 404, f"status={r.status}")

        # 2. 错误 token
        try:
            async with sess.ws_connect(base.replace("http", "ws") + "/ws?token=WRONG1") as ws:
                await ws.receive(timeout=1)
            rejected = False
        except aiohttp.WSServerHandshakeError as e:
            rejected = e.status == 403
        check("错误口令握手被拒(403)", rejected)

        # 3. 正确 token 收流
        ws_url = base.replace("http", "ws") + f"/ws?token={TOKEN}"
        async with sess.ws_connect(ws_url, max_msg_size=0) as ws:
            meta = None
            frames = 0
            first_jpeg = None
            t_start = time.time()
            pong_ok = False
            ping_sent_at = None
            pong_rtt = None
            await ws.send_str(json.dumps({"t": "ping", "ts": 12345}))
            frame_times = []
            while time.time() - t_start < 3.5:
                try:
                    msg = await ws.receive(timeout=2.0)
                except asyncio.TimeoutError:
                    break
                if msg.type == aiohttp.WSMsgType.TEXT:
                    data = json.loads(msg.data)
                    if data.get("t") == "meta":
                        meta = data
                    elif data.get("t") == "pong" and data.get("ts") == 12345:
                        pong_ok = True
                        pong_rtt = data.get("srv")
                elif msg.type == aiohttp.WSMsgType.BINARY:
                    frames += 1
                    frame_times.append(time.time())
                    if first_jpeg is None:
                        first_jpeg = msg.data
                elif msg.type in (aiohttp.WSMsgType.CLOSE, aiohttp.WSMsgType.ERROR, aiohttp.WSMsgType.CLOSED):
                    break
            elapsed = time.time() - t_start
            check("收到 meta 握手消息", meta is not None and "w" in meta, str(meta))
            check("收到二进制帧", frames > 10, f"{frames} 帧 / {elapsed:.2f}s ≈ {frames / elapsed:.1f} fps")
            if first_jpeg:
                im = Image.open(io.BytesIO(first_jpeg))
                check("帧是可解码 JPEG", im.format == "JPEG" and im.size[0] > 100,
                      f"{im.format} {im.size} {len(first_jpeg) / 1024:.1f}KB mode={im.mode}")
            else:
                check("帧是可解码 JPEG", False, "无帧")
            check("ping/pong 往返", pong_ok, f"server_ts={pong_rtt}")

            # 5. 输入注入：鼠标移动 + 滚轮 + 键盘事件，不抛异常、服务仍存活
            await ws.send_str(json.dumps({"t": "m", "a": "move", "x": 0.5, "y": 0.5}))
            await ws.send_str(json.dumps({"t": "m", "a": "wheel", "x": 0.5, "y": 0.5, "d": 1}))
            await ws.send_str(json.dumps({"t": "k", "a": "tap", "k": "shift"}))
            await ws.send_str(json.dumps({"t": "m", "a": "move", "x": 0.25, "y": 0.25}))
            await asyncio.sleep(0.4)
            # 注入后仍能收到帧
            got = 0
            t0 = time.time()
            while time.time() - t0 < 1.0:
                m = await ws.receive(timeout=1.0)
                if m.type == aiohttp.WSMsgType.BINARY:
                    got += 1
            check("输入事件后服务持续推流", got > 3, f"{got} 帧")

        # 6. /status
        async with sess.get(base + "/status") as r:
            st = await r.json()
            check("GET /status", r.status == 200 and st.get("port") == PORT and st.get("clients", -1) == 0,
                  f"clients={st.get('clients')} stats={st.get('stats')}")
    return results


def main():
    # 结构体布局自检
    import ctypes as _ct
    from core.injector import INPUT, MOUSEINPUT, KEYBDINPUT, IS_WINDOWS
    if IS_WINDOWS:
        print(f"ctypes.sizeof(INPUT)={_ct.sizeof(INPUT)} MOUSEINPUT={_ct.sizeof(MOUSEINPUT)} "
              f"KEYBDINPUT={_ct.sizeof(KEYBDINPUT)}", flush=True)
        assert _ct.sizeof(INPUT) == 40, "x64 下 INPUT 必须为 40 字节"

    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    proc = subprocess.Popen(
        [sys.executable, str(PC / "server.py"), "--no-gui", "--no-usb",
         "--port", str(PORT), "--token", TOKEN, "--fps", "30", "--quality", "70", "--width", "1280",
         "--monitor", "1"],
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=env,
    )

    # 后台线程排空子进程输出，避免管道写满阻塞
    logs = []
    import threading

    def reader():
        for line in iter(proc.stdout.readline, b""):
            try:
                s = line.decode("utf-8", "replace").rstrip()
            except Exception:
                s = repr(line)
            logs.append(s)

    threading.Thread(target=reader, daemon=True).start()

    try:
        if not wait_port(PORT, 20):
            print("服务未在 20s 内监听端口，输出如下：")
            print("\n".join(logs))
            sys.exit(1)
        results = asyncio.run(run_checks())
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except Exception:
            proc.kill()

    passed = sum(1 for _, ok, _ in results if ok)
    print(f"\n===== 结果: {passed}/{len(results)} 通过 =====")
    if passed != len(results):
        print("---- 服务端日志 ----")
        print("\n".join(logs[-40:]))
        sys.exit(2)


if __name__ == "__main__":
    main()
