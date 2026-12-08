"""Generate the standalone C++ launcher update manifest from its Windows version resource."""
import argparse
import ctypes as c
from ctypes import wintypes as w
import hashlib
import json
from pathlib import Path
import struct
from urllib.parse import urlsplit


def file_version(path, *, production_only=False):
    with path.open("rb") as image:
        dos = image.read(64)
        if len(dos) != 64 or dos[:2] != b"MZ":
            raise ValueError("EXE has no DOS header")
        image.seek(struct.unpack_from("<I", dos, 60)[0])
        if image.read(6) != b"PE\0\0\x64\x86":
            raise ValueError("expected an AMD64 executable")
    api = c.windll.version
    api.GetFileVersionInfoSizeW.argtypes = (w.LPCWSTR, c.POINTER(w.DWORD))
    api.GetFileVersionInfoW.argtypes = (w.LPCWSTR, w.DWORD, w.DWORD, w.LPVOID)
    api.VerQueryValueW.argtypes = (w.LPVOID, w.LPCWSTR, c.POINTER(c.c_void_p), c.POINTER(w.UINT))
    size = api.GetFileVersionInfoSizeW(str(path), None)
    data = c.create_string_buffer(size)
    if not size or not api.GetFileVersionInfoW(str(path), 0, size, data):
        raise ValueError("EXE has no readable Windows version information")

    def query(key):
        address, length = c.c_void_p(), w.UINT()
        if not api.VerQueryValueW(data, key, c.byref(address), c.byref(length)):
            raise ValueError(f"EXE has no {key} resource")
        return address

    if c.wstring_at(query(r"\StringFileInfo\080404b0\ProductName")) != "OF Launcher":
        raise ValueError("EXE belongs to a different product")
    fixed = c.cast(query("\\"), c.POINTER(w.DWORD))
    if fixed[0] != 0xfeef04bd or fixed[9] != 1:
        raise ValueError("expected an application file version")
    if production_only and fixed[7] & 0x00000008:  # VS_FF_PRIVATEBUILD
        raise ValueError("release artifacts require a production launcher, not a test build")
    version = f"{fixed[2] >> 16}.{fixed[2] & 0xffff}.{fixed[3] >> 16}"
    revision = fixed[3] & 0xffff
    return f"{version}.{revision}" if revision else version


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("exe", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--asset-url", default="OFLauncher.exe")
    args = parser.parse_args()
    if args.exe.name != "OFLauncher.exe" or not 0 < args.exe.stat().st_size <= 32 * 1024 * 1024:
        parser.error("expected an OFLauncher.exe under 32 MiB")
    if args.asset_url != "OFLauncher.exe":
        url = urlsplit(args.asset_url)
        if url.scheme != "https" or not url.hostname or url.username or url.password or url.fragment:
            parser.error("the asset URL must use HTTPS")
    doc = {"schema": 1, "product": "OFLauncher-win-x64", "version": file_version(args.exe, production_only=True),
           "url": args.asset_url, "size": args.exe.stat().st_size,
           "sha256": hashlib.sha256(args.exe.read_bytes()).hexdigest()}
    args.output.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
