"""Exercise the launcher's read-only selection of restored-character resources."""

import hashlib
import io
import json
import os
from pathlib import Path
import re
import runpy
import struct
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch


class Kit:
    BUILD = "2026-10-21-14-05-50"
    PATCH = "2026-11-07-22-39-35"
    PACKAGE = "DefaultPackage"
    PREFIX = "PackageManifest_DefaultPackage"
    HASH = re.compile(rb"\.bundle.{4}\x20\x00([a-f0-9]{32})\x08\x00[a-f0-9]{8}(.{8})", re.S)

    class GameDispatch:
        def __init__(self, origin, host, port):
            self.origin = origin

        def response(self, route):
            if self.reject_view and hasattr(self.assets, "installed"):
                return 503, {}
            return 200, {"status": True, "is_server_open": True, "hotOssUrl": self.origin + "/Resources",
                         "currentVersion": self.assets.build + "_" + self.assets.plaza_version}


def forwarded_version(label, client_version, reconnect):
    """Replay one real kit login in memory, stopping before the realm response."""
    from remote_realm import RemotePlayer, MsgId, pb, encode, receive
    request = pb.PlayerLoginReq(resource_version=label, client_version=client_version, is_reconnect=reconnect)
    game = io.BytesIO(encode(MsgId.PlayerLoginReq, request.SerializeToString(), 2))
    client = SimpleNamespace(settimeout=lambda timeout: None, recv_into=game.readinto)
    frames = []
    realm = SimpleNamespace(sendall=frames.append, recv_into=io.BytesIO().readinto)
    host = SimpleNamespace(stages=SimpleNamespace(message=lambda msg: None))
    try:
        RemotePlayer(None, realm, "fixture", 1).play(client, host)
    except EOFError:
        pass
    assert len(frames) == 1
    head, body = receive(SimpleNamespace(recv_into=io.BytesIO(frames[0]).readinto))
    sent = pb.PlayerLoginReq.FromString(body)
    assert head.msg_id == MsgId.PlayerLoginReq and head.packet_id == 2 and sent.is_reconnect == reconnect
    return sent.resource_version


def status_transitions(status_type, output):
    status = status_type(output)
    status.note("checking")
    for kind in ("missing", "corrupt", "repaired"):
        status.note(kind, publish=False)
    status.live = True
    status.note("ready")

    def check(kind, missing, corrupt):
        assert json.loads(output.read_bytes()) == dict(
            status=kind, checked=0, missing=missing, corrupt=corrupt, repaired=1)

    check("repaired", 1, 1)
    status.note("missing")
    check("missing", 2, 1)
    for _ in range(29):
        status.note("missing")
    check("missing", 2, 1)
    status.note("missing")
    check("missing", 32, 1)
    with patch.object(Path, "replace", side_effect=PermissionError):
        status.note("corrupt")
    check("missing", 32, 1)
    status.note("corrupt")
    check("corrupt", 32, 3)
    status.note("missing")
    check("missing", 33, 3)


def verify(root, wire=False):
    gateway = runpy.run_path(str(Path(__file__).resolve().parents[1] / "compat/legacy_gateway.py"))
    client, source, views = root / "client", root / "source", root / "resources"
    package = Path("launcher_Data/yoo") / Kit.PACKAGE
    patch_id, version = "2026-11-25-19-54-41", "5072-07-23-21-41-38"
    folder = views / version
    folder.mkdir(parents=True)
    status_transitions(gateway["ResourceStatus"], root / "resource-check.json")
    for game in (client, source):
        (game / package / "ManifestFiles").mkdir(parents=True)
        (game / "version").write_text(Kit.BUILD, encoding="ascii")

    def write_pair(directory, label, data):
        (directory / f"{Kit.PREFIX}_{label}.bytes").write_bytes(data)
        (directory / f"{Kit.PREFIX}_{label}.hash").write_bytes(hashlib.md5(data).hexdigest().encode())

    def activate(game, label, data):
        directory = game / package / "ManifestFiles"
        write_pair(directory, label, data)
        (directory / (Kit.PREFIX + ".version")).write_text(label, encoding="ascii")

    def dispatch(expected, original=source, *, missing=False, reject_view=False):
        env = {"OF_LAUNCHER_ASSET_DIR": str(client), "OF_LAUNCHER_SOURCE_ASSET_DIR": str(original or "")}
        report = root / "resource-session.json"
        with patch.dict(os.environ, env):
            bridge = gateway["launcher_dispatch"](Kit, views, status_file=report)("http://127.0.0.1:1", "127.0.0.1", 2)
        bridge.reject_view = reject_view
        if wire:
            from hidden_characters import supports_roster
        else:
            supports_roster = lambda label: label.startswith("50")
        # Each game process has its own gateway, including on subsequent launches.
        roster = SimpleNamespace(supports_roster=supports_roster)
        with patch.dict(sys.modules, hidden_characters=roster):
            for route in (gateway["REGION"], gateway["UPDATE"]):
                status, reply = bridge.response(route)
                assert status == 200 and reply["currentVersion"] == Kit.BUILD + "_" + expected, reply
            if wire:
                for reconnect in (False, True):
                    sent = forwarded_version(version, Kit.BUILD, reconnect)
                    assert sent == ("" if missing else version), sent
                    assert forwarded_version(patch_id, Kit.BUILD, reconnect) == patch_id
            assert roster.supports_roster(version) == (not missing)
            result = json.loads(report.read_bytes())["status"]
            if missing:
                assert result == "fallback", result
            elif bridge.assets is bridge.installed:
                assert result == "installed", result
            else:
                assert result in {"ready", "repaired"}, result
            assert roster.supports_roster("5073-01-01-00-00-00")
        with bridge.assets.open(Kit.PREFIX + ".version") as stream:
            assert stream.read() == expected.encode()
        return bridge.assets

    base, config = b"stock manifest", b"restored character configuration"
    digest = hashlib.md5(config).hexdigest()
    ordinary, mod = b"ordinary", b"player replacement"
    other = hashlib.md5(ordinary).hexdigest()
    manifest = (b"characters.bundle" + bytes(4) + b"\x20\x00" + digest.encode() +
                b"\x08\x0012345678" + struct.pack("<Q", len(config)) +
                b"stock.bundle" + bytes(4) + b"\x20\x00" + other.encode() +
                b"\x08\x0012345678" + struct.pack("<Q", len(ordinary)))
    bundle = folder / (digest + ".bundle")
    bundle.write_bytes(config)
    write_pair(folder, version, manifest)
    index = {"build": Kit.BUILD, "patch": patch_id, "version": version,
             "files": sorted(path.name for path in folder.iterdir()),
             "source_sha256": hashlib.sha256(base).hexdigest(),
             "manifest_sha256": hashlib.sha256(manifest).hexdigest(),
             "manifest_size": {patch_id: len(base), version: len(manifest)}}

    def write_index(*others):
        (views / "index.json").write_text(json.dumps({"format": 1, "views": [index, *others]}), encoding="utf-8")

    write_index()
    activate(client, patch_id, base)
    activate(source, patch_id, base)
    with dispatch(version).open(bundle.name) as stream:
        assert stream.read() == config
    dispatch(patch_id, reject_view=True)  # Dispatch failed before probing any resources.
    # An independent player kit can override ordinary content in its local cache.
    cached_mod = client / package / "CacheFiles" / other[:2] / other / "__data"
    cached_mod.parent.mkdir(parents=True)
    cached_mod.write_bytes(mod)
    packaged = client / "launcher_Data/StreamingAssets/yoo" / Kit.PACKAGE / (other + ".bundle")
    packaged.parent.mkdir(parents=True)
    packaged.write_bytes(ordinary)
    with dispatch(version, original=None).open(packaged.name) as stream:
        assert stream.read() == mod
    # Stock bridges prefer a same-length original over a truncated private cache.
    # Only the requested file is checked. Community kits stay pass-through.
    with dispatch(version).open(packaged.name) as stream:
        assert stream.read() == ordinary
    packaged.write_bytes(b"short")
    damaged = dispatch(version)
    try:
        damaged.open(packaged.name).close()
    except OSError:
        assert damaged.installed.report.counts["corrupt"] == 1
    else:
        raise AssertionError("serving an incomplete managed resource as a successful download")
    packaged.write_bytes(ordinary)

    bundle.write_bytes(config[:5])
    dispatch(patch_id, missing=True)
    bundle.write_bytes(bytes([config[0] ^ 1]) + config[1:])
    dispatch(patch_id, missing=True)
    # Unity has retained the overlay manifest but has evicted the model configuration.
    activate(client, version, manifest)
    dispatch(patch_id, missing=True)
    bundle.unlink()
    dispatch(patch_id, original=None, missing=True)
    # A complete cached copy can serve an otherwise missing release file.
    cached = client / package / "CacheFiles" / digest[:2] / digest / "__data"
    cached.parent.mkdir(parents=True)
    cached.write_bytes(config)
    with dispatch(version).open(bundle.name) as stream:
        assert stream.read() == config

    # A same-length corrupt cache must not mask an intact source copy.
    wrong = bytes([config[0] ^ 1]) + config[1:]
    cached.write_bytes(wrong)
    source_copy = source / cached.relative_to(client)
    source_copy.parent.mkdir(parents=True)
    source_copy.write_bytes(config)
    repaired = dispatch(version)
    assert repaired.installed.report.counts["repaired"] == 1
    source_copy.unlink()
    with repaired.open(bundle.name) as stream:
        assert stream.read() == config
    assert cached.read_bytes() == wrong
    dispatch(patch_id, missing=True)

    # Distinct editions ship some byte-identical assets. Only the listed,
    # digest-named bundle may be borrowed, never the other view's manifest.
    peer = dict(index, version="4725-07-24-16-03-49", build="another-build", files=[bundle.name])
    duplicate = views / peer["version"] / bundle.name
    duplicate.parent.mkdir()
    duplicate.write_bytes(config)
    write_index(peer)
    for damaged in (None, wrong):
        if damaged:
            bundle.write_bytes(damaged)
        repaired = dispatch(version, original=None)
        assert repaired.installed.report.counts["repaired"] == 1
        with repaired.open(bundle.name) as stream:
            assert stream.read() == config
        with repaired.open(f"{Kit.PREFIX}_{version}.bytes") as stream:
            assert stream.read() == manifest
    duplicate.write_bytes(wrong)
    dispatch(patch_id, missing=True)
    duplicate.write_bytes(config)
    # A matching digest cannot override the selected manifest's declared size.
    bad_length = manifest.replace(struct.pack("<Q", len(config)), struct.pack("<Q", len(config) + 1), 1)
    with patch.dict(index, manifest_sha256=hashlib.sha256(bad_length).hexdigest()):
        activate(client, version, bad_length)
        write_index(peer)
        dispatch(patch_id, missing=True)
    activate(client, version, manifest)
    write_index(dict(peer, files=[]))
    dispatch(patch_id, missing=True)

    # Neither an untrusted directory label nor a redirected view may
    # supply an otherwise valid copy from outside the resource tree.
    outside = root / "outside" / bundle.name
    outside.parent.mkdir()
    outside.write_bytes(config)
    write_index(dict(peer, version="../outside"))
    dispatch(patch_id, missing=True)
    write_index(peer)
    resolve = Path.resolve

    def redirect(path, *args, **kwargs):
        return outside if path == duplicate else resolve(path, *args, **kwargs)

    with patch.object(Path, "resolve", redirect):
        dispatch(patch_id, missing=True)

    bundle.unlink()
    # Modified manifests retain their own version, even with the same label and size.
    custom = b"X" + manifest[1:]
    activate(client, version, custom)
    cached.unlink()
    with dispatch(version).open(f"{Kit.PREFIX}_{version}.bytes") as stream:
        assert stream.read() == custom

    # A standalone kit without a view index cannot tell which bundles were added.
    activate(client, version, manifest)
    (views / "index.json").unlink()
    dispatch(version)


if __name__ == "__main__":
    with TemporaryDirectory() as work:
        verify(Path(work), wire="--wire" in sys.argv)
