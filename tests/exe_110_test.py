# -*- coding: utf-8 -*-
"""针对打包后的 dist/老张的屏幕拓展工具.exe (v1.5.3) 的端到端验收：
自动帧率 / hello 上限联动 / UDP 发现 / mDNS 发布 / 扩展模式接口 / 固定帧率回退。
运行: python tests/exe_110_test.py
"""
from __future__ import annotations

import asyncio
import json
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

import aiohttp

ROOT = Path(__file__).resolve().parent.parent
EXE = ROOT / "dist" / "老张的屏幕拓展工具.exe"
PORT = 9491
TOKEN = "EXE110"

results = []


def check(name, ok, detail=""):
    results.append((name, ok))
    print(("  [PASS] " if ok else "  [FAIL] ") + name + (f"  -> {detail}" if detail else ""), flush=True)


def wait_port(port, timeout=25):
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
            time.sleep(0.2)
    return False


def udp_discover(timeout=2.5):
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
    if hasattr(socket, "SIO_UDP_CONNRESET"):
        try:
            s.ioctl(socket.SIO_UDP_CONNRESET, False)
        except OSError:
            pass
    s.settimeout(0.5)
    try:
        s.sendto(json.dumps({"app": "second-screen", "t": "discover"}).encode(), ("255.255.255.255", 9472))
        s.sendto(json.dumps({"app": "second-screen", "t": "discover"}).encode(), ("127.0.0.1", 9472))
        t0 = time.time()
        while time.time() - t0 < timeout:
            try:
                data, addr = s.recvfrom(4096)
            except socket.timeout:
                continue
            except ConnectionResetError:
                continue
            msg = json.loads(data.decode("utf-8", "replace"))
            if msg.get("t") == "announce" and msg.get("port") == PORT:
                return msg
    finally:
        s.close()
    return None


def mdns_browse(timeout=8.0):
    from zeroconf import ServiceBrowser, Zeroconf

    found = []

    class L:
        def add_service(self, zc, type_, name):
            info = zc.get_service_info(type_, name)
            if info:
                props = {k.decode(): (v.decode() if v else "") for k, v in info.properties.items()}
                if props.get("port") == str(PORT):
                    found.append((name, info.port, props, info.parsed_addresses()))

        def update_service(self, *a):
            pass

        def remove_service(self, *a):
            pass

    zc = Zeroconf()
    ServiceBrowser(zc, "_secondscreen._tcp.local.", L())
    t0 = time.time()
    while time.time() - t0 < timeout and not found:
        time.sleep(0.2)
    zc.close()
    return found[0] if found else None


async def run_checks():
    base = f"http://127.0.0.1:{PORT}"
    async with aiohttp.ClientSession() as sess:
        async with sess.get(base + "/status") as r:
            st = await r.json()
        check("exe /status 可访问且版本 1.5.3", st.get("version") == "1.5.3", f"version={st.get('version')} port={st.get('port')}")
        check("自动帧率默认开启 (fps=0)", st.get("stats", {}).get("auto_fps") is True,
              f"target={st.get('stats', {}).get('target_fps')} hz={st.get('displayHz')}")
        check("已上报屏幕刷新率", int(st.get("displayHz") or 0) >= 30, f"displayHz={st.get('displayHz')}")
        check("发现服务默认开启", (st.get("discovery") or {}).get("enabled") is True, str(st.get("discovery")))

        # UDP
        ann = udp_discover()
        check("UDP 9472 discover → announce", bool(ann) and ann.get("port") == PORT and ann.get("ver") == "1.5.3",
              json.dumps(ann, ensure_ascii=False) if ann else "无应答")
        if ann:
            check("announce 携带 ips / token / name", bool(ann.get("ips")) and bool(ann.get("token")) and bool(ann.get("name")),
                  f"ips={ann.get('ips')} token={ann.get('token')} name={ann.get('name')} pair={ann.get('pair')}")

        # mDNS（zeroconf 被打进 exe 才能被浏览到）
        md = await asyncio.to_thread(mdns_browse)
        check("mDNS _secondscreen._tcp 已发布", md is not None,
              f"{md[0]} -> {md[3]}:{md[1]} txt={md[2]}" if md else "未发现（可能 zeroconf 未打进 exe）")

        # hello 上限联动
        hz = int(st.get("displayHz") or 60)
        async with sess.ws_connect(base.replace("http", "ws") + f"/ws?token={TOKEN}") as ws:
            meta = None
            t0 = time.time()
            while time.time() - t0 < 2:
                m = await ws.receive(timeout=2)
                if m.type == aiohttp.WSMsgType.TEXT:
                    d = json.loads(m.data)
                    if d.get("t") == "meta":
                        meta = d
                        break
            check("exe WS 收到 meta", bool(meta) and meta.get("w", 0) > 0, str(meta))
            await ws.send_str(json.dumps({"t": "hello", "maxFps": 60, "device": "Pad60"}))
            got = None
            t0 = time.time()
            while time.time() - t0 < 2:
                m = await ws.receive(timeout=2)
                if m.type == aiohttp.WSMsgType.TEXT:
                    d = json.loads(m.data)
                    if d.get("t") == "hello":
                        got = d
                        break
            check("hello(maxFps=60) → 目标 60", bool(got) and got.get("fps") == 60 and got.get("displayHz") == hz, str(got))
            async with sess.get(base + "/status") as r:
                st2 = await r.json()
            check("status: clientCap=60 且 target=60", st2.get("clientCap") == 60 and st2.get("stats", {}).get("target_fps") == 60.0,
                  f"clientCap={st2.get('clientCap')} target={st2.get('stats', {}).get('target_fps')} clientsInfo={st2.get('clientsInfo')}")
            await ws.send_str(json.dumps({"t": "hello", "maxFps": 144, "device": "Pad144"}))
            exp = min(hz, 144)
            t0 = time.time()
            while time.time() - t0 < 2:
                m = await ws.receive(timeout=2)
                if m.type == aiohttp.WSMsgType.TEXT:
                    d = json.loads(m.data)
                    if d.get("t") == "hello":
                        got = d
                        break
            check(f"hello(maxFps=144) → min(屏幕{hz},144)={exp}", bool(got) and got.get("fps") == exp, str(got))
        await asyncio.sleep(0.5)
        async with sess.get(base + "/status") as r:
            st3 = await r.json()
        check("断开后回落到屏幕刷新率", st3.get("clientCap") == 0 and st3.get("stats", {}).get("target_fps") == float(hz),
              f"clientCap={st3.get('clientCap')} target={st3.get('stats', {}).get('target_fps')}")

        # 固定帧率 & 回自动
        async with sess.post(base + "/api/settings", json={"fps": 36}) as r:
            ok = r.status == 200
        await asyncio.sleep(1.6)
        async with sess.get(base + "/status") as r:
            st4 = await r.json()
        check("固定 36fps 生效", ok and st4.get("stats", {}).get("auto_fps") is False
              and abs(st4.get("stats", {}).get("target_fps", 0) - 36) < 0.01
              and st4.get("params", {}).get("fps") == 36,
              f"target={st4.get('stats', {}).get('target_fps')} params.fps={st4.get('params', {}).get('fps')}")
        async with sess.post(base + "/api/settings", json={"fps": 0}) as r:
            ok = r.status == 200
        async with sess.get(base + "/status") as r:
            st5 = await r.json()
        check("改回自动帧率", ok and st5.get("stats", {}).get("auto_fps") is True
              and st5.get("stats", {}).get("target_fps") == float(hz),
              f"target={st5.get('stats', {}).get('target_fps')}")

        # 发现开关
        async with sess.post(base + "/api/settings", json={"discovery": False}) as r:
            ok = r.status == 200
        await asyncio.sleep(0.4)
        ann_off = udp_discover(1.2)
        check("关闭发现后 UDP 无应答", ok and ann_off is None, str(ann_off))
        await sess.post(base + "/api/settings", json={"discovery": True})
        await asyncio.sleep(0.6)
        ann_on = udp_discover(2.0)
        check("重新开启发现后恢复应答", bool(ann_on), json.dumps(ann_on, ensure_ascii=False) if ann_on else "无")

        # 扩展模式接口参数校验
        async with sess.post(base + "/api/display-mode", json={"mode": "bogus"}) as r:
            bad = r.status
        check("/api/display-mode 非法参数返回 400", bad == 400, f"status={bad}")

        # 远程访问（外网）：默认未开启、状态字段齐全、非法 mode 400（不触发真实建链）
        rem = st.get("remote") or {}
        check("status.remote 默认未开启且字段齐全", rem.get("enabled") is False and rem.get("active") is False
              and rem.get("busy") is False and rem.get("mode") == "auto" and st.get("tokenRequired") is False,
              str(rem))
        async with sess.get(base + "/api/remote") as r:
            rem_get = await r.json()
        check("GET /api/remote 可访问", r.status == 200 and "enabled" in rem_get and "active" in rem_get, str(rem_get))
        async with sess.post(base + "/api/remote", json={"enabled": True, "mode": "bogus"}) as r:
            bad_rem = await r.json()
        check("POST /api/remote 非法 mode 返回 400", r.status == 400 and bad_rem.get("ok") is False, str(bad_rem))
        async with sess.post(base + "/api/remote", json={"mode": "auto"}) as r:
            no_enabled = r.status
        check("POST /api/remote 缺少 enabled 返回 400", no_enabled == 400, f"status={no_enabled}")

        # 背景图接口：默认 → 上传 GIF → 自定义生效 → 删除恢复默认 → 非法数据 400
        async with sess.get(base + "/bg") as r:
            head = await r.read()
            ct = r.headers.get("Content-Type", "")
            st_bg = r.status
        check("GET /bg 默认背景返回图片", st_bg == 200 and ct.startswith("image/") and len(head) > 10000,
              f"status={st_bg} ct={ct} bytes={len(head)}")
        check("status.bg 默认未自定义", st.get("bg", {}).get("custom") is False and bool(st.get("bg", {}).get("url")),
              str(st.get("bg")))
        gif = (b"GIF89a\x01\x00\x01\x00\x80\x00\x00\x00\x00\x00\xff\xff\xff"
               b"!\xf9\x04\x01\x00\x00\x00\x00,\x00\x00\x00\x00\x01\x00\x01\x00\x00\x02\x02D\x01\x00;")
        async with sess.post(base + "/api/bg", data=gif) as r:
            ok_up = r.status == 200
        async with sess.get(base + "/status") as r:
            stb = await r.json()
        async with sess.get(base + "/bg") as r:
            body = await r.read()
            ct2 = r.headers.get("Content-Type", "")
        check("POST /api/bg 上传 GIF 生效", ok_up and stb.get("bg", {}).get("custom") is True
              and ct2.startswith("image/gif") and body == gif,
              f"up={ok_up} bg={stb.get('bg')} ct={ct2} bytes={len(body)}")
        async with sess.delete(base + "/api/bg") as r:
            ok_del = r.status == 200
        async with sess.get(base + "/status") as r:
            stb2 = await r.json()
        check("DELETE /api/bg 恢复默认", ok_del and stb2.get("bg", {}).get("custom") is False,
              f"del={ok_del} bg={stb2.get('bg')}")
        async with sess.post(base + "/api/bg", data=b"not an image at all") as r:
            bad_bg = r.status
        check("POST /api/bg 非图片数据返回 400", bad_bg == 400, f"status={bad_bg}")

        # 面板/页面仍可访问
        for path in ("/", "/panel", "/qr.png", "/bg", "/static/bg.js"):
            async with sess.get(base + path) as r:
                await r.read()
                check(f"GET {path} 200", r.status == 200, f"status={r.status}")


def main():
    if not EXE.exists():
        print("缺少 dist/老张的屏幕拓展工具.exe")
        sys.exit(1)
    before = subprocess.run(["tasklist", "/FI", "IMAGENAME eq 老张的屏幕拓展工具.exe", "/NH"],
                            capture_output=True, text=True, errors="replace").stdout
    if "老张的屏幕拓展工具.exe" in before:
        print("已有 老张的屏幕拓展工具.exe 在运行，先关闭再跑测试：", before.strip())
        sys.exit(1)
    log_path = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "SecondScreen" / "app.log"
    log_size = log_path.stat().st_size if log_path.exists() else 0

    proc = subprocess.Popen([str(EXE), "--port", str(PORT), "--token", TOKEN, "--no-usb"])
    try:
        if not wait_port(PORT, 30):
            print("exe 未在 30s 内就绪")
            sys.exit(1)
        time.sleep(0.8)
        asyncio.run(run_checks())
    finally:
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], capture_output=True)
        time.sleep(1.2)
        try:
            proc.wait(timeout=5)
        except Exception:
            pass

    print("\n---- exe 日志（本次启动新增部分） ----")
    if log_path.exists():
        data = log_path.read_bytes()[log_size:].decode("utf-8", "replace")
        tail = [ln for ln in data.splitlines() if ln.strip()][-25:]
        print("\n".join(tail))
        for key in ("自动帧率", "局域网自动发现", "mDNS 已发布", "权限：管理员", "虚拟显示器驱动"):
            check(f"日志包含: {key}", any(key in ln for ln in tail))

    passed = sum(1 for _, ok in results if ok)
    print(f"\n===== exe 1.5.3 验收: {passed}/{len(results)} 通过 =====")
    if passed != len(results):
        sys.exit(2)


if __name__ == "__main__":
    main()
