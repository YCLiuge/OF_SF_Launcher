"""Exercise file-based Mod updates with the two local release DLLs, without running either DLL."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import tempfile


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").digest()


def verify(exe, source, root, legacy=None, bundled=None):
    source_core = source / "mod.dll"
    source_private = source / "OverField.PrivateServer.dll"
    expected = digest(source_core), digest(source_private)
    bundled_files = []
    if bundled:
        portable = root / "portable"
        package = portable / "stock-client/overfield-mod"
        package.mkdir(parents=True)
        packaged_exe = portable / exe.name
        shutil.copyfile(exe, packaged_exe)
        exe = packaged_exe
        for name in (source_core.name, source_private.name):
            bundled_files.append(package / name)
            shutil.copyfile(bundled / name, package / name)
        bundled_digests = tuple(map(digest, bundled_files))

    client = root / "测试 客户端"
    (client / "MelonLoader/net6").mkdir(parents=True)
    shutil.copyfile(Path(os.environ["SystemRoot"]) / "System32/ping.exe", client / "launcher.exe")
    for name in ("version.dll", "MelonLoader/net6/MelonLoader.dll"):
        (client / name).touch()
    receipt = root / "receipt.json"

    def run(action, *files, error=None):
        receipt.unlink(missing_ok=True)
        proc = subprocess.run([exe, "--test-overfield-mod", client / "launcher.exe", action,
                               *(files or ("-",)), receipt], timeout=30)
        data = json.loads(receipt.read_bytes())
        if error:
            assert proc.returncode == 1 and not data["ok"] and error in data["error"], data
        else:
            assert proc.returncode == 0 and data["ok"], data
            return data["status"], data["private"]

    available, enabled, disabled, conflict = 1, 2, 3, 4
    assert run("status") == (available, available)
    mods = client / "Mods"
    mods.mkdir()
    login = mods / "OFChannelLogin.dll"
    login.write_bytes(b"untouched OF launcher login")
    core, private = mods / source_core.name, mods / source_private.name
    assert not core.exists() and not private.exists()
    if bundled:
        assert run("enable") == (enabled, available)
        assert digest(core) == bundled_digests[0] and not private.exists()
        assert run("enable-private") == (enabled, enabled)
        assert digest(private) == bundled_digests[1]
    if legacy:
        assert run("enable", legacy) == (enabled, available)
        assert (client / "UserLibs/Chat.Client.dll").is_file() and digest(core) != expected[0]
    assert run("import", source_core, source_private) == (enabled, enabled)
    assert (digest(core), digest(private)) == expected
    assert run("disable-private") == (enabled, disabled)
    parked = Path(str(private) + ".oflauncher-disabled")
    assert not private.exists() and digest(parked) == expected[1]

    updates = root / "文件更新"
    updates.mkdir()
    for original in (source_core, source_private):
        copy = updates / original.name
        shutil.copyfile(original, copy)
        with copy.open("ab") as stream:
            stream.write(b"\nfixture revision\n")
    next_core, next_private = updates / core.name, updates / private.name
    bad = root / private.name
    bad.write_bytes(b"invalid DLL")
    run("import", next_core, bad, error=private.name)
    assert (digest(core), digest(parked)) == expected

    parked.chmod(stat.S_IREAD)
    try:
        run("import", next_core, next_private, error="无法替换")
        assert (digest(core), digest(parked)) == expected
    finally:
        parked.chmod(stat.S_IREAD | stat.S_IWRITE)
    assert run("import", next_core, next_private) == (enabled, disabled)
    assert (digest(core), digest(parked)) == (digest(next_core), digest(next_private))
    assert run("enable-private") == (enabled, enabled)
    assert digest(private) == digest(next_private)
    if bundled:
        assert run("disable") == (disabled, enabled)
        assert not core.exists()
        assert run("enable") == (enabled, enabled)
        assert digest(core) == digest(next_core)

    game = subprocess.Popen([client / "launcher.exe", "-n", "15", "127.0.0.1"], stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW)
    try:
        assert game.poll() is None
        run("import", source_core, error="请退出游戏")
        assert digest(core) == digest(next_core)
    finally:
        game.terminate()
        game.wait(timeout=5)

    core.write_bytes(b"a different Mod called mod.dll")
    assert run("status") == (conflict, enabled)
    run("import", source_core, error="冲突")
    if bundled:
        run("enable", error="冲突")
        assert tuple(map(digest, bundled_files)) == bundled_digests
    assert core.read_bytes() == b"a different Mod called mod.dll"
    assert run("import", source_private) == (conflict, enabled)
    assert login.read_bytes() == b"untouched OF launcher login"
    assert (digest(source_core), digest(source_private)) == expected
    assert not list(client.glob(".of-mod-*"))


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("exe", type=Path)
    cli.add_argument("source", type=Path)
    cli.add_argument("--legacy-zip", type=Path)
    cli.add_argument("--bundled-dir", type=Path, help="test the DLLs from a packaged launcher")
    args = cli.parse_args()
    exe, source = (path.resolve(strict=True) for path in (args.exe, args.source))
    with tempfile.TemporaryDirectory(prefix="of-mod-files-") as folder:
        verify(exe, source, Path(folder) / "standalone", legacy=args.legacy_zip.resolve(strict=True) if args.legacy_zip else None)
        verify(exe, source, Path(folder) / "bundled", bundled=(args.bundled_dir or source).resolve(strict=True))
    print("Mod files: offline and local install, update, disabled state, rollback, running game and conflict checks passed.")
