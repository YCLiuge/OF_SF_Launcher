"""Exercise the real demo through its Win32 controls using isolated temporary realms."""
import argparse
import ctypes
from ctypes import wintypes
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tests"))
from home_ui import enum_proc, text, user, wait, window_for


user.EnumChildWindows.argtypes = [wintypes.HWND, enum_proc, wintypes.LPARAM]
user.IsWindowVisible.argtypes = [wintypes.HWND]
TITLE = "区服登录实验 · OF Launcher"


def controls(window):
    result = {}

    @enum_proc
    def add(hwnd, _):
        if user.IsWindowVisible(hwnd):
            result[text(hwnd)] = hwnd
        return True

    user.EnumChildWindows(window, add, 0)
    return result


def observe(root, events, ports):
    for session in root.glob("OFRealmDemo-*"):
        try:
            lines = (session / "events.jsonl").read_bytes().splitlines()
        except FileNotFoundError:
            lines = []
        for line in lines:
            try:
                data = json.loads(line)
            except (UnicodeError, json.JSONDecodeError):
                continue  # A writer may be halfway through the last line.
            events[data["stage"]] = data
        for record in session.glob("*/rust-host.json"):
            try:
                host = json.loads(record.read_bytes())
            except (FileNotFoundError, UnicodeError, json.JSONDecodeError):
                continue
            ports.update(host[k] for k in ("port", "adminPort", "dispatchPort") if host.get(k))


def closed_ports(ports):
    for port in ports:
        with socket.socket() as probe:
            probe.settimeout(0.25)
            if probe.connect_ex(("127.0.0.1", port)) == 0:
                return False
    return True


def run_case(exe, release, screenshots, case):
    # Use the same inherited ACL as a normal run. PG's restricted Windows token
    # also needs to traverse the directory to initialise its demo cluster.
    root = Path(tempfile.gettempdir()) / ("ofui-" + uuid.uuid4().hex[:12])
    root.mkdir()
    env = dict(os.environ, TEMP=str(root), TMP=str(root))
    proc = subprocess.Popen([exe, "--release", release], cwd=exe.parent, env=env)
    window = None
    events, ports = {}, set()
    try:
        window = wait(lambda: window_for(proc.pid, TITLE), "Demo window did not open")
        invalid = case == "rejected"
        button = "测试无效票据" if invalid else "登录并进入"
        action = wait(lambda: controls(window).get(button), "Missing demo action: " + button)
        assert user.PostMessageW(action, 0x00F5, 0, 0)  # BM_CLICK
        end = time.monotonic() + 150
        wanted = "票据已拒绝" if invalid else "已进入首场景"
        while time.monotonic() < end:
            observe(root, events, ports)
            if case == "cancel" and "realm" in events:
                break  # Close mid-run after the private realm reports ready.
            labels = controls(window)
            if wanted in labels and "再次登录" in labels and case != "cancel":
                if screenshots:
                    from PIL import ImageGrab
                    user.UpdateWindow(window)
                    picture = ImageGrab.grab(window=window)
                    assert picture.width >= 500 and picture.height >= 300
                    picture.save(screenshots / ("rejected.png" if invalid else "preview.png"))
                break
            if proc.poll() is not None or "error" in events:
                raise AssertionError(f"{case} failed: {list(events)}; {events.get('error')}")
            time.sleep(0.045)
        else:
            raise AssertionError(f"{case} timed out; stages: {list(events)}")
        if invalid:
            assert "rejected" in events and "scene" not in events, list(events)
        if case == "success":
            assert all(stage in events for stage in ("verified", "character", "scene")), list(events)
            assert events["scene"].get("scene") and events["character"].get("nickname"), events
        assert ports, "Did not observe any listening ports belonging to this realm"
    finally:
        if window and proc.poll() is None:
            user.PostMessageW(window, 0x10, 0, 0)  # WM_CLOSE
        proc.wait(timeout=135)
        # The demo cleans its own database. Never remove a live database from the test.
        wait(lambda: not any(root.glob("OFRealmDemo-*")), "Demo session was left behind", timeout=30)
        if not any(root.iterdir()):
            root.rmdir()
    assert proc.returncode == 0 and closed_ports(ports), (case, proc.returncode, ports)
    print(f"{case}: real window, stages {list(events)}, realm stopped")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("exe", type=Path)
    parser.add_argument("--release", required=True, type=Path)
    parser.add_argument("--screenshots", type=Path)
    parser.add_argument("--case", choices=("success", "rejected", "cancel"), action="append")
    args = parser.parse_args()
    if args.screenshots:
        args.screenshots.mkdir(parents=True, exist_ok=True)
    for case in args.case or ("success", "rejected", "cancel"):
        run_case(args.exe.resolve(strict=True), args.release.resolve(strict=True), args.screenshots, case)
