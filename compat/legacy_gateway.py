"""Run a selected, existing OF_SF gateway kit in a local launcher session."""

import ctypes
from ctypes import wintypes
from functools import cached_property
import hashlib
import io
import ipaddress
import json
import os
from pathlib import Path
import re
import runpy
import signal
import socket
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
kernel.OpenEventW.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR]
kernel.OpenEventW.restype = wintypes.HANDLE
kernel.SetEvent.argtypes = [wintypes.HANDLE]
kernel.SetEvent.restype = wintypes.BOOL

UPDATE = "/dispatch/client_hot_update"
REGION = "/dispatch/region_info"
VERSION_LABEL = re.compile(r"[A-Za-z0-9_.-]{1,96}")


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

    def label(self, path):
        try:
            with self.open_first((path,)) as stream:
                value = stream.read(100).decode("utf-8-sig", errors="replace").strip()
            if VERSION_LABEL.fullmatch(value) and value not in (".", ".."):
                return value
        except OSError:
            pass

    @cached_property
    def build(self):
        return self.label(self.root / "version") or self.default_build

    @cached_property
    def manifest(self):
        active = self.active / "ManifestFiles"
        name = self.prefix + ".version"
        for folder, version in ((active, self.label(active / name)),
                                (self.packaged, self.label(self.packaged / name)),
                                (self.packaged, self.build),
                                (active, self.default_patch)):
            if not version:
                continue
            try:
                for suffix in (".bytes", ".hash"):
                    with self.open_first((folder / f"{self.prefix}_{version}{suffix}",)) as stream:
                        if not stream.read(1):
                            raise FileNotFoundError("Empty manifest")
            except OSError:
                continue
            return version, folder
        raise FileNotFoundError("No complete installed manifest")

    @property
    def plaza_version(self):
        return self.manifest[0]

    def open(self, name):
        if name == self.prefix + ".version":
            return io.BytesIO(self.plaza_version.encode("ascii"))
        if re.fullmatch(re.escape(self.prefix) + r"_[A-Za-z0-9_.-]{1,96}\.(bytes|hash)", name):
            version, folder = self.manifest
            if name in (f"{self.prefix}_{version}.bytes", f"{self.prefix}_{version}.hash"):
                return self.open_first((folder / name,))
            return self.open_first((self.active / "ManifestFiles" / name, self.packaged / name,
                                    self.root / ".of-plaza-stock" / name))
        if re.fullmatch(r"[A-Za-z0-9_.-]{1,96}\.bundle", name):
            stem = name.removesuffix(".bundle")
            paths = [self.packaged / name, self.root / ".of-plaza-stock" / name]
            if re.fullmatch(r"[a-fA-F0-9]{32}", stem):
                paths.insert(0, self.active / "CacheFiles" / stem[:2] / stem / "__data")
            return self.open_first(paths)
        raise FileNotFoundError("Unsupported resource name")


class ResourceOverlay:
    def __init__(self, installed, folder, version, files):
        self.installed = installed
        self.build = installed.build
        self.plaza_version = version
        self.folder = folder
        self.files = files

    def open(self, name):
        if name == self.installed.prefix + ".version":
            return io.BytesIO(self.plaza_version.encode("ascii"))
        if name in self.files:
            return (self.folder / name).open("rb")
        return self.installed.open(name)


def select_overlay(installed, folder):
    if folder is None:
        return None
    try:
        with (folder / "index.json").open("rb") as stream:
            data = stream.read(32769)
        if len(data) > 32768:
            return None
        index = json.loads(data)
        if index["format"] != 1:
            return None
        active = installed.plaza_version
        for view in index["views"]:
            if view["build"] != installed.build or active not in (view["patch"], view["version"]):
                continue
            version = view["version"]
            if not re.fullmatch(r"[0-9]{4}(?:-[0-9]{2}){5}", version):
                continue
            directory = folder / version
            files = frozenset(view["files"])
            if not all(Path(name).name == name and (directory / name).is_file() for name in files):
                continue
            expected = view["source_sha256"] if active == view["patch"] else view["manifest_sha256"]
            # Match only this manifest to its compiled overlay. A player's
            # modified manifest and all ordinary bundles remain pass-through.
            with installed.open(f"{installed.prefix}_{active}.bytes") as stream:
                if stream.seek(0, 2) != view["manifest_size"][active]:
                    continue
                stream.seek(0)
                if hashlib.file_digest(stream, "sha256").hexdigest() != expected:
                    continue
            return ResourceOverlay(installed, directory, version, files)
    except (OSError, ValueError, TypeError, KeyError, AttributeError, RecursionError):
        pass
    return None


def check_configuration(dispatch, respond, prefix):
    update_status, update = respond(UPDATE)
    if update_status != 200 or not update.get("status"):
        return None
    region_status, region = respond(REGION)
    if region_status != 200 or not region.get("is_server_open"):
        return None
    version = update.get("currentVersion")
    mount = update.get("hotOssUrl")
    if version != region.get("currentVersion") or not isinstance(version, str) or not isinstance(mount, str):
        return None
    base = dispatch.origin + "/Resources"
    if mount == base:
        assets = dispatch.assets
    elif mount.startswith(base + "/pinned/"):
        assets = dispatch.release_views.get(mount.removeprefix(base + "/pinned/"))
    else:
        return None
    if assets is None or not version.startswith(assets.build + "_"):
        return None
    label = version.removeprefix(assets.build + "_")
    if not VERSION_LABEL.fullmatch(label):
        return None
    with assets.open(prefix + ".version") as stream:
        if stream.read(97).strip() != label.encode("ascii"):
            return None
    for suffix in (".hash", ".bytes"):
        with assets.open(f"{prefix}_{label}{suffix}") as stream:
            if not stream.read(1):
                return None
    return {UPDATE: (update_status, update), REGION: (region_status, region)}


def launcher_dispatch(game_dispatch, overlays=None, bootstrap=None):
    base = game_dispatch.GameDispatch
    prefix = game_dispatch.PREFIX

    class InstanceDispatch(base):
        def __init__(self, dispatch_url, game_host, game_port, **_):
            super().__init__(dispatch_url, game_host, game_port)
            game = Path(os.environ["OF_LAUNCHER_ASSET_DIR"])
            self.installed = InstalledAssets(game, game_dispatch.BUILD, game_dispatch.PATCH, prefix,
                                             game_dispatch.PACKAGE)
            self.config_lock = threading.Lock()
            self.config = None
            self.waiting_for = {REGION, UPDATE} if bootstrap else set()

        def prepare_configuration(self):
            original = super()
            respond = getattr(original, "_feature_base_response", original.response)
            overlay = select_overlay(self.installed, overlays)
            for assets in (overlay, self.installed) if overlay else (self.installed,):
                self.assets = assets
                try:
                    ready = check_configuration(self, respond, prefix)
                    if ready is not None:
                        return ready
                except (OSError, ValueError):
                    pass
            failure = (503, {"status": False, "error": "client_manifest_unavailable"})
            return {UPDATE: failure, REGION: failure}

        def response(self, route, *, refresh_resources=False):
            if route == "/dispatch/get_login_url_list":
                # The launcher has already selected the loopback dispatch origin.
                return 200, {"LoginUrlList": []}
            if route in (UPDATE, REGION):
                with self.config_lock:
                    if self.config is None:
                        self.config = self.prepare_configuration()
                    status, response = self.config[route]
                    if (route in self.waiting_for and status == 200 and
                            kernel.WaitForSingleObject(bootstrap[0], 0) == 0):
                        if len(self.waiting_for) > 1 or kernel.SetEvent(bootstrap[1]):
                            self.waiting_for.remove(route)
                    return status, response
            original = super()
            return getattr(original, "_feature_base_response", original.response)(route)

    return InstanceDispatch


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


def configure_lan_realm(host):
    import remote_password

    address = str(ipaddress.ip_address(host))

    class LanChannels:
        def open(self, port):
            return socket.create_connection((address, port), timeout=12)

    class LanAccounts(remote_password.RemotePassword):
        @classmethod
        def configured(cls, identity, bind):
            if not ipaddress.ip_address(bind).is_loopback or os.environ.get("OF_ACCOUNT_NATIVE") != "1":
                raise ValueError("The LAN relay must use the launcher's loopback account gateway.")
            http_port, game_port = (int(os.environ[name]) for name in ("OF_REMOTE_HTTP_PORT", "OF_REMOTE_GAME_PORT"))
            if not (1 <= http_port <= 65535 and 1 <= game_port <= 65535):
                raise ValueError("Invalid LAN account or game port.")
            return cls(identity, LanChannels(), http_port, game_port)

    remote_password.RemotePassword = LanAccounts


def main():
    root, state, parent, lease, *overlay_args = sys.argv[1:]
    root, state, lease = Path(root), Path(state), Path(lease)
    if os.environ.get("OF_BIND") != "127.0.0.1":
        raise ValueError("The launcher compatibility gateway must bind to loopback.")
    parent_handle = kernel.OpenProcess(0x00100000, False, int(parent))
    if not parent_handle:
        raise RuntimeError("Launcher process is no longer available.")

    app = root / "app"
    sys.path[:0] = [str(app), str(app / "upstream"), str(root / "vendor" / "win64"),
                    str(root / "vendor" / "common")]
    if lan_host := os.environ.get("OF_LAUNCHER_LAN_HOST"):
        configure_lan_realm(lan_host)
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
            # Bilibili's channel SDK is retired for the supported 1.1.12 build. The
            # launcher passes the selected channel explicitly so the gateway does
            # not fall back to the TapTap QuickSDK verification route.
            return os.environ.get("OF_LAUNCHER_CHANNEL", "") != "bilibili"

    native_account_seats.NativeAccountSeats = InstanceSeats

    overlays = Path(overlay_args[0]) if overlay_args else root.parent / "stock-client/resources"
    bootstrap = None
    if name := os.environ.get("OF_LAUNCHER_BOOTSTRAP"):
        bootstrap = (kernel.OpenEventW(0x00100000, False, name + "-armed"),
                     kernel.OpenEventW(0x0002, False, name + "-received"))
        if not all(bootstrap):
            raise RuntimeError("Could not open the launcher startup events.")
    game_dispatch.GameDispatch = launcher_dispatch(game_dispatch, overlays, bootstrap)
    threading.Thread(target=stop_after_session, args=(parent_handle, lease), daemon=True).start()
    sys.argv = [str(root / "of.py"), "--state", str(state), "start"]
    runpy.run_path(sys.argv[0], run_name="__main__")


if __name__ == "__main__":
    try:
        main()
    except ImportError:
        # The launcher displays a kit repair hint for this code without copying third-party diagnostics.
        sys.exit(78)
