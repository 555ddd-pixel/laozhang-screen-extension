# -*- coding: utf-8 -*-
"""针对打包后的 dist/老张的屏幕拓展工具.exe (v1.5.5) 的端到端验收：
自动帧率 / hello 上限联动 / UDP 发现 / mDNS 发布 / 扩展模式接口 / 固定帧率回退。
运行: python tests/exe_110_test.py
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

import aiohttp
from aiohttp import web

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
        check("exe /status 可访问且版本 1.5.5", st.get("version") == "1.5.5", f"version={st.get('version')} port={st.get('port')}")
        check("自动帧率默认开启 (fps=0)", st.get("stats", {}).get("auto_fps") is True,
              f"target={st.get('stats', {}).get('target_fps')} hz={st.get('displayHz')}")
        check("已上报屏幕刷新率", int(st.get("displayHz") or 0) >= 30, f"displayHz={st.get('displayHz')}")
        check("发现服务默认开启", (st.get("discovery") or {}).get("enabled") is True, str(st.get("discovery")))

        # UDP
        ann = udp_discover()
        check("UDP 9472 discover → announce", bool(ann) and ann.get("port") == PORT and ann.get("ver") == "1.5.5",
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

        # 自动更新接口（默认开启）
        upd = st.get("update") or {}
        check("status.update 字段齐全且当前版本 1.5.5",
              upd.get("current") == "1.5.5" and upd.get("canAutoUpdate") is True
              and upd.get("state") in ("idle", "checking", "uptodate", "available", "error")
              and isinstance(upd.get("auto"), bool) and isinstance(upd.get("progress"), dict),
              f"state={upd.get('state')} auto={upd.get('auto')} current={upd.get('current')}")
        async with sess.get(base + "/api/update") as r:
            uget = await r.json()
        check("GET /api/update 可访问", r.status == 200 and uget.get("current") == "1.5.5", f"status={r.status}")
        async with sess.post(base + "/api/update", json={"auto": False}) as r:
            uoff = await r.json()
        check("POST /api/update 关闭自动更新", r.status == 200 and uoff.get("ok") is True and uoff.get("auto") is False,
              f"auto={uoff.get('auto')}")
        async with sess.post(base + "/api/update", json={}) as r:
            ubad = r.status
        check("POST /api/update 缺少 auto 返回 400", ubad == 400, f"status={ubad}")
        async with sess.post(base + "/api/update", json={"auto": True}) as r:
            uon = await r.json()
        check("POST /api/update 重新开启自动更新", r.status == 200 and uon.get("auto") is True, f"auto={uon.get('auto')}")
        async with sess.get(base + "/panel") as r:
            panel_html = await r.text()
        async with sess.get(base + "/static/panel.js") as r:
            panel_js = await r.text()
        check("控制台含版本更新页与脚本逻辑", 'id="view-update"' in panel_html and 'id="btn-upd-check"' in panel_html
              and "renderUpdate" in panel_js and "/api/update/apply" in panel_js, f"html={len(panel_html)} js={len(panel_js)}")

        # 面板/页面仍可访问
        for path in ("/", "/panel", "/qr.png", "/bg", "/static/bg.js"):
            async with sess.get(base + path) as r:
                await r.read()
                check(f"GET {path} 200", r.status == 200, f"status={r.status}")


class ManifestServer:
    """本地 mock 更新清单服务（后台线程跑 aiohttp）。"""

    def __init__(self, port: int):
        self.port = port
        self.manifest: dict = {}
        self.loop = None
        self.runner = None
        self.ready = threading.Event()

    def start(self):
        def run():
            self.loop = asyncio.new_event_loop()
            asyncio.set_event_loop(self.loop)
            app = web.Application()

            async def get_manifest(request):
                return web.Response(
                    text=json.dumps(self.manifest, ensure_ascii=False),
                    content_type="application/json", charset="utf-8")

            async def not_found(request):
                return web.Response(status=404, text="not found")

            app.router.add_get("/update.json", get_manifest)
            app.router.add_get("/missing.exe", not_found)

            async def boot():
                self.runner = web.AppRunner(app)
                await self.runner.setup()
                site = web.TCPSite(self.runner, "127.0.0.1", self.port)
                await site.start()
                self.ready.set()

            self.loop.run_until_complete(boot())
            self.loop.run_forever()

        threading.Thread(target=run, daemon=True, name="mock-manifest").start()
        self.ready.wait(5)

    def stop(self):
        if self.loop is not None:
            if self.runner is not None:
                fut = asyncio.run_coroutine_threadsafe(self.runner.cleanup(), self.loop)
                try:
                    fut.result(timeout=3)
                except Exception:
                    pass
            self.loop.call_soon_threadsafe(self.loop.stop)


def run_update_phase():
    """第二阶段：--no-update 启动 exe + 本地清单 mock，验证老版本检测与自动更新失败降级（不会替换真实 exe）。"""
    print("\n---- 自动更新链路（本地清单 mock，--no-update 启动） ----", flush=True)
    port, mport, token = 9493, 9494, "UPD01"
    ms = ManifestServer(mport)
    ms.manifest = {"version": "1.5.5", "notes": "初始", "exe": {
        "url": f"http://127.0.0.1:{mport}/missing.exe", "sha256": "00" * 32, "size": 10}}
    ms.start()
    exe_path = EXE
    exe_sha_before = hashlib.sha256(exe_path.read_bytes()).hexdigest()
    log_path = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "SecondScreen" / "app.log"
    log_size = log_path.stat().st_size if log_path.exists() else 0
    env = dict(os.environ)
    env["SS_UPDATE_URL"] = f"http://127.0.0.1:{mport}/update.json"
    base = f"http://127.0.0.1:{port}"
    proc = subprocess.Popen([str(EXE), "--port", str(port), "--token", token, "--no-usb", "--no-update"], env=env)
    try:
        if not wait_port(port, 30):
            check("更新验收 exe 启动就绪", False, "30s 未就绪")
            return
        time.sleep(0.6)

        async def flow():
            async with aiohttp.ClientSession() as sess:
                async with sess.get(base + "/api/update") as r:
                    u = await r.json()
                check("--no-update 启动：auto=False 且状态 idle",
                      r.status == 200 and u.get("auto") is False and u.get("state") == "idle",
                      f"auto={u.get('auto')} state={u.get('state')}")

                # 清单 1.5.5 == 当前版本 → 已是最新
                async with sess.post(base + "/api/update/check") as r:
                    c1 = await r.json()
                check("检查更新：同版本 → uptodate", r.status == 200 and c1.get("ok") is True
                      and c1.get("state") == "uptodate" and c1.get("available") is False and c1.get("latest") == "1.5.5",
                      f"state={c1.get('state')} latest={c1.get('latest')}")
                async with sess.post(base + "/api/update/apply") as r:
                    a1 = await r.json()
                check("已是最新时立即更新 → 400 且提示无需更新",
                      r.status == 400 and a1.get("ok") is False and "无需更新" in (a1.get("error") or ""),
                      f"status={r.status} error={a1.get('error')}")

                # 清单 1.5.6 > 当前版本 → 发现新版
                ms.manifest = {"version": "1.5.6", "notes": "自动更新验收测试", "published": "2026-12-22",
                               "exe": {"url": f"http://127.0.0.1:{mport}/missing.exe", "sha256": "00" * 32, "size": 123},
                               "apk": {"url": f"http://127.0.0.1:{mport}/a.apk", "sha256": "11" * 32, "size": 1}}
                async with sess.post(base + "/api/update/check") as r:
                    c2 = await r.json()
                check("检查更新：1.5.6 > 1.5.5 → available",
                      r.status == 200 and c2.get("ok") is True and c2.get("state") == "available"
                      and c2.get("available") is True and c2.get("latest") == "1.5.6" and c2.get("notes") == "自动更新验收测试"
                      and c2.get("exeUrl") == f"http://127.0.0.1:{mport}/missing.exe" and c2.get("size") == 123,
                      f"state={c2.get('state')} latest={c2.get('latest')} msg={c2.get('message')}")
                async with sess.get(base + "/status") as r:
                    st = await r.json()
                su = st.get("update") or {}
                check("/status.update 暴露新版本提示", su.get("available") is True and su.get("latest") == "1.5.6"
                      and "新版本" in (su.get("message") or ""), str(su.get("message")))

                # 立即更新：下载地址 404 → 后台线程失败进入 error，不替换 exe
                async with sess.post(base + "/api/update/apply") as r:
                    a2 = await r.json()
                check("立即更新已开始下载", r.status == 200 and a2.get("ok") is True
                      and a2.get("state") in ("downloading", "applying", "restarting", "error"),
                      f"status={r.status} state={a2.get('state')}")
                t0 = time.time()
                last = {}
                while time.time() - t0 < 12:
                    async with sess.get(base + "/api/update") as r:
                        last = await r.json()
                    if last.get("state") == "error":
                        break
                    await asyncio.sleep(0.15)
                check("下载失败 → 状态 error 且保留失败原因", last.get("state") == "error"
                      and "404" in (last.get("error") or ""), f"state={last.get('state')} error={last.get('error')}")

        asyncio.run(flow())
    finally:
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], capture_output=True)
        time.sleep(1.0)
        try:
            proc.wait(timeout=5)
        except Exception:
            pass
        ms.stop()

    exe_sha_after = hashlib.sha256(EXE.read_bytes()).hexdigest()
    check("更新失败后原 exe 未被改动", exe_sha_before == exe_sha_after, f"{exe_sha_before[:12]} → {exe_sha_after[:12]}")
    upd_dir = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "SecondScreen" / "update"
    leftover = [p.name for p in upd_dir.glob("app-1.5.6.exe*")] if upd_dir.is_dir() else []
    check("更新失败后无残留新版文件", not leftover, str(leftover))
    if log_path.exists():
        data = log_path.read_bytes()[log_size:].decode("utf-8", "replace")
        check("日志包含自动更新记录", "[更新] 发现新版本 v1.5.6" in data and "自动更新失败" in data,
              " | ".join(ln for ln in data.splitlines() if "[更新]" in ln)[:300])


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

    run_update_phase()

    passed = sum(1 for _, ok in results if ok)
    print(f"\n===== exe 1.5.5 验收: {passed}/{len(results)} 通过 =====")
    if passed != len(results):
        sys.exit(2)


if __name__ == "__main__":
    main()
