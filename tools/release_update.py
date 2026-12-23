# -*- coding: utf-8 -*-
"""发布新版更新清单：
  1. 读取 dist/老张的屏幕拓展工具.exe 与 dist/老张的屏幕拓展工具-<版本>-release.apk（sha256 / 大小）
  2. 上传到蓝奏云网盘（主下载源，国内速度快），取得分享链接与提取码
  3. 生成仓库根目录 update.json（主源=蓝奏云，mirrors=GitHub raw 镜像）
  4. 用程序内置更新器（pc/core/updater.py）按清单真实下载并校验新版 exe，确认自动更新链路可用

用法：
  python tools/release_update.py --notes "本次更新说明" [--version 1.5.5] [--version-code 10]
                                 [--skip-verify] [--no-upload] [--push]
  --no-upload  不重新上传蓝奏云，复用现有 update.json 中的蓝奏云地址（仅更新哈希/说明/镜像）
  --push       生成并校验成功后自动 git add / commit / push update.json
"""
from __future__ import annotations

import argparse
import datetime as _dt
import hashlib
import json
import re
import shutil
import subprocess
import sys
import urllib.parse
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PC = ROOT / "pc"
TOOLS = ROOT / "tools"
sys.path.insert(0, str(PC))
sys.path.insert(0, str(TOOLS))

from core import updater  # noqa: E402

REPO = updater.REPO
EXE_NAME = "老张的屏幕拓展工具.exe"
DIST = ROOT / "dist"
MANIFEST = ROOT / "update.json"


def sha256_of(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def detect_version() -> tuple[str, int]:
    app = (PC / "app.py").read_text(encoding="utf-8", errors="replace")
    m = re.search(r'^VERSION\s*=\s*"([^"]+)"', app, re.M)
    ver = m.group(1) if m else ""
    gradle = (ROOT / "android" / "app" / "build.gradle.kts").read_text(encoding="utf-8", errors="replace")
    m2 = re.search(r'versionCode\s*=\s*(\d+)', gradle)
    vc = int(m2.group(1)) if m2 else 0
    return ver, vc


def raw_url(filename: str) -> str:
    return f"https://raw.githubusercontent.com/{REPO}/main/dist/{urllib.parse.quote(filename)}"


def lanzou_file_id(share_url: str, timeout: float = 15.0) -> str:
    """从蓝奏云分享页 HTML 中提取数字文件 ID（用于删除旧上传）。"""
    import urllib.request
    try:
        req = urllib.request.Request(str(share_url), headers={"User-Agent": updater.BROWSER_UA})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            html = r.read(512 * 1024).decode("utf-8", "replace")
    except Exception:
        return ""
    m = re.search(r"ajaxfile\.php\?file=(\d+)", html) or re.search(r"file_id['\"]?\s*[:=]\s*['\"]?(\d+)", html)
    return m.group(1) if m else ""


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="生成 update.json：蓝奏云主源 + GitHub 镜像")
    ap.add_argument("--version", default="")
    ap.add_argument("--version-code", type=int, default=0)
    ap.add_argument("--notes", default="")
    ap.add_argument("--skip-verify", action="store_true", help="跳过真实下载校验")
    ap.add_argument("--no-upload", action="store_true", help="复用现有 update.json 的蓝奏云链接")
    ap.add_argument("--push", action="store_true", help="校验成功后自动提交并推送 update.json")
    args = ap.parse_args(argv)

    det_ver, det_vc = detect_version()
    version = (args.version or det_ver).strip()
    version_code = args.version_code or det_vc
    if not version:
        print("[发布] 无法确定版本号，请用 --version 指定")
        return 2
    if det_ver and version != det_ver:
        print(f"[发布] 警告：--version={version} 与 pc/app.py 的 VERSION={det_ver} 不一致")
    notes = args.notes.strip()
    if not notes:
        print("[发布] 缺少 --notes 更新说明")
        return 2

    exe_path = DIST / EXE_NAME
    apk_name = f"老张的屏幕拓展工具-{version}-release.apk"
    apk_path = DIST / apk_name
    for p in (exe_path, apk_path):
        if not p.is_file():
            print(f"[发布] 缺少成品：{p}")
            return 2

    exe_sha, exe_size = sha256_of(exe_path), exe_path.stat().st_size
    apk_sha, apk_size = sha256_of(apk_path), apk_path.stat().st_size
    print(f"[发布] 版本 v{version} (versionCode {version_code})")
    print(f"[发布] exe: {exe_path.name} {exe_size} 字节 sha256={exe_sha}")
    print(f"[发布] apk: {apk_path.name} {apk_size} 字节 sha256={apk_sha}")

    old = {}
    if MANIFEST.is_file():
        try:
            old = json.loads(MANIFEST.read_text(encoding="utf-8"))
        except Exception:
            old = {}

    lz_exe = lz_apk = None
    if args.no_upload:
        if str(old.get("version")) == version and (old.get("exe") or {}).get("url") and (old.get("apk") or {}).get("url"):
            lz_exe = dict(old["exe"])
            lz_apk = dict(old["apk"])
            print("[发布] 复用现有 update.json 的蓝奏云地址")
        else:
            print("[发布] --no-upload 需要 update.json 已有同版本的蓝奏云地址")
            return 2
    else:
        import lanzou_upload  # noqa: E402
        cli = lanzou_upload.LanzouClient()
        info = cli.user_info()
        if info.get("zt") != 1:
            print(f"[发布] 蓝奏云登录态无效：{info}")
            return 2
        print(f"[发布] 蓝奏云账号：{info.get('usename')}  域名：{info.get('userdomain')}")

        def _progress(done, total):
            if total:
                print(f"\r        上传 {done * 100 // total}% ", end="", flush=True)

        uploaded_ids: list[str] = []
        try:
            print("[发布] 上传 exe 到蓝奏云…")
            lz_exe = cli.upload_with_pwd(exe_path, progress=_progress)
            print()
            uploaded_ids.append(lz_exe["id"])
            print(f"        → {lz_exe['url']}  提取码 {lz_exe['pwd']}")
            print("[发布] 上传 APK 到蓝奏云…")
            lz_apk = cli.upload_with_pwd(apk_path, progress=_progress)
            print()
            uploaded_ids.append(lz_apk["id"])
            print(f"        → {lz_apk['url']}  提取码 {lz_apk['pwd']}")
            # 同一版本重新发布：删除上一轮上传到蓝奏云的旧文件，避免重复占用
            if str(old.get("version")) == version:
                for kind in ("exe", "apk"):
                    old_url = str((old.get(kind) or {}).get("url") or "")
                    new_url = (lz_exe if kind == "exe" else lz_apk)["url"]
                    if old_url and old_url != new_url:
                        old_id = lanzou_file_id(old_url)
                        if old_id and old_id not in uploaded_ids:
                            try:
                                print(f"[发布] 清理旧版蓝奏云文件（{kind} id={old_id}）：{cli.delete(old_id)}")
                            except Exception as de:  # noqa: BLE001
                                print(f"[发布] 清理旧文件 {old_id} 失败（忽略）：{de}")
        except Exception as e:  # noqa: BLE001
            print(f"\n[发布] 上传失败：{e}")
            for fid in uploaded_ids:
                try:
                    print(f"[发布] 回滚删除已上传文件 {fid}: {cli.delete(fid)}")
                except Exception as de:  # noqa: BLE001
                    print(f"[发布] 回滚删除 {fid} 失败：{de}")
            return 1

    now = _dt.datetime.now().astimezone()
    manifest = {
        "version": version,
        "notes": notes,
        "published": now.isoformat(timespec="seconds"),
        "exe": {
            "url": lz_exe["url"],
            "pwd": lz_exe.get("pwd", ""),
            "sha256": exe_sha,
            "size": exe_size,
            "mirrors": [raw_url(exe_path.name)],
        },
        "apk": {
            "url": lz_apk["url"],
            "pwd": lz_apk.get("pwd", ""),
            "sha256": apk_sha,
            "size": apk_size,
            "versionCode": int(version_code),
            "mirrors": [raw_url(apk_name)],
        },
    }
    MANIFEST.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"[发布] 已写出 {MANIFEST}")

    if not args.skip_verify:
        print("[发布] 按清单用内置更新器真实下载校验（走蓝奏云主源）…")
        parsed = updater.parse_manifest(MANIFEST.read_bytes(), "")
        if parsed["version"] != version:
            print("[发布] 校验失败：清单版本解析不一致")
            return 1
        logs: list[str] = []
        res = updater.prepare_exe_update(parsed, "", log=logs.append)
        for line in logs:
            print("        " + line)
        if not res.get("ok"):
            print(f"[发布] 校验失败：{res.get('error')}")
            return 1
        ok_exe = (res.get("sha256") == exe_sha and res.get("size") == exe_size
                  and res.get("source") == lz_exe["url"])
        print(f"        exe 下载校验：{'通过' if ok_exe else '不通过'} source={res.get('source')} sha={res.get('sha256')[:16]}…")
        if not ok_exe:
            print("[发布] 校验失败：蓝奏云下载内容与本地成品不一致")
            return 1
        r_apk = updater.resolve_lanzou_direct(lz_apk["url"], lz_apk.get("pwd", ""))
        print(f"        apk 蓝奏云直链解析：{'通过' if r_apk.get('ok') else '失败 ' + str(r_apk.get('error'))}")
        if not r_apk.get("ok"):
            return 1
        try:
            updater.cleanup_leftovers()
        except Exception:
            pass
        print("[发布] 自动更新链路校验通过（蓝奏云主源可用，提取码有效）")

    if args.push:
        def git(*a):
            print("[发布] git " + " ".join(a))
            return subprocess.run(["git", "-C", str(ROOT), *a]).returncode

        rc = git("add", "update.json")
        if rc == 0:
            rc = git("commit", "-m", f"发布 v{version} 更新清单 update.json（蓝奏云主源）")
        if rc == 0:
            rc = git("push", "origin", "main")
        if rc != 0:
            print("[发布] git 提交/推送失败，请手动处理")
            return 1

    print("[发布] 完成。")
    print("        下一步：确认已提交并推送 update.json 到 main（客户端从 raw.githubusercontent.com / jsDelivr 拉取）。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
