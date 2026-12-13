"""Exercise compiled PC stage views against an unpacked player kit, entirely offline."""
from argparse import ArgumentParser
from functools import lru_cache
import hashlib
import json
import os
from pathlib import Path
import runpy
import struct
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch
import zlib

from resource_overlay import Kit

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from plaza_stage import stage_rows


@lru_cache(maxsize=350)
def unpack(raw, size):
    from plaza_assets import _lz4
    return bytes(_lz4(raw, size))


def inspect_bundle(blob, record):
    assert hashlib.md5(blob).hexdigest().encode() == record[6:38]
    assert struct.pack("<I", zlib.crc32(blob)).hex().encode() == record[40:48]
    assert struct.unpack_from("<Q", record, 48)[0] == len(blob)
    header = blob.index(b"\0", blob.index(b"\0", 12)+1)+1
    total, packed, size, flags = struct.unpack_from(">QIII", blob, header)
    assert total == len(blob) and packed == size and flags & 63 == 0
    info = (header + 35) & ~15
    count, = struct.unpack_from(">I", blob, info+16)
    at = (info + packed + 15) & ~15
    node = bytearray()
    for i in range(count):
        size, length, mode = struct.unpack_from(">IIH", blob, info+20+10*i)
        raw = blob[at:at+length]
        node.extend(unpack(raw, size) if mode else raw)
        at += length
    assert at == len(blob) and zlib.crc32(node) == struct.unpack_from("<I", record)[0]
    active = []
    paths = set()
    for asset, a, b in stage_rows(node).values():
        paths.add(asset)
        dates = bytes(node[a:a+19]), bytes(node[b:b+19])
        if dates == (b"2020-01-01 00:00:00", b"2099-12-31 23:59:59"):
            active.append(asset)
        else:
            assert dates == (b"2000-01-01 00:00:00", b"2000-01-01 00:00:01")
    return paths, active


class Feed:
    def __init__(self, stage):
        self.stage, self.calls = stage, 0

    def _resource_settings(self, *, include_plaza):
        self.calls += 1
        assert include_plaza and self.calls == 1
        if isinstance(self.stage, BaseException):
            raise self.stage
        if self.stage is None:  # A legacy origin.
            return {"release": "auto", "plaza": {}}
        return {"release": "auto", "plaza": {}, "plaza_stage": self.stage}


def exercise(resources, view, catalog, root):
    gateway = runpy.run_path(str(ROOT / "compat/legacy_gateway.py"))
    folder = resources / view["version"]
    raw = (folder / "stages.bin").read_bytes()
    assert hashlib.sha256(raw).hexdigest() == view["stage_sha256"]
    meta = json.loads(raw[4:4+int.from_bytes(raw[:4], "little")])
    assert set(meta["stages"]) == {str(i) for i in catalog}
    active = root / "launcher_Data/yoo/DefaultPackage/ManifestFiles"
    active.mkdir(parents=True)
    (root / "version").write_text(view["build"], encoding="ascii")

    def activate(label, data):
        (active / (Kit.PREFIX+".version")).write_text(label, encoding="ascii")
        name = Kit.PREFIX+"_"+label
        (active / (name+".bytes")).write_bytes(data)
        (active / (name+".hash")).write_text(hashlib.md5(data).hexdigest(), encoding="ascii")

    def launch(stage, expected, modified=False):
        env = {"OF_LAUNCHER_ASSET_DIR": str(root), "OF_LAUNCHER_SOURCE_ASSET_DIR": ""}
        with patch.dict(os.environ, env):
            bridge = gateway["launcher_dispatch"](Kit, resources)("http://127.0.0.1:1", "127.0.0.1", 2)
        bridge.maintenance = Feed(stage)
        bridge.reject_view = False
        for route in (gateway["REGION"], gateway["UPDATE"], gateway["REGION"]):
            status, reply = bridge.response(route)
            assert status == 200 and reply["currentVersion"] == view["build"]+"_"+expected, reply
        assert bridge.maintenance.calls == int(not modified)
        return bridge.assets

    label = view["version"]
    original = (folder / f"{Kit.PREFIX}_{label}.bytes").read_bytes()
    activate(label, original)
    launch(None, label)
    launch(TimeoutError(), label)
    launch(OSError(), label)
    launch(True, label)
    launch("47", label)
    launch(999, label)
    seen = {}
    for logical, path in catalog.items():
        label = meta["stages"][str(logical)]
        assets = launch(logical, label)
        with assets.open(f"{Kit.PREFIX}_{label}.bytes") as stream:
            data = stream.read()
        assert hashlib.sha256(data).hexdigest() == meta["variants"][label][0]
        if label not in seen:
            record = data[meta["record"]:meta["record"]+56]
            with assets.open(record[6:38].decode()+".bundle") as stream:
                seen[label] = inspect_bundle(stream.read(), record)
        known, active_paths = seen[label]
        assert active_paths == ([path] if path in known else []), (view["patch"], logical, active_paths)
        # Reopen the last issued manifest on the next launch, including stage switches.
        activate(label, data)
    launch(None, view["version"])
    activate(label, bytes([data[0] ^ 1])+data[1:])
    launch(47, label, modified=True)
    print("PASS", view["patch"], len(catalog), "logical stages,", len(seen), "validated bundles / cached changes")


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--portable", type=Path, required=True)
    parser.add_argument("--resources", type=Path, required=True)
    args = parser.parse_args()
    server = args.portable / "OverField-Server"
    sys.path[:0] = [str(server / p) for p in ("app", "app/upstream", "vendor/common", "vendor/win64")]
    catalog = json.loads((server / "resources/data/Scene.json").read_bytes())["scene_theme"]["datas"]
    catalog = {r["i_d"]: r["asset_path"] for r in catalog}
    for view in json.loads((args.resources / "index.json").read_bytes())["views"]:
        with TemporaryDirectory() as scratch:
            exercise(args.resources, view, catalog, Path(scratch))
