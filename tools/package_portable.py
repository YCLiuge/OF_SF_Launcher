"""Build the Windows portable launcher from a Rust server release ZIP and an EDB PostgreSQL binary ZIP."""
import argparse
from datetime import datetime, timedelta
import hashlib
import io
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import struct
import subprocess
import tempfile
import uuid
import zipfile
import zlib

if __package__:
    from .make_update import file_version
    from .plaza_stage import compile_stages
else:
    from make_update import file_version
    from plaza_stage import compile_stages

PG_TOOLS = ("initdb", "postgres", "pg_ctl", "psql", "pg_dump", "pg_restore")
NOTICES = ("server_license.txt", "commandlinetools_3rd_party_licenses.txt")
INTEROP_GENERATOR = "MelonLoader/Dependencies/Il2CppAssemblyGenerator/"
INTEROP_RUNTIME = "MelonLoader/net6/Il2CppInterop.Runtime.dll"
INTEROP_TOOLCHAIN = (INTEROP_RUNTIME,
                     "MelonLoader/net6/Il2CppInterop.Generator.dll",
                     "MelonLoader/net6/Il2CppInterop.Common.dll",
                     INTEROP_GENERATOR + "Cpp2IL/Cpp2IL.exe",
                     INTEROP_GENERATOR + "Cpp2IL/Plugins/Cpp2IL.Plugin.StrippedCodeRegSupport.dll",
                     INTEROP_GENERATOR + "OFInteropGen/OFInteropGen.dll",
                     INTEROP_GENERATOR + "OFInteropGen/OFInteropGen.runtimeconfig.json")
INTEROP_DATABASES = ("MethodAddressToToken.db", "MethodXrefScanCache.db")
PG_MANIFEST = b'''<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<assembly xmlns="urn:schemas-microsoft-com:asm.v1" manifestVersion="1.0">
  <assemblyIdentity type="win32" name="PostgreSQL.Runtime" version="1.0.0.0" processorArchitecture="amd64"/>
  <application xmlns="urn:schemas-microsoft-com:asm.v3">
    <windowsSettings>
      <activeCodePage xmlns="http://schemas.microsoft.com/SMI/2019/WindowsSettings">UTF-8</activeCodePage>
    </windowsSettings>
  </application>
</assembly>
'''


def sha256(path):
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def dependencies(image):
    """Read the import directory of an x64 PE image. DLLs can have system and app-local imports."""
    def u16(pos):
        return struct.unpack_from("<H", image, pos)[0]

    def u32(pos):
        return struct.unpack_from("<I", image, pos)[0]

    pe = u32(0x3c)
    optional = pe + 24
    if image[pe:pe + 4] != b"PE\0\0" or u16(pe + 4) != 0x8664 or u16(optional) != 0x20b:
        raise ValueError("Expected a Windows x64 PE image")
    table = optional + u16(pe + 20)
    sections = [struct.unpack_from("<4I", image, table + 40 * n + 8) for n in range(u16(pe + 6))]

    def file_offset(rva):
        for size, base, raw_size, start in sections:
            if base <= rva < base + max(size, raw_size):
                return start + rva - base
        raise ValueError(f"Missing PE section for RVA {rva:#x}")

    import_rva = u32(optional + 120)
    if import_rva:
        pos = file_offset(import_rva)
        while u32(pos + 12):
            name = file_offset(u32(pos + 12))
            yield image[name:image.index(b"\0", name)].decode("ascii").lower()
            pos += 20


def pg_runtime(archive, vc_dir):
    bins = {p.rsplit("/", 1)[-1].lower(): p for p in archive.namelist()
            if p.startswith("pgsql/bin/") and p.count("/") == 2 and p.endswith((".dll", ".exe"))}
    crt = {p.name.lower(): p for p in vc_dir.glob("*.dll")}
    if "vcruntime140.dll" not in crt:
        raise ValueError("Select the x64 Microsoft.VC143.CRT redistributable directory")
    payload = {}
    todo = [t + ".exe" for t in PG_TOOLS]
    for entry in archive.infolist():
        if entry.is_dir() or not entry.filename.startswith("pgsql/"):
            continue
        name = entry.filename.removeprefix("pgsql/")
        path = PurePosixPath(name)
        module = path.parent == PurePosixPath("lib") and path.suffix == ".dll" and (
            "_and_" in path.name or path.name in ("dict_snowball.dll", "plpgsql.dll"))
        share = path.parent == PurePosixPath("share") or name.startswith((
            "share/timezone/", "share/timezonesets/", "share/tsearch_data/", "share/extension/plpgsql"))
        translation = name.startswith(("share/locale/zh_CN/", "share/locale/zh_TW/")) and (
            path.name.partition("-")[0] in (*PG_TOOLS, "plpgsql", "libpq5"))
        if module or share or translation or name in NOTICES:
            data = archive.read(entry)
            payload[name] = data
            if module:
                todo.extend(d for d in dependencies(data) if d in bins or d in crt)
    while todo:
        name = todo.pop()
        key = "bin/" + name
        if key in payload:
            continue
        data = archive.read(bins[name]) if name in bins else crt[name].read_bytes()
        payload[key] = data
        todo.extend(d for d in dependencies(data) if d in bins or d in crt)
    for name in (*NOTICES, "share/postgres.bki", "lib/plpgsql.dll", "share/extension/plpgsql.control"):
        if not payload.get(name):
            raise ValueError(f"PostgreSQL ZIP is missing {name}")
    # EDB's Windows 17 binaries have no embedded manifest. UTF-8 keeps initdb's
    # bootstrap SQL readable when its share directory has a localized name.
    for tool in PG_TOOLS:
        payload[f"bin/{tool}.exe.manifest"] = PG_MANIFEST
    return payload


def register_remote_gameplay(payload):
    """The legacy bridge relays only packets registered in its handler catalog."""
    prefix = "OverField-Server/"
    source = Path(__file__).resolve().parents[1] / "compat/remote_gameplay/GenericSceneA.py"
    target = prefix + "app/upstream/handlers/GenericSceneA.py"
    code = source.read_bytes()
    # Never supersede a new implementation silently on a later runtime update.
    if target in payload and payload[target] != code:
        raise ValueError(f"Review the upstream implementation of {target} before shipping")
    payload[target] = code
    record = prefix + "RUNTIME-SOURCES.txt"
    note = f"Gateway handler GenericSceneA.py: {hashlib.sha256(code).hexdigest()}\n".encode("ascii")
    if note not in payload.get(record, b""):
        payload[record] = payload.get(record, b"") + note


def player_runtime(source):
    # Use the player project's distributed bridge and bundled Python as a unit.
    prefix = "OverField-Server/"
    modules = ("app/", "resources/data/", "resources/swirlnoisetexture/",
               "runtime-win64/", "vendor/common/", "vendor/win64/")
    payload = {}
    with zipfile.ZipFile(source) as archive:
        for entry in archive.infolist():
            if entry.is_dir() or not entry.filename.startswith(prefix):
                continue
            name = entry.filename.removeprefix(prefix)
            if name.startswith(modules) or name in ("of.py", "LICENSE-of-ps.txt"):
                if entry.filename in payload:
                    raise ValueError(f"Duplicate player runtime entry {name}")
                payload[entry.filename] = archive.read(entry)
    for name in ("of.py", "app/game_dispatch.py", "app/native_account_seats.py", "app/save_import_data.py",
                 "runtime-win64/python.exe", "runtime-win64/LICENSE.txt", "LICENSE-of-ps.txt"):
        if not payload.get(prefix + name):
            raise ValueError(f"Player release ZIP is missing {name}")
    payload[prefix + "RUNTIME-SOURCES.txt"] = (
        f"Player compatibility runtime: {source.name}\nSHA-256: {sha256(source)}\n"
        "Source: https://github.com/YCLiuge/OF_SF_Launcher\n"
    ).encode("utf-8")
    register_remote_gameplay(payload)
    return payload


def resource_views(sources, scene_json=None):
    """Encode compiled Rust recipe data as fixed, standalone resource overlays."""
    root = "stock-client/resources/"
    prefix = "PackageManifest_DefaultPackage"
    stamp_pattern = r"[0-9]{4}(?:-[0-9]{2}){5}"
    payload, views, seen = {}, [], set()
    for index_path, original in sources:
        index = json.loads(index_path.read_bytes())
        build = index["build"]
        patch = original.stem.removeprefix(prefix + "_")
        if (index["format"] != 1 or not all(re.fullmatch(stamp_pattern, s) for s in (build, patch))
                or original.name != f"{prefix}_{patch}.bytes" or (build, patch) in seen):
            raise ValueError("Expected a distinct retail recipe and its original manifest")
        seen.add((build, patch))
        view = index["views"]["auto" if patch == index["patch"] else patch]
        recipe = view["recipe"]

        def load(digest):
            if not re.fullmatch(r"[0-9a-f]{64}", digest):
                raise ValueError("Invalid recipe object name")
            data = (index_path.parent / "objects" / digest).read_bytes()
            if hashlib.sha256(data).hexdigest() != digest:
                raise ValueError("Recipe object was changed")
            return data

        manifest = bytearray(load(recipe["manifest"]))
        offsets = recipe["record"], recipe["stamp"]
        record, stamp = offsets
        if (recipe["patch"] != patch or not 0 <= record <= len(manifest) - 56
                or not 0 <= stamp <= len(manifest) - len(patch)
                or manifest[stamp:stamp + len(patch)] != patch.encode("ascii")):
            raise ValueError("Recipe does not describe this manifest")
        normal = recipe["normal"]
        config = load(normal["bundle"])
        asset_name = hashlib.md5(config).hexdigest()
        node = load(normal["node"])
        unity_crc = zlib.crc32(node)
        # A YooAsset bundle record contains the Unity CRC, content name,
        # file CRC in little-endian hex, and file length.
        entry = (struct.pack("<IH", unity_crc, 32) + asset_name.encode("ascii") + b"\x08\x00"
                 + struct.pack("<I", zlib.crc32(config)).hex().encode("ascii") + struct.pack("<Q", len(config)))
        manifest[record:record+56] = entry
        seconds = int.from_bytes(hashlib.sha256(manifest).digest()[:4], "big")
        version = (datetime(recipe["year"], 1, 1) + timedelta(seconds=seconds)).strftime("%Y-%m-%d-%H-%M-%S")
        manifest[stamp:stamp+len(patch)] = version.encode("ascii")
        files = {f"{prefix}_{version}.bytes": bytes(manifest),
                 f"{prefix}_{version}.hash": hashlib.md5(manifest).hexdigest().encode("ascii"),
                 asset_name + ".bundle": config}
        for leaf, digest in view["objects"].items():
            if re.fullmatch(r"[0-9a-f]{32}\.bundle", leaf) and leaf[:-7].encode("ascii") in manifest:
                files[leaf] = load(digest)
        views.append({"build": build, "patch": patch, "version": version, "files": sorted(files),
                      "source_sha256": sha256(original), "manifest_sha256": hashlib.sha256(manifest).hexdigest(),
                      "manifest_size": {patch: original.stat().st_size, version: len(manifest)}})
        target = {f"{root}{version}/{name}": data for name, data in files.items()}
        if scene_json:
            stages = compile_stages(recipe, config, node, manifest, json.loads(scene_json)["scene_theme"]["datas"])
            views[-1]["stage_sha256"] = hashlib.sha256(stages).hexdigest()
            target[f"{root}{version}/stages.bin"] = stages
        if payload.keys() & target.keys():
            raise ValueError("Conflicting resource view versions")
        payload.update(target)
    if views:
        payload[root + "index.json"] = json.dumps({"format": 1, "views": views}).encode("utf-8")
    return payload


def rebuild_stock_route(payload, refs=None):
    """Compile against the selected loader and published interop, never a player's Mods/."""
    seeds = sorted(n.rsplit("/", 1)[0] for n in payload
                   if n.startswith("stock-client/interop-v1/") and n.endswith("/UnityEngine.CoreModule.dll"))
    if not seeds and not refs:
        raise ValueError("Stock plaza support requires --interop-seed or --interop-references")
    def interop(name):
        return (refs / name).read_bytes() if refs else payload[seeds[0] + "/" + name]

    sdks = subprocess.check_output(["dotnet", "--list-sdks"], text=True).splitlines()
    if not sdks:
        raise ValueError("A .NET SDK is required to build the stock client route module")
    version, location = sdks[-1].split(" [", 1)
    compiler = Path(location.rstrip("]")) / version / "Roslyn/bincore/csc.dll"
    framework = "shared/Microsoft.NETCore.App/6.0.36/"
    with tempfile.TemporaryDirectory(prefix="of-stock-route-") as directory:
        root = Path(directory)
        references = []
        for filename in ("System.Private.CoreLib.dll", "System.Runtime.dll", "System.Collections.dll", "System.Reflection.dll",
                         "System.Private.Uri.dll", "netstandard.dll"):
            path = root / filename
            path.write_bytes(payload["stock-client/dotnet/" + framework + filename])
            references.append(f"-reference:{path}")
        for filename in ("UnityEngine.CoreModule.dll", "Il2Cppmscorlib.dll"):
            path = root / filename
            path.write_bytes(interop(filename))
            references.append(f"-reference:{path}")
        for filename in ("MelonLoader.dll", "0Harmony.dll", "Il2CppInterop.Runtime.dll"):
            path = root / filename
            path.write_bytes(payload["stock-client/loader/MelonLoader/net6/" + filename])
            references.append(f"-reference:{path}")
        if not compiler.is_file():
            raise ValueError(f".NET SDK compiler is missing: {compiler}")
        output = root / "OFRetailRoute.dll"
        compat = Path(__file__).resolve().parents[1] / "compat"
        sources = [compat / name for name in ("StockRoute.cs", "StockGuides.cs", "StockGacha.cs",
                                               "StockPlaza.cs", "PlazaScenery.cs", "PlazaPreset.cs")]
        subprocess.run(["dotnet", str(compiler), "-nologo", "-noconfig", "-nostdlib+", "-target:library",
                        "-optimize+", "-deterministic+", f"-out:{output}", *references, *map(str, sources)], check=True)
        payload["stock-client/loader/Mods/OFRetailRoute.dll"] = output.read_bytes()
        for path in sources:
            payload["stock-client/source/" + path.name] = path.read_bytes()


def stock_runtime(source, dotnet_zip):
    tool = "client_tools/channel_login/"
    root = "stock-client/"
    loader = root + "loader/"
    offline_tools = loader + "MelonLoader/Dependencies/Il2CppAssemblyGenerator/"
    framework = "935db5c6cee19f2c016e67168bfae7b491044735de76c673abb3b125dd325fd5e779d7efe12ba80178d46689ae70a25e558a3fa846417d44c5f4ca256e7f4bf2"
    with dotnet_zip.open("rb") as stream:
        if hashlib.file_digest(stream, "sha512").hexdigest() != framework:
            raise ValueError("Expected the Microsoft .NET 6.0.36 Windows x64 runtime ZIP")

    def bundled(archive, name, digest):
        data = archive.read(tool + name)
        if hashlib.sha256(data).hexdigest() != digest:
            raise ValueError(f"Unexpected stock client component: {name}")
        return data

    payload = {}
    with zipfile.ZipFile(source) as release, zipfile.ZipFile(dotnet_zip) as dotnet:
        melon = bundled(release, "MelonLoader.x64.zip", "5b2b2f3d1cd42b59ec886c5bdc2663edae87a0097a4f4a8f58c0965a99dda416")
        tools = bundled(release, "Il2CppGeneratorOffline.zip", "627009ed3746f11289e8f0c845d6c4b1a319cadcf185b1c96666473de8145de4")
        with zipfile.ZipFile(io.BytesIO(melon)) as melon_zip, zipfile.ZipFile(io.BytesIO(tools)) as tools_zip:
            origins = {
                "Cpp2IL/Cpp2IL.exe": "663fb432433b4371fd1ee0ebc321a8fff2a9aac5ac4230c843f9e03ddee4e04c",
                "Cpp2IL/Plugins/Cpp2IL.Plugin.StrippedCodeRegSupport.dll": "2cc4f8c66541f18b4daed5410149ee7859c3190454d30bda5ccd0895d2989ee6",
            }
            for name, digest in origins.items():
                if hashlib.sha256(tools_zip.read(name)).hexdigest() != digest:
                    raise ValueError(f"Stock runtime differs from the upstream Cpp2IL release: {name}")
            for archive, prefix in ((melon_zip, loader), (tools_zip, offline_tools), (dotnet, root + "dotnet/")):
                for entry in archive.infolist():
                    if not entry.is_dir():
                        payload[prefix + entry.filename] = archive.read(entry)
        payload[loader + "Mods/OFChannelLogin.dll"] = bundled(
            release, "OFChannelLogin.dll", "fa67eaaad383ee0623e52938c55516ec22c33a030b61a34372c1bb2cd1f04ec5")
        for name in ("ChannelLoginMod.cs", "OFChannelLogin.csproj"):
            payload[root + "source/" + name] = release.read(tool + name)
        for name in ("OFInteropGen.cs", "OFInteropGen.csproj"):
            payload[root + "source/" + name] = release.read("client_tools/interop_gen/" + name)
    payload[loader + "UserData/Loader.cfg"] = (
        b"[loader]\ndisable_start_screen = true\n[console]\nhide_console = true\n"
        b'[unityengine]\nforce_offline_generation = true\nforce_il2cpp_dumper_version = "2022.1.0-pre-release.21"\n'
    )
    payload[root + "SOURCES.txt"] = (
        f"OF_SF_Launcher release: {source.name}\nSHA-256: {sha256(source)}\n"
        "OF_SF_Launcher: https://github.com/YCLiuge/OF_SF_Launcher\n"
        "MelonLoader 0.7.3: https://github.com/LavaGang/MelonLoader/releases/tag/v0.7.3\n"
        "Cpp2IL 2022.1.0-pre-release.21: https://github.com/SamboyCoding/Cpp2IL/releases/tag/2022.1.0-pre-release.21\n"
        "Microsoft .NET: https://dotnet.microsoft.com/download/dotnet/6.0\n"
    ).encode("utf-8")
    return payload


def interop_seed(client, stock_payload):
    """Package the interop output of a prepared client for the same stock toolchain."""
    client = client.resolve(strict=True)
    if client.name.casefold() != "client" or not (client.parent / ".stock-ready").is_file():
        raise ValueError("Select a launcher-prepared Client directory")
    owner = json.loads((client.parent / "client-config.json").read_bytes())
    if (not isinstance(owner, dict) or owner.get("instance") != client.parent.name
            or not isinstance(owner.get("source"), str) or not owner["source"]):
        raise ValueError("Prepared client is missing its launcher cache record")

    with (client / "GameAssembly.dll").open("rb") as assembly:
        game_key = hashlib.file_digest(assembly, "sha512").hexdigest().upper()
    metadata_key = sha256(client / "launcher_Data/il2cpp_data/Metadata/global-metadata.dat").upper()
    identity = json.loads((client.parent / ".stock-ready").read_bytes())
    if not isinstance(identity, dict) or identity.get("gameAssembly") != game_key or identity.get("metadata") != metadata_key:
        raise ValueError("Prepare this client's interop with the current launcher before packaging it")
    config = (client / INTEROP_GENERATOR / "Config.cfg").read_text(encoding="utf-8-sig")
    recorded = re.findall(r'^\s*GameAssemblyHash\s*=\s*"([0-9A-Fa-f]{128})"\s*$', config, re.MULTILINE)
    if [value.upper() for value in recorded] != [game_key]:
        raise ValueError("Regenerate the client's interop assemblies for its current GameAssembly.dll first")

    loader = "stock-client/loader/"
    sdk = INTEROP_GENERATOR + "UnityDependencies/"
    packaged_sdk = {name.removeprefix(loader) for name in stock_payload
                    if name.startswith(loader + sdk) and name.endswith(".dll")}
    client_sdk = {sdk + file.name for file in (client / sdk).glob("*.dll")}
    if not packaged_sdk or packaged_sdk != client_sdk:
        raise ValueError("Prepared client and stock runtime use different Unity dependencies")
    for name in (*INTEROP_TOOLCHAIN, *sorted(packaged_sdk)):
        expected = stock_payload.get(loader + name)
        if not expected or (client / name).read_bytes() != expected:
            raise ValueError(f"Prepared client and stock runtime differ at {name}")

    outputs = {}
    for file in (client / "MelonLoader/Il2CppAssemblies").iterdir():
        if file.name not in INTEROP_DATABASES and file.suffix.casefold() != ".dll":
            continue
        if ((file.name not in INTEROP_DATABASES and file.suffix != ".dll")
                or not re.fullmatch(r"[A-Za-z0-9_.-]+", file.name) or file.is_symlink()
                or not file.is_file() or not (data := file.read_bytes())):
            raise ValueError(f"Invalid generated interop file {file.name}")
        outputs[file.name] = data
    needed = {"Assembly-CSharp.dll", "Il2Cppmscorlib.dll", "UnityEngine.CoreModule.dll", *INTEROP_DATABASES}
    if not needed <= outputs.keys() or len({name.casefold() for name in outputs}) != len(outputs):
        raise ValueError("Generated interop output is incomplete or has conflicting filenames")
    manifest = {"format": 1, "gameAssembly": game_key, "metadata": metadata_key,
                "interopRuntime": hashlib.sha256(stock_payload[loader + INTEROP_RUNTIME]).hexdigest().upper(),
                "files": {name: len(data) for name, data in outputs.items()}}
    root = f"stock-client/interop-v1/{game_key[:16]}-{metadata_key[:16]}/"
    outputs["manifest.json"] = json.dumps(manifest, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return {root + name: data for name, data in outputs.items()}


def overfield_mod_payload(directory):
    """Stage the supplied Mod files for installation through the launcher switches."""
    directory = Path(directory)
    if not directory.is_dir():
        raise ValueError(f"Expected an OverField Mod directory: {directory}")
    mod_names = ("mod.dll", "OverField.PrivateServer.dll")
    files = {}
    for name in (*mod_names, "Chat.Client.dll"):
        file = directory / name
        try:
            mode = file.stat(follow_symlinks=False).st_mode
        except FileNotFoundError:
            continue
        if not stat.S_ISREG(mode) or not (data := file.read_bytes()):
            raise ValueError(f"Expected a nonempty regular Mod file: {file}")
        files[name] = data
    if not any(name in files for name in mod_names):
        raise ValueError(f"Expected mod.dll or OverField.PrivateServer.dll in {directory}")
    return {"stock-client/overfield-mod/" + name: data for name, data in files.items()}


def assemble(args):
    file_version(args.launcher, production_only=True)
    payload = {"OFLauncher.exe": args.launcher.read_bytes()}
    with zipfile.ZipFile(args.server_zip) as archive:
        for entry in archive.infolist():
            if not entry.is_dir():
                payload["host/" + entry.filename] = archive.read(entry)
    for name in ("host/of-game-server.exe", "host/LICENSE", "host/resources/data/Ability.json"):
        if not payload.get(name):
            raise ValueError(f"Rust release ZIP is missing {name}")
    with zipfile.ZipFile(args.postgres_zip) as archive:
        for name, data in pg_runtime(archive, args.vc_redist).items():
            key = "host/postgres/" + name
            if key in payload:
                raise ValueError(f"Conflicting server and PostgreSQL entry {key}")
            payload[key] = data
    redist_notice = next((folder / "Licenses/1033/Redist.txt" for folder in args.vc_redist.parents
                          if (folder / "Licenses/1033/Redist.txt").is_file()), None)
    if redist_notice:
        payload["host/postgres/licenses/Microsoft-Redist.txt"] = redist_notice.read_bytes()
    sources = [
        f"Rust server release: {args.server_zip.name}",
        f"SHA-256: {sha256(args.server_zip)}",
        f"PostgreSQL binary distribution: {args.postgres_zip.name}",
        f"SHA-256: {sha256(args.postgres_zip)}",
        "PostgreSQL Windows binaries: https://www.postgresql.org/download/windows/",
        "Microsoft Visual C++ runtime: https://aka.ms/vs/17/redist.txt",
        "PostgreSQL and third-party notices: postgres/server_license.txt and postgres/commandlinetools_3rd_party_licenses.txt",
    ]
    payload["host/RUNTIME-SOURCES.txt"] = ("\n".join(sources) + "\n").encode("utf-8")
    if args.player_zip:
        payload.update(player_runtime(args.player_zip))
        if args.dotnet_zip:
            payload.update(stock_runtime(args.stock_zip or args.player_zip, args.dotnet_zip))
            for client in args.interop_seed:
                seed = interop_seed(client, payload)
                if payload.keys() & seed.keys():
                    raise ValueError("Conflicting prepared interop versions")
                payload.update(seed)
            rebuild_stock_route(payload, args.interop_references)
        payload.update(resource_views(args.resource_view, payload.get("OverField-Server/resources/data/Scene.json")))
    if args.overfield_mod:
        payload.update(overfield_mod_payload(args.overfield_mod))

    for name in payload:
        parts = name.split("/")
        if "\\" in name or ":" in name or any(part in ("", ".", "..") for part in parts):
            raise ValueError(f"Invalid release entry {name!r}")
    if len({name.casefold() for name in payload}) != len(payload):
        raise ValueError("Release entries differ only in case")
    return payload


def write_zip(payload, destination):
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=destination.parent, delete=False) as scratch:
        scratch_path = Path(scratch.name)
    try:
        with zipfile.ZipFile(scratch_path, "w") as bundle:
            for name, data in sorted(payload.items()):
                # Fixed timestamps and ordering give identical bytes for identical inputs.
                bundle.writestr(zipfile.ZipInfo(name), data, zipfile.ZIP_DEFLATED, 6)
        os.replace(scratch_path, destination)
    finally:
        scratch_path.unlink(missing_ok=True)


def install_runtime(payload, launcher, component):
    root = launcher.parent / component
    expected = {name for name in payload if name.startswith(component + "/")}
    if root.exists():
        # A failed or accidental build must never replace an operator's data in place.
        existing = {p.relative_to(launcher.parent).as_posix(): p for p in root.rglob("*") if p.is_file()}
        if not set(existing) <= expected or any(p.read_bytes() != payload[name] for name, p in existing.items()):
            raise ValueError(f"Use an empty release directory for a different runtime: {root}")
        for name in expected - set(existing):
            target = launcher.parent / name
            target.parent.mkdir(parents=True, exist_ok=True)
            with target.open("xb") as output:
                output.write(payload[name])
    else:
        # On Windows TemporaryDirectory applies a private ACL. PostgreSQL
        # drops privileges and needs to read these public program files.
        stage = launcher.parent / (".runtime-release-" + uuid.uuid4().hex)
        stage.mkdir()
        try:
            for name in sorted(expected):
                target = stage / name
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(payload[name])
            (stage / component).rename(root)
        finally:
            shutil.rmtree(stage)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--launcher", type=Path, required=True)
    parser.add_argument("--server-zip", type=Path, required=True, help="OF_SF_Rebuild dist release ZIP")
    parser.add_argument("--postgres-zip", type=Path, required=True, help="EDB x64 PostgreSQL 17 binaries ZIP")
    parser.add_argument("--vc-redist", type=Path, required=True, help="x64/Microsoft.VC143.CRT")
    parser.add_argument("--player-zip", type=Path, help="Include the existing OF_SF_Launcher player gateway and save reader")
    parser.add_argument("--dotnet-zip", type=Path, help="Include stock client support with Microsoft's .NET 6.0.36 x64 runtime ZIP")
    parser.add_argument("--stock-zip", type=Path, help="OF_SF_Launcher release for the offline stock components. Defaults to --player-zip")
    parser.add_argument("--interop-references", type=Path, metavar="DIRECTORY",
                        help="Compile stock route with local generated interop references without shipping a seed")
    parser.add_argument("--interop-seed", action="append", type=Path, default=[], metavar="PREPARED_CLIENT",
                        help="Bundle generated interop output from a launcher-prepared Client directory (repeatable)")
    parser.add_argument("--overfield-mod", type=Path, metavar="DIRECTORY",
                        help="Bundle mod.dll and/or OverField.PrivateServer.dll and optional Chat.Client.dll")
    parser.add_argument("--resource-view", action="append", nargs=2, type=Path, default=[],
                        metavar=("RECIPE_INDEX", "ORIGINAL_MANIFEST"),
                        help="Bundle a compiled Rust retail recipe and its matching stock manifest")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--install-host", action="store_true", help="also install the selected runtimes beside the input EXE")
    args = parser.parse_args()
    if (args.dotnet_zip and not args.player_zip) or ((args.stock_zip or args.interop_seed or args.interop_references) and not args.dotnet_zip):
        parser.error("Stock client support requires --player-zip and --dotnet-zip.")
    if args.resource_view and not args.player_zip:
        parser.error("Stock resource views require --player-zip.")
    files = assemble(args)
    if args.install_host:
        install_runtime(files, args.launcher, "host")
        if args.player_zip:
            install_runtime(files, args.launcher, "OverField-Server")
        if args.dotnet_zip or args.resource_view or args.overfield_mod:
            install_runtime(files, args.launcher, "stock-client")
    write_zip(files, args.output)
    digest = sha256(args.output)
    args.output.with_suffix(args.output.suffix + ".sha256").write_text(f"{digest}  {args.output.name}\n", encoding="utf-8")
    print(f"{args.output}: {args.output.stat().st_size:,} bytes, {len(files)} files, "
          f"SHA-256 {digest}")
