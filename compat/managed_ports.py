"""Change a prepared player's loopback ports using its own route exporter."""
import ctypes
from ctypes import wintypes
from contextlib import contextmanager
import hashlib
import importlib.util
import json
import msvcrt
import os
from pathlib import Path
import re
import sys
import tempfile


class Busy(Exception):
    pass


def owned(home, name):
    path = home / name
    if path.resolve() != path:
        raise ValueError("redirected package path")
    return path


def read(path):
    with path.open("rb") as stream:
        raw = stream.read(1024 * 1024 + 1)
    if len(raw) > 1024 * 1024:
        raise ValueError("oversized metadata")
    data = json.loads(raw)
    if not isinstance(data, dict):
        raise ValueError("invalid metadata")
    return data


def save(path, data):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        tmp = Path(stream.name)
        try:
            stream.write((json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))
            stream.flush()
            os.fsync(stream.fileno())
        except BaseException:
            stream.close()
            tmp.unlink(missing_ok=True)
            raise
    try:
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def pair(http, game):
    if http == game or any(type(n) is not int or not 0 < n <= 65535 for n in (http, game)):
        raise ValueError("invalid ports")
    return {"http": http, "game": game}


def ports(record):
    return pair(record["http"], record["game"])


def url(value):
    return "http://127.0.0.1:" + str(value["http"])


@contextmanager
def exclusive(home, exe):
    # Take the same byte-range lock as the original player launcher.
    with owned(home, ".launcher.lock").open("a+b") as lock:
        lock.seek(0)
        try:
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError as error:
            raise Busy from error
        # Windows permits an exclusive read handle to a running image. Request FILE_WRITE_DATA
        # as well so the image section blocks this open; we never write to the executable.
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                                       wintypes.LPVOID, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
        kernel.CreateFileW.restype = wintypes.HANDLE
        kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        handle = kernel.CreateFileW(str(exe), 0x80000002, 0, None, 3, 0, None)
        if handle == wintypes.HANDLE(-1).value:
            code = ctypes.get_last_error()
            if code in (32, 33):
                raise Busy
            if code == 5:
                raise ValueError("read-only player executable")
            raise ctypes.WinError(code)
        try:
            yield
        finally:
            kernel.CloseHandle(handle)


def stage_route(home, stage, endpoint):
    baseline = owned(home, "ClientSettings/data.unity3d")
    module = owned(home, "client_tools/native_endpoint.py")
    if not baseline.is_file() or not module.is_file():
        raise ValueError("missing route exporter")
    spec = importlib.util.spec_from_file_location("native_endpoint", module)
    exporter = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(exporter)
    stage.parent.mkdir(exist_ok=True)
    owned(home, stage.with_name("." + stage.name + ".endpoint.lock").relative_to(home))
    # This fixed staging file belongs to this helper; a terminated export may have left it here.
    prior = digest(stage) if stage.exists() else None
    result = exporter.export_config(baseline, stage, endpoint, previous_sha256=prior)
    if not re.fullmatch("[0-9a-f]{64}", result["sha256"]):
        raise ValueError("invalid exported route")
    return result["sha256"]


def repair(home, old, new):
    meta_path = owned(home, "client-config.json")
    owner_path = owned(home, "Client/.of-private-client.json")
    ports_path = owned(home, "player-ports.json")
    journal = owned(home, ".of-launcher-ports.pending.json")
    legacy = owned(home, ".client-route.pending.json")
    meta, owner, current = read(meta_path), read(owner_path), read(ports_path)
    instance = meta.get("instance")
    if (not isinstance(instance, str) or not instance or instance != owner.get("instance") or
            meta.get("layout") != 3 or owner.get("layout") != 3 or
            not isinstance(meta.get("source"), str) or not meta["source"] or
            Path(meta["source"]) != Path(owner.get("source", ""))):
        raise ValueError("not an owned player")
    source = Path(meta["source"])
    if not source.is_absolute() or source.resolve() in (home, home / "Client") or home.is_relative_to(source.resolve()):
        raise ValueError("not an independent player")

    pending = read(journal) if journal.exists() else None
    if not pending and legacy.exists():
        raise Busy
    actual = ports(current)
    if not pending:
        if actual == new and current.get("launcherPrevious") == old and meta.get("url") == url(new):
            return
        if actual != old or meta.get("url") != url(old):
            raise ValueError("stale player configuration")
        if old["http"] == new["http"]:
            if old != new:
                save(ports_path, dict(current, **new, launcherPrevious=old))
            return

    route = owned(home, "Client/launcher_Data/data.unity3d")
    stage = owned(home, "ClientSettingsPending/launcher-ports.unity3d")
    route_hash = digest(route)
    if pending:
        if pending["instance"] != instance:
            raise ValueError("foreign transaction")
        # Always finish the recorded move. The caller reloads player-ports after recovery.
        old, new = ports(pending["old"]), ports(pending["new"])
        if actual != old and actual != new:
            raise ValueError("unexpected ports during recovery")
        previous, expected = pending["oldSha"], pending["newSha"]
    else:
        previous = meta["sha256"]
        if route_hash != previous:
            raise ValueError("player changed the generated route")
        expected = stage_route(home, stage, url(new))
        if digest(route) != previous:
            raise ValueError("route changed during export")
        pending = dict(instance=instance, old=old, new=new, oldSha=previous, newSha=expected)
        save(journal, pending)

    if ((meta.get("url"), meta.get("sha256")) not in ((url(old), previous), (url(new), expected)) or
            route_hash not in (previous, expected)):
        raise ValueError("route changed during migration")
    if route_hash != expected and digest(stage) != expected:
        raise ValueError("staged route changed")
    updated = dict(meta, url=url(new), sha256=expected)
    if legacy.exists():
        receipt = read(legacy)
        if (receipt.get("instance"), receipt.get("url"), receipt.get("sha256")) != (instance, url(new), expected):
            raise Busy
    else:
        # The original launcher understands this record if reopened between the following atomic writes.
        save(legacy, updated)
    if actual != new or current.get("launcherPrevious") != old:
        save(ports_path, dict(current, **new, launcherPrevious=old))
    if route_hash != expected:
        os.replace(stage, route)
    if meta != updated:
        save(meta_path, updated)
    if (owner.get("url"), owner.get("sha256")) != (url(new), expected):
        save(owner_path, dict(owner, url=url(new), sha256=expected))
    legacy.unlink()
    journal.unlink()


def main():
    folder, old_http, old_game, new_http, new_game = sys.argv[1:]
    home = Path(folder)
    if not home.is_absolute():
        raise ValueError("invalid player folder")
    home = home.resolve(strict=True)
    exe = owned(home, "Client/launcher.exe")
    if not exe.is_file() or not all(owned(home, name).is_file() for name in
            ("client-config.json", "Client/.of-private-client.json", "player-ports.json")):
        raise ValueError("missing player metadata")
    with exclusive(home, exe):
        repair(home, pair(int(old_http), int(old_game)), pair(int(new_http), int(new_game)))


if __name__ == "__main__":
    try:
        main()
    except Busy:
        sys.exit(3)
    except (ValueError, TypeError, KeyError, FileNotFoundError, ImportError, AttributeError):
        sys.exit(2)
    except Exception:
        sys.exit(4)
