"""Run a selected, existing OF_SF gateway kit in a local launcher session."""

import ctypes
from ctypes import wintypes
from functools import cached_property
import ipaddress
import json
import os
from pathlib import Path
import re
import runpy
import signal
import sys
import threading
import time


kernel = ctypes.WinDLL("kernel32", use_last_error=True)
kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
kernel.OpenProcess.restype = wintypes.HANDLE
kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
kernel.WaitForSingleObject.restype = wintypes.DWORD
kernel.CloseHandle.argtypes = [wintypes.HANDLE]
kernel.GetProcessTimes.argtypes = [wintypes.HANDLE] + [ctypes.POINTER(wintypes.FILETIME)] * 4


class InstalledAssets:
    """Expose requested resources as installed, without interpreting their contents."""

    def __init__(self, root, build, patch, prefix, package):
        self.root = root.resolve()
        self.default_build = build
        self.default_patch = patch
        self.prefix = prefix
        self.active = root / "launcher_Data" / "yoo" / package
        self.packaged = root / "launcher_Data" / "StreamingAssets" / "yoo" / package

    def open_first(self, paths):
        for path in paths:
            try:
                resolved = path.resolve(strict=True)
                if resolved.is_relative_to(self.root):
                    return resolved.open("rb")
            except (FileNotFoundError, NotADirectoryError):
                continue
        raise FileNotFoundError("Requested resource is absent")

    def label(self, paths, fallback):
        try:
            with self.open_first(paths) as stream:
                value = stream.read(97).strip().decode("ascii", errors="replace")
            if re.fullmatch(r"[A-Za-z0-9_.-]{1,96}", value) and value not in (".", ".."):
                return value
        except OSError:
            pass
        return fallback

    @cached_property
    def build(self):
        return self.label((self.root / "version",), self.default_build)

    @property
    def plaza_version(self):
        name = self.prefix + ".version"
        return self.label((self.active / "ManifestFiles" / name, self.packaged / name), self.default_patch)

    def open(self, name):
        if name == self.prefix + ".version" or re.fullmatch(re.escape(self.prefix) + r"_[A-Za-z0-9_.-]{1,96}\.(bytes|hash)", name):
            return self.open_first((self.active / "ManifestFiles" / name, self.packaged / name,
                                    self.root / ".of-plaza-stock" / name))
        if re.fullmatch(r"[A-Za-z0-9_.-]{1,96}\.bundle", name):
            stem = name.removesuffix(".bundle")
            paths = [self.packaged / name, self.root / ".of-plaza-stock" / name]
            if re.fullmatch(r"[a-fA-F0-9]{32}", stem):
                paths.insert(0, self.active / "CacheFiles" / stem[:2] / stem / "__data")
            return self.open_first(paths)
        raise FileNotFoundError("Unsupported resource name")


def game_handle(pid, started):
    handle = kernel.OpenProcess(0x00100000 | 0x1000, False, pid)
    if not handle:
        return None
    times = [wintypes.FILETIME() for _ in range(4)]
    if kernel.GetProcessTimes(handle, *map(ctypes.byref, times)):
        if started == (times[0].dwHighDateTime << 32 | times[0].dwLowDateTime):
            return handle
    kernel.CloseHandle(handle)
    return None


def stop_after_session(parent, lease):
    deadline = None
    try:
        while True:
            try:
                record = json.loads(lease.read_text(encoding="utf-8"))
                pid, started = int(record["pid"]), int(record["created"])
            except (OSError, ValueError, TypeError, KeyError):
                if deadline is None:
                    if kernel.WaitForSingleObject(parent, 100) == 0:
                        # The game may have been created just before the launcher closed.
                        deadline = time.monotonic() + 4
                elif time.monotonic() >= deadline:
                    break
                else:
                    time.sleep(0.1)
                continue
            handle = game_handle(pid, started)
            if handle:
                kernel.WaitForSingleObject(handle, 0xFFFFFFFF)
                kernel.CloseHandle(handle)
            break
    finally:
        kernel.CloseHandle(parent)
    # of.py handles SIGTERM by closing listeners and releasing its state lock.
    signal.raise_signal(signal.SIGTERM)


def main():
    root, state, parent, lease = sys.argv[1:]
    root, state, lease = Path(root), Path(state), Path(lease)
    if os.environ.get("OF_BIND") != "127.0.0.1":
        raise ValueError("The launcher compatibility gateway must bind to loopback.")
    parent_handle = kernel.OpenProcess(0x00100000, False, int(parent))
    if not parent_handle:
        raise RuntimeError("Launcher process is no longer available.")

    app = root / "app"
    sys.path[:0] = [str(app), str(app / "upstream"), str(root / "vendor" / "win64"),
                    str(root / "vendor" / "common")]
    import native_account_seats
    import game_dispatch

    class InstanceSeats(native_account_seats.NativeAccountSeats):
        @classmethod
        def configured(cls, identity, bind):
            if os.environ.get("OF_ACCOUNT_NATIVE") != "1":
                return None
            executable = Path(os.environ["OF_PRIVATE_CLIENT_EXE"])
            if not ipaddress.ip_address(bind).is_loopback or not executable.is_absolute():
                raise ValueError("The launcher requires an absolute local process binding.")
            return cls(identity, executable.resolve())

        def requires_channel_verification(self):
            # The launcher ticket route remains separate from channel-SDK authentication.
            return True

    native_account_seats.NativeAccountSeats = InstanceSeats

    class InstanceDispatch(game_dispatch.GameDispatch):
        def __init__(self, dispatch_url, game_host, game_port, **_):
            super().__init__(dispatch_url, game_host, game_port)
            game = Path(os.environ["OF_LAUNCHER_ASSET_DIR"])
            self.assets = InstalledAssets(game, game_dispatch.BUILD, game_dispatch.PATCH,
                                          game_dispatch.PREFIX, game_dispatch.PACKAGE)

        def response(self, route):
            if route == "/dispatch/get_login_url_list":
                # An empty list tells the game to continue on its configured dispatch origin.
                # This loopback gateway already connects to the realm selected in the launcher.
                return 200, {"LoginUrlList": []}
            return super().response(route)

    game_dispatch.GameDispatch = InstanceDispatch
    threading.Thread(target=stop_after_session, args=(parent_handle, lease), daemon=True).start()
    sys.argv = [str(root / "of.py"), "--state", str(state), "start"]
    runpy.run_path(sys.argv[0], run_name="__main__")


if __name__ == "__main__":
    try:
        main()
    except ImportError:
        # The launcher displays a kit repair hint for this code without copying third-party diagnostics.
        sys.exit(78)
