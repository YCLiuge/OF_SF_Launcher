"""Exercise update discovery, consent, verified replacement, restart and rollback on private copies."""
import ctypes as c
from ctypes import wintypes as w
import hashlib
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile
import uuid

from home_ui import enum_proc, put, text, user, wait, window_for

ROOT = Path(__file__).resolve().parents[1]
TITLE = "开放空间 · OF Launcher"
kernel = c.WinDLL("kernel32", use_last_error=True)
kernel.OpenProcess.argtypes = (w.DWORD, w.BOOL, w.DWORD)
kernel.OpenProcess.restype = w.HANDLE
kernel.CloseHandle.argtypes = (w.HANDLE,)
kernel.QueryFullProcessImageNameW.argtypes = (w.HANDLE, w.DWORD, w.LPWSTR, c.POINTER(w.DWORD))
kernel.CreateEventW.argtypes = (w.LPVOID, w.BOOL, w.BOOL, w.LPCWSTR)
kernel.CreateEventW.restype = w.HANDLE
kernel.WaitForSingleObject.argtypes = (w.HANDLE, w.DWORD)
user.GetWindowTextW.argtypes = (w.HWND, w.LPWSTR, c.c_int)


def private_home(target):
    found = []
    @enum_proc
    def visit(hwnd, _):
        title = c.create_unicode_buffer(80)
        user.GetWindowTextW(hwnd, title, len(title))
        if title.value == TITLE:
            pid = w.DWORD()
            user.GetWindowThreadProcessId(hwnd, c.byref(pid))
            handle = kernel.OpenProcess(0x1000, False, pid.value)
            if handle:
                try:
                    module, size = c.create_unicode_buffer(32768), w.DWORD(32768)
                    if kernel.QueryFullProcessImageNameW(handle, 0, module, c.byref(size)) and Path(module.value) == target:
                        found.append(hwnd)
                finally:
                    kernel.CloseHandle(handle)
        return not found
    user.EnumWindows(visit, 0)
    return found[0] if found else None


def click(hwnd, widget):
    user.PostMessageW(hwnd, 0x111, widget, user.GetDlgItem(hwnd, widget))


def close_launcher(hwnd):
    pid = w.DWORD()
    user.GetWindowThreadProcessId(hwnd, c.byref(pid))
    handle = kernel.OpenProcess(0x100000, False, pid.value)
    if not handle:
        raise c.WinError(c.get_last_error())
    try:
        user.PostMessageW(hwnd, 0x10, 0, 0)
        assert kernel.WaitForSingleObject(handle, 10000) == 0, "launcher did not release its working directory"
    finally:
        kernel.CloseHandle(handle)


def ui_update(exe, folder):
    state = folder / "测试 配置"
    target = folder / "OF [Launcher] 验证.exe"
    shutil.copyfile(exe, target)
    shutil.copyfile(Path(os.environ["SystemRoot"]) / "System32/lz32.dll", folder / "version.dll")
    channel = folder / "channel"
    channel.mkdir()
    candidate = channel / "OFLauncher.exe"
    feed = channel / "of-launcher-win-x64.json"
    # Only advance the fixed version resource in the private copy. Program code stays identical.
    image = exe.read_bytes()
    find = struct.pack("<II", 0xFEEF04BD, 0x10000)
    assert image.count(find) == 1
    version_pos = image.index(find) + len(find)
    minor_major, patch_revision = struct.unpack_from("<II", image, version_pos)
    revision = patch_revision & 0xffff
    assert revision < 65535
    newer = bytearray(image)
    struct.pack_into("<IIII", newer, version_pos, minor_major, patch_revision + 1,
                     minor_major, patch_revision + 1)
    candidate.write_bytes(newer)
    subprocess.run([sys.executable, str(ROOT / "tools/make_update.py"), str(candidate), "--output", str(feed)], check=True)
    release = json.loads(feed.read_text(encoding="utf-8"))
    legacy_version = f"{minor_major >> 16}.{minor_major & 0xffff}.{patch_revision >> 16}"
    old = f"{legacy_version}.{revision}" if revision else legacy_version
    assert release["version"] == f"{legacy_version}.{revision + 1}"
    def write(**changes):
        feed.write_text(json.dumps(release | changes), encoding="utf-8")

    write(version=old)
    startup = subprocess.STARTUPINFO()
    startup.dwFlags = subprocess.STARTF_USESHOWWINDOW
    startup.wShowWindow = 0
    proc = subprocess.Popen([str(target), "--state-dir", str(state)], cwd=folder, startupinfo=startup,
                            env=os.environ | {"OF_LAUNCHER_UPDATE_FEED": str(feed)})
    try:
        home = wait(lambda: window_for(proc.pid, TITLE), "private launcher never opened")
        status = lambda: text(user.GetDlgItem(home, 219))
        footer = lambda: text(user.GetDlgItem(home, 230))
        def manual(phrase):
            put(user.GetDlgItem(home, 219), "")
            click(home, 230)
            try:
                wait(lambda: phrase in status(), phrase)
            except AssertionError as error:
                raise AssertionError((phrase, status())) from error
        manual("最新版本")
        write(version=legacy_version)
        manual("最新版本")
        write(version="0.0.0")
        manual("最新版本")
        write(version="0.7.12.1.0")
        manual("更新版本格式无效")
        write(version="0.7")
        manual("更新版本格式无效")
        write(url="http://invalid.example/OFLauncher.exe")
        manual("HTTPS")
        write(product="different application")
        manual("不匹配")
        write(size=len(newer) + 1)
        manual("发现")
        assert "有更新" in footer()
        def consent(answer):
            if not window_for(proc.pid, "启动器更新"):
                click(home, 230)
            dialog = wait(lambda: window_for(proc.pid, "启动器更新"), "missing update confirmation")
            click(dialog, answer)
            wait(lambda: not window_for(proc.pid, "启动器更新"), "update confirmation did not close")
        consent(7)
        assert target.read_bytes() == image and proc.poll() is None
        consent(6)
        wait(lambda: "校验失败" in status(), "invalid size was accepted")
        assert target.read_bytes() == image and not list(folder.glob(".of-update-*"))
        user.PostMessageW(home, 0x10, 0, 0)
        assert proc.wait(10) == 0

        # Startup discovery operates without any manual request.
        write()
        proc = subprocess.Popen([str(target), "--state-dir", str(state)], cwd=folder, startupinfo=startup,
                                env=os.environ | {"OF_LAUNCHER_UPDATE_FEED": str(feed)})
        home = wait(lambda: window_for(proc.pid, TITLE), "private launcher never reopened")
        wait(lambda: "有更新" in footer(), "automatic discovery missing")
        # Same byte count, wrong digest. Retrying the verified package needs no second launch.
        bad = bytearray(newer)
        bad[-1] ^= 1
        candidate.write_bytes(bad)
        consent(6)
        wait(lambda: "校验失败" in status(), "digest mismatch was accepted")
        assert target.read_bytes() == image and not list(folder.glob(".of-update-*"))
        candidate.write_bytes(newer)
        consent(6)
        assert proc.wait(timeout=20) == 0
        new_home = wait(lambda: private_home(target), "updated binary did not reopen")
        wait(lambda: not list(folder.glob(".of-update-*")), "replacement was not acknowledged")
        assert target.read_bytes() == newer
        # The restarted instance must hold the same profile's exclusive lock.
        try:
            with (state / "instances.lock").open("ab"):
                raise AssertionError("restart lost the --state-dir argument")
        except PermissionError:
            pass
        close_launcher(new_home)
    finally:
        if proc.poll() is None:
            proc.terminate()
            proc.wait(5)
        leftover = private_home(target)
        if leftover:
            close_launcher(leftover)


def rollback(folder):
    # A valid, harmless Windows program that exits before acknowledging the new UI.
    system = Path(os.environ["SystemRoot"]) / "System32"
    previous, next_image = system / "whoami.exe", system / "where.exe"
    target, stage = folder / "rollback.exe", folder / "rollback-stage.exe"
    shutil.copyfile(previous, target)
    shutil.copyfile(next_image, stage)
    name = "Local\\OFLauncher.Update.Test." + str(uuid.uuid4())
    ready = kernel.CreateEventW(None, True, False, name)
    assert ready
    script = (ROOT / "compat/apply_update.ps1").read_text(encoding="utf-8-sig")
    cmd = [str(system / "WindowsPowerShell/v1.0/powershell.exe"), "-NoProfile", "-NonInteractive",
           "-Command", script]
    parent = subprocess.Popen([sys.executable, "-c", "import sys; sys.stdin.read()"], stdin=subprocess.PIPE)
    try:
        with subprocess.Popen(cmd, env=os.environ | {
            "OF_UPDATE_READY": name, "OF_UPDATE_PARENT": str(parent.pid),
            "OF_UPDATE_TARGET": str(target), "OF_UPDATE_STAGE": str(stage), "OF_UPDATE_ARGS": "",
            "OF_UPDATE_SHA256": hashlib.sha256(stage.read_bytes()).hexdigest(),
        }, creationflags=subprocess.CREATE_NO_WINDOW, stdout=subprocess.DEVNULL) as helper:
            assert kernel.WaitForSingleObject(ready, 15000) == 0, "rollback helper never became ready"
            parent.communicate(timeout=5)
            assert helper.wait(20) == 1, "failed candidate unexpectedly confirmed"
        assert target.read_bytes() == previous.read_bytes()
        assert not list(folder.glob("rollback-stage*")) and not (folder / "rollback.exe.update-lock").exists()
    finally:
        if parent.poll() is None:
            parent.kill()
            parent.wait()
        kernel.CloseHandle(ready)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="of-update-") as folder:
        rollback(Path(folder))
        print("PASS early-exit rollback and cleanup", flush=True)
        if "--rollback-only" not in sys.argv:
            ui_update(Path(sys.argv[1]).resolve(), Path(folder))
            print("PASS same/older, HTTPS, product, background notification, consent, retry, size/SHA-256, replace/relaunch, argument preservation")
