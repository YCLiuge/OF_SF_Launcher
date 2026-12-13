"""Read a synthetic local world's status through either build's normal Windows UI.

No server or database is started. Optional process diagnostics require psutil.
"""
import argparse
from importlib.util import find_spec
import json
import os
from pathlib import Path
import subprocess
import tempfile
import time

from home_ui import text, user, wait, window_for


def observe_helper(pid, world):
    import psutil

    launcher = psutil.Process(pid)
    child = wait(lambda: next((c for c in launcher.children()
                              if c.name().lower() == "powershell.exe"), None),
                 "Status helper was not observed")
    compat = Path(__file__).resolve().parents[1] / "compat"
    script = b"\n".join((compat / f"{name}.ps1").read_bytes()
                        for name in ("private_database", "local_server")).decode("utf8")
    args = child.cmdline()
    # Only compare known arguments. Never log the environment or script text.
    flags = ["-NoLogo", "-NoProfile", "-NonInteractive", "-Command"]
    info = dict(flags_match=args[1:-1] == flags, script_match=args[-1] == script,
                cwd_matches_world=world.samefile(child.cwd()))
    try:
        result = child.wait(timeout=5)
    except psutil.TimeoutExpired:
        try:
            cpu = child.cpu_times()
            info.update(cpu_seconds_at_5s=round(cpu.user + cpu.system, 3),
                        threads_at_5s=child.num_threads(),
                        lock_at_5s=(world / "rust-host.lock").is_file())
        except psutil.NoSuchProcess:
            pass
        result = child.wait(timeout=220)
    info["exit_code"] = f"0x{result & 0xffffffff:08x}"
    return info


def check(exe, kit, scratch, diagnostics, exe_cwd):
    with tempfile.TemporaryDirectory(dir=scratch) as tmp:
        state = Path(tmp).resolve()
        world = state / "local-server"
        world.mkdir()
        record = dict(port=18443, listen="127.0.0.1")
        (world / "rust-host.json").write_text(json.dumps(record), encoding="utf8")
        config = dict(schemaVersion=1, instances=[], hostKit=str(kit), hostAddress=record["listen"])
        (state / "instances.json").write_text(json.dumps(config), encoding="utf8")
        env = {k: v for k, v in os.environ.items() if not k.upper().startswith(("OF_", "OFSF_", "PG"))}
        env["OF_LAUNCHER_UPDATE_FEED"] = str(state / "offline.json")
        startup = subprocess.STARTUPINFO()
        startup.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        startup.wShowWindow = 0
        proc = subprocess.Popen([exe, "--state-dir", state], env=env, startupinfo=startup,
                                cwd=exe.parent if exe_cwd else state)
        try:
            home = wait(lambda: window_for(proc.pid, "开放空间 · OF Launcher"), "Launcher not ready")
            field = lambda key: user.GetDlgItem(home, key)
            wait(lambda: user.IsWindowEnabled(field(223)), "Client discovery not complete")
            began = time.monotonic()
            user.PostMessageW(home, 0x111, 201, field(201))
            info = observe_helper(proc.pid, world) if diagnostics else {}
            wait(lambda: user.GetWindowLongW(field(214), -16) & 0x10000000
                 and user.IsWindowEnabled(field(1)) and text(field(219)) != "正在读取本地服状态…",
                 "Host status did not finish", timeout=225)
            info.update(exe=str(exe), exe_cwd=exe_cwd, elapsed=round(time.monotonic() - began, 2),
                        lock=(world / "rust-host.lock").is_file(), message=text(field(219)))
            print(json.dumps(info), flush=True)
            user.PostMessageW(home, 0x10, 0, 0)
            assert proc.wait(timeout=10) == 0
            assert info["lock"] and not info["message"], "Host status failed"
        finally:
            if proc.poll() is None:
                proc.terminate()
                proc.wait(timeout=5)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", type=Path, required=True)
    parser.add_argument("--kit", type=Path, required=True)
    parser.add_argument("--scratch", type=Path)
    parser.add_argument("--diagnostics", action="store_true")
    parser.add_argument("--exe-cwd", action="store_true")
    args = parser.parse_args()
    if args.diagnostics and find_spec("psutil") is None:
        parser.error("--diagnostics requires psutil")
    check(args.exe.resolve(strict=True), args.kit.resolve(strict=True), args.scratch,
          args.diagnostics, args.exe_cwd)
