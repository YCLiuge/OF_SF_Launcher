"""Run a selected, existing OF_SF gateway kit in a local launcher session."""

import ctypes
from ctypes import wintypes
from functools import cached_property
import hashlib
import io
import ipaddress
import json
import msvcrt
import os
from pathlib import Path
import re
import runpy
import signal
import socket
import struct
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

    def __init__(self, root, build, patch, prefix, package, source=None, bundle_record=None):
        self.root = root.resolve()
        self.default_build = build
        self.default_patch = patch
        self.prefix = prefix
        self.active, self.packaged = self.package_paths(self.root, package)
        self.source = source.resolve() if source else None
        if self.source == self.root or (self.source and self.label(self.source / "version") != self.build):
            self.source = None
        self.source_packages = self.package_paths(self.source, package) if self.source else None
        self.bundle_record = bundle_record
        self.bundle_lengths = {}

    @staticmethod
    def package_paths(root, package):
        data = root / "launcher_Data"
        return data / "yoo" / package, data / "StreamingAssets" / "yoo" / package

    def open_first(self, paths, size=None):
        for path in paths:
            try:
                resolved = path.resolve(strict=True)
                if not resolved.is_relative_to(self.root) and not (
                        self.source and resolved.is_relative_to(self.source)):
                    continue
                if resolved.is_file():
                    length = resolved.stat().st_size
                    if length and (size is None or size == length):
                        return resolved.open("rb")
            except (FileNotFoundError, NotADirectoryError, PermissionError):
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
        return self.find_manifest()

    def find_manifest(self, *, exclude=None, baseline=None):
        active = self.active / "ManifestFiles"
        name = self.prefix + ".version"
        candidates = [(active, self.label(active / name))]
        if self.source_packages:
            source_active, source_packaged = self.source_packages
            source_active /= "ManifestFiles"
            candidates.append((source_active, self.label(source_active / name)))
        if baseline:
            candidates.extend(((active, baseline), (self.root / ".of-plaza-stock", baseline)))
        candidates.extend(((self.packaged, self.label(self.packaged / name)),
                           (self.packaged, self.build), (active, self.default_patch)))
        if self.source_packages:
            candidates.extend(((source_packaged, self.label(source_packaged / name)),
                               (source_packaged, self.build), (source_active, self.default_patch)))
        for folder, version in dict.fromkeys(candidates):
            if not version or version == exclude:
                continue
            try:
                validate_pair(lambda leaf: self.open_first((folder / leaf,)), self.prefix, version)
            except OSError:
                continue
            return version, folder
        raise FileNotFoundError("No complete installed manifest")

    @property
    def plaza_version(self):
        return self.manifest[0]

    def prepare(self):
        self.bundle_lengths = self.read_lengths(self) if self.source_packages else {}

    def read_lengths(self, assets):
        if not isinstance(self.bundle_record, re.Pattern):
            return {}
        try:
            with assets.open(f"{self.prefix}_{assets.plaza_version}.bytes") as stream:
                return {match[1].decode("ascii"): struct.unpack("<Q", match[2])[0]
                        for match in self.bundle_record.finditer(stream.read())}
        except (OSError, ValueError, TypeError, IndexError, struct.error):
            return {}

    def open(self, name):
        if name == self.prefix + ".version":
            return io.BytesIO(self.plaza_version.encode("ascii"))
        if re.fullmatch(re.escape(self.prefix) + r"_[A-Za-z0-9_.-]{1,96}\.(bytes|hash)", name):
            version, folder = self.manifest
            if name in (f"{self.prefix}_{version}.bytes", f"{self.prefix}_{version}.hash"):
                return self.open_first((folder / name,))
            paths = [self.active / "ManifestFiles" / name, self.packaged / name,
                     self.root / ".of-plaza-stock" / name]
            if self.source_packages:
                active, packaged = self.source_packages
                paths.extend((active / "ManifestFiles" / name, packaged / name))
            return self.open_first(paths)
        if re.fullmatch(r"[A-Za-z0-9_.-]{1,96}\.bundle", name):
            stem = name.removesuffix(".bundle")
            paths = [self.packaged / name, self.root / ".of-plaza-stock" / name]
            if re.fullmatch(r"[a-fA-F0-9]{32}", stem):
                paths.insert(0, self.active / "CacheFiles" / stem[:2] / stem / "__data")
                if self.source_packages:
                    active, packaged = self.source_packages
                    paths.extend((active / "CacheFiles" / stem[:2] / stem / "__data", packaged / name))
                expected = self.bundle_lengths.get(stem.lower())
                if expected:
                    try:
                        return self.open_first(paths, expected)
                    except FileNotFoundError:
                        pass
            return self.open_first(paths)
        raise FileNotFoundError("Unsupported resource name")


def validate_pair(open_file, prefix, version):
    with open_file(f"{prefix}_{version}.hash") as stream:
        expected = stream.read(128).strip()
    with open_file(f"{prefix}_{version}.bytes") as stream:
        if not expected or not stream.read(1):
            raise OSError("Empty resource manifest or checksum")
        # Compare the two files only when the checksum uses YooAsset's MD5 format.
        # A community branch can use its own manifest and opaque checksum format.
        if re.fullmatch(rb"[a-fA-F0-9]{32}", expected):
            stream.seek(0)
            if hashlib.file_digest(stream, "md5").hexdigest().encode("ascii") != expected.lower():
                raise OSError("Resource manifest checksum mismatch")


class IncompleteOverlay(OSError):
    pass


class ResourceOverlay:
    def __init__(self, installed, folder, view, files):
        self.installed = installed
        self.build = installed.build
        self.plaza_version = view["version"]
        self.baseline = view["patch"]
        self.folder = folder
        self.files = files

    def prepare(self):
        if self.installed.plaza_version == self.plaza_version:
            # The cached pair has already matched the exact release manifest.
            self.files = frozenset(name for name in self.files if name.endswith(".bundle"))
        else:
            validate_pair(self.open, self.installed.prefix, self.plaza_version)
        # Only probe the handful of overlay files. Ordinary game bundles and
        # community replacements are never enumerated or hashed here.
        lengths = self.installed.read_lengths(self)
        if not self.installed.source_packages:
            # Standalone kits can override ordinary stock bundles in CacheFiles.
            bundled = (name.removesuffix(".bundle") for name in self.files if name.endswith(".bundle"))
            lengths = {key: lengths[key] for key in bundled if key in lengths}
        self.installed.bundle_lengths = lengths
        for name in self.files:
            if not name.endswith(".bundle"):
                continue
            expected = lengths.get(name.removesuffix(".bundle"))
            try:
                with self.open(name) as stream:
                    size = stream.seek(0, 2)
                    if size and (not expected or size == expected):
                        continue
            except OSError:
                pass
            with self.installed.open(name) as stream:
                if expected and stream.seek(0, 2) != expected:
                    raise OSError("Incomplete cached overlay bundle")
            self.files = self.files - {name}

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
            if not re.fullmatch(r"[0-9]{4}(?:-[0-9]{2}){5}", version) or not VERSION_LABEL.fullmatch(view["patch"]):
                continue
            directory = folder / version
            files = frozenset(view["files"])
            if not all(Path(name).name == name for name in files):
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
            return ResourceOverlay(installed, directory, view, files)
    except (OSError, ValueError, TypeError, KeyError, AttributeError, RecursionError):
        pass
    return None


def disable_missing_roster(version):
    # A game can report the previous cached label even after taking the
    # fallback manifest. The kit consults this capability on login and resume.
    # Each launcher gateway serves one game, so only its failed view is masked.
    try:
        import hidden_characters
    except ImportError:
        return
    supported = getattr(hidden_characters, "supports_roster", None)
    if callable(supported):
        hidden_characters.supports_roster = lambda label: label != version and supported(label)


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
    # Only a failed probe of a recognized overlay means its models are
    # unavailable. An unsupported kit or a failed dispatch is inconclusive.
    if isinstance(assets, ResourceOverlay):
        try:
            assets.prepare()
        except OSError as error:
            raise IncompleteOverlay from error
    elif isinstance(assets, InstalledAssets):
        assets.prepare()
    update = {**update, "ofLauncherBuild": assets.build, "ofLauncherPatch": label}
    return {UPDATE: (update_status, update), REGION: (region_status, region)}


def launcher_dispatch(game_dispatch, overlays=None, bootstrap=None):
    base = game_dispatch.GameDispatch
    prefix = game_dispatch.PREFIX

    class InstanceDispatch(base):
        def __init__(self, dispatch_url, game_host, game_port, **_):
            super().__init__(dispatch_url, game_host, game_port)
            game = Path(os.environ["OF_LAUNCHER_ASSET_DIR"])
            source = os.environ.get("OF_LAUNCHER_SOURCE_ASSET_DIR")
            self.installed = InstalledAssets(game, game_dispatch.BUILD, game_dispatch.PATCH, prefix,
                                             game_dispatch.PACKAGE, Path(source) if source else None,
                                             getattr(game_dispatch, "HASH", None))
            self.config_lock = threading.Lock()
            self.config = None
            self.waiting_for = {REGION, UPDATE} if bootstrap else set()

        def prepare_configuration(self):
            original = super()
            respond = getattr(original, "_feature_base_response", original.response)
            overlay = select_overlay(self.installed, overlays)
            missing = None
            for assets in (overlay, self.installed) if overlay else (self.installed,):
                self.assets = assets
                try:
                    ready = check_configuration(self, respond, prefix)
                    if ready is not None:
                        if missing:
                            disable_missing_roster(missing)
                        return ready
                except IncompleteOverlay:
                    missing = overlay.plaza_version
                except (OSError, ValueError):
                    continue
                if missing and self.installed.plaza_version == missing:
                    # Unity can retain a previously issued manifest after pruning
                    # its bundles. Retrying that same manifest would still claim
                    # support for models the game cannot load.
                    try:
                        self.installed.manifest = self.installed.find_manifest(
                            exclude=missing, baseline=overlay.baseline)
                    except OSError:
                        break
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


def configure_mod_resume(parent):
    pipe = os.environ.get("OF_LAUNCHER_MOD_RESUME_PIPE", "")
    if not re.fullmatch(r"\\\\\.\\pipe\\ofsf-mod-resume-[0-9a-fA-F-]{36}", pipe):
        return
    expected = int(os.environ.get("OF_LAUNCHER_MOD_CONTROL_PID", "0"))
    created = int(os.environ.get("OF_LAUNCHER_MOD_CONTROL_CREATED", "0"))
    if expected != parent or not created or not os.environ.get("OF_PLAYER_REALM_TLS"):
        return
    import remote_password

    account = getattr(remote_password, "RemotePassword", None)
    exchange = getattr(account, "_exchange", None)
    if exchange is None:
        return
    kernel.GetNamedPipeServerProcessId.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    kernel.GetNamedPipeServerProcessId.restype = wintypes.BOOL
    changed = threading.Event()
    lock = threading.Lock()
    latest = None

    def handoff():
        nonlocal latest
        while True:
            changed.wait()
            with lock:
                value, latest = latest, None
                changed.clear()
            try:
                with open(pipe, "r+b", buffering=0) as stream:
                    owner = wintypes.DWORD()
                    handle = msvcrt.get_osfhandle(stream.fileno())
                    if not kernel.GetNamedPipeServerProcessId(handle, ctypes.byref(owner)) or owner.value != expected:
                        continue
                    identity = game_handle(owner.value, created)
                    if not identity:
                        continue
                    try:
                        if kernel.WaitForSingleObject(identity, 0) != 0:
                            stream.write(b"\x00\x00\x00\x2f" + value.encode("ascii"))
                            stream.read(1)
                    finally:
                        kernel.CloseHandle(identity)
            except OSError:
                pass

    def exchange_with_resume(self, slot, credential):
        nonlocal latest
        reply = exchange(self, slot, credential)
        value = getattr(reply, "resume_token", None)
        if isinstance(value, str) and re.fullmatch(r"ofr_[A-Za-z0-9_-]{43}", value):
            with lock:
                latest = value
                changed.set()
        return reply

    threading.Thread(target=handoff, name="ofsf-mod-resume", daemon=True).start()
    account._exchange = exchange_with_resume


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
    configure_mod_resume(int(parent))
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
