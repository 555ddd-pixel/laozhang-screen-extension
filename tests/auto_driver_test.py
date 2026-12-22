# -*- coding: utf-8 -*-
"""启动自动提权 + 自动准备虚拟显示器驱动 单元测试。

覆盖（不弹出真实 UAC，全部通过 monkeypatch 验证流程）：
  1. driver_status / ensure_driver：已装直接复用；未装自动调用安装（成功/失败）
  2. request_elevation：源码模式 / 打包模式命令行拼装、UAC 取消(返回码<=32)与成功(>32)
  3. auto_prepare_driver：启动后台流程（已装 / 非管理员 / 管理员自动安装成功/失败）
  4. set_display_mode：DisplaySwitch 无法调用时给出明确错误
运行: python tests/auto_driver_test.py
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PC = ROOT / "pc"
if str(PC) not in sys.path:
    sys.path.insert(0, str(PC))

import app  # noqa: E402
from core import vdisplay  # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append((name, ok))
    print(("  [PASS] " if ok else "  [FAIL] ") + name + (f"  -> {detail}" if detail else ""), flush=True)


class _Patch:
    """临时替换模块属性，退出时还原。"""

    def __init__(self, obj, name, value):
        self.obj, self.name, self.value = obj, name, value
        self.old = None

    def __enter__(self):
        self.old = getattr(self.obj, self.name)
        setattr(self.obj, self.name, self.value)
        return self

    def __exit__(self, *exc):
        setattr(self.obj, self.name, self.old)
        return False


def test_driver_status_and_ensure():
    st = vdisplay.driver_status()
    check("driver_status 字段齐全", all(k in st for k in ("supported", "admin", "present", "active")), str(st))
    check("driver_status 在当前环境已装驱动/管理员", st.get("present") is True and st.get("admin") is True, str(st))

    res = vdisplay.ensure_driver()
    check("ensure_driver 已安装时幂等返回 ok/already",
          bool(res.get("ok")) and bool(res.get("already")) and not res.get("installed"), str(res))

    calls = []

    def fake_install_ok():
        calls.append("install")
        return True, "虚拟显示器驱动安装成功"

    with _Patch(vdisplay, "vdd_present", lambda: False), _Patch(vdisplay, "install_vdd", fake_install_ok):
        res = vdisplay.ensure_driver()
    check("ensure_driver 未装时自动安装成功", bool(res.get("ok")) and bool(res.get("installed")) and calls == ["install"], str(res))

    with _Patch(vdisplay, "vdd_present", lambda: False), _Patch(vdisplay, "install_vdd", lambda: (False, "需要以管理员身份运行")):
        res = vdisplay.ensure_driver()
    check("ensure_driver 安装失败返回原因", not res.get("ok") and "管理员" in str(res.get("message")), str(res))


def test_request_elevation():
    calls = []

    def fake_shell(exe, params, cwd):
        calls.append((exe, params, cwd))
        return 5  # 用户在 UAC 弹窗点了「否」

    entry = str(Path(app.__file__).resolve())
    with _Patch(vdisplay, "_shell_execute_runas", fake_shell):
        ok, code = vdisplay.request_elevation(["--port", "9499", "--token", "ABC123", "--elevated"], entry=entry)
    check("request_elevation 用户取消 UAC 返回 False/5", (ok, code) == (False, 5), f"{ok},{code}")
    exe, params, cwd = calls[-1] if calls else ("", "", "")
    check("源码模式命令行含 app.py 与全部参数", entry in params and "--port 9499" in params and "--elevated" in params,
          params)
    check("源码模式使用当前解释器并保留工作目录", exe == sys.executable and cwd == os.getcwd(), f"{exe} | {cwd}")

    calls.clear()
    with _Patch(vdisplay, "_shell_execute_runas", lambda exe, params, cwd: (calls.append((exe, params)), 42)[1]):
        ok, code = vdisplay.request_elevation(["--elevated"])
    check("request_elevation UAC 已拉起返回 True/42", (ok, code) == (True, 42) and len(calls) == 1, f"{ok},{code}")

    # 打包模式（sys.frozen=True）：不能再把脚本路径当参数，直接启动 exe 自己
    calls.clear()
    old_frozen = getattr(sys, "frozen", None)
    try:
        setattr(sys, "frozen", True)
        with _Patch(vdisplay, "_shell_execute_runas", fake_shell):
            ok, code = vdisplay.request_elevation(["--port", "9499", "--elevated"], entry=entry)
        params = calls[-1][1] if calls else ""
        check("打包模式参数不含脚本路径，仅透传参数", params == "--port 9499 --elevated", params)
    finally:
        if old_frozen is None:
            try:
                delattr(sys, "frozen")
            except Exception:
                pass
        else:
            setattr(sys, "frozen", old_frozen)


def test_auto_prepare_driver():
    logs = []

    def log(s):
        logs.append(s)

    # 1) 已安装 → 不触发安装
    called = []
    with _Patch(vdisplay, "vdd_present", lambda: True), \
         _Patch(vdisplay, "ensure_driver", lambda: called.append(1) or {"ok": True, "message": "x"}):
        res = app.auto_prepare_driver(log=log)
    check("启动准备：已安装直接跳过", bool(res.get("ok")) and bool(res.get("already")) and not called
          and any("已就绪" in x for x in logs), " / ".join(logs))

    # 2) 未装且非管理员 → 不安装并提示
    logs.clear(); called.clear()
    with _Patch(vdisplay, "vdd_present", lambda: False), _Patch(vdisplay, "is_admin", lambda: False), \
         _Patch(vdisplay, "ensure_driver", lambda: called.append(1) or {"ok": True}):
        res = app.auto_prepare_driver(log=log)
    check("启动准备：非管理员不尝试安装", not res.get("ok") and not called
          and any("管理员" in x for x in logs), " / ".join(logs))

    # 3) 未装且是管理员 → 自动安装成功
    logs.clear(); called.clear()
    with _Patch(vdisplay, "vdd_present", lambda: False), _Patch(vdisplay, "is_admin", lambda: True), \
         _Patch(vdisplay, "ensure_driver", lambda: called.append(1) or
                {"ok": True, "already": False, "installed": True, "message": "虚拟显示器驱动安装成功"}):
        res = app.auto_prepare_driver(log=log)
    check("启动准备：管理员自动安装成功并记录日志", bool(res.get("ok")) and bool(res.get("installed"))
          and called == [1] and any("自动安装完成" in x for x in logs), " / ".join(logs))

    # 4) 安装失败 → 日志写明原因
    logs.clear()
    with _Patch(vdisplay, "vdd_present", lambda: False), _Patch(vdisplay, "is_admin", lambda: True), \
         _Patch(vdisplay, "ensure_driver", lambda: {"ok": False, "message": "SetupDiCreateDeviceInfo 失败"}):
        res = app.auto_prepare_driver(log=log)
    check("启动准备：安装失败记录具体原因", not res.get("ok")
          and any("自动安装失败" in x and "SetupDiCreateDeviceInfo" in x for x in logs), " / ".join(logs))


def test_switch_failure_message():
    with _Patch(vdisplay, "_safe_monitors", lambda: []), _Patch(vdisplay, "switch_mode", lambda mode: False):
        res = vdisplay.set_display_mode("extend")
    check("DisplaySwitch 无法调用时返回明确错误",
          not res.get("ok") and "DisplaySwitch" in str(res.get("message")), str(res.get("message")))


def main():
    print(f"版本: app={app.VERSION} server={__import__('server').VERSION}")
    test_driver_status_and_ensure()
    test_request_elevation()
    test_auto_prepare_driver()
    test_switch_failure_message()
    passed = sum(1 for _, ok in results if ok)
    print(f"\n===== 自动提权/驱动准备测试: {passed}/{len(results)} 通过 =====")
    if passed != len(results):
        sys.exit(2)


if __name__ == "__main__":
    main()
