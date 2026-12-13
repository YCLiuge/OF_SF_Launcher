"""Exercise stock launch confirmation and cleanup with an isolated Rust realm."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import socket
import struct
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
import tomllib
from urllib.parse import urlsplit
from urllib.request import ProxyHandler, Request, build_opener
from uuid import uuid4

from native_game import enter


STOCK_ID = "00000000-0000-0000-0000-000000000001"
BUILD = "2026-10-21-14-05-50"
BILIBILI = "2026-10-21-14-06-13"
NICKNAME = "Launch Fixture"
HTTP = build_opener(ProxyHandler({}))
BUNDLE = "1d9b2a1a87973b5ce1b5470fe2a657df"
BUNDLE_DATA = b"complete fixture bundle"
MANIFEST = (b"fixture.bundle" + bytes(4) + b"\x20\x00" + BUNDLE.encode("ascii") + b"\x08\x00"
            + b"00000000" + struct.pack("<Q", len(BUNDLE_DATA)))


def write(path, value):
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(value), encoding="utf-8")
    temporary.replace(path)


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def post(url, fields):
    body = json.dumps(fields).encode()
    request = Request(url, body, {"Content-Type": "application/json"})
    with HTTP.open(request, timeout=10) as response:
        return json.load(response)


def free_port():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def prepare_fixture(root, kit, protocol, cache_root):
    source = root / "stock"
    source.mkdir()
    entry = source / "launcher.exe"
    entry.write_bytes(b"Fixture source entry")
    (source / "version").write_text(BUILD, encoding="ascii")

    cache = cache_root / STOCK_ID
    client = cache / "Client"
    runtime = kit / "runtime-win64"
    shutil.copytree(runtime, client)
    shutil.copyfile(runtime / "python.exe", client / "launcher.exe")
    for name in ("GameAssembly.dll", "UnityPlayer.dll", "baselib.dll"):
        (client / name).write_bytes(b"Fixture game binary")
    write(cache / "client-config.json", {
        "instance": STOCK_ID,
        "source": str(entry),
        "channel": "bilibili" if BUILD == BILIBILI else "taptap",
        "build": BUILD,
    })
    (cache / ".stock-ready").write_text("1\n", encoding="ascii")
    dependencies = ("app", "app/upstream", "vendor/common", "vendor/win64", "tests")
    sys_paths = ["python313.zip", ".", str(Path(__file__).resolve().parent),
                 *(str(protocol / folder) for folder in dependencies)]
    (client / "python313._pth").write_text("\n".join(sys_paths), encoding="utf-8")
    files = ["MelonLoader/net6/MelonLoader.dll", "Mods/OFChannelLogin.dll",
             "MelonLoader/net6/0Harmony.dll", "MelonLoader/net6/Il2CppInterop.Runtime.dll",
             "MelonLoader/net6/MelonLoader.runtimeconfig.json", "UserData/Loader.cfg",
             "MelonLoader/Il2CppAssemblies/Assembly-CSharp.dll",
             "MelonLoader/Il2CppAssemblies/Il2Cppmscorlib.dll",
             "MelonLoader/Il2CppAssemblies/UnityEngine.CoreModule.dll",
             "MelonLoader/Il2CppAssemblies/MethodAddressToToken.db",
             "MelonLoader/Il2CppAssemblies/MethodXrefScanCache.db",
             "MelonLoader/Dependencies/Il2CppAssemblyGenerator/Config.cfg"]
    for file in files:
        path = client / file
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"Fixture component")
    shutil.copyfile(Path(os.environ["SystemRoot"]) / "System32/version.dll", client / "version.dll")
    shutil.copyfile(source / "version", client / "version")
    manifest = source / "launcher_Data/yoo/DefaultPackage/ManifestFiles"
    manifest.mkdir(parents=True)
    digest = hashlib.md5(MANIFEST).hexdigest().encode("ascii")
    for name, content in ((".version", b"fixture"), ("_fixture.bytes", MANIFEST), ("_fixture.hash", digest)):
        (manifest / ("PackageManifest_DefaultPackage" + name)).write_bytes(content)
    cache = client / "launcher_Data/yoo/DefaultPackage/ManifestFiles"
    cache.mkdir(parents=True)
    for file in manifest.iterdir():
        shutil.copyfile(file, cache / file.name)
    (cache / "PackageManifest_DefaultPackage_fixture.bytes").write_bytes(b"incomplete previous download")
    bundle = manifest.parent / "CacheFiles" / BUNDLE[:2] / BUNDLE / "__data"
    bundle.parent.mkdir(parents=True)
    bundle.write_bytes(BUNDLE_DATA)
    interrupted = cache.parent / "CacheFiles" / BUNDLE[:2] / BUNDLE / "__data"
    interrupted.parent.mkdir(parents=True)
    interrupted.write_bytes(b"partial")
    return entry, client


def game(mode, protocol, certificate, receipt):
    origin = os.environ["OF_SF_DISPATCH_URL"]
    port = int(os.environ["OF_LOCAL_GAME_PORT"])
    routes = []
    result = {"dispatch": urlsplit(origin).port, "game": port, "routes": routes,
              "hideGuides": os.getenv("OF_SF_HIDE_GUIDES") == "1", "workingDirectory": os.getcwd()}
    if mode in ("partial", "both"):
        config = post(origin + "/dispatch/client_hot_update", {})
        assert config["status"]
        build, patch = config["currentVersion"].split("_")
        resources = f"{config['hotOssUrl']}/{build}/"
        for leaf, content in (("PackageManifest_DefaultPackage.version", patch.encode("ascii")),
                              (f"PackageManifest_DefaultPackage_{patch}.bytes", MANIFEST),
                              (BUNDLE + ".bundle", BUNDLE_DATA)):
            with HTTP.open(resources + leaf, timeout=10) as resource:
                assert resource.read() == content
        routes.append("client_hot_update")
    if mode == "both":
        region = post(origin + "/dispatch/region_info", {})
        assert region["is_server_open"] and config["currentVersion"] == region["currentVersion"]
        assert region["gate_tcp_port"] == port
        routes.append("region_info")
        result.update(enter(protocol, certificate, port))
    write(receipt, result)
    if mode == "both":
        deadline = time.monotonic() + 30
        while not receipt.with_suffix(".exit").exists():
            if time.monotonic() >= deadline:
                raise TimeoutError("Fixture did not acknowledge the successful game launch")
            time.sleep(0.02)
    return 0 if mode == "both" else 17


def game_receipt(path, finished):
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        if path.exists():
            result = read(path)
            if finished(result):
                return result
        time.sleep(0.02)
    raise AssertionError("Fixture game failed to report its launch state")


def assert_released(ports):
    deadline = time.monotonic() + 8
    while True:
        try:
            with socket.socket() as first, socket.socket() as second:
                for probe, port in zip((first, second), ports):
                    probe.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
                    probe.bind(("127.0.0.1", port))
            return
        except OSError:
            if time.monotonic() >= deadline:
                raise
            time.sleep(0.02)


def exercise(exe, kit, host_kit, protocol, root, state=None, host_launcher=None):
    cross_volume = state is not None
    state = state or root
    cache_root = exe.parent / ".of-launcher-clients" if cross_volume else root / "stock-clients"
    entry, client = prepare_fixture(root, kit, protocol, cache_root)
    env = {key: value for key, value in os.environ.items() if not key.upper().startswith(("OFSF_", "OF_", "PG"))}
    env.update(OF_ACCOUNT_REGISTRATION="open", OFSF_REQUIRE_ACCOUNT_CHALLENGE="0")
    world = root / "world"
    host_port = free_port()

    def command(option, name, data, timeout):
        request = state / (name + "-input.json")
        receipt = root / (name + "-output.json")
        write(request, data)
        runner = host_launcher if option == "--test-host" and host_launcher else exe
        proc = subprocess.run([runner, option, request, receipt], timeout=timeout, env=env)
        result = read(receipt)
        assert proc.returncode == (0 if result["ok"] else 1), result
        return result

    def host(action):
        return command("--test-host", action, {"action": action, "kit": str(host_kit), "world": str(world),
                      "listen": "127.0.0.1", "port": host_port}, 220)

    try:
        started = host("start")
        assert started.get("running"), {k: v for k, v in started.items() if k != "invite"}
        record = read(world / "rust-host.json")
        account = post(f"http://127.0.0.1:{record['dispatchPort']}/local/v1/accounts/register",
                       {"username": "launcher_fixture", "password": "a synthetic test credential", "nickname": NICKNAME})
        assert account["created"]
        script = Path(__file__).resolve()
        certificate = world / "certs/127.0.0.1.crt"
        previous_workdir = None
        for mode, routes in (("early", []), ("partial", ["client_hot_update"]),
                             ("both", ["client_hot_update", "region_info"])):
            if mode == "both":
                (client / "version.dll").write_bytes(b"")
                (client / "UserData/Loader.cfg").unlink()
                if BUILD == BILIBILI:
                    (client / "winmm.dll").unlink(missing_ok=True)
            receipt = root / (mode + "-game.json")
            dispatch, data = free_port(), free_port()
            while dispatch == data:
                data = free_port()
            request = {"entry": str(entry), "kit": str(kit), "realm": started["invite"], "stock": True,
                       "dispatch": dispatch, "game": data, "nickname": NICKNAME, "birthday": "2001-01-15",
                       "hideGuides": mode != "early",
                       "arguments": ["-B", str(script), "--game", mode, str(protocol), str(certificate), str(receipt)]}
            try:
                result = command("--test-online", mode, request, 35)
                assert result["ok"] == (mode == "both"), result
                game_result = game_receipt(receipt, lambda data: data["routes"] == routes)
                assert game_result["hideGuides"] == request["hideGuides"], game_result
                if cross_volume:
                    workdir = Path(game_result["workingDirectory"])
                    assert str(workdir).isascii() and workdir != client and workdir.samefile(client), game_result
                    assert workdir.parents[1].samefile(state) or workdir.is_relative_to(root), game_result
                    assert previous_workdir is None or workdir == previous_workdir, game_result
                    previous_workdir = workdir
                trace = result["progress"]
                assert any(row["step"] == row["total"] and not row["complete"] for row in trace), trace
                assert trace[-1]["complete"] == (mode == "both"), trace
                if mode == "both":
                    assert game_result["entered"] and game_result["nickname"] == NICKNAME, game_result
                    loader = kit.parent / "stock-client/loader"
                    assert (client / "version.dll").read_bytes() == (loader / "version.dll").read_bytes()
                    if BUILD == BILIBILI:
                        assert (client / "winmm.dll").read_bytes() == (loader / "version.dll").read_bytes()
                    packaged = tomllib.loads((loader / "UserData/Loader.cfg").read_text(encoding="utf-8"))
                    repaired = tomllib.loads((client / "UserData/Loader.cfg").read_text(encoding="utf-8"))
                    for section, values in packaged.items():
                        assert all(repaired[section][key] == value for key, value in values.items()), section
                else:
                    assert "17" in result["error"], result
            finally:
                if mode == "both":
                    receipt.with_suffix(".exit").touch()
            assert_released((game_result["dispatch"], game_result["game"]))
    finally:
        stopped = host("stop")
        assert stopped["ok"] and not stopped["active"], stopped


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "--game":
        sys.exit(game(sys.argv[2], *map(Path, sys.argv[3:])))
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("exe", "kit", "host-kit", "protocol-kit"):
        parser.add_argument("--" + key, type=Path, required=True)
    parser.add_argument("--host-launcher", type=Path, help="use a separate test launcher to control the host")
    parser.add_argument("--build", default=BUILD, help="stock client build stamp")
    parser.add_argument("--cross-volume", action="store_true", help="place launch state and the game cache on different local volumes")
    args = parser.parse_args()
    BUILD = args.build
    paths = [path.resolve(strict=True) for path in (args.exe, args.kit, args.host_kit, args.protocol_kit)]
    control = args.host_launcher.resolve(strict=True) if args.host_launcher else None
    artifacts = Path(__file__).resolve().parents[1] / "artifacts"
    artifacts.mkdir(exist_ok=True)
    scratch = artifacts / ("stock-launch-" + uuid4().hex)
    scratch.mkdir()
    try:
        if args.cross_volume:
            with TemporaryDirectory(prefix="of-state-") as folder:
                state = Path(folder)
                if state.drive.casefold() == scratch.drive.casefold() or not str(state).isascii():
                    parser.error("cross-volume fixture requires an ASCII temporary directory on another local drive")
                portable = scratch / ("便携启动器" * 9)
                portable.mkdir()
                launcher = portable / paths[0].name
                shutil.copyfile(paths[0], launcher)
                exercise(launcher, *paths[1:], scratch, state=state, host_launcher=control or paths[0])
        else:
            exercise(*paths, scratch, host_launcher=control)
    finally:
        if not (scratch / "world/private-postgres/data/postmaster.pid").exists():
            shutil.rmtree(scratch)
    print("Stock launch passed: zero/one dispatch response fails, both responses enter Rust, and both ports are released.")
