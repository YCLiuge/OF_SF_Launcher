"""Build client_tools/channel_login/OFChannelLogin.dll against the bundled MelonLoader archive."""
import argparse
import hashlib
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import zipfile

REPO = Path(__file__).resolve().parents[1]


def loader_digest(repo: Path) -> str:
    source = (repo / "client_tools" / "channel_login.py").read_text(encoding="utf-8")
    match = re.search(r'^MELONLOADER_SHA256 = "([0-9a-f]{64})"$', source, re.M)
    if match is None:
        raise ValueError("Could not locate the bundled MelonLoader digest")
    return match.group(1)


def build(repo: Path) -> tuple[str, int]:
    src_dir = repo / "client_tools" / "channel_login"
    ml_zip = src_dir / "MelonLoader.x64.zip"
    out_dll = src_dir / "OFChannelLogin.dll"
    with ml_zip.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != loader_digest(repo):
            raise ValueError("The MelonLoader archive does not match the bundled digest")
    with tempfile.TemporaryDirectory(prefix="of-channel-mod-") as tmp:
        tmp_p = Path(tmp)
        ml_dir = tmp_p / "ml"
        proj_dir = tmp_p / "src"
        out_dir = tmp_p / "out"
        proj_dir.mkdir()
        shutil.copy2(src_dir / "OFChannelLogin.csproj", proj_dir / "OFChannelLogin.csproj")
        shutil.copy2(src_dir / "ChannelLoginMod.cs", proj_dir / "ChannelLoginMod.cs")
        references = ml_dir / "net6"
        references.mkdir(parents=True)
        with zipfile.ZipFile(ml_zip) as zf:
            for name in ("MelonLoader.dll", "0Harmony.dll"):
                (references / name).write_bytes(zf.read(f"MelonLoader/net6/{name}"))
        cmd = [
            "dotnet",
            "build",
            str(proj_dir / "OFChannelLogin.csproj"),
            "-c",
            "Release",
            f"-p:MelonLoaderDir={ml_dir}",
            f"-p:OutputPath={out_dir}",
            "--disable-build-servers",
            "-p:NuGetAudit=false",
            "--nologo",
        ]
        subprocess.run(cmd, check=True)
        data = (out_dir / "OFChannelLogin.dll").read_bytes()
        out_dll.write_bytes(data)
        return hashlib.sha256(data).hexdigest(), len(data)


def update_hashes(repo: Path, new_sha: str) -> None:
    mod_py = repo / "client_tools" / "channel_login.py"
    text = mod_py.read_text(encoding="utf-8")
    match = re.search(r'^MOD_SHA256 = "([0-9a-f]{64})"$', text, re.M)
    if not match:
        raise ValueError("Could not locate MOD_SHA256 in client_tools/channel_login.py")
    old_sha = match.group(1)
    if old_sha != new_sha:
        text = text.replace(f'MOD_SHA256 = "{old_sha}"', f'MOD_SHA256 = "{new_sha}"', 1)
        if f'"{old_sha}"' not in text:
            legacy_end = re.search(r"^(LEGACY_MOD_SHA256 = \([\s\S]*?)(\n\))", text, re.M)
            if not legacy_end:
                raise ValueError("Could not locate LEGACY_MOD_SHA256 in client_tools/channel_login.py")
            insert = f'\n    "{old_sha}",  # retired previous build'
            text = text[:legacy_end.start(2)] + insert + text[legacy_end.start(2):]
        mod_py.write_bytes(text.replace("\r\n", "\n").encode("utf-8"))

    pkg_py = repo / "tools" / "package_player_patch.py"
    pkg_text = pkg_py.read_text(encoding="utf-8")
    pkg_pattern = re.compile(
        r'(entries\["client_tools/channel_login/OFChannelLogin\.dll"\]=\(\s*'
        r'repo/"client_tools/channel_login/OFChannelLogin\.dll",\s*")([0-9a-f]{64})(",\s*\))'
    )
    updated_pkg, count = pkg_pattern.subn(rf"\g<1>{new_sha}\g<3>", pkg_text, count=1)
    if count != 1:
        raise ValueError("Could not update OFChannelLogin.dll SHA-256 in tools/package_player_patch.py")
    pkg_py.write_bytes(updated_pkg.replace("\r\n", "\n").encode("utf-8"))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, default=REPO)
    parser.add_argument("--update-hashes", action="store_true", help="Update MOD_SHA256 and package_player_patch.py")
    args = parser.parse_args()
    repo = args.repo.resolve()
    sha, size = build(repo)
    if args.update_hashes:
        update_hashes(repo, sha)
    print(f"OFChannelLogin.dll SHA256={sha} SIZE={size}")


if __name__ == "__main__":
    main()
