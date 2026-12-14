"""Reproduce the stale 5072 resource loop with a real, disposable loopback player gateway."""
from argparse import ArgumentParser
import ctypes
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from gateway_lifecycle import healthy, wait
from verify import loopback_ports


def embedded(exe):
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    pointer = ctypes.c_void_p
    for api in ("LoadLibraryExW", "FindResourceW", "LoadResource", "LockResource"):
        getattr(kernel, api).restype = pointer
    module = pointer(kernel.LoadLibraryExW(str(exe), None, 2))  # LOAD_LIBRARY_AS_DATAFILE
    assert module
    try:
        resource = pointer(kernel.FindResourceW(module, pointer(104), pointer(10)))
        size = kernel.SizeofResource(module, resource)
        raw = kernel.LockResource(pointer(kernel.LoadResource(module, resource)))
        assert 0 < size < 1 << 20 and raw
        return ctypes.string_at(raw, size)
    finally:
        kernel.FreeLibrary(module)


def verify(root, portable, original, script, baseline):
    prefix = "PackageManifest_DefaultPackage"
    kit = portable / "OverField-Server"
    views = portable / "stock-client/resources"
    view = next(v for v in json.loads((views / "index.json").read_bytes())["views"]
                if v["version"] == "5072-07-23-21-41-38")
    label, patch, build = view["version"], view["patch"], view["build"]
    client, stock = root / "client", root / "stock"
    package = "launcher_Data/yoo/DefaultPackage"
    manifest = (views / label / f"{prefix}_{label}.bytes").read_bytes()
    bundle = next(leaf for leaf in view["files"] if leaf.endswith(".bundle"))
    original_bundle = (views / label / bundle).read_bytes()
    assert hashlib.sha256(original.read_bytes()).hexdigest() == view["source_sha256"]

    def activate(path, version, data):
        directory = path / package / "ManifestFiles"
        directory.mkdir(parents=True, exist_ok=True)
        (path / "version").write_text(build, encoding="ascii")
        (directory / (prefix+".version")).write_text(version, encoding="ascii")
        (directory / f"{prefix}_{version}.bytes").write_bytes(data)
        (directory / f"{prefix}_{version}.hash").write_text(hashlib.md5(data).hexdigest(), encoding="ascii")

    def launch(name, directory, version, *, missing=False, corrupt=False):
        run = root / name
        run.mkdir()
        dispatch, game = loopback_ports()
        address = f"http://127.0.0.1:{dispatch}"
        env = {k: v for k, v in os.environ.items() if not k.upper().startswith(("OF_", "OFSF_", "PG"))}
        env.update(OF_BIND="127.0.0.1", OF_GAME_HOST="127.0.0.1", OF_HTTP_PORT=str(dispatch),
                   OF_GAME_PORT=str(game), OF_DISPATCH_URL=address, OF_ACCOUNT_NATIVE="1",
                   OF_PRIVATE_CLIENT_EXE=str(client / "launcher.exe"), OF_NATIVE_SESSION=name,
                   OF_LAUNCHER_ASSET_DIR=str(client), OF_LAUNCHER_SOURCE_ASSET_DIR=str(stock),
                   OF_LAUNCHER_CHANNEL="taptap")
        args = [kit / "runtime-win64/python.exe", "-I", "-B", script, kit, run / "state",
                str(os.getpid()), run / "lease.json", directory]
        with subprocess.Popen(args, env=env, cwd=kit, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                              creationflags=subprocess.CREATE_NO_WINDOW) as child:
            try:
                wait(lambda: healthy(dispatch, name), "Private fixture gateway did not start", seconds=15)
                for route in ("client_hot_update", "region_info"):
                    with urlopen(Request(f"{address}/dispatch/{route}", data=b"{}"), timeout=12) as reply:
                        assert json.load(reply)["currentVersion"] == build + "_" + version
                base = f"{address}/Resources/{build}/"
                with urlopen(base + prefix + ".version", timeout=5) as reply:
                    assert reply.read() == version.encode()
                with urlopen(base + f"{prefix}_{version}.bytes", timeout=8) as reply:
                    served = reply.read()
                    if version == patch:
                        assert served == original.read_bytes()
                if version == label:
                    try:
                        with urlopen(base + bundle, timeout=8) as reply:
                            assert not missing and (reply.read() == original_bundle) != corrupt
                    except HTTPError as error:
                        assert missing and error.code == 404
                if not baseline:
                    report = json.loads((run / "resource-check.json").read_bytes())
                    assert set(report) == {"status", "checked", "missing", "corrupt", "repaired"}
                    if version == label:
                        assert report["status"] == "repaired" and report["repaired"] > 0
                    else:
                        assert report["status"] == "fallback", report
                    assert report["corrupt" if name != "absent-index" else "missing"] > 0
                    if name == "absent-index":
                        # The repaired preflight already counted a missing resource.
                        # The first unrelated live 404 still needs a visible status.
                        try:
                            with urlopen(base + "0" * 32 + ".bundle", timeout=5):
                                raise AssertionError("unexpected fixture bundle")
                        except HTTPError as error:
                            assert error.code == 404
                        current = json.loads((run / "resource-check.json").read_bytes())
                        assert current == dict(report, status="missing", missing=report["missing"] + 1), current
                print("REPRO" if baseline else "PASS", name, version, flush=True)
            finally:
                if child.poll() is None:
                    child.terminate()
                    child.wait(8)

    activate(stock, patch, original.read_bytes())
    activate(client, label, manifest)
    launch("absent-index", root / "no-index", label if baseline else patch, missing=baseline)
    broken = root / "damaged"
    shutil.copytree(views, broken)
    (broken / label / bundle).write_bytes(bytes([original_bundle[0] ^ 1]) + original_bundle[1:])
    backups = [p for p in broken.glob("*/" + bundle) if p.parent.name != label]
    if backups and not baseline:
        launch("other-view", broken, label)
    for copy in backups:
        copy.unlink()  # only in this test's temporary damaged view
    launch("same-length", broken, label if baseline else patch, corrupt=baseline)
    if not baseline:
        cached = client / package / "CacheFiles" / bundle[:2] / bundle[:-7] / "__data"
        cached.parent.mkdir(parents=True)
        cached.write_bytes(original_bundle)
        launch("cached-repair", broken, label)
    assert (client / package / "ManifestFiles" / f"{prefix}_{label}.bytes").read_bytes() == manifest


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--portable", type=Path, required=True, help="Original unpacked 0.7.15 kit")
    parser.add_argument("--original", type=Path, required=True, help="Original TapTap 11/25 evening manifest")
    parser.add_argument("--exe", type=Path, help="Run the exact RCDATA gateway from this compiled launcher")
    parser.add_argument("--baseline", action="store_true")
    options = parser.parse_args()
    with TemporaryDirectory() as work:
        folder = Path(work)
        script = folder / "gateway.py"
        if options.exe or options.baseline:
            script.write_bytes(embedded((options.exe or options.portable / "OFLauncher.exe").resolve()))
        else:
            script = Path(__file__).resolve().parents[1] / "compat/legacy_gateway.py"
        verify(folder, options.portable.resolve(), options.original.resolve(), script, options.baseline)
