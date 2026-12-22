# -*- coding: utf-8 -*-
"""网络辅助：本机局域网 IP、可用端口、二维码生成。"""
from __future__ import annotations

import ipaddress
import socket


def _is_private(ip: str) -> bool:
    try:
        return ipaddress.ip_address(ip).is_private
    except ValueError:
        return False


def get_lan_ips() -> list[str]:
    """返回本机可能被手机访问到的 IPv4 地址，最可能的排最前。"""
    ips: list[str] = []

    # 1) 默认路由出口地址（不发包）
    for probe in (("8.8.8.8", 80), ("223.5.5.5", 80), ("192.168.1.1", 80)):
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.settimeout(0.2)
            s.connect(probe)
            ip = s.getsockname()[0]
            s.close()
            if ip and not ip.startswith("127.") and ip not in ips:
                ips.append(ip)
        except OSError:
            pass

    # 2) 主机名解析出的所有地址
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = info[4][0]
            if ip and not ip.startswith("127.") and ip not in ips:
                ips.append(ip)
    except OSError:
        pass

    # 私有网段优先（192.168 > 10 > 172.16-31），其余排后
    def rank(ip: str):
        if ip.startswith("192.168."):
            return 0
        if ip.startswith("10."):
            return 1
        if ip.startswith("172."):
            return 2
        if ip.startswith("169.254."):
            return 9
        return 3 if _is_private(ip) else 5

    ips.sort(key=rank)
    return ips


def find_free_port(preferred: int = 9471, host: str = "0.0.0.0") -> int:
    for port in range(preferred, preferred + 40):
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            s.bind((host, port))
            return port
        except OSError:
            continue
        finally:
            s.close()
    # 让系统随便给一个
    s = socket.socket()
    s.bind((host, 0))
    port = s.getsockname()[1]
    s.close()
    return port


def make_qr_matrix(data: str) -> list[list[bool]]:
    """生成二维码模块矩阵（True=黑）。"""
    import qrcode

    qr = qrcode.QRCode(version=None, error_correction=qrcode.constants.ERROR_CORRECT_M, box_size=1, border=2)
    qr.add_data(data)
    qr.make(fit=True)
    m = qr.get_matrix()
    return [[bool(c) for c in row] for row in m]


def make_qr_png(data: str, size: int = 360) -> bytes:
    """生成二维码 PNG 字节（给本机控制面板 /qr.png 用）。"""
    import io

    from PIL import Image

    matrix = make_qr_matrix(data)
    n = len(matrix)
    box = max(2, size // n)
    dim = n * box
    img = Image.new("RGB", (dim, dim), "white")
    px = img.load()
    for r, row in enumerate(matrix):
        for c, v in enumerate(row):
            if v:
                for y in range(r * box, (r + 1) * box):
                    for x in range(c * box, (c + 1) * box):
                        px[x, y] = (0, 0, 0)
    buf = io.BytesIO()
    img.save(buf, format="PNG", optimize=True)
    return buf.getvalue()
