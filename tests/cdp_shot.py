# -*- coding: utf-8 -*-
"""
用 Edge 无头 + CDP 真实等待渲染，截取页面验证 UI。
不依赖命令行传 URL（新配置目录的同步确认弹窗会吞掉 URL），而是连上后 Page.navigate。

用法：
  python tests/cdp_shot.py <port> <token> <out.png> [width] [height] [page]
  page 默认 "/"（手机端页面），传 "/panel" 截电脑端控制台。
"""
import asyncio
import base64
import json
import os
import subprocess
import sys
import tempfile
import urllib.parse
import urllib.request

import aiohttp

EDGE_CANDIDATES = [
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
]


def find_browser():
    for p in EDGE_CANDIDATES:
        if os.path.exists(p):
            return p
    raise RuntimeError("未找到 Edge/Chrome")


async def main(port: int, token: str, out_png: str, width: int = 844, height: int = 390, page: str = "/"):
    browser = find_browser()
    profile = tempfile.mkdtemp(prefix="cdp_shot_")
    # Git Bash 会把 /panel 这类参数当成路径转换掉，这里统一归一化
    page = "/" + page.strip("/") if page.strip("/") else "/"
    target_url = f"http://127.0.0.1:{port}{page}?token={token}"
    port_cdp = 9333
    proc = subprocess.Popen([
        browser, "--headless=new", "--disable-gpu", "--no-first-run", "--hide-scrollbars",
        "--disable-sync", "--disable-background-networking",
        "--disable-features=msEdgeSyncPromo,EdgeSyncPromo,msEdgeFirstRunExperience,msEdgeOnRamp",
        f"--remote-debugging-port={port_cdp}", f"--user-data-dir={profile}",
        f"--window-size={width},{height}", "about:blank",
    ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        ws_url = None
        for _ in range(80):
            try:
                urllib.request.urlopen(f"http://127.0.0.1:{port_cdp}/json/version", timeout=1).read()
                req = urllib.request.Request(
                    f"http://127.0.0.1:{port_cdp}/json/new?{urllib.parse.quote(target_url, safe='')}",
                    method="PUT")
                target = json.loads(urllib.request.urlopen(req, timeout=5).read())
                ws_url = target.get("webSocketDebuggerUrl")
                if ws_url:
                    break
            except Exception:
                pass
            await asyncio.sleep(0.3)
        if not ws_url:
            print("无法连接 CDP")
            return 1

        async with aiohttp.ClientSession() as sess:
            async with sess.ws_connect(ws_url, max_msg_size=0) as ws:
                mid = 0

                async def call(method, params=None):
                    nonlocal mid
                    mid += 1
                    payload = json.dumps({"id": mid, "method": method, "params": params or {}})
                    if os.environ.get("CDP_DEBUG"):
                        print("  [cdp->]", payload[:200])
                    await ws.send_str(payload)
                    while True:
                        msg = await ws.receive(timeout=25)
                        if msg.type != aiohttp.WSMsgType.TEXT:
                            continue
                        d = json.loads(msg.data)
                        if os.environ.get("CDP_DEBUG"):
                            print("  [cdp]", str(d)[:180])
                        if d.get("id") == mid:
                            return d

                await call("Page.enable")
                await call("Runtime.enable")
                # 新标签页有时停在 about:blank（启动 URL 被 Edge 引导页吞掉），显式导航一次
                nav = await call("Page.navigate", {"url": target_url})
                if os.environ.get("CDP_DEBUG"):
                    print("  [nav]", str(nav)[:200])

                # 等页面加载完成
                want = f"127.0.0.1:{port}{page}"
                for _ in range(50):
                    loc = await call("Runtime.evaluate", {
                        "expression": "location.href + '|' + document.readyState", "returnByValue": True})
                    val = str(loc.get("result", {}).get("result", {}).get("value", ""))
                    href, _, ready = val.partition("|")
                    if want in href and ready in ("interactive", "complete"):
                        break
                    await asyncio.sleep(0.2)

                await asyncio.sleep(3.5)   # 真实时间等帧流稳定

                js = """
                    (() => {
                      const c = document.querySelector('#screen');
                      if (!c) {
                        const t = (s) => (document.querySelector(s) || {}).textContent;
                        const q = document.querySelector('#qr');
                        return JSON.stringify({
                          page: 'panel', href: location.href, title: document.title,
                          bodyLen: document.body ? document.body.innerHTML.length : -1,
                          clients: t('#st-clients'), fps: t('#st-fps'),
                          res: t('#st-res'), enc: t('#st-enc'), backend: t('#st-backend'),
                          wifiUrl: t('#wifi-url'), qrLoaded: q ? q.naturalWidth : -1,
                          usbMsg: t('#usb-msg'), usbClass: (document.querySelector('#usb-msg') || {}).className,
                          ipOptions: (document.querySelector('#ip-sel') || {options: []}).options.length,
                          monOptions: (document.querySelector('#mon-sel') || {options: []}).options.length
                        });
                      }
                      const hud = (document.querySelector('#hud-text') || {}).textContent || '';
                      const fps = (document.querySelector('#hud-fps') || {}).textContent || '';
                      const rtt = (document.querySelector('#hud-rtt') || {}).textContent || '';
                      let nonBlack = -1;
                      try {
                        const g = c.getContext('2d');
                        const d = g.getImageData(0, 0, c.width, c.height).data;
                        let n = 0, step = 4 * 37;
                        for (let i = 0; i < d.length; i += step) { if (d[i] + d[i+1] + d[i+2] > 30) n++; }
                        nonBlack = Math.round(n / (d.length / step) * 1000) / 1000;
                      } catch (e) { nonBlack = -2; }
                      return JSON.stringify({hud, fps, rtt, cw: c.width, ch: c.height,
                        cssW: c.style.width, cssH: c.style.height, nonBlack,
                        overlayHidden: document.querySelector('#overlay').classList.contains('hidden'),
                        toolbarVisible: !document.querySelector('#toolbar').classList.contains('hidden')});
                    })()
                """
                ev = await call("Runtime.evaluate", {"expression": js, "returnByValue": True})
                res = ev.get("result", {}).get("result", {})
                print("页面状态:", res.get("value", json.dumps(ev, ensure_ascii=False)[:600]))

                shot = await call("Page.captureScreenshot", {"format": "png"})
                with open(out_png, "wb") as f:
                    f.write(base64.b64decode(shot["result"]["data"]))
                print("截图已保存:", out_png, os.path.getsize(out_png), "bytes")
        return 0
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except Exception:
            proc.kill()


if __name__ == "__main__":
    port, token, out = int(sys.argv[1]), sys.argv[2], sys.argv[3]
    w = int(sys.argv[4]) if len(sys.argv) > 4 else 844
    h = int(sys.argv[5]) if len(sys.argv) > 5 else 390
    pg = sys.argv[6] if len(sys.argv) > 6 else "/"
    sys.exit(asyncio.run(main(port, token, out, w, h, pg)))
