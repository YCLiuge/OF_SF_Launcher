"""Build a local launcher patch from a verified portable ZIP, never an installed directory."""

import argparse
import hashlib
from pathlib import Path
from zipfile import ZipFile

if __package__:
    from .package_portable import dependencies, file_version, rebuild_stock_route, register_remote_gameplay, sha256, write_zip
else:
    from package_portable import dependencies, file_version, rebuild_stock_route, register_remote_gameplay, sha256, write_zip


def replace_host(files, server, expected):
    """Keep the base release's resources, notices, PostgreSQL and other executables."""
    image = server.read_bytes()
    digest = hashlib.sha256(image).hexdigest()
    if digest != expected.lower():
        raise ValueError("Unexpected game server SHA-256")
    if not set(dependencies(image)):
        raise ValueError("Expected a Windows x64 game server with an import table")
    name = "host/of-game-server.exe"
    checksums = "host/SHA256SUMS"
    old = hashlib.sha256(files[name]).hexdigest().encode() + b"  of-game-server.exe"
    if files[checksums].splitlines().count(old) != 1:
        raise ValueError("The original game server does not match host/SHA256SUMS")
    files[checksums] = files[checksums].replace(old, digest.encode() + b"  of-game-server.exe")
    files[name] = image
    notice = "host/RUNTIME-SOURCES.txt"
    files[notice] += (f"\nLocal patch: of-game-server.exe\nSHA-256: {digest}\n").encode("ascii")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", type=Path, required=True, help="original portable ZIP")
    parser.add_argument("--base-sha256", required=True, help="digest from the verified release")
    parser.add_argument("--launcher", type=Path, required=True, help="production OFLauncher.exe")
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--game-server", type=Path, help="optional replacement of-game-server.exe")
    parser.add_argument("--rebuild-route", action="store_true",
                        help="Recompile the login component with the verified portable ZIP's own Unity bindings")
    parser.add_argument("--server-sha256", help="expected digest of the replacement executable")
    args = parser.parse_args()
    if bool(args.game_server) != bool(args.server_sha256):
        parser.error("--game-server and --server-sha256 must be supplied together")
    version = file_version(args.launcher, production_only=True)
    destination = args.output_dir / f"OFLauncher-{version}-Windows-x64.zip"
    checksum = destination.with_suffix(".zip.sha256")
    if destination.exists() or checksum.exists():
        parser.error("Use a fresh output directory to preserve existing release files")

    with args.base.open("rb") as source:
        if hashlib.file_digest(source, "sha256").hexdigest() != args.base_sha256.lower():
            raise ValueError("Unexpected portable ZIP SHA-256")
        source.seek(0)
        with ZipFile(source) as archive:
            files = {}
            names = set()
            for entry in archive.infolist():
                name = entry.filename
                if (name.casefold() in names or "\\" in name or ":" in name
                        or any(part in ("", ".", "..") for part in name.split("/"))):
                    raise ValueError(f"Unexpected or duplicate portable entry {name!r}")
                names.add(name.casefold())
                files[name] = archive.read(entry)
    for name in ("OFLauncher.exe", "OverField-Server/of.py", "host/of-game-server.exe",
                 "stock-client/loader/Mods/OFRetailRoute.dll"):
        if not files.get(name):
            raise ValueError(f"Missing portable entry {name}")
    files["OFLauncher.exe"] = args.launcher.read_bytes()
    if args.rebuild_route:
        register_remote_gameplay(files)
        rebuild_stock_route(files)
    if args.game_server:
        replace_host(files, args.game_server, args.server_sha256)
    write_zip(files, destination)
    with ZipFile(destination) as archive:
        if archive.namelist() != sorted(files) or any(archive.read(k) != v for k, v in files.items()):
            raise ValueError("Rebuilt portable ZIP differs from the selected files")
    digest = sha256(destination)
    checksum.write_text(f"{digest}  {destination.name}\n", encoding="ascii")
    print(f"{digest}  {destination}")


if __name__ == "__main__":
    main()
