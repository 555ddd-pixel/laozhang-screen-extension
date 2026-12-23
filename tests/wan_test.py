# -*- coding: utf-8 -*-
"""
外网远程访问（WAN）测试：
  A. 纯函数：UPnP IGD 描述解析 / 外部 IP / UPnP 错误码解析
  B. WanManager + 假 cloudflared：开启隧道 → 获得地址 → 关闭后进程被杀
  C. 真实 server.py + 假 cloudflared：
     - 未开启时 /status 等本机免口令可用
     - 开启后敏感接口强制口令（无口令 403、带 X-SS-Token / ?token= 通过）
     - 页面 /、/bg、/static 公开；WS 仍需口令
     - /qr.png?remote=1 生成远程二维码
     - 非法 mode 返回 400；关闭后无需口令且假进程退出
运行: python tests/wan_test.py
"""
from __future__ import annotations

import asyncio
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PC = ROOT / "pc"
sys.path.insert(0, str(PC))

import aiohttp  # noqa: E402

from core import wan  # noqa: E402

PORT = 9486
TOKEN = "WANTST"
results: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: str = ""):
    results.append((name, bool(ok), detail))
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}" + (f"  -> {detail}" if detail else ""))


def wait_port(port: int, timeout: float = 15) -> bool:
    import socket
    t0 = time.time()
    while time.time() - t0 < timeout:
        try:
            with socket.create_connection(("127.0.0.1", port), 0.4):
                return True
        except OSError:
            time.sleep(0.15)
    return False


def pid_alive(pid: int) -> bool:
    if not pid:
        return False
    out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH"], capture_output=True,
                         text=True, errors="replace").stdout
    return str(pid) in out


FAKE_CF = r'''
import os, sys, time
try:
    with open(os.environ["FAKE_PID_FILE"], "w") as f:
        f.write(str(os.getpid()))
except Exception:
    pass
sys.stdout.write("INF Thank you for trying Cloudflare Tunnel.\n")
sys.stdout.write("INF |  https://wan-fake-123.trycloudflare.com  |\n")
sys.stdout.flush()
time.sleep(300)
'''


def make_fake_cf(tmp: Path) -> str:
    script = tmp / "fake_cf.py"
    script.write_text(FAKE_CF, encoding="utf-8")
    exe = sys.executable.replace("\\", "/")
    return f'"{exe}" "{script.as_posix()}"'


def test_pure():
    print("---- A. UPnP 解析 ----")
    desc = b"""<?xml version="1.0"?>
<root xmlns="urn:schemas-upnp-org:device-1-0">
  <device><serviceList>
    <service><serviceType>urn:schemas-upnp-org:service:Layer3Forwarding:1</serviceType><controlURL>/ctl/L3F</controlURL></service>
    <service><serviceType>urn:schemas-upnp-org:service:WANPPPConnection:1</serviceType><controlURL>/ctl/PPP</controlURL></service>
    <service><serviceType>urn:schemas-upnp-org:service:WANIPConnection:2</serviceType><controlURL>/ctl/IP</controlURL></service>
  </serviceList></device>
</root>"""
    svcs = wan.parse_igd_services(desc, "http://192.168.1.1:5000/desc.xml")
    check("IGD 描述解析出 WANIPConnection 优先", len(svcs) == 2 and svcs[0][0].endswith("/ctl/IP")
          and "WANIPConnection:2" in svcs[0][1], str(svcs))

    ext = b"""<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/"><s:Body>
      <u:GetExternalIPAddressResponse xmlns:u="urn:schemas-upnp-org:service:WANIPConnection:2">
      <NewExternalIPAddress>203.0.113.7</NewExternalIPAddress></u:GetExternalIPAddressResponse></s:Body></s:Envelope>"""
    check("解析公网 IP", wan.parse_external_ip(ext) == "203.0.113.7", wan.parse_external_ip(ext))

    err = b"""<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/"><s:Body><s:Fault>
      <detail><UPnPError xmlns="urn:schemas-upnp-org:control-1-0"><errorCode>718</errorCode>
      <errorDescription>ConflictInMappingEntry</errorDescription></UPnPError></detail></s:Fault></s:Body></s:Envelope>"""
    code, desc_txt = wan.parse_upnp_error(err)
    check("解析 UPnP 错误码 718", code == 718 and "Conflict" in desc_txt, f"{code} {desc_txt}")
    check("公网/内网 IP 判断", wan.looks_public("8.8.8.8") and not wan.looks_public("192.168.1.5")
          and not wan.looks_public("100.64.1.2"))


def test_manager_unit(tmp: Path):
    print("---- B. WanManager + 假 cloudflared ----")
    pid_file = tmp / "cf.pid"
    os.environ["SS_CLOUDFLARED"] = make_fake_cf(tmp)
    os.environ["FAKE_PID_FILE"] = str(pid_file)
    os.environ["SS_WAN_NO_DOWNLOAD"] = "1"
    active_log: list[bool] = []
    mgr = wan.WanManager(18999, TOKEN, lambda: "192.168.1.50",
                         log=lambda m: None, on_active=lambda a: active_log.append(a))
    mgr.configure(True, "cloudflare")
    t0 = time.time()
    while time.time() - t0 < 12:
        st = mgr.status()
        if st["active"] or (not st["busy"]):
            break
        time.sleep(0.15)
    st = mgr.status()
    check("cloudflared 隧道建立并得到地址", st["active"] and st["kind"] == "cloudflare"
          and st["url"] == f"https://wan-fake-123.trycloudflare.com/?token={TOKEN}",
          f"url={st['url']} msg={st['message']} err={st['error']}")
    check("on_active 回调为 True", active_log and active_log[-1] is True, str(active_log))
    pid = int(pid_file.read_text()) if pid_file.exists() else 0
    check("假 cloudflared 进程在运行", pid > 0 and pid_alive(pid), f"pid={pid}")
    mgr.configure(False)
    t0 = time.time()
    while time.time() - t0 < 6:
        st = mgr.status()
        if not st["busy"] and not st["active"]:
            break
        time.sleep(0.15)
    time.sleep(0.4)
    check("关闭后 active=False 且回调 False", not st["active"] and active_log[-1] is False
          and not st["enabled"], str(st))
    check("关闭后假进程已被终止", not pid_alive(pid), f"pid={pid}")
    mgr.stop()


async def test_server(tmp: Path):
    print("---- C. server.py 集成（隧道 + 口令校验） ----")
    pid_file = tmp / "cf2.pid"
    env = dict(os.environ)
    env["SS_CLOUDFLARED"] = make_fake_cf(tmp)
    env["FAKE_PID_FILE"] = str(pid_file)
    env["SS_WAN_NO_DOWNLOAD"] = "1"
    proc = subprocess.Popen(
        [sys.executable, str(PC / "server.py"), "--no-gui", "--no-usb", "--no-discovery",
         "--port", str(PORT), "--token", TOKEN],
        cwd=str(PC), env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    try:
        if not wait_port(PORT, 20):
            check("server.py 启动", False, "端口未就绪")
            return
        base = f"http://127.0.0.1:{PORT}"
        async with aiohttp.ClientSession() as sess:
            async with sess.get(base + "/status") as r:
                st0 = await r.json()
            check("初始：remote 未开启且本机免口令", r.status == 200 and st0.get("remote", {}).get("active") is False
                  and st0.get("remote", {}).get("enabled") is False and st0.get("tokenRequired") is False,
                  f"remote={st0.get('remote')}")
            check("/status 含版本 1.5.5", st0.get("version") == "1.5.5", str(st0.get("version")))

            async with sess.post(base + "/api/remote", json={"enabled": True, "mode": "cloudflare"}) as r:
                up = await r.json()
            check("POST /api/remote 开启（返回 busy）", up.get("ok") is True and up.get("enabled") is True, str(up)[:160])

            st = None
            t0 = time.time()
            while time.time() - t0 < 15:
                async with sess.get(base + "/status", headers={"X-SS-Token": TOKEN}) as r:
                    if r.status == 200:
                        st = await r.json()
                        rem = st.get("remote", {})
                        if rem.get("active") or (not rem.get("busy")):
                            break
                await asyncio.sleep(0.25)
            rem = (st or {}).get("remote", {})
            check("远程访问已激活并返回隧道地址", bool(rem.get("active")) and rem.get("kind") == "cloudflare"
                  and rem.get("url") == f"https://wan-fake-123.trycloudflare.com/?token={TOKEN}",
                  f"{rem.get('url')} err={rem.get('error')}")
            check("status.tokenRequired=True", (st or {}).get("tokenRequired") is True, str((st or {}).get("tokenRequired")))
            pid = int(pid_file.read_text()) if pid_file.exists() else 0

            # 鉴权矩阵
            async with sess.get(base + "/status") as r:
                s_none = r.status
            async with sess.get(base + "/status", headers={"X-SS-Token": TOKEN}) as r:
                s_hdr = r.status
            async with sess.get(base + f"/status?token={TOKEN}") as r:
                s_q = r.status
            check("/status 无口令 403，带口令 200", s_none == 403 and s_hdr == 200 and s_q == 200,
                  f"none={s_none} hdr={s_hdr} query={s_q}")
            async with sess.get(base + "/") as r:
                s_idx = r.status
            async with sess.get(base + "/bg") as r:
                s_bg = r.status
            async with sess.get(base + "/static/app.js") as r:
                s_js = r.status
            async with sess.get(base + "/panel") as r:
                s_panel_no = r.status
            async with sess.get(base + f"/panel?token={TOKEN}") as r:
                s_panel_ok = r.status
            check("公开路径 /、/bg、/static 仍 200；/panel 需口令", s_idx == 200 and s_bg == 200 and s_js == 200
                  and s_panel_no == 403 and s_panel_ok == 200,
                  f"/={s_idx} bg={s_bg} js={s_js} panel={s_panel_no}/{s_panel_ok}")
            async with sess.post(base + "/api/settings", json={"quality": 70}) as r:
                s_api_no = r.status
            async with sess.post(base + "/api/settings", json={"quality": 70},
                                 headers={"X-SS-Token": TOKEN}) as r:
                s_api_ok = r.status
            check("/api/settings 无口令 403，带口令 200", s_api_no == 403 and s_api_ok == 200,
                  f"none={s_api_no} ok={s_api_ok}")
            async with sess.get(base + f"/qr.png?remote=1&token={TOKEN}") as r:
                qr_ok = r.status == 200 and r.headers.get("Content-Type", "").startswith("image/png")
                qr_len = len(await r.read())
            async with sess.get(base + "/qr.png?remote=1") as r:
                qr_no = r.status
            check("远程二维码需口令且可生成", qr_ok and qr_len > 500 and qr_no == 403,
                  f"ok={qr_ok} bytes={qr_len} none={qr_no}")

            # WS：无口令被拒，带口令可收发 meta
            ws_no = 0
            try:
                async with sess.ws_connect(f"ws://127.0.0.1:{PORT}/ws?token=BADBAD") as ws:
                    await ws.receive(timeout=1)
            except aiohttp.WSServerHandshakeError as e:
                ws_no = e.status
            ws_meta = None
            async with sess.ws_connect(f"ws://127.0.0.1:{PORT}/ws?token={TOKEN}") as ws:
                m = await ws.receive(timeout=3)
                if m.type == aiohttp.WSMsgType.TEXT:
                    d = json.loads(m.data)
                    if d.get("t") == "meta":
                        ws_meta = d
            check("WS 错口令 403；正确口令收到 meta（经隧道同样可用）", ws_no == 403 and bool(ws_meta)
                  and ws_meta.get("w", 0) > 0, f"bad={ws_no} meta={ws_meta}")

            async with sess.post(base + "/api/remote", json={"enabled": True, "mode": "bogus"},
                                 headers={"X-SS-Token": TOKEN}) as r:
                bad_mode = r.status
            check("非法 mode 返回 400", bad_mode == 400, f"status={bad_mode}")

            async with sess.post(base + "/api/remote", json={"enabled": False},
                                 headers={"X-SS-Token": TOKEN}) as r:
                off = await r.json()
            t0 = time.time()
            while time.time() - t0 < 6:
                async with sess.get(base + "/status") as r:
                    if r.status == 200:
                        st_end = await r.json()
                        if not st_end.get("remote", {}).get("busy"):
                            break
                await asyncio.sleep(0.2)
            check("关闭后恢复免口令且 remote inactive", r.status == 200
                  and st_end.get("remote", {}).get("active") is False
                  and st_end.get("remote", {}).get("enabled") is False
                  and st_end.get("tokenRequired") is False, str(st_end.get("remote")))
            await asyncio.sleep(0.5)
            check("关闭后假 cloudflared 进程已退出", pid > 0 and not pid_alive(pid), f"pid={pid}")
    finally:
        try:
            proc.terminate()
            proc.wait(timeout=5)
        except Exception:
            proc.kill()
        # 清理假进程
        try:
            p = int(pid_file.read_text())
            if pid_alive(p):
                subprocess.run(["taskkill", "/F", "/PID", str(p)], capture_output=True)
        except Exception:
            pass


def main():
    tmp = Path(tempfile.mkdtemp(prefix="wan_test_"))
    try:
        os.environ["SS_WAN_NO_DOWNLOAD"] = "1"
        test_pure()
        test_manager_unit(tmp)
        asyncio.run(test_server(tmp))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    passed = sum(1 for _, ok, _ in results if ok)
    print(f"\n===== 远程访问测试: {passed}/{len(results)} 通过 =====")
    if passed != len(results):
        sys.exit(2)


if __name__ == "__main__":
    main()
