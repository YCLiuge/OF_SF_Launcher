"""Build the optional r13-compat.3 player gateway from the verified r13-compat.2 ZIP."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile
import zipfile

from build_compat_help import SOURCES, git_file
from package_player_patch import compiler_arguments

BASE_SHA256 = "20e997b829e73e2b7c769c256c5aead71ddffa0baac72923a7f96f8e98440fb0"
SERVER_COMMIT = "9c223a1b73cc225000df82b072a5734a2d5fc997"
MODULE = "OverField-Server/app/social_game_fields.py"
GUIDE = "玩家说明.md"
INDEX = "player-files.json"
MARKER = ".of-player-patch.json"
VERSION = "1.1.12-r13-compat.3"
PACKAGE = f"OF_SF-Launcher-{VERSION}-Windows-x64"


def digest(data):
    return hashlib.sha256(data).hexdigest()


def build(base, server, output):
    if digest(base.read_bytes()) != BASE_SHA256:
        raise ValueError("Expected the verified r13-compat.2 Windows ZIP")
    module = git_file(server, SERVER_COMMIT, MODULE)
    output.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output) as staging:
        work = Path(staging)
        archive = work / (PACKAGE + ".zip")
        with zipfile.ZipFile(base) as original, zipfile.ZipFile(archive, "w") as target:
            index = json.loads(original.read(INDEX))
            files = index["files"]
            if set(original.namelist()) != set(files) | {INDEX, MARKER} or len(original.infolist()) != len(files) + 2:
                raise ValueError("Unexpected package manifest")
            for name in (MODULE, GUIDE):
                if name not in files:
                    raise ValueError("Missing base package file: " + name)
            for entry in original.infolist():
                name = entry.filename
                if name == INDEX:
                    continue
                data = original.read(entry)
                if name in files and digest(data) != files[name]:
                    raise ValueError("Unexpected digest: " + name)
                if name == MODULE:
                    data = module
                elif name == GUIDE:
                    title, body = data.decode("utf-8").split("\n", 1)
                    note = "r13-compat.3 支持原版游戏的区服兑换码。在游戏设置里输入服主提供的兑换码，按区服提示领取。升级时关闭游戏和登陆器，把新 EXE 放到原登陆器文件夹的上一级运行，或将 ZIP 完整解压覆盖到原文件夹。"
                    data = (title + "\n\n" + note + "\n" + body).encode("utf-8")
                if name in (MODULE, GUIDE):
                    files[name] = digest(data)
                target.writestr(entry, data)
            target.writestr(original.getinfo(INDEX), (json.dumps(index, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))
        executable = work / (PACKAGE + ".exe")
        version = work / "ReleaseVersion.cs"
        version.write_text(
            'using System.Reflection;\n[assembly: AssemblyVersion("1.1.12.13")]\n'
            '[assembly: AssemblyFileVersion("1.1.12.15")]\n'
            f'[assembly: AssemblyInformationalVersion("{VERSION}")]\n', encoding="utf-8",
        )
        subprocess.run([*compiler_arguments(), "/deterministic+", str(version), "/out:" + str(executable),
                        "/resource:" + str(archive) + ",OF_SF.zip", str(SOURCES / "PortableEntry.cs")], check=True)
        sums = work / "SHA256SUMS.txt"
        sums.write_text("".join(f"{digest(f.read_bytes())}  {f.name}\n" for f in (executable, archive)), encoding="ascii")
        for built in (archive, executable, sums):
            os.replace(built, output / built.name)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-zip", type=Path, required=True)
    parser.add_argument("--server-checkout", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    build(args.base_zip.resolve(), args.server_checkout.resolve(), args.output.resolve())
