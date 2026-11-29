"""Rebuild the r13 compatibility launcher from the public r9 Windows ZIP on Windows."""
import argparse
import hashlib
import json
from pathlib import Path
import struct
import subprocess
import tempfile
import zipfile

from package_player_patch import compiler_arguments


ROOT = Path(__file__).resolve().parents[1]
SOURCES = ROOT / "client_tools/sources"
TITLE = "OF_SF 登陆器.exe"
RELEASE_NAME = "OF_SF-Launcher-1.1.12-r13-Windows-x64"
R9_SHA256 = "f170d7e495721df9942946ab51c655fa8b70eb1bff93379483ba93d51d54a720"
ART_SHA256 = "8dafb3280119a0d4e4613f360c6f3ab86f8fc43e89470d2c19e5dcbb6e25a4b0"
SERVER_COMMIT = "469a215270f6960d4104d337fa40e18c57982d56"
IMPORT_COMMIT = "9944b3d62fa3f7938d6c34f4cf3e4786c59ae92d"


def digest(data):
    return hashlib.sha256(data).hexdigest()


def git_file(checkout, revision, name):
    return subprocess.check_output(["git", "-C", str(checkout), "cat-file", "blob", revision + ":" + name])


def illustration(assembly):
    signature = b"\x89PNG\r\n\x1a\n"
    offset = assembly.find(signature, 4)
    while offset >= 0:
        size = struct.unpack_from("<I", assembly, offset - 4)[0]
        image = assembly[offset:offset + size]
        if digest(image) == ART_SHA256:
            return image
        offset = assembly.find(signature, offset + len(signature))
    raise ValueError("Expected the verified r9 illustration resource")


def build(seed, server, output):
    if digest(seed.read_bytes()) != R9_SHA256:
        raise ValueError("Expected the public v1.1.12-r9 Windows ZIP")
    output.mkdir(parents=True, exist_ok=True)
    package = output / (RELEASE_NAME + ".zip")
    portable = package.with_suffix(".exe")
    compiler = compiler_arguments() + [str(SOURCES / "ReleaseVersion.cs")]
    with zipfile.ZipFile(seed) as original, tempfile.TemporaryDirectory() as folder:
        work = Path(folder)
        art = work / "Illustration.png"
        art.write_bytes(illustration(original.read(TITLE)))
        import_window = work / "ImportWindow.cs"
        import_window.write_text(git_file(server, IMPORT_COMMIT, "client_tools/sources/ImportWindow.cs").decode("utf-8"), encoding="utf-8")
        inner = work / TITLE
        subprocess.run(compiler + [
            "/resource:" + str(art) + ",Illustration.png",
            "/resource:" + str(SOURCES / "LauncherWindow.xaml") + ",LauncherWindow.xaml",
            "/out:" + str(inner), str(SOURCES / "PlayerPatch.cs"), str(SOURCES / "RealmAccounts.cs"),
            str(SOURCES / "LauncherAccount.cs"), str(import_window),
        ], check=True)
        modules = [
            "client_tools/private_account_api.py",
            "OverField-Server/app/player_birthday.py",
            "OverField-Server/app/remote_realm.py",
            "OverField-Server/app/social_game_fields.py",
            "OverField-Server/app/save_import_data.py",
        ]
        changes = {
            TITLE: inner.read_bytes(),
            **{name: git_file(server, SERVER_COMMIT, name) for name in modules},
            "玩家说明.md": (ROOT / "client_tools/PLAYER_PATCH.md").read_bytes(),
        }
        manifest = json.loads(original.read("player-files.json"))
        for name, payload in changes.items():
            manifest["files"][name] = digest(payload)
        changes["player-files.json"] = json.dumps(manifest, ensure_ascii=False, sort_keys=True).encode()
        with zipfile.ZipFile(package, "w") as archive:
            for entry in original.infolist():
                data = changes.get(entry.filename)
                archive.writestr(entry, original.read(entry) if data is None else data)
            for name in sorted(set(changes) - set(original.namelist())):
                entry = zipfile.ZipInfo(name, date_time=(2026, 11, 29, 0, 0, 0))
                archive.writestr(entry, changes[name], compress_type=zipfile.ZIP_DEFLATED)
        subprocess.run(compiler + [
            "/out:" + str(portable), "/resource:" + str(package) + ",OF_SF.zip", str(SOURCES / "PortableEntry.cs"),
        ], check=True)
    with zipfile.ZipFile(package) as bundle:
        for name, expected in manifest["files"].items():
            if digest(bundle.read(name)) != expected:
                raise ValueError("Bundle integrity mismatch: " + name)
    sums = "".join(f"{digest(path.read_bytes())}  {path.name}\n" for path in (package, portable))
    (output / "SHA256SUMS.txt").write_text(sums, encoding="utf-8")
    print(sums, end="")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--r9-zip", required=True, type=Path)
    parser.add_argument("--server-checkout", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    build(args.r9_zip.resolve(), args.server_checkout.resolve(), args.output.resolve())
