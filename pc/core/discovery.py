# -*- coding: utf-8 -*-
"""局域网自动发现：UDP 广播应答/公告 + mDNS(Bonjour) 服务发布。

UDP 9472 协议（JSON）：
  发现请求  {"app":"second-screen","t":"discover","ver":1}
  电脑公告  {"app":"second-screen","t":"announce","name":主机名,"ver":"1.1.0",
             "port":9471,"ips":["192.168.x.x"],"pair":true,"token":"ABCDEF"}
  - announce 中的 token 只在“同一局域网自动连接（免扫码）”开启时携带
  - 电脑每 2 秒广播一次公告；收到 discover 时也会立刻单播回应请求方

mDNS：发布 _secondscreen._tcp 服务（iOS 用 Bonjour 发现；zeroconf 未安装时自动跳过）。
"""
from __future__ import annotations

import json
import re
import socket
import threading
import time

DISCOVERY_PORT = 9472
DISCOVERY_MAGIC = b"SS_DISCOVER"


def broadcast_targets(ips: list[str]) -> list[str]:
    targets = ["255.255.255.255"]
    for ip in ips:
        parts = ip.split(".")
        if len(parts) == 4:
            b = ".".join(parts[:3] + ["255"])
            if b not in targets:
                targets.append(b)
    return targets


def _safe_name(name: str) -> str:
    s = re.sub(r"[^A-Za-z0-9-]+", "-", (name or "").strip()).strip("-")
    return s or "SecondScreen"


class DiscoveryResponder:
    """UDP 9472：响应发现请求 + 周期性广播公告。"""

    def __init__(self, get_info, port: int = DISCOVERY_PORT, log=print):
        self._get_info = get_info
        self.port = port
        self._log = log
        self._stop = threading.Event()
        self._sock: socket.socket | None = None
        self._thread: threading.Thread | None = None
        self._last_announce = 0.0
        self.last_request_at = 0.0
        self.last_request_from: str | None = None
        self.requests = 0

    def start(self) -> bool:
        if self._thread is not None:
            return True
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
            s.bind(("0.0.0.0", self.port))
            s.settimeout(0.5)
            # Windows：关闭 ICMP Port Unreachable -> WSAECONNRESET，避免一次失败回复把监听循环打死
            if hasattr(socket, "SIO_UDP_CONNRESET"):
                try:
                    s.ioctl(socket.SIO_UDP_CONNRESET, False)
                except OSError:
                    pass
        except OSError as e:
            self._log(f"[发现] UDP {self.port} 启动失败：{e}（可能已有另一个实例在运行）")
            return False
        self._sock = s
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="discovery", daemon=True)
        self._thread.start()
        self._log(f"[发现] 局域网自动发现已监听 UDP {self.port}")
        return True

    def stop(self):
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=1.5)
            self._thread = None
        if self._sock is not None:
            try:
                self._sock.close()
            except Exception:
                pass
            self._sock = None

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    # ---------------- 内部 ----------------
    def _response(self) -> bytes:
        info = self._get_info() or {}
        payload = {
            "app": "second-screen",
            "t": "announce",
            "ver": info.get("ver", "1.1.0"),
            "name": info.get("name") or socket.gethostname(),
            "port": int(info.get("port", 9471)),
            "ips": list(info.get("ips") or []),
            "pair": bool(info.get("auto_pair", True)),
        }
        if payload["pair"]:
            payload["token"] = info.get("token", "")
        return json.dumps(payload, ensure_ascii=False).encode("utf-8")

    def _announce(self):
        try:
            info = self._get_info() or {}
            data = self._response()
            for t in broadcast_targets(list(info.get("ips") or [])):
                try:
                    self._sock.sendto(data, (t, self.port))
                except OSError:
                    pass
        except Exception:
            pass

    def _loop(self):
        s = self._sock
        if s is None:
            return
        while not self._stop.is_set():
            now = time.time()
            if now - self._last_announce >= 2.0:
                self._last_announce = now
                self._announce()
            try:
                data, addr = s.recvfrom(2048)
            except socket.timeout:
                continue
            except OSError:
                if self._stop.is_set():
                    break
                time.sleep(0.05)
                continue
            if not data:
                continue
            is_req = False
            if data.strip() == DISCOVERY_MAGIC:
                is_req = True
            else:
                try:
                    msg = json.loads(data.decode("utf-8", "ignore"))
                    if (isinstance(msg, dict) and msg.get("app") == "second-screen"
                            and msg.get("t") == "discover"):
                        is_req = True
                except Exception:
                    pass
            if not is_req:
                continue
            self.requests += 1
            self.last_request_at = time.time()
            self.last_request_from = addr[0]
            try:
                s.sendto(self._response(), addr)
            except OSError:
                pass
            self._log(f"[发现] {addr[0]} 请求发现，已回应")


class MdnsAdvertiser:
    """zeroconf 发布 _secondscreen._tcp 服务（iOS Bonjour 发现）。未安装 zeroconf 时静默跳过。"""

    def __init__(self, get_info, log=print):
        self._get_info = get_info
        self._log = log
        self._zc = None
        self._info = None
        self.running = False
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()

    def start(self) -> bool:
        """异步发布：zeroconf 探测会阻塞 1.7s+，放到后台线程，绝不拖慢服务/采集启动。"""
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return True
            self._stop.clear()
            self._thread = threading.Thread(target=self._worker, name="mdns", daemon=True)
            self._thread.start()
            return True

    def _worker(self):
        try:
            from zeroconf import ServiceInfo, Zeroconf
        except Exception:
            self._log("[发现] 未安装 zeroconf，跳过 mDNS（其他端仍可用 UDP 广播发现）")
            return
        zc = None
        info = None
        try:
            info = self._get_info() or {}
            ips = [ip for ip in (info.get("ips") or []) if ip and ":" not in ip]
            if not ips or self._stop.is_set():
                return
            name = _safe_name(info.get("name") or socket.gethostname())
            port = int(info.get("port", 9471))
            service_type = "_secondscreen._tcp.local."
            props = {
                "port": str(port).encode(),
                "ver": str(info.get("ver", "")).encode(),
                "pair": b"1" if info.get("auto_pair", True) else b"0",
            }
            if info.get("auto_pair", True):
                props["token"] = str(info.get("token", "")).encode()
            service_info = ServiceInfo(
                service_type,
                f"{name}-{port}.{service_type}",
                addresses=[socket.inet_aton(ip) for ip in ips],
                port=port,
                properties=props,
                server=f"{name}-{port}.local.",
            )
            zc = Zeroconf()
            if self._stop.is_set():
                zc.close()
                return
            zc.register_service(service_info)
            with self._lock:
                if self._stop.is_set():
                    try:
                        zc.unregister_service(service_info)
                    except Exception:
                        pass
                    zc.close()
                    return
                self._zc, self._info = zc, service_info
                self.running = True
            self._log(f"[发现] mDNS 已发布 {name}-{port}.{service_type} -> {ips}:{port}")
        except Exception as e:  # noqa: BLE001
            self._log(f"[发现] mDNS 发布失败：{e}")
            try:
                if zc is not None:
                    zc.close()
            except Exception:
                pass

    def stop(self):
        self._stop.set()
        th = self._thread
        if th is not None and th.is_alive():
            th.join(timeout=3.0)
        self._thread = None
        with self._lock:
            zc, info = self._zc, self._info
            self._zc = None
            self._info = None
            self.running = False
        try:
            if zc is not None and info is not None:
                zc.unregister_service(info)
        except Exception:
            pass
        try:
            if zc is not None:
                zc.close()
        except Exception:
            pass
