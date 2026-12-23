# -*- coding: utf-8 -*-
"""更新器单元/集成测试（本地 mock HTTP 服务，无需外网）：
  1. 版本比较 / 清单解析（update.json 与 GitHub Releases API）
  2. 清单获取（显式 URL / 失败）
  3. 蓝奏云分享页解析（新旧接口、提取码、失效页）
  4. 蓝奏云直链反爬挑战（acw_sc__v2 固定向量 + 自动应答重试 gzip 挑战页）
  5. 下载校验（sha256 / 大小 / 失败清理 .part）
  6. prepare_exe_update：主源（蓝奏云）失败 → 回退 GitHub 镜像；非 PE 文件拒绝
  7. apply_update.bat 内容与参数转义
  8. Updater 状态机：uptodate / available / error / 自动更新（冻结模拟）/ 设备占用延后
  9. cleanup_leftovers 残留清理
可选：设置 SS_LZ_URL / SS_LZ_PWD 后对真实蓝奏云链接做端到端下载验证。
运行: python tests/updater_test.py
"""
from __future__ import annotations

import gzip
import hashlib
import http.server
import json
import os
import shutil
import socketserver
import sys
import tempfile
import threading
import time
import urllib.parse
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PC = ROOT / "pc"
sys.path.insert(0, str(PC))

from core import updater  # noqa: E402

results: list[tuple[str, bool]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    results.append((name, ok))
    print(("  [PASS] " if ok else "  [FAIL] ") + name + (f"  -> {detail}" if detail else ""), flush=True)


# ------------------------------------------------------------------ mock 服务
PE_BYTES = b"MZ" + b"\x90" * 64 + b"LAOZHANG-SCREEN-NEW-EXE-PAYLOAD" * 2048
PE_SHA = hashlib.sha256(PE_BYTES).hexdigest()
ARG1 = "FC6B4896E12CCC5C0C96C2DB40E12CFEAFBB2624"
ACW_EXPECT = "6b2bbb961e1a2e2b4a972d35fce3a59b23e1f1be"


class MockState:
    def __init__(self):
        self.routes: dict[str, object] = {}
        self.calls: list[dict] = []
        self.base = ""


class MockHandler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):  # 静默
        pass

    def _handle(self, method: str):
        st: MockState = self.server.state  # type: ignore[attr-defined]
        parsed = urllib.parse.urlparse(self.path)
        body = b""
        n = int(self.headers.get("Content-Length") or 0)
        if n:
            body = self.rfile.read(n)
        st.calls.append({"method": method, "path": self.path, "headers": dict(self.headers), "body": body})
        fn = st.routes.get(parsed.path)
        if fn is None:
            self.send_response(404)
            self.send_header("Content-Length", "9")
            self.end_headers()
            self.wfile.write(b"not found")
            return
        status, headers, data = fn(self, parsed, body)
        self.send_response(status)
        for k, v in headers.items():
            self.send_header(k, v)
        if "Content-Length" not in headers:
            self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        if method != "HEAD":
            self.wfile.write(data)

    def do_GET(self):
        self._handle("GET")

    def do_POST(self):
        self._handle("POST")


class MockServer:
    def __init__(self):
        self.state = MockState()
        self.httpd = socketserver.ThreadingTCPServer(("127.0.0.1", 0), MockHandler)
        self.httpd.daemon_threads = True
        self.httpd.state = self.state  # type: ignore[attr-defined]
        self.state.base = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()

    def url(self, path: str) -> str:
        return self.state.base + path

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


def static(status: int, body: bytes, ct: str = "application/octet-stream", extra: dict | None = None):
    def fn(handler, parsed, reqbody):
        h = {"Content-Type": ct}
        if extra:
            h.update(extra)
        return status, h, body
    return fn


class EnvGuard:
    """临时修改模块函数 / 环境变量，退出时还原。"""

    def __init__(self):
        self.saved_attrs: list[tuple[object, str, object]] = []
        self.saved_env: dict[str, str | None] = {}

    def patch(self, obj, name, value):
        self.saved_attrs.append((obj, name, getattr(obj, name)))
        setattr(obj, name, value)

    def setenv(self, key, value):
        if key not in self.saved_env:
            self.saved_env[key] = os.environ.get(key)
        if value is None:
            os.environ.pop(key, None)
        else:
            os.environ[key] = value

    def restore(self):
        for obj, name, val in reversed(self.saved_attrs):
            setattr(obj, name, val)
        self.saved_attrs.clear()
        for k, v in self.saved_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        self.saved_env.clear()


# ------------------------------------------------------------------ 测试主体
def test_versions():
    print("\n[1] 版本号解析与比较")
    check("parse_version('v1.5.5')", updater.parse_version("v1.5.5") == (1, 5, 5, 0))
    check("parse_version('1.5.4.0')", updater.parse_version("1.5.4.0") == (1, 5, 4, 0))
    check("parse_version('bad') 归零", updater.parse_version("bad") == (0, 0, 0, 0))
    check("normalize_version('v1.5.5.0') == '1.5.5'", updater.normalize_version("v1.5.5.0") == "1.5.5")
    check("1.5.10 > 1.5.9", updater.is_newer("1.5.10", "1.5.9") is True)
    check("1.5.5 > 1.5.4", updater.is_newer("1.5.5", "1.5.4") is True)
    check("1.5.5 !> 1.5.5", updater.is_newer("1.5.5", "1.5.5") is False)
    check("1.5.4 !> 1.5.5", updater.is_newer("1.5.4", "1.5.5") is False)
    check("2.0 > 1.9.9", updater.is_newer("2.0", "1.9.9") is True)


def test_parse_manifest():
    print("\n[2] 清单解析")
    m = updater.parse_manifest(json.dumps({
        "version": "v1.5.5",
        "notes": "修复若干问题",
        "published": "2026-12-22T10:00:00+08:00",
        "exe": {
            "url": "https://wwa.lanzn.com/abc123",
            "pwd": "7x9k",
            "sha256": "SHA256:" + "AB" * 32,
            "size": "12345",
            "mirrors": ["https://github.com/x/y/releases/download/v1.5.5/app.exe",
                        {"url": "https://mirror.example/app.exe"}],
        },
        "apk": {"url": "https://example/app.apk", "sha256": "cd" * 32, "size": 999, "versionCode": "10"},
    }).encode("utf-8"), "https://raw.githubusercontent.com/x/y/main/update.json")
    check("version 规范化", m["version"] == "1.5.5", m["version"])
    check("notes / published", m["notes"] == "修复若干问题" and m["published"].startswith("2026-12-22"))
    check("exe.url / pwd", m["exe"]["url"].endswith("abc123") and m["exe"]["pwd"] == "7x9k", str(m["exe"]))
    check("exe.sha256 去前缀并小写", m["exe"]["sha256"] == "ab" * 32)
    check("exe.size 转 int", m["exe"]["size"] == 12345)
    check("exe.mirrors 2 条（字符串 + 字典）", len(m["exe"]["mirrors"]) == 2
          and m["exe"]["mirrors"][0].startswith("https://github.com/")
          and isinstance(m["exe"]["mirrors"][1], dict) and m["exe"]["mirrors"][1]["url"].endswith("app.exe"),
          str(m["exe"]["mirrors"]))
    check("apk.versionCode", m["apk"].get("versionCode") == 10)

    # 老式扁平字段 + 相对地址
    m2 = updater.parse_manifest(json.dumps({
        "latest": "1.6.0", "body": "说明", "exe_url": "dist/app.exe",
        "exe_sha256": "ef" * 32, "exe_size": 10, "apk_url": "dist/app.apk",
        "apk_versionCode": 11,
    }).encode("utf-8"), "https://example.com/repo/update.json")
    check("兼容 exe_url / latest / body", m2["version"] == "1.6.0" and m2["notes"] == "说明")
    check("相对地址按清单位置补全", m2["exe"]["url"] == "https://example.com/repo/dist/app.exe", m2["exe"]["url"])
    check("apk 扁平字段", m2["apk"]["url"].endswith("dist/app.apk") and m2["apk"].get("versionCode") == 11)

    # Releases API 结构
    api = {
        "tag_name": "v1.5.5",
        "name": "v1.5.5",
        "body": "更新说明\n- 项1",
        "published_at": "2026-12-22T02:00:00Z",
        "assets": [
            {"name": "老张的屏幕拓展工具.exe", "browser_download_url": "https://github.com/x/y/releases/download/v1.5.5/app.exe",
             "digest": "sha256:" + "11" * 32, "size": 777},
            {"name": "老张的屏幕拓展工具-1.5.5-release.apk", "browser_download_url": "https://github.com/x/y/releases/download/v1.5.5/app.apk",
             "digest": "sha256:" + "22" * 32, "size": 888},
        ],
    }
    m3 = updater.parse_manifest(json.dumps(api).encode(), "https://api.github.com/repos/x/y/releases/latest")
    check("Releases API: tag_name → version", m3["version"] == "1.5.5")
    check("Releases API: exe 资产识别", m3["exe"]["url"].endswith("app.exe") and m3["exe"]["sha256"] == "11" * 32
          and m3["exe"]["size"] == 777, str(m3["exe"]))
    check("Releases API: apk 资产识别", m3["apk"]["url"].endswith("app.apk") and m3["apk"]["sha256"] == "22" * 32)

    bad_ok = False
    try:
        updater.parse_manifest(b"{not json", "")
    except Exception:
        bad_ok = True
    check("非法 JSON 抛异常", bad_ok)
    bad2 = False
    try:
        updater.parse_manifest(b'{"notes":"x"}', "")
    except Exception:
        bad2 = True
    check("缺版本号抛异常", bad2)


def test_fetch_manifest(srv: MockServer):
    print("\n[3] 清单获取")
    manifest = {
        "version": "1.5.5",
        "notes": "自动更新测试",
        "published": "2026-12-22",
        "exe": {"url": srv.url("/lz/share1"), "pwd": "abcd", "sha256": PE_SHA, "size": len(PE_BYTES),
                "mirrors": [srv.url("/files/app.exe")]},
        "apk": {"url": srv.url("/files/app.apk"), "sha256": "00" * 32, "size": 10},
    }
    srv.state.routes["/update.json"] = static(200, json.dumps(manifest).encode(), "application/json")

    env = EnvGuard()
    try:
        env.setenv("SS_UPDATE_URL", srv.url("/update.json"))
        res = updater.fetch_manifest()
        check("显式 SS_UPDATE_URL 获取成功", res["ok"] and res["manifest"]["version"] == "1.5.5", str(res.get("error")))
        cu = updater.check_for_update("1.5.4")
        check("check_for_update(1.5.4) → 有新版", cu["ok"] and cu["available"] and cu["latest"] == "1.5.5",
              f"{cu.get('latest')} avail={cu.get('available')}")
        cu2 = updater.check_for_update("1.5.5")
        check("check_for_update(1.5.5) → 已最新", cu2["ok"] and not cu2["available"])
        env.setenv("SS_UPDATE_URL", srv.url("/missing.json"))
        bad = updater.check_for_update("1.5.4")
        check("清单 404 → ok=False 且带错误信息", (not bad["ok"]) and bool(bad["error"]) and not bad["available"],
              bad.get("error", ""))
    finally:
        env.restore()


def test_manifest_race(srv: MockServer):
    print("\n[3.1] 清单来源竞争与 GitHub contents API")
    import base64 as _b64
    full = {"version": "1.5.5", "notes": "蓝奏云主源", "published": "2026-12-22",
            "exe": {"url": "https://wwa.lanzouv.com/iabc", "pwd": "dc9k", "sha256": PE_SHA, "size": len(PE_BYTES)},
            "apk": {"url": "https://wwa.lanzouv.com/iabd", "pwd": "4tnf", "sha256": "00" * 32, "size": 10}}
    wrapped = {"name": "update.json", "path": "update.json", "encoding": "base64", "size": 123,
               "content": _b64.b64encode(json.dumps(full, ensure_ascii=False).encode("utf-8")).decode("ascii")}
    srv.state.routes["/contents/update.json"] = static(200, json.dumps(wrapped).encode(), "application/json")
    m = updater.parse_manifest(json.dumps(wrapped).encode(), "https://api.github.com/x/contents/update.json")
    check("contents API base64 包装解析", m["version"] == "1.5.5" and m["exe"]["pwd"] == "dc9k" and m["exe"]["url"].endswith("iabc"), str(m["exe"]))

    # 仓库里残留的旧 Releases（v1.3.0）先返回 → 仍应选中 update.json 的 1.5.5
    stale = {"tag_name": "v1.3.0", "body": "旧版本", "published_at": "2025-01-01T00:00:00Z",
             "assets": [{"name": "LaoZhang-Screen-Extension-1.3.0-Windows.exe",
                         "browser_download_url": "https://github.com/x/y/releases/download/v1.3.0/old.exe",
                         "size": 1, "digest": "sha256:" + "00" * 32}]}
    srv.state.routes["/repos/x/releases/latest"] = static(200, json.dumps(stale).encode(), "application/json")
    env = EnvGuard()
    try:
        env.patch(updater, "MANIFEST_URLS", (srv.url("/repos/x/releases/latest"), srv.url("/contents/update.json")))
        env.setenv("SS_UPDATE_URL", None)
        res = updater.fetch_manifest(timeout=3)
        check("旧 Releases 先返回时仍选中更新版本 update.json",
              res["ok"] and res["manifest"]["version"] == "1.5.5" and res["source"] == srv.url("/contents/update.json")
              and res["manifest"]["exe"]["url"].startswith("https://wwa.lanzouv.com/"), f"{res.get('source')} ver={(res.get('manifest') or {}).get('version')}")
        cu = updater.check_for_update("1.5.4", timeout=3)
        check("低版本客户端判定有新版（1.5.4 → 1.5.5）", cu["ok"] and cu["available"] and cu["latest"] == "1.5.5" and cu["exe"]["pwd"] == "dc9k")
        cu2 = updater.check_for_update("1.5.5", timeout=3)
        check("同版本客户端判定已最新", cu2["ok"] and not cu2["available"])

        # 同版本竞争：Releases API 与 update.json 均为 1.5.6 → 优先 update.json（携带蓝奏云主源）
        full2 = dict(full, version="1.5.6")
        wrapped2 = dict(wrapped, content=_b64.b64encode(json.dumps(full2, ensure_ascii=False).encode()).decode())
        srv.state.routes["/contents/update.json"] = static(200, json.dumps(wrapped2).encode(), "application/json")
        rel2 = {"tag_name": "v1.5.6", "body": "release", "published_at": "2026-12-24T00:00:00Z",
                "assets": [{"name": "app.exe", "browser_download_url": srv.url("/files/app.exe"), "size": len(PE_BYTES),
                            "digest": "sha256:" + PE_SHA}]}
        srv.state.routes["/repos/x/releases/latest"] = static(200, json.dumps(rel2).encode(), "application/json")
        res2 = updater.fetch_manifest(timeout=3)
        check("同版本时优先 update.json 而非 Releases API",
              res2["ok"] and res2["manifest"]["version"] == "1.5.6" and res2["source"] == srv.url("/contents/update.json")
              and res2["manifest"]["exe"]["url"].startswith("https://wwa.lanzouv.com/"), str(res2.get("source")))
        # Releases API 版本更高时采用 Releases API
        rel3 = dict(rel2, tag_name="v1.7.0")
        srv.state.routes["/repos/x/releases/latest"] = static(200, json.dumps(rel3).encode(), "application/json")
        res3 = updater.fetch_manifest(timeout=3)
        check("Releases API 版本更高时采用它", res3["ok"] and res3["manifest"]["version"] == "1.7.0"
              and res3["source"] == srv.url("/repos/x/releases/latest")
              and res3["manifest"]["exe"]["url"] == srv.url("/files/app.exe"), str(res3.get("source")))
        # 全部失败
        env.patch(updater, "MANIFEST_URLS", (srv.url("/nope1"), srv.url("/repos/x/releases/latest2")))
        res4 = updater.fetch_manifest(timeout=1.5)
        check("全部来源失败 → ok=False 合并错误", res4["ok"] is False and bool(res4["error"]) and res4["manifest"] is None, res4.get("error", ""))
    finally:
        env.restore()


def test_lanzou_parse(srv: MockServer):
    print("\n[4] 蓝奏云分享页解析")
    check("is_lanzou_url 识别", updater.is_lanzou_url("https://wwa.lanzn.com/iabc123") is True
          and updater.is_lanzou_url("https://abc.lanzoux.com/xyz") is True
          and updater.is_lanzou_url("https://wwi.lanzoup.com/i123") is True
          and updater.is_lanzou_url("https://github.com/a/b") is False
          and updater.is_lanzou_url("https://notlanz.example/lanzou") is False
          and updater.is_lanzou_url("") is False)
    check("acw_sc_v2 固定向量", updater.acw_sc_v2(ARG1) == ACW_EXPECT, updater.acw_sc_v2(ARG1))

    # 新版分享页（无密码）
    srv.state.routes["/s/new1"] = static(200, f"""<html><body>
        <input id="pwd" /><script>
        var isngis = 'SIGN_NEW1';
        $.ajax({{ url: '{srv.url("/ajaxfile.php")}?file=123456', type: 'post',
                 data: {{ action:'downprocess', sign: 'SIGN_NEW1', kd: 1, p: '' }} }});
        </script></body></html>""".encode(), "text/html; charset=utf-8")

    def ajax_new(handler, parsed, body):
        f = urllib.parse.parse_qs(body.decode(), keep_blank_values=True)
        ok = f.get("action") == ["downprocess"] and f.get("sign") == ["SIGN_NEW1"] and f.get("kd") == ["1"] and "p" in f
        if not ok:
            return 200, {"Content-Type": "application/json"}, json.dumps({"zt": 0, "inf": "bad params"}).encode()
        return 200, {"Content-Type": "application/json"}, json.dumps({
            "zt": 1, "dom": srv.state.base.replace("http://", "https://").replace("https://", "http://") + "",
            "url": "?file=99&token=xyz", "inf": "老张的屏幕拓展工具.exe"}).encode()

    srv.state.routes["/ajaxfile.php"] = ajax_new
    srv.state.calls.clear()
    r = updater.resolve_lanzou_direct(srv.url("/s/new1"))
    check("新版接口解析成功", r["ok"] and r["url"] == srv.state.base + "/file/?file=99&token=xyz", str(r))
    check("直接下载地址带上 referer", r.get("referer", "").endswith("/s/new1"))
    post = [c for c in srv.state.calls if c["method"] == "POST" and c["path"].startswith("/ajaxfile.php")]
    check("POST 参数含 downprocess/sign/kd/p", bool(post) and b"sign=SIGN_NEW1" in post[0]["body"] and b"kd=1" in post[0]["body"],
          post[0]["body"].decode() if post else "无请求")

    # 需要提取码：未提供 → 报错；提供 → 表单带 p
    srv.state.routes["/s/pwd1"] = static(200, f"""<html><body>
        <input type="text" name="pwd" id="passwdinput" /><script>
        var isngis = 'SIGN_PWD';
        $.ajax({{ url: '{srv.url("/ajaxfile.php")}?file=777', type: 'post',
                 data: {{ action:'downprocess', sign: 'SIGN_PWD', kd: 1, p: pwd }} }});
        </script></body></html>""".encode(), "text/html; charset=utf-8")

    def ajax_pwd(handler, parsed, body):
        f = urllib.parse.parse_qs(body.decode(), keep_blank_values=True)
        if f.get("p") != ["9z9z"]:
            return 200, {"Content-Type": "application/json"}, json.dumps({"zt": 0, "inf": "密码不正确"}).encode()
        return 200, {"Content-Type": "application/json"}, json.dumps({"zt": 1, "dom": srv.state.base, "url": "?k=1"}).encode()

    srv.state.routes["/ajaxfile.php"] = ajax_pwd
    r = updater.resolve_lanzou_direct(srv.url("/s/pwd1"))
    check("需要提取码但未提供 → 明确报错", (not r["ok"]) and "提取码" in r.get("error", ""), str(r))
    r = updater.resolve_lanzou_direct(srv.url("/s/pwd1"), pwd="9z9z")
    check("提供正确提取码 → 解析成功", r["ok"] and r["url"] == srv.state.base + "/file/?k=1", str(r))
    r = updater.resolve_lanzou_direct(srv.url("/s/pwd1"), pwd="wrong")
    check("提取码错误 → 返回蓝奏云错误", (not r["ok"]) and "密码不正确" in r.get("error", ""), str(r))

    # 旧版 ajaxm.php 接口
    srv.state.routes["/s/old1"] = static(200, f"""<html><body><script>
        var skdklds = 'SIGN_OLD';
        $.ajax({{ url: '{srv.url("/ajaxm.php")}?file=555', type: 'post',
                 data: {{ action:'downprocess', sign:'SIGN_OLD', ves:1 }} }});
        </script></body></html>""".encode(), "text/html; charset=utf-8")

    def ajax_old(handler, parsed, body):
        f = urllib.parse.parse_qs(body.decode())
        if f.get("action") != ["downprocess"] or f.get("sign") != ["SIGN_OLD"] or f.get("ves") != ["1"]:
            return 200, {"Content-Type": "application/json"}, b'{"zt":0}'
        return 200, {"Content-Type": "application/json"}, json.dumps({"zt": 1, "dom": srv.state.base, "url": "/file/?old=1"}).encode()

    srv.state.routes["/ajaxm.php"] = ajax_old
    r = updater.resolve_lanzou_direct(srv.url("/s/old1"))
    check("旧版 ajaxm.php 接口解析成功", r["ok"] and r["url"] == srv.state.base + "/file/?old=1", str(r))

    # 失效页
    srv.state.routes["/s/dead"] = static(200, "<html><body>文件取消分享了</body></html>".encode(), "text/html")
    r = updater.resolve_lanzou_direct(srv.url("/s/dead"))
    check("失效分享链接 → 报错", (not r["ok"]) and "失效" in r.get("error", ""), str(r))
    r = updater.resolve_lanzou_direct("")
    check("空链接 → 报错", (not r["ok"]) and bool(r.get("error")))


def test_lanzou_download(srv: MockServer, tmp: Path):
    print("\n[5] 蓝奏云直链挑战重试与下载校验")
    srv.state.routes["/s/dl1"] = static(200, f"""<html><body><script>
        var isngis = 'SIGN_DL';
        $.ajax({{ url: '{srv.url("/ajaxfile.php")}?file=321', type: 'post',
                 data: {{ action:'downprocess', sign:'SIGN_DL', kd:1, p:'' }} }});
        </script></body></html>""".encode(), "text/html; charset=utf-8")

    def ajax_dl(handler, parsed, body):
        return 200, {"Content-Type": "application/json"}, json.dumps({
            "zt": 1, "dom": srv.state.base, "url": "?file=321&t=1"}).encode()

    srv.state.routes["/ajaxfile.php"] = ajax_dl
    gz_page = gzip.compress(f"<html><script>var arg1='{ARG1}';document.cookie='acw_sc__v2='+x;</script></html>".encode())
    plain_page = f"<!DOCTYPE html><html><script>var arg1='{ARG1}';</script></html>".encode()

    def make_direct(page: bytes, seen: dict):
        def direct(handler, parsed, body):
            cookie = handler.headers.get("Cookie") or ""
            if f"acw_sc__v2={ACW_EXPECT}" not in cookie:
                seen["challenge"] += 1
                return 200, {"Content-Type": "text/html; charset=utf-8"}, page
            seen["binary"] += 1
            seen["cookie"] = cookie
            seen["referer"] = handler.headers.get("Referer") or ""
            return 200, {"Content-Type": "application/octet-stream", "Content-Length": str(len(PE_BYTES))}, PE_BYTES
        return direct

    # 场景 A：明文挑战页
    seen = {"challenge": 0, "binary": 0, "cookie": "", "referer": ""}
    srv.state.routes["/file/"] = make_direct(plain_page, seen)
    prog = []
    logs = []
    dest = tmp / "lz_dl.exe"
    r = updater.download_lanzou(srv.url("/s/dl1"), dest, pwd="", sha256=PE_SHA, size=len(PE_BYTES),
                                progress=lambda d, t: prog.append((d, t)), log=logs.append)
    check("明文挑战页自动应答后下载成功", r["ok"] and dest.is_file() and dest.read_bytes() == PE_BYTES, str(r))
    check("挑战 1 轮后携带正确 acw_sc__v2 cookie 通过", seen["challenge"] == 1 and seen["binary"] == 1
          and seen["cookie"] == f"acw_sc__v2={ACW_EXPECT}", f"challenge={seen['challenge']} binary={seen['binary']} cookie={seen['cookie']}")
    check("带 Referer 请求直链", seen["referer"].endswith("/s/dl1"), seen["referer"])
    check("sha256 / size 正确", r.get("sha256") == PE_SHA and r.get("size") == len(PE_BYTES))
    check("进度回调收到累计字节", bool(prog) and prog[-1][0] == len(PE_BYTES) and prog[-1][1] == len(PE_BYTES))
    check("日志记录了自动应答挑战", any("校验" in s for s in logs), " | ".join(logs))

    # 场景 B：gzip 压缩的挑战页
    seen_gz = {"challenge": 0, "binary": 0, "cookie": "", "referer": ""}
    srv.state.routes["/file/"] = make_direct(gz_page, seen_gz)
    dest_gz = tmp / "lz_dl_gz.exe"
    r = updater.download_lanzou(srv.url("/s/dl1"), dest_gz, sha256=PE_SHA, size=len(PE_BYTES))
    check("gzip 挑战页也能解压并应答", r["ok"] and dest_gz.read_bytes() == PE_BYTES
          and seen_gz["challenge"] == 1 and seen_gz["binary"] == 1, f"{r.get('error', '')} {seen_gz}")
    srv.state.routes["/file/"] = make_direct(plain_page, {"challenge": 0, "binary": 0, "cookie": "", "referer": ""})

    # sha256 不一致：失败且不留下成品与 .part
    dest2 = tmp / "lz_bad.exe"
    r = updater.download_lanzou(srv.url("/s/dl1"), dest2, sha256="ff" * 32, size=len(PE_BYTES))
    check("sha256 不一致 → 失败", (not r["ok"]) and "sha256" in r.get("error", ""), str(r))
    check("失败后无残留文件", (not dest2.exists()) and (not (tmp / "lz_bad.exe.part").exists()))

    # 大小不一致
    dest3 = tmp / "lz_size.exe"
    r = updater.download_lanzou(srv.url("/s/dl1"), dest3, size=len(PE_BYTES) + 100)
    check("大小不一致 → 失败", (not r["ok"]) and "不完整" in r.get("error", ""), str(r))

    # 无法识别的 HTML 页
    srv.state.routes["/s/direct_bad"] = static(200, f"""<html><body><script>
        var isngis = 'SIGN_BAD';
        $.ajax({{ url: '{srv.url("/ajaxfile.php")}?file=9', type: 'post',
                 data: {{ action:'downprocess', sign:'SIGN_BAD', kd:1, p:'' }} }});
        </script></body></html>""".encode(), "text/html; charset=utf-8")
    srv.state.routes["/ajaxfile.php"] = static(200, json.dumps({"zt": 1, "dom": srv.state.base, "url": "?bad=1"}).encode(), "application/json")
    srv.state.routes["/file/"] = static(200, b"<html><body>unknown page</body></html>", "text/html")
    r = updater.download_lanzou(srv.url("/s/direct_bad"), tmp / "lz_unknown.exe")
    check("直链返回无法识别页面 → 失败", (not r["ok"]) and "无法识别" in r.get("error", ""), str(r))


def test_download_and_prepare(srv: MockServer, tmp: Path):
    print("\n[6] 普通下载与 prepare_exe_update 回退")
    env = EnvGuard()
    try:
        env.setenv("LOCALAPPDATA", str(tmp / "lad"))

        # download_file
        srv.state.routes["/files/app.exe"] = static(200, PE_BYTES)
        d1 = tmp / "df_ok.exe"
        prog = []
        r = updater.download_file(srv.url("/files/app.exe"), d1, sha256=PE_SHA, size=len(PE_BYTES),
                                  progress=lambda a, b: prog.append((a, b)))
        check("download_file 成功", r["ok"] and d1.read_bytes() == PE_BYTES and r["size"] == len(PE_BYTES), str(r))
        check("download_file 进度回调", bool(prog) and prog[-1][0] == len(PE_BYTES))

        d2 = tmp / "df_bad.exe"
        r = updater.download_file(srv.url("/files/app.exe"), d2, sha256="00" * 32)
        check("download_file sha256 不符 → 失败且无残留", (not r["ok"]) and not d2.exists() and not (tmp / "df_bad.exe.part").exists())
        r = updater.download_file(srv.url("/files/missing.exe"), tmp / "df_404.exe")
        check("download_file 404 → 失败", (not r["ok"]) and bool(r.get("error")))
        r = updater.download_file("", tmp / "df_empty.exe")
        check("download_file 空地址 → 失败", (not r["ok"]) and "缺少下载地址" in r.get("error", ""))

        # prepare_exe_update：蓝奏云为主源，但分享已失效 → 回退 GitHub 镜像
        env.patch(updater, "is_lanzou_url", lambda u: "/lz/" in str(u))
        srv.state.routes["/lz/dead"] = static(200, "<html>文件取消分享了</html>".encode(), "text/html; charset=utf-8")
        logs = []
        manifest = {"version": "1.5.5", "exe": {
            "url": srv.url("/lz/dead"), "pwd": "", "sha256": PE_SHA, "size": len(PE_BYTES),
            "mirrors": [srv.url("/files/app.exe")]}}
        r = updater.prepare_exe_update(manifest, "1.5.4", log=logs.append)
        check("主源蓝奏云失效 → 回退镜像成功", r["ok"] and r.get("source") == srv.url("/files/app.exe"), str(r))
        check("回退后的文件位于更新目录 app-1.5.5.exe", r["ok"] and Path(r["path"]) == updater.update_dir() / "app-1.5.5.exe"
              and Path(r["path"]).read_bytes() == PE_BYTES, r.get("path", ""))
        check("回退日志包含切换备用源提示", any("切换备用下载源" in s for s in logs), " | ".join(logs))

        # 主源成功（蓝奏云走挑战流程）优先于镜像
        srv.state.routes["/lz/ok"] = static(200, f"""<html><body><script>
            var isngis = 'SIGN_OK';
            $.ajax({{ url: '{srv.url("/ajaxfile.php")}?file=42', type: 'post',
                     data: {{ action:'downprocess', sign:'SIGN_OK', kd:1, p:'' }} }});
            </script></body></html>""".encode(), "text/html; charset=utf-8")
        srv.state.routes["/ajaxfile.php"] = static(200, json.dumps({"zt": 1, "dom": srv.state.base, "url": "?lzok=1"}).encode(), "application/json")
        srv.state.routes["/file/"] = static(200, PE_BYTES)
        manifest2 = {"version": "1.5.6", "exe": {
            "url": srv.url("/lz/ok"), "pwd": "", "sha256": PE_SHA, "size": len(PE_BYTES),
            "mirrors": [srv.url("/files/app.exe")]}}
        r = updater.prepare_exe_update(manifest2, "1.5.4")
        check("蓝奏云主源可用时不走镜像", r["ok"] and r.get("source") == srv.url("/lz/ok"), str(r))

        # 非 PE 文件被拒绝
        srv.state.routes["/files/notpe.exe"] = static(200, b"<html>this is not an exe</html>", "text/html")
        r = updater.prepare_exe_update({"version": "1.5.7", "exe": {"url": srv.url("/files/notpe.exe")}}, "1.5.4")
        check("非 Windows 程序被拒绝", (not r["ok"]) and "有效的 Windows 程序" in r.get("error", ""), str(r))

        # 全部失败 → 合并错误
        r = updater.prepare_exe_update({"version": "1.5.8", "exe": {
            "url": srv.url("/lz/dead"), "mirrors": [srv.url("/files/notpe.exe")]}}, "1.5.4")
        check("主源与镜像全部失败 → 合并错误信息", (not r["ok"]) and "蓝奏云" in r["error"] and "备用源" in r["error"], r.get("error", ""))
        r = updater.prepare_exe_update({"version": "1.5.8", "exe": {}}, "1.5.4")
        check("清单无 exe 地址 → 报错", (not r["ok"]) and "未提供" in r.get("error", ""))
    finally:
        env.restore()


def test_batch():
    print("\n[7] apply_update.bat 生成")
    text = updater.build_apply_batch(r"C:\New Folder\新版.exe", r"C:\App 100%\老张的屏幕拓展工具.exe",
                                     args=["--port", "9500", "--token", "AB CD", "--note", "50%"], pid=4321)
    check("等待旧进程退出", 'set "WAITPID=4321"' in text and 'tasklist /FI "PID eq %WAITPID%"' in text and ":wait" in text)
    check("使用 copy 到 .new 再 move 覆盖", 'copy /y "%NEW%" "%TARGET%.new"' in text and 'move /y "%TARGET%.new" "%TARGET%"' in text)
    check("路径中的 % 被转义", "%TARGET%" in text and 'set "TARGET=C:\\App 100%%\\老张的屏幕拓展工具.exe"' in text, text.splitlines()[2])
    check("带引号转义参数重新启动", 'start "" "%TARGET%" --port 9500 --token "AB CD" --note 50%%' in text,
          [l for l in text.splitlines() if l.startswith("start")][0])
    check("清理残留并自删", 'del "%TARGET%.new"' in text and 'del "%~f0"' in text)
    gbk_ok = True
    try:
        text.encode("gbk")
    except Exception:
        gbk_ok = False
    check("可 GBK 编码（中文路径可靠）", gbk_ok)
    check("CRLF 换行", "\r\n" in text and text.endswith("\r\n"))


def test_updater_state(srv: MockServer, tmp: Path):
    print("\n[8] Updater 状态机与自动更新策略")
    manifest = {
        "version": "1.5.5",
        "notes": "修复若干问题",
        "published": "2026-12-22",
        "exe": {"url": srv.url("/files/app.exe"), "sha256": PE_SHA, "size": len(PE_BYTES)},
        "apk": {"url": srv.url("/files/app.apk"), "sha256": "00" * 32, "size": 10},
    }
    srv.state.routes["/update.json"] = static(200, json.dumps(manifest).encode(), "application/json")
    srv.state.routes["/files/app.exe"] = static(200, PE_BYTES)
    url = srv.url("/update.json")
    logs: list[str] = []

    # 1.5.4 → 发现新版
    u = updater.Updater("1.5.4", auto=True, manifest_url=url, log=logs.append)
    st0 = u.status()
    check("初始状态 idle", st0["state"] == "idle" and st0["current"] == "1.5.4" and st0["available"] is False)
    need_keys = {"current", "latest", "available", "state", "message", "error", "notes", "published", "source",
                 "checkedAt", "auto", "canAutoUpdate", "progress", "exeUrl", "apkUrl", "size"}
    check("status 字段齐全", need_keys.issubset(st0.keys()), str(sorted(need_keys - set(st0.keys()))))
    st = u.check()
    check("check → available", st["state"] == "available" and st["available"] and st["latest"] == "1.5.5"
          and st["notes"] == "修复若干问题" and st["size"] == len(PE_BYTES), f"{st['state']} {st['message']}")
    check("source 记录清单来源", st["source"] == url)
    check("日志记录了发现新版本", any("发现新版本 v1.5.5" in s for s in logs))

    # 已是最新
    u2 = updater.Updater("1.5.5", auto=True, manifest_url=url, log=logs.append)
    st = u2.check()
    check("1.5.5 → uptodate", st["state"] == "uptodate" and not st["available"], f"{st['state']} {st['message']}")

    # 清单失败
    u3 = updater.Updater("1.5.4", manifest_url=srv.url("/nope.json"), log=logs.append)
    st = u3.check()
    check("清单获取失败 → error", st["state"] == "error" and bool(st["error"]), f"{st['state']} {st['error']}")

    # 源码运行不支持自动替换（且错误信息不被 status 空 error 覆盖）
    env = EnvGuard()
    try:
        env.patch(updater, "is_frozen", lambda: False)
        env.patch(updater, "current_exe", lambda: None)
        r = u.apply()
        check("源码运行 apply → 拒绝并给出原因", (r.get("ok") is False) and "源码运行" in r.get("error", ""), str(r.get("error")))
        r2 = u.apply()
        check("错误提示未被 status 覆盖", "源码运行" in (r2.get("error") or ""), str(r2.get("error")))

        # 自动更新：冻结模拟
        fake_exe = tmp / "app" / "老张的屏幕拓展工具.exe"
        fake_exe.parent.mkdir(parents=True, exist_ok=True)
        fake_exe.write_bytes(b"MZ old")
        calls = []

        def fake_prepare(m, cur, progress=None, log=None):
            if progress:
                progress(50, 100)
                progress(100, 100)
            return {"ok": True, "path": str(tmp / "new.exe"), "size": 100, "sha256": PE_SHA, "source": m["exe"]["url"]}

        def fake_apply(new_exe, target_exe=None, args=None, pid=None):
            calls.append({"new": new_exe, "target": target_exe, "args": args, "pid": pid})
            return {"ok": True, "bat": "x.bat"}

        env.patch(updater, "is_frozen", lambda: True)
        env.patch(updater, "current_exe", lambda: fake_exe)
        env.patch(updater, "prepare_exe_update", fake_prepare)
        env.patch(updater, "apply_exe_update", fake_apply)

        # 设备占用 → 不立即更新
        u4 = updater.Updater("1.5.4", auto=True, manifest_url=url, log=logs.append, is_busy=lambda: True)
        st = u4.auto_cycle()
        check("设备使用中 → 保持 available 并提示稍后更新", st["state"] == "available" and "设备使用中" in st["message"], st["message"])
        check("设备使用中未触发替换", len(calls) == 0)

        # 空闲 → 自动下载并进入 restarting
        u5 = updater.Updater("1.5.4", auto=True, manifest_url=url, log=logs.append,
                             is_busy=lambda: False, relaunch_args=["--port", "9500", "--token", "T1"])
        st = u5.auto_cycle()
        check("空闲 → 自动开始更新", st["state"] in ("downloading", "applying", "restarting"), st["state"])
        t0 = time.time()
        while time.time() - t0 < 3 and u5.status()["state"] != "restarting":
            time.sleep(0.02)
        st = u5.status()
        check("自动更新完成 → restarting", st["state"] == "restarting" and st["progress"]["percent"] == 100,
              f"{st['state']} {st['message']} pct={st['progress']['percent']}")
        check("替换调用携带目标 exe / 重启参数 / 旧进程 pid", len(calls) == 1 and calls[0]["target"] == fake_exe
              and calls[0]["args"] == ["--port", "9500", "--token", "T1"] and calls[0]["pid"] == os.getpid(), str(calls))
        check("日志记录开始自动更新与重启", any("开始自动下载并更新" in s for s in logs) and any("正在重启以完成更新" in s for s in logs))

        # 自动更新关闭 → 只提示不下载
        calls.clear()
        u6 = updater.Updater("1.5.4", auto=False, manifest_url=url, log=logs.append, is_busy=lambda: False)
        st = u6.auto_cycle()
        check("自动更新关闭 → 保持 available 不下载", st["state"] == "available" and len(calls) == 0, st["state"])
        u6.set_auto(True)
        check("set_auto 持久开关", u6.status()["auto"] is True)

        # 下载失败 → error
        env.patch(updater, "prepare_exe_update", lambda *a, **k: {"ok": False, "error": "模拟下载失败"})
        u7 = updater.Updater("1.5.4", auto=True, manifest_url=url, log=logs.append, is_busy=lambda: False)
        u7.auto_cycle()
        t0 = time.time()
        while time.time() - t0 < 3 and u7.status()["state"] != "error":
            time.sleep(0.02)
        st = u7.status()
        check("自动更新下载失败 → error 且保留原因", st["state"] == "error" and "模拟下载失败" in st["error"], f"{st['state']} {st['error']}")

        # 替换失败 → error
        env.patch(updater, "prepare_exe_update", fake_prepare)
        env.patch(updater, "apply_exe_update", lambda *a, **k: {"ok": False, "error": "无法写入目标"})
        u8 = updater.Updater("1.5.4", auto=True, manifest_url=url, log=logs.append, is_busy=lambda: False)
        u8.auto_cycle()
        t0 = time.time()
        while time.time() - t0 < 3 and u8.status()["state"] != "error":
            time.sleep(0.02)
        st = u8.status()
        check("替换失败 → error 且保留原因", st["state"] == "error" and "无法写入目标" in st["error"], f"{st['state']} {st['error']}")

        # 后台自动检查线程：延迟后检查一次，可被 stop 终止
        env.patch(updater, "is_frozen", lambda: False)
        env.patch(updater, "current_exe", lambda: None)
        u9 = updater.Updater("1.5.4", auto=True, manifest_url=url, log=logs.append)
        u9.start_auto(delay=0.05)
        t0 = time.time()
        while time.time() - t0 < 3 and u9.status()["state"] in ("idle", "checking"):
            time.sleep(0.02)
        check("start_auto 后台线程自动检查到新版", u9.status()["state"] == "available", u9.status()["state"])
        t_start = u9._thread
        u9.start_auto(delay=0.05)
        check("start_auto 不重复起线程", u9._thread is t_start)
        u9.stop()
        check("stop 后线程退出", (not u9._thread.is_alive()) or (t_start.join(3), not t_start.is_alive())[1])
    finally:
        env.restore()


def test_cleanup(tmp: Path):
    print("\n[9] cleanup_leftovers 残留清理")
    env = EnvGuard()
    try:
        env.setenv("LOCALAPPDATA", str(tmp / "lad2"))
        d = updater.update_dir()
        fake_exe = tmp / "clean" / "app.exe"
        fake_exe.parent.mkdir(parents=True, exist_ok=True)
        fake_exe.write_bytes(b"MZ")
        (fake_exe.parent / "app.exe.new").write_bytes(b"MZ new")
        for name in ("app-1.5.5.exe", "app-1.5.5.exe.part", "apply_update.bat", "keep.txt"):
            (d / name).write_bytes(b"x")
        updater.cleanup_leftovers(fake_exe)
        check("exe.new 被清理", not (fake_exe.parent / "app.exe.new").exists())
        check("更新目录 app-*.exe / .part / bat 被清理",
              not (d / "app-1.5.5.exe").exists() and not (d / "app-1.5.5.exe.part").exists() and not (d / "apply_update.bat").exists())
        check("无关文件保留", (d / "keep.txt").exists())
        check("目标 exe 本身保留", fake_exe.exists())
    finally:
        env.restore()


def test_real_lanzou(tmp: Path):
    url = os.environ.get("SS_LZ_URL", "").strip()
    if not url:
        print("\n[10] 真实蓝奏云端到端：未设置 SS_LZ_URL，跳过")
        return
    pwd = os.environ.get("SS_LZ_PWD", "").strip()
    sha = os.environ.get("SS_LZ_SHA256", "").strip()
    print("\n[10] 真实蓝奏云端到端下载")
    dest = tmp / "real_lz.bin"
    r = updater.download_lanzou(url, dest, pwd=pwd, sha256=sha, log=lambda s: print("      " + s))
    check("真实蓝奏云链接解析并下载成功", r["ok"] and dest.is_file() and dest.stat().st_size > 0, str(r))
    if r["ok"]:
        print(f"      size={r['size']} sha256={r['sha256']}")


def main():
    print("===== 更新器测试开始 =====")
    tmp = Path(tempfile.mkdtemp(prefix="ss_upd_test_"))
    srv = MockServer()
    try:
        test_versions()
        test_parse_manifest()
        test_fetch_manifest(srv)
        test_manifest_race(srv)
        test_lanzou_parse(srv)
        test_lanzou_download(srv, tmp)
        test_download_and_prepare(srv, tmp)
        test_batch()
        test_updater_state(srv, tmp)
        test_cleanup(tmp)
        test_real_lanzou(tmp)
    finally:
        srv.close()
        shutil.rmtree(tmp, ignore_errors=True)
    passed = sum(1 for _, ok in results if ok)
    print(f"\n===== 更新器测试: {passed}/{len(results)} 通过 =====")
    sys.exit(0 if passed == len(results) else 1)


if __name__ == "__main__":
    main()
