"""Exercise stock interop seeds without running a game or the real generator."""

import hashlib
import json
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import tomllib


STOCK_ID = "00000000-0000-0000-0000-000000000001"
METADATA = "launcher_Data/il2cpp_data/Metadata/global-metadata.dat"
GENERATOR = "MelonLoader/Dependencies/Il2CppAssemblyGenerator"
RUNTIME = "MelonLoader/net6/Il2CppInterop.Runtime.dll"
ASSEMBLIES = "MelonLoader/Il2CppAssemblies"
SEED_FILES = (
    "Assembly-CSharp.dll", "Il2Cppmscorlib.dll", "UnityEngine.CoreModule.dll",
    "MethodAddressToToken.db", "MethodXrefScanCache.db",
)


def write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


def fixture(root):
    source = root / "stock"
    for name in ("launcher.exe", "GameAssembly.dll", "UnityPlayer.dll", "baselib.dll", METADATA):
        write(source / name, name.encode("ascii"))
    write(source / "version", b"2026-10-21-14-05-50")
    write(source / "launcher_Data/StreamingAssets/yoo/DefaultPackage/sample.bundle", b"Source-only assets")

    kit = root / "OverField-Server"
    write(kit / "of.py", b"")
    write(kit / "runtime-win64/python.exe", b"")
    stock = root / "stock-client"
    write(stock / "dotnet/dotnet.exe", b"Dotnet fixture")
    loader = stock / "loader"
    for name in ("version.dll", "MelonLoader/net6/MelonLoader.dll", "MelonLoader/net6/0Harmony.dll", RUNTIME,
                 "MelonLoader/net6/MelonLoader.runtimeconfig.json", "UserData/Loader.cfg",
                 "Mods/OFChannelLogin.dll", "Mods/OFRetailRoute.dll", f"{GENERATOR}/OFInteropGen/OFInteropGen.dll"):
        write(loader / name, name.encode("ascii"))
    # Any attempt to invoke the generator fails immediately with its filename in the error.
    write(loader / GENERATOR / "Cpp2IL/Cpp2IL.exe", b"Intentionally not a Windows executable")

    assembly = hashlib.sha512((source / "GameAssembly.dll").read_bytes()).hexdigest().upper()
    metadata = hashlib.sha256((source / METADATA).read_bytes()).hexdigest().upper()
    interop = hashlib.sha256((loader / RUNTIME).read_bytes()).hexdigest().upper()
    seed = stock / "interop-v1" / f"{assembly[:16]}-{metadata[:16]}"
    files = {name: f"Prebuilt file: {name}".encode("ascii") for name in SEED_FILES}
    for name, data in files.items():
        write(seed / name, data)
    manifest = {"format": 1, "gameAssembly": assembly, "metadata": metadata, "interopRuntime": interop,
                "files": {name: len(data) for name, data in files.items()}}
    write(seed / "manifest.json", json.dumps(manifest).encode("utf-8"))
    return source, kit, seed, files, manifest


def prepare(exe, root, source, kit):
    # Keep this port assigned to a socket without accepting any connections.
    with socket.socket() as offline:
        offline.bind(("127.0.0.1", 0))
        request = {"entry": str(source / "launcher.exe"), "kit": str(kit), "stock": True,
                   "realm": f"https://127.0.0.1:{offline.getsockname()[1]}", "dispatch": 18881, "game": 11033,
                   "arguments": []}
        input_path = write(root / "input.json", json.dumps(request).encode("utf-8"))
        output = root / "output.json"
        process = subprocess.run([exe, "--test-online", input_path, output], timeout=25)
        result = json.loads(output.read_bytes())
        assert process.returncode == 1 and not result["ok"], result
    home = root / "stock-clients" / STOCK_ID
    assert not list(home.parent.glob(".preparing-*")), result
    assert not list(home.glob(".preparing-*")), result
    assert not list((home / "Client/MelonLoader").glob(".Il2CppAssemblies.old-*")), result
    return home, result


def test_hit(exe, root):
    source, kit, seed, files, manifest = fixture(root)
    home, result = prepare(exe, root, source, kit)
    assert result["progress"][-1]["step"] == 2, result
    assert (home / ".stock-ready").is_file(), result
    client = home / "Client"
    assert {path.name: path.read_bytes() for path in (client / ASSEMBLIES).iterdir()} == files
    config = tomllib.loads((client / GENERATOR / "Config.cfg").read_text(encoding="utf-8"))
    assert config["Il2CppAssemblyGenerator"]["GameAssemblyHash"] == manifest["gameAssembly"]

    patched = client / ASSEMBLIES / "Assembly-CSharp.dll"
    patched.write_bytes(b"Player's local assembly change")
    assert (seed / patched.name).read_bytes() == files[patched.name], "Installed DLL was linked to the package"
    (seed / "manifest.json").unlink()
    _, warm = prepare(exe, root, source, kit)
    assert warm["progress"][-1]["step"] == 2 and patched.read_bytes() == b"Player's local assembly change", warm

    # Fail the commit after staging succeeded. The replaced directory must be restored.
    (seed / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    (client / ASSEMBLIES / "Il2Cppmscorlib.dll").unlink()
    config_path = client / GENERATOR / "Config.cfg"
    config_path.unlink()
    config_path.mkdir()
    _, blocked = prepare(exe, root, source, kit)
    assert "无法替换启动器配置" in blocked["error"], blocked
    assert not (home / ".stock-ready").exists()
    assert not (client / ASSEMBLIES / "Il2Cppmscorlib.dll").exists()
    assert patched.read_bytes() == b"Player's local assembly change"


def test_fallbacks(exe, root):
    for case in ("metadata", "full-hash", "runtime", "truncated"):
        case_root = root / case
        source, kit, seed, _, manifest = fixture(case_root)
        if case == "metadata":
            (source / METADATA).write_bytes(b"Altered IL2CPP metadata")
        elif case == "full-hash":
            digest = manifest["gameAssembly"]
            manifest["gameAssembly"] = digest[:-1] + ("1" if digest[-1] == "0" else "0")
            (seed / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
        elif case == "runtime":
            (kit.parent / "stock-client/loader" / RUNTIME).write_bytes(b"Different runtime")
        else:
            (seed / "MethodXrefScanCache.db").write_bytes(b"Incomplete")
        original = {path.relative_to(source): path.read_bytes() for path in source.rglob("*") if path.is_file()}
        home, result = prepare(exe, case_root, source, kit)
        assert "Cpp2IL.exe" in result["error"] and result["progress"][-1]["step"] == 1, result
        assert not (home / ".stock-ready").exists(), result
        assert not (home / "Client" / ASSEMBLIES).exists(), result
        assert {path.relative_to(source): path.read_bytes() for path in source.rglob("*") if path.is_file()} == original


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="of-interop-seed-") as folder:
        launcher = Path(sys.argv[1]).resolve(strict=True)
        scratch = Path(folder)
        test_hit(launcher, scratch / "hit")
        test_fallbacks(launcher, scratch / "fallbacks")
    print("Interop seeds passed: cold install, warm reuse, exact matching, fallback and atomic rollback.")
