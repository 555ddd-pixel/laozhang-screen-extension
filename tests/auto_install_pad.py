"""等待平板重新上线后自动安装 APK 并启动 App。

用法: python tests/auto_install_pad.py [等待秒数]
"""
import os
import subprocess
import sys
import time

ADB = r"C:\Users\Administrator\AndroidDev\sdk\platform-tools\adb.exe"
SERIAL = "IN7XPJFA4TPFJF6H"
APK = r"C:\Users\Administrator\WorkBuddy\2026-12-22-14-30-04\second-screen\dist\老张的屏幕拓展工具-1.5.0-release.apk"
PKG = "com.secondscreen"
ACT = "com.secondscreen/.MainActivity"
SHOT = r"C:\Users\Administrator\WorkBuddy\2026-12-22-14-30-04\second-screen\tests\pad_install.png"


def run(args, timeout=15, binary=False):
    try:
        p = subprocess.run(args, capture_output=True, timeout=timeout)
        out = p.stdout if binary else (p.stdout or b"").decode("utf-8", "replace") + (p.stderr or b"").decode("utf-8", "replace")
        return p.returncode, out
    except subprocess.TimeoutExpired:
        return -1, b"" if binary else "TIMEOUT"


def dev_state():
    rc, out = run([ADB, "devices"], timeout=12)
    for line in out.splitlines():
        parts = line.split()
        if len(parts) >= 2 and parts[0] == SERIAL:
            return parts[1]
    return None


def main():
    wait_s = int(sys.argv[1]) if len(sys.argv) > 1 else 600
    t0 = time.time()
    last = object()
    print(f"waiting up to {wait_s}s for {SERIAL} ...", flush=True)
    while time.time() - t0 < wait_s:
        st = dev_state()
        if st != last:
            print(f"[{time.time() - t0:5.1f}s] state={st}", flush=True)
            last = st
        if st == "device":
            print("device online, installing ...", flush=True)
            rc, out = run([ADB, "-s", SERIAL, "install", "-r", APK], timeout=180)
            print("install rc=", rc, out.strip()[-600:], flush=True)
            if rc != 0 or "Success" not in out:
                print("INSTALL_FAILED", flush=True)
                return 1
            rc, out = run([ADB, "-s", SERIAL, "shell", "pm", "path", PKG], timeout=15)
            print("pm path:", out.strip(), flush=True)
            rc, out = run([ADB, "-s", SERIAL, "shell", "dumpsys", "package", PKG], timeout=15)
            ver = [l.strip() for l in out.splitlines() if "versionName" in l]
            print("version:", ver[:1], flush=True)
            run([ADB, "-s", SERIAL, "shell", "am", "force-stop", PKG], timeout=10)
            rc, out = run([ADB, "-s", SERIAL, "shell", "am", "start", "-n", ACT], timeout=15)
            print("am start rc=", rc, out.strip()[:200], flush=True)
            time.sleep(2.5)
            rc, raw = run([ADB, "-s", SERIAL, "exec-out", "screencap", "-p"], timeout=20, binary=True)
            if rc == 0 and raw[:4] == b"\x89PNG":
                open(SHOT, "wb").write(raw)
                print("screenshot saved:", SHOT, len(raw), "bytes", flush=True)
            else:
                print("screenshot failed rc=", rc, "bytes=", len(raw), flush=True)
            rc, out = run([ADB, "-s", SERIAL, "shell", "dumpsys", "window"], timeout=15)
            for l in out.splitlines():
                if "mCurrentFocus" in l:
                    print(l.strip(), flush=True)
                    break
            print("DONE", flush=True)
            return 0
        time.sleep(1.5)
    print("TIMEOUT waiting for device", flush=True)
    return 2


if __name__ == "__main__":
    sys.exit(main())
