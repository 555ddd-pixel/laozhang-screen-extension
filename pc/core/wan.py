# -*- coding: utf-8 -*-
"""
外网远程访问（WAN）：让不在同一 Wi-Fi 的手机 / 另一台电脑的浏览器也能连上并控制本机。

两种接入方式（纯标准库，无额外依赖）：
- cloudflare：Cloudflare 快速隧道（cloudflared tunnel --url http://127.0.0.1:<port>）
  → 自动得到 https://xxx.trycloudflare.com 地址，免路由器设置、穿透 CGNAT；
  本机没有 cloudflared 时会自动尝试从 GitHub 下载到 %LOCALAPPDATA%\\SecondScreen\\bin。
- upnp：UPnP IGD 端口映射，把本机端口映射到公网 IP（需路由器开启 UPnP 且有公网 IP）。
- auto：优先 cloudflare，失败则回退 upnp。

安全：开启远程访问后由 server.py 的鉴权中间件强制所有敏感接口校验口令；
WanManager 自身只负责建立/拆除隧道与维护状态。
"""
from __future__ import annotations

import html
import ipaddress
import os
import re
import shlex
import shutil
import socket
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from queue import Empty, Queue

PREFIX = "[远程]"
CLOUDFLARE_DOWNLOAD = "https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-windows-amd64.exe"
TUNNEL_RE = re.compile(r"https://[a-zA-Z0-9-]+\.trycloudflare\.com")
MODES = ("auto", "cloudflare", "upnp")
UPNP_ERR = {718: "ExternalPortInUse", 725: "OnlyPermanentLeasesSupported", 724: "SamePortValuesRequired"}


class WanError(RuntimeError):
    pass


def _is_public_ip(ip: str) -> bool:
    try:
        a = ipaddress.ip_address(ip.strip())
    except ValueError:
        return False
    return bool(a.is_global) and not (a.is_private or a.is_loopback or a.is_link_local
                                      or a.is_multicast or a.is_unspecified)


# ------------------------------------------------------------------ UPnP IGD
def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _xml_text(root: ET.Element, name: str) -> str:
    for el in root.iter():
        if _local(el.tag) == name:
            return (el.text or "").strip()
    return ""


def parse_igd_services(xml_bytes: bytes, location: str) -> list[tuple[str, str]]:
    """从 IGD 设备描述 XML 中找出 WANIPConnection / WANPPPConnection 的 (controlURL, serviceType)。"""
    root = ET.fromstring(xml_bytes)
    base = _xml_text(root, "URLBase") or location
    out: list[tuple[str, str]] = []
    for el in root.iter():
        if _local(el.tag) != "service":
            continue
        st = ""
        cu = ""
        for ch in el:
            n = _local(ch.tag)
            if n == "serviceType":
                st = (ch.text or "").strip()
            elif n == "controlURL":
                cu = (ch.text or "").strip()
        if not st or not cu:
            continue
        if "WANIPConnection" in st or "WANPPPConnection" in st:
            out.append((urllib.parse.urljoin(base, cu), st))
    # 优先 WANIPConnection:2 / :1，其次 WANPPPConnection
    def rank(item):
        st = item[1]
        if "WANIPConnection:2" in st:
            return 0
        if "WANIPConnection" in st:
            return 1
        return 2
    out.sort(key=rank)
    return out


def parse_external_ip(xml_bytes: bytes) -> str:
    root = ET.fromstring(xml_bytes)
    return _xml_text(root, "NewExternalIPAddress")


def parse_upnp_error(xml_bytes: bytes) -> tuple[int, str]:
    root = ET.fromstring(xml_bytes)
    code = _xml_text(root, "errorCode")
    desc = _xml_text(root, "errorDescription")
    try:
        return int(code), desc
    except ValueError:
        return 0, desc


def _soap(control_url: str, service_type: str, action: str, args: list[tuple[str, object]],
          timeout: float = 4.0) -> bytes:
    body = (
        '<?xml version="1.0"?>'
        '<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/" '
        's:encodingStyle="http://schemas.xmlsoap.org/soap/encoding/"><s:Body>'
        f'<u:{action} xmlns:u="{service_type}">'
        + "".join(f"<{k}>{html.escape(str(v))}</{k}>" for k, v in args)
        + f"</u:{action}></s:Body></s:Envelope>"
    ).encode("utf-8")
    req = urllib.request.Request(control_url, data=body, method="POST", headers={
        "Content-Type": 'text/xml; charset="utf-8"',
        "SOAPAction": f'"{service_type}#{action}"',
        "Connection": "close",
    })
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.read()
    except urllib.error.HTTPError as e:
        raw = e.read() if hasattr(e, "read") else b""
        code, desc = 0, ""
        try:
            code, desc = parse_upnp_error(raw)
        except Exception:
            pass
        raise WanError(f"UPnP {action} 失败（{code or e.code} {desc or UPNP_ERR.get(code, '')}）") from e
    except Exception as e:  # noqa: BLE001
        raise WanError(f"UPnP {action} 请求失败：{e}") from e


def _http_get_xml(url: str, timeout: float = 2.5) -> bytes:
    req = urllib.request.Request(url, headers={"Connection": "close", "User-Agent": "LaoZhang-Screen/1.5"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read(512 * 1024)


def ssdp_locations(timeout: float = 2.2) -> list[str]:
    """SSDP 搜索 IGD，返回去重后的 LOCATION 列表。"""
    targets = (
        "urn:schemas-upnp-org:device:InternetGatewayDevice:1",
        "urn:schemas-upnp-org:service:WANIPConnection:1",
        "upnp:rootdevice",
    )
    seen: list[str] = []
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
    sock.settimeout(0.25)
    try:
        sock.bind(("", 0))
        for st in targets:
            msg = (
                "M-SEARCH * HTTP/1.1\r\n"
                "HOST: 239.255.255.250:1900\r\n"
                'MAN: "ssdp:discover"\r\n'
                "MX: 2\r\n"
                f"ST: {st}\r\n\r\n"
            ).encode("ascii")
            try:
                sock.sendto(msg, ("239.255.255.250", 1900))
            except OSError:
                pass
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                data, _addr = sock.recvfrom(4096)
            except socket.timeout:
                continue
            except OSError:
                break
            text = data.decode("utf-8", "replace")
            for line in text.splitlines():
                if line.lower().startswith("location:"):
                    loc = line.split(":", 1)[1].strip()
                    if loc and loc not in seen:
                        seen.append(loc)
                    break
    finally:
        try:
            sock.close()
        except Exception:
            pass
    return seen


def discover_igd(timeout: float = 2.2) -> list[tuple[str, str]]:
    """返回可用的 (controlURL, serviceType) 候选。"""
    cands: list[tuple[str, str]] = []
    for loc in ssdp_locations(timeout):
        try:
            xml_bytes = _http_get_xml(loc)
            for item in parse_igd_services(xml_bytes, loc):
                if item not in cands:
                    cands.append(item)
        except Exception:
            continue
    return cands


class UpnpMapping:
    """一次端口映射的创建 / 删除。"""

    def __init__(self, control: str, service: str, ext_port: int, int_port: int,
                 int_client: str, description: str = "LaoZhang-Screen"):
        self.control = control
        self.service = service
        self.ext_port = ext_port
        self.int_port = int_port
        self.int_client = int_client
        self.description = description

    def add(self) -> None:
        base_args = [
            ("NewRemoteHost", ""),
            ("NewExternalPort", self.ext_port),
            ("NewProtocol", "TCP"),
            ("NewInternalPort", self.int_port),
            ("NewInternalClient", self.int_client),
            ("NewEnabled", 1),
            ("NewPortMappingDescription", self.description),
        ]
        try:
            _soap(self.control, self.service, "AddPortMapping", base_args + [("NewLeaseDuration", 0)])
        except WanError as e:
            # 部分路由器要求非 0 租期，或临时租期
            if "OnlyPermanentLeases" in str(e) or "（725" in str(e):
                _soap(self.control, self.service, "AddPortMapping", base_args + [("NewLeaseDuration", 604800)])
            else:
                raise

    def delete(self) -> None:
        _soap(self.control, self.service, "DeletePortMapping", [
            ("NewRemoteHost", ""),
            ("NewExternalPort", self.ext_port),
            ("NewProtocol", "TCP"),
        ], timeout=2.0)


def upnp_external_ip(control: str, service: str) -> str:
    try:
        return parse_external_ip(_soap(control, service, "GetExternalIPAddress", []))
    except WanError:
        return ""


# ------------------------------------------------------------------ WanManager
class WanManager:
    def __init__(self, port: int, token: str, ip_getter, log=None, on_active=None):
        self.port = int(port)
        self.token = str(token)
        self._ip_getter = ip_getter
        self._log = log or (lambda *_a: None)
        self._on_active = on_active
        self._lock = threading.RLock()
        self._enabled = False
        self._mode = "auto"
        self._busy = False
        self._kind = ""
        self._base_url = ""
        self._url = ""
        self._error = ""
        self._message = ""
        self._proc: subprocess.Popen | None = None
        self._upnp: UpnpMapping | None = None
        self._gen = 0
        self._active = False
        self._tunnel_threads: list[threading.Thread] = []

    # ---- 状态 ----
    def status(self) -> dict:
        with self._lock:
            return {
                "enabled": bool(self._enabled),
                "active": bool(self._active),
                "busy": bool(self._busy),
                "mode": self._mode,
                "kind": self._kind,
                "url": self._url,
                "baseUrl": self._base_url,
                "error": self._error,
                "message": self._message,
                "tokenRequired": bool(self._active),
            }

    def _logline(self, text: str) -> None:
        try:
            self._log(f"{PREFIX} {text}")
        except Exception:
            pass

    def _notify(self, active: bool) -> None:
        with self._lock:
            changed = bool(active) != self._active
            self._active = bool(active)
            if not active:
                self._url = ""
                self._base_url = ""
                self._kind = ""
        if changed and self._on_active is not None:
            try:
                self._on_active(bool(active))
            except Exception:
                pass

    def configure(self, enabled: bool, mode: str | None = None) -> dict:
        mode = (mode or "").strip().lower() if mode is not None else None
        if mode is not None and mode not in MODES:
            raise ValueError("mode 只能是 auto / cloudflare / upnp")
        old_upnp = None
        old_proc = None
        with self._lock:
            if mode is not None:
                self._mode = mode
            self._gen += 1
            gen = self._gen
            self._enabled = bool(enabled)
            self._error = ""
            if enabled:
                self._busy = True
                self._message = "正在建立远程访问…"
                self._logline(f"正在开启远程访问（方式={self._mode}）…")
            else:
                old_proc = self._proc
                self._proc = None
                old_upnp = self._upnp
                self._upnp = None
                self._busy = True
                self._message = "正在关闭远程访问…"
                self._notify(False)
                self._logline("正在关闭远程访问…")
        # 关闭旧的资源（锁外执行，避免阻塞状态查询）
        if old_proc is not None:
            self._kill_proc(old_proc)
        if old_upnp is not None:
            threading.Thread(target=self._safe_delete_upnp, args=(old_upnp,), daemon=True).start()
        if not enabled:
            threading.Thread(target=self._finish_disable, args=(gen,), daemon=True).start()
            return self.status()
        threading.Thread(target=self._enable_worker, args=(gen, self._mode), daemon=True).start()
        return self.status()

    def stop(self) -> None:
        with self._lock:
            self._gen += 1
            self._enabled = False
            proc = self._proc
            self._proc = None
            upnp = self._upnp
            self._upnp = None
            self._busy = False
            self._message = "未开启（远程访问已关闭）"
            self._error = ""
        self._notify(False)
        if proc is not None:
            self._kill_proc(proc)
        if upnp is not None:
            try:
                upnp.delete()
            except Exception:
                pass
        self._logline("已停止")

    # ---- 内部 ----
    def _finish_disable(self, gen: int) -> None:
        time.sleep(0.25)
        with self._lock:
            if gen == self._gen:
                self._busy = False
                self._message = "未开启"
                self._error = ""
        self._logline("远程访问已关闭")

    def _safe_delete_upnp(self, mapping: UpnpMapping) -> None:
        try:
            mapping.delete()
            self._logline(f"已删除路由器端口映射（外网端口 {mapping.ext_port}）")
        except Exception as e:  # noqa: BLE001
            self._logline(f"删除端口映射失败（可忽略）：{e}")

    def _kill_proc(self, proc: subprocess.Popen) -> None:
        try:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=2)
                except Exception:
                    proc.kill()
        except Exception:
            pass

    def _stale(self, gen: int) -> bool:
        return gen != self._gen or not self._enabled

    def _enable_worker(self, gen: int, mode: str) -> None:
        errors: list[str] = []
        kinds = ("cloudflare", "upnp") if mode == "auto" else (mode,)
        for kind in kinds:
            if self._stale(gen):
                return
            try:
                if kind == "cloudflare":
                    self._start_cloudflare(gen)
                else:
                    self._start_upnp(gen)
                return
            except Exception as e:  # noqa: BLE001
                msg = str(e) or e.__class__.__name__
                errors.append(msg)
                self._logline(f"{kind} 方式失败：{msg}")
                with self._lock:
                    if gen != self._gen:
                        return
        if errors:
            detail = "；".join(errors)
            with self._lock:
                if gen != self._gen:
                    return
                self._busy = False
                self._error = detail
                self._message = "远程访问未开启：" + detail
            self._logline(self._message)

    # ---- Cloudflare 快速隧道 ----
    def _find_cloudflared(self) -> list[str] | None:
        env = os.environ.get("SS_CLOUDFLARED", "").strip()
        if env:
            if os.path.isfile(env):
                return [env]
            try:
                parts = shlex.split(env)
            except ValueError:
                parts = env.split()
            parts = [p.strip('"') for p in parts if p]
            return parts or None
        exe = shutil.which("cloudflared") or shutil.which("cloudflared.exe")
        if exe:
            return [exe]
        local = self._local_cloudflared_path()
        if local.is_file() and local.stat().st_size > 1024 * 1024:
            return [str(local)]
        return None

    @staticmethod
    def _local_cloudflared_path():
        from pathlib import Path
        base = Path(os.environ.get("LOCALAPPDATA") or Path.home())
        return base / "SecondScreen" / "bin" / "cloudflared.exe"

    def _download_cloudflared(self) -> str:
        if os.environ.get("SS_WAN_NO_DOWNLOAD"):
            raise WanError("未找到 cloudflared（已禁用自动下载，请安装 cloudflared 或改用 UPnP）")
        if os.name != "nt":
            raise WanError("未找到 cloudflared，请先安装（https://developers.cloudflare.com/cloudflare-one/connections/connect-networks/downloads/）或改用 UPnP")
        dst = self._local_cloudflared_path()
        tmp = dst.with_suffix(".part")
        try:
            dst.parent.mkdir(parents=True, exist_ok=True)
            self._logline("未检测到 cloudflared，正在从 GitHub 下载（约 60MB，仅首次）…")
            req = urllib.request.Request(CLOUDFLARE_DOWNLOAD, headers={"User-Agent": "LaoZhang-Screen/1.5"})
            total = 0
            last_log = 0.0
            with urllib.request.urlopen(req, timeout=25) as r, open(tmp, "wb") as f:
                while True:
                    chunk = r.read(256 * 1024)
                    if not chunk:
                        break
                    f.write(chunk)
                    total += len(chunk)
                    now = time.time()
                    if now - last_log > 4:
                        last_log = now
                        self._logline(f"下载 cloudflared… {total // (1024 * 1024)} MB")
            if total < 1024 * 1024:
                raise WanError("cloudflared 下载不完整")
            os.replace(tmp, dst)
            self._logline(f"cloudflared 下载完成（{total // (1024 * 1024)} MB）")
            return str(dst)
        except WanError:
            raise
        except Exception as e:  # noqa: BLE001
            try:
                if tmp.exists():
                    tmp.unlink()
            except Exception:
                pass
            raise WanError(f"下载 cloudflared 失败（网络受限可手动安装后重试，或改用 UPnP）：{e}") from e

    def _start_cloudflare(self, gen: int) -> None:
        base = self._find_cloudflared()
        if not base:
            try:
                base = [self._download_cloudflared()]
            except WanError as e:
                raise WanError(str(e)) from e
        local_url = f"http://127.0.0.1:{self.port}"
        cmd = list(base) + ["tunnel", "--no-autoupdate", "--url", local_url]
        flags = 0
        if os.name == "nt":
            flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        try:
            proc = subprocess.Popen(
                cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                text=True, encoding="utf-8", errors="replace", bufsize=1, creationflags=flags,
            )
        except Exception as e:  # noqa: BLE001
            raise WanError(f"启动 cloudflared 失败：{e}") from e
        with self._lock:
            if self._stale(gen):
                self._kill_proc(proc)
                return
            self._proc = proc
        q: Queue = Queue()

        def reader():
            try:
                for line in proc.stdout:  # type: ignore[union-attr]
                    q.put(line)
            except Exception:
                pass
            q.put(None)

        threading.Thread(target=reader, daemon=True).start()
        deadline = time.time() + 45
        url = ""
        tail: list[str] = []
        while time.time() < deadline:
            if self._stale(gen):
                self._kill_proc(proc)
                return
            try:
                line = q.get(timeout=0.4)
            except Empty:
                if proc.poll() is not None:
                    break
                continue
            if line is None:
                break
            tail.append(line.rstrip())
            if len(tail) > 12:
                tail.pop(0)
            m = TUNNEL_RE.search(line)
            if m:
                url = m.group(0)
                break
        if not url:
            self._kill_proc(proc)
            with self._lock:
                if self._proc is proc:
                    self._proc = None
            detail = next((ln for ln in reversed(tail) if ln.strip()), "未输出隧道地址")
            raise WanError(f"Cloudflare 隧道未建立（{detail[:160]}）")
        full = f"{url}/?token={self.token}"
        with self._lock:
            if self._stale(gen) or self._proc is not proc:
                self._kill_proc(proc)
                return
            self._kind = "cloudflare"
            self._base_url = url
            self._url = full
            self._busy = False
            self._error = ""
            self._message = "已通过 Cloudflare 隧道开启（HTTPS，免路由器设置）"
        self._notify(True)
        self._logline(f"Cloudflare 隧道已建立：{url}")
        # 进程退出监控：异常退出时自动下线并提示
        def watch():
            try:
                proc.wait()
            except Exception:
                pass
            with self._lock:
                if self._proc is not proc:
                    return
                self._proc = None
                if not self._enabled or gen != self._gen:
                    return
                self._busy = False
                self._error = "Cloudflare 隧道进程已退出（可重新开启）"
                self._message = self._error
            self._notify(False)
            self._logline(self._error)

        threading.Thread(target=watch, daemon=True).start()

    # ---- UPnP 端口映射 ----
    def _start_upnp(self, gen: int) -> None:
        try:
            lan_ip = (self._ip_getter() or "").strip()
        except Exception:
            lan_ip = ""
        if not lan_ip or lan_ip.startswith("127."):
            try:
                from core import netutil
                ips = [ip for ip in netutil.get_lan_ips() if not ip.startswith("127.")]
                lan_ip = ips[0] if ips else lan_ip
            except Exception:
                pass
        if not lan_ip or lan_ip.startswith("127."):
            raise WanError("未找到本机局域网 IP，无法建立端口映射")
        cands = discover_igd()
        if not cands:
            raise WanError("未在路由器上发现 UPnP 服务（可能未开启 UPnP 或网络不支持）")
        last_err: Exception | None = None
        for control, service in cands:
            if self._stale(gen):
                return
            ext_ip = upnp_external_ip(control, service)
            ext_port = self.port
            mapping = None
            for attempt in range(4):
                try:
                    m = UpnpMapping(control, service, ext_port, self.port, lan_ip)
                    m.add()
                    mapping = m
                    break
                except Exception as e:  # noqa: BLE001
                    last_err = e
                    s = str(e)
                    if "718" in s or "725" in s or "ExternalPortInUse" in s or "OnlyPermanentLeases" in s:
                        ext_port = self.port + 1 + attempt if attempt < 2 else 20000 + (int(time.time()) % 20000)
                        continue
                    break
            if mapping is None:
                continue
            with self._lock:
                if self._stale(gen):
                    try:
                        mapping.delete()
                    except Exception:
                        pass
                    return
                self._upnp = mapping
            if not ext_ip:
                ext_ip = self._public_ip_fallback()
            warn = ""
            if not ext_ip:
                self._safe_delete_upnp(mapping)
                with self._lock:
                    self._upnp = None
                raise WanError("路由器未返回公网 IP（可改用 Cloudflare 隧道）")
            if not _is_public_ip(ext_ip):
                warn = f"注意：公网 IP {ext_ip} 属于内网/运营商 NAT，外网可能无法直接连上，建议改用 Cloudflare 隧道"
            full = f"http://{ext_ip}:{ext_port}/?token={self.token}"
            with self._lock:
                self._kind = "upnp"
                self._base_url = f"http://{ext_ip}:{ext_port}"
                self._url = full
                self._busy = False
                self._error = ""
                self._message = warn or f"已通过路由器 UPnP 映射端口 {ext_port}（需路由器有公网 IP）"
            self._notify(True)
            self._logline(f"UPnP 端口映射成功：{ext_ip}:{ext_port} → {lan_ip}:{self.port}")
            return
        raise WanError(str(last_err) if last_err else "UPnP 端口映射失败（路由器可能不支持自动映射）")

    @staticmethod
    def _public_ip_fallback() -> str:
        for url in ("https://api.ipify.org", "https://ifconfig.me/ip"):
            try:
                with urllib.request.urlopen(url, timeout=3) as r:
                    ip = r.read(64).decode("ascii", "replace").strip()
                try:
                    ipaddress.ip_address(ip)
                    return ip
                except ValueError:
                    pass
            except Exception:
                continue
        return ""


def looks_public(ip: str) -> bool:
    return _is_public_ip(ip)
