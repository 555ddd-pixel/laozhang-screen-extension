# -*- coding: utf-8 -*-
"""蓝奏云客户端接口封装：读取本机蓝奏云客户端登录态，上传文件到网盘并获取分享链接 / 提取码。

来源：蓝奏云 Windows 客户端（%APPDATA%\\lanzouClient\\Local Storage\\leveldb）保存的 my-cookie-jar。
命令行：
    python tools/lanzou_upload.py info
    python tools/lanzou_upload.py list [folder_id]
    python tools/lanzou_upload.py upload <文件路径> [--folder -1]
    python tools/lanzou_upload.py pwd <file_id>
    python tools/lanzou_upload.py delete <file_id>

也可作为模块使用：
    from lanzou_upload import LanzouClient
    c = LanzouClient()
    up = c.upload("dist/老张的屏幕拓展工具.exe")   # {id, f_id, is_newd, url, pwd, name, size}
"""
from __future__ import annotations

import json
import mimetypes
import os
import sys
import time
import urllib.parse
import urllib.request
import uuid
from pathlib import Path

BASE = "https://desktopapi.woozooo.com"
API_USER = BASE + "/api-user.php"
API_UPLOAD = BASE + "/api-html5up.php"
API_DOUPLOAD = BASE + "/api-doupload.php"
PVER = "1.0.2"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36")


def leveldb_dir() -> Path:
    appdata = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
    return Path(appdata) / "lanzouClient" / "Local Storage" / "leveldb"


def load_cookie_jar(leveldb: Path | None = None) -> dict:
    """从蓝奏云客户端 Local Storage leveldb 中读出 my-cookie-jar 的全部 cookie。"""
    d = leveldb or leveldb_dir()
    candidates = sorted(d.glob("*.log"), key=lambda p: p.stat().st_mtime, reverse=True) if d.is_dir() else []
    dec = json.JSONDecoder()
    raw = b""
    for p in candidates:
        raw += p.read_bytes()[-4 * 1024 * 1024:]
    # 兜底：旧日志已合并进 .ldb 文件
    if d.is_dir():
        for p in sorted(d.glob("*.ldb"), key=lambda p: p.stat().st_mtime, reverse=True):
            raw += p.read_bytes()[-2 * 1024 * 1024:]
    if not raw:
        raise RuntimeError(f"未找到蓝奏云客户端数据：{d}")
    best = None
    pos = 0
    while True:
        i = raw.find(b"my-cookie-jar", pos)
        if i < 0:
            break
        pos = i + 1
        j = raw.find(b"{", i)
        if j < 0:
            break
        try:
            text = raw[j:j + 65536].decode("utf-8", "ignore")
            obj, _ = dec.raw_decode(text)
        except Exception:
            continue
        if isinstance(obj, dict) and isinstance(obj.get("jar"), dict) and obj["jar"].get("pcookie"):
            best = obj["jar"]
    if not best:
        raise RuntimeError("蓝奏云客户端未登录或 cookie 已失效，请先打开蓝奏云客户端登录一次")
    return best


class LanzouClient:
    def __init__(self, jar: dict | None = None, timeout: float = 120.0):
        self.jar = dict(jar or load_cookie_jar())
        self.timeout = timeout
        self.uid = str(self.jar.get("ylogin") or "")
        self.pcookie = str(self.jar.get("pcookie") or "")
        if not self.pcookie or not self.uid:
            raise RuntimeError("蓝奏云登录态缺少 ylogin / pcookie，请重新登录蓝奏云客户端")
        self.folder_id = str(self.jar.get("folder_id_c") or "-1")

    # ---- 基础请求 ----
    def _headers(self, extra: dict | None = None) -> dict:
        cookie = "; ".join(f"{k}={v}" for k, v in self.jar.items() if v is not None)
        h = {
            "User-Agent": UA,
            "Cookie": cookie,
            "Origin": BASE,
            "Referer": BASE + "/",
            "X-Requested-With": "XMLHttpRequest",
            "Accept": "application/json, text/javascript, */*; q=0.01",
            "Accept-Language": "zh-CN,zh;q=0.9",
        }
        if extra:
            h.update(extra)
        return h

    def _post(self, url: str, fields: dict, query: str = "", timeout: float | None = None) -> dict:
        if query:
            url = url + query
        data = urllib.parse.urlencode(fields).encode("utf-8")
        req = urllib.request.Request(url, data=data, headers=self._headers(
            {"Content-Type": "application/x-www-form-urlencoded; charset=UTF-8"}), method="POST")
        with urllib.request.urlopen(req, timeout=timeout or self.timeout) as r:
            body = r.read().decode("utf-8", "replace")
        try:
            return json.loads(body)
        except Exception:
            return {"zt": -1, "raw": body[:500]}

    # ---- 接口 ----
    def user_info(self) -> dict:
        return self._post(API_USER, {"userid": self.uid, "pver": PVER, "pcookie": self.pcookie}, timeout=30)

    def list_files(self, folder_id: str | int | None = None, pg: int = 1) -> list[dict]:
        fid = str(self.folder_id if folder_id is None else folder_id)
        query = f"?fileId=1&uid={urllib.parse.quote(self.uid)}"
        res = self._post(API_DOUPLOAD, {"task": "5", "folder_id": fid, "pg": str(pg), "vei": "2",
                                        "pcookie": self.pcookie}, query=query, timeout=30)
        text = res.get("text")
        if isinstance(text, list):
            return text
        if isinstance(text, str) and text.strip():
            try:
                t = json.loads(text)
                return t if isinstance(t, list) else []
            except Exception:
                return []
        return []

    def upload(self, path, folder_id: str | int | None = None, progress=None) -> dict:
        """上传文件并返回 {id, f_id, is_newd, url, pwd, name, size}。"""
        p = Path(path)
        if not p.is_file():
            raise FileNotFoundError(str(p))
        fid = str(self.folder_id if folder_id is None else folder_id)
        size = p.stat().st_size
        name = p.name
        ctype = mimetypes.guess_type(name)[0] or "application/octet-stream"
        boundary = "----WebKitFormBoundary" + uuid.uuid4().hex[:16]
        fields = [
            ("task", "1"), ("vie", "2"), ("ve", "2"), ("id", "WU_FILE_0"),
            ("name", name), ("type", ctype),
            ("lastModifiedDate", time.strftime("%a %b %d %Y %H:%M:%S GMT%z", time.localtime())),
            ("size", str(size)), ("folder_id_bb_n", "-1"),
            ("pcookie", self.pcookie), ("folder_id_c", fid),
        ]
        parts: list[bytes] = []
        for k, v in fields:
            parts.append(f"--{boundary}\r\nContent-Disposition: form-data; name=\"{k}\"\r\n\r\n{v}\r\n".encode("utf-8"))
        # 文件名（兼容中文）
        safe_name = name.replace('"', "%22")
        parts.append((
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"upload_file\"; filename=\"{safe_name}\"\r\n"
            f"Content-Type: {ctype}\r\n\r\n").encode("utf-8"))
        parts.append(p.read_bytes())
        parts.append(f"\r\n--{boundary}--\r\n".encode("utf-8"))
        payload = b"".join(parts)
        if progress:
            progress(0, size)
        req = urllib.request.Request(
            API_UPLOAD, data=payload, method="POST",
            headers=self._headers({
                "Content-Type": f"multipart/form-data; boundary={boundary}",
                "Content-Length": str(len(payload)),
                "Referer": BASE + "/upload",
                "Accept": "*/*",
            }))
        with urllib.request.urlopen(req, timeout=self.timeout) as r:
            body = r.read().decode("utf-8", "replace")
        if progress:
            progress(size, size)
        try:
            res = json.loads(body)
        except Exception:
            raise RuntimeError(f"上传返回异常：{body[:300]}")
        text = res.get("text")
        if isinstance(text, str):
            try:
                text = json.loads(text)
            except Exception:
                raise RuntimeError(f"上传失败：{res.get('info') or text[:300]}")
        if not isinstance(text, list) or not text or not isinstance(text[0], dict):
            raise RuntimeError(f"上传失败：{res.get('info') or res.get('info') or body[:300]}")
        info = text[0]
        f_id = str(info.get("f_id") or "")
        is_newd = str(info.get("is_newd") or "").rstrip("/")
        url = f"{is_newd}/{f_id}" if is_newd and f_id else ""
        if not url:
            raise RuntimeError(f"上传成功但未返回分享链接：{info}")
        return {"id": str(info.get("id") or ""), "f_id": f_id, "is_newd": is_newd,
                "url": url, "name": name, "size": size}

    def get_pwd(self, file_id: str) -> str:
        """取文件提取码（task=22）。"""
        res = self._post(API_DOUPLOAD, {"task": "22", "file_id": str(file_id), "pcookie": self.pcookie}, timeout=30)
        info = res.get("info")
        if isinstance(info, str):
            try:
                info = json.loads(info)
            except Exception:
                info = {}
        if isinstance(info, dict):
            pwd = info.get("pwd") or res.get("pwd") or ""
            return str(pwd).strip()
        return str(res.get("pwd") or "").strip()

    def delete(self, file_id: str) -> dict:
        return self._post(API_DOUPLOAD, {"task": "6", "file_id": str(file_id), "pcookie": self.pcookie}, timeout=30)

    def upload_with_pwd(self, path, folder_id: str | int | None = None, progress=None) -> dict:
        up = self.upload(path, folder_id=folder_id, progress=progress)
        try:
            up["pwd"] = self.get_pwd(up["id"]) if up.get("id") else ""
        except Exception:
            up["pwd"] = ""
        return up


def main(argv: list[str]) -> int:
    if not argv:
        print(__doc__)
        return 2
    cmd, args = argv[0], argv[1:]
    c = LanzouClient()
    if cmd == "info":
        print(json.dumps(c.user_info(), ensure_ascii=False, indent=2))
    elif cmd == "list":
        folders = args[0] if args else None
        print(json.dumps(c.list_files(folders), ensure_ascii=False, indent=2))
    elif cmd == "upload":
        if not args:
            print("用法: upload <文件> [--folder ID]")
            return 2
        folder = -1
        if "--folder" in args:
            folder = args[args.index("--folder") + 1]
        up = c.upload_with_pwd(args[0], folder_id=folder)
        print(json.dumps(up, ensure_ascii=False, indent=2))
    elif cmd == "pwd":
        print(c.get_pwd(args[0]))
    elif cmd == "delete":
        print(json.dumps(c.delete(args[0]), ensure_ascii=False))
    else:
        print("未知命令: " + cmd)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
