"""Use directory junctions for native components that require ASCII paths."""

import ctypes
from ctypes import wintypes
import hashlib
import os
from pathlib import Path
import tempfile


def _ascii_existing(path):
    if str(path).isascii():
        return path
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    short_path = kernel.GetShortPathNameW
    short_path.argtypes = (wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.DWORD)
    short_path.restype = wintypes.DWORD
    size = short_path(str(path), None, 0)
    if size:
        buffer = ctypes.create_unicode_buffer(size)
        if 0 < short_path(str(path), buffer, size) < size and buffer.value.isascii():
            short = Path(buffer.value)
            if short.samefile(path):
                return short
    return None


def ascii_directory(directory):
    """Return an ASCII spelling of an existing directory without reserving a drive letter."""
    path = Path(directory).absolute()
    if os.name != "nt" or str(path).isascii():
        return path
    target = path.resolve(strict=True)
    short = _ascii_existing(target)
    if short is not None:
        return short
    if len(target.drive) != 2 or target.drive[1] != ":":
        raise ValueError("请把游戏副本放在本机磁盘。")
    from _winapi import CreateJunction
    volume = target.stat().st_dev

    local = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData/Local")
    records = local / "OF_SF" / "NativePaths"
    records.mkdir(parents=True, exist_ok=True)
    key = hashlib.sha256(os.path.normcase(str(target)).encode("utf-8")).hexdigest()
    record = records / key
    try:
        with record.open(encoding="utf-8") as handle:
            cached = Path(handle.read(32768))
        if (cached.is_absolute() and str(cached).isascii() and cached.parent.stat().st_dev == volume
                and cached.is_junction() and cached.samefile(target)):
            return cached
    except OSError:
        pass

    # Windows may refuse native executables launched through a junction that crosses volumes.
    # mkdtemp uses a private ACL on Windows with Python 3.13+.
    candidates = (records, Path(tempfile.gettempdir()), *target.parents)
    for candidate in candidates:
        try:
            if not candidate.is_dir() or candidate.resolve().is_relative_to(target):
                continue
            base = _ascii_existing(candidate)
            if base is None or base.stat().st_dev != volume:
                continue
            alias_root = Path(tempfile.mkdtemp(prefix="ofsf-", dir=base))
        except OSError:
            continue
        link = alias_root / "runtime"
        try:
            CreateJunction(str(target), str(link))
        except OSError:
            # CreateJunction can leave an empty directory when the file system rejects junctions.
            if link.exists():
                link.rmdir()
            alias_root.rmdir()
            continue
        try:
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=records, delete=False) as handle:
                pending = Path(handle.name)
                handle.write(str(link))
            try:
                os.replace(pending, record)
            finally:
                pending.unlink(missing_ok=True)
        except OSError:
            # The junction can still be used for this launch.
            pass
        return link
    raise ValueError("无法为游戏建立兼容目录。请在「设置」选择与原游戏同盘、路径为英文的副本存放位置。")


def dos_device(drive):
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    query = kernel.QueryDosDeviceW
    query.argtypes = (wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.DWORD)
    query.restype = wintypes.DWORD
    buffer = ctypes.create_unicode_buffer(32768)
    return buffer.value if query(drive, buffer, len(buffer)) else ""


def remove_exact_dos_mapping(drive, raw_target):
    # RAW_TARGET_PATH | REMOVE_DEFINITION | EXACT_MATCH_ON_REMOVE
    # Preserve a replacement device even if the letter changed after it was checked.
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    define = kernel.DefineDosDeviceW
    define.argtypes = (wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR)
    define.restype = wintypes.BOOL
    return bool(define(7, drive, raw_target))
