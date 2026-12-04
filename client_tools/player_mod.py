"""One-click installation, status inspection, module import, and removal for optional OF_SF mods."""
import hashlib
import io
import json
import os
from pathlib import Path, PurePosixPath
import shutil
import stat
import sys
import tempfile
import urllib.request
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parent))

HOST_COMMIT = "eac420fcacc4cb48e09746ef2b5f7ca760d00a76"
HOST_URL = f"https://raw.githubusercontent.com/jianx14/overfiled-mod/{HOST_COMMIT}/mod.zip"
PACKAGE_URL = "https://github.com/YCLiuge/OF_Contracts/releases/download/v0.1.0/OF_SF-ModCatalog-0.1.0-Windows.zip"
HOST_HASH = "ca023007efa1de20b4756341ce5f8728f639dff1615e179c2dd4eea43d8f14ba"
PACKAGE_HASH = "bfc9c7fcdb39a06ed1773dc0cb3ba910f234e816f49a8e5db9d19334d3c649e3"
MOD_HASH = "a9a9e445bd5f6108edebda969b0ba799fb60b8742c976bcaad2841147ee34e9a"
CHAT_HASH = "5b0e169235ec8d51ea469d4ca3165ece58ed859c22643582b4e89c6b7b77dcf0"
CATALOG_HASH = "05551ba97e7d35c593464b0212288fe49b3af35998acd87a94f06be8cc70ee05"
LIMIT = 20 * 1024 * 1024
EXTRA_LIMIT = 64 * 1024 * 1024


def digest(data):
    return hashlib.sha256(data).hexdigest()


def archive(url, expected, local=None):
    if local:
        stream = Path(local).open("rb")
    else:
        request = urllib.request.Request(url, headers={"User-Agent": "OF-SF-Launcher"})
        stream = urllib.request.urlopen(request, timeout=30)
    with stream:
        if not local and not stream.geturl().startswith("https://"):
            raise ValueError("下载连接必须使用 HTTPS。")
        data = stream.read(LIMIT + 1)
    if len(data) > LIMIT or digest(data) != expected:
        raise ValueError("安装包 SHA-256 不匹配。请下载此版本对应的安装包。")
    return zipfile.ZipFile(io.BytesIO(data))


def atomic_write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as output:
            output.write(data)
        os.replace(name, path)
    finally:
        Path(name).unlink(missing_ok=True)


def _check_no_reparse(client, paths):
    for path in paths:
        for part in (path, *path.parents):
            if part == client.parent:
                break
            if part.is_symlink() or (
                part.exists()
                and part.stat(follow_symlinks=False).st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT
            ):
                raise ValueError("Mod 目录含文件链接，请检查工作副本。")


def write_catalog_config(origin, ca_file=""):
    """Persist %LOCALAPPDATA%\\OF_SF\\mod-catalog.json so OfContractsModule connects automatically."""
    origin = (origin or "").strip().rstrip("/")
    if not origin:
        return None
    if not origin.startswith("https://") and not origin.startswith(("http://127.0.0.1:", "http://localhost:")):
        return None
    folder = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "OF_SF"
    folder.mkdir(parents=True, exist_ok=True)
    cfg = {"origin": origin}
    if ca_file:
        ca_path = Path(ca_file)
        if ca_path.is_file():
            cfg["ca"] = str(ca_path.resolve())
    target = folder / "mod-catalog.json"
    atomic_write(target, (json.dumps(cfg, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))
    return target


def install(client, package=None, host=None):
    paths = [
        client / "Mods/mod.dll",
        client / "UserLibs/Chat.Client.dll",
        client / "Mods/cache/ofsf_catalog.dll",
        client / "Mods/cache/manifest.json",
    ]
    mod, chat, catalog, manifest = paths
    _check_no_reparse(client, paths)
    for path, expected in ((mod, MOD_HASH), (chat, CHAT_HASH)):
        if path.exists() and (path.stat().st_size > LIMIT or digest(path.read_bytes()) != expected):
            raise ValueError(f"{path.name} 是其他版本，请从项目主页核对兼容性。原文件已保留。")
    if manifest.exists() and manifest.stat().st_size > 2 * 1024 * 1024:
        raise ValueError("本机模块清单过大。")
    state = json.loads(manifest.read_bytes()) if manifest.exists() else {"modules": []}
    if not isinstance(state, dict) or not isinstance(state.get("modules"), list) or not all(isinstance(row, dict) for row in state["modules"]):
        raise ValueError("已有模块清单格式错误。")
    entries = [row for row in state["modules"] if row.get("id") == "ofsf_catalog"]
    if len(entries) > 1:
        raise ValueError("已有清单包含重复的目录模块。")
    if entries and (entries[0].get("hash") != CATALOG_HASH or entries[0].get("version") != "0.1.0"):
        raise ValueError("现有目录模块是其他版本。请通过上游更新，已保留原版本。")
    if catalog.exists() and (catalog.stat().st_size > LIMIT or digest(catalog.read_bytes()) != CATALOG_HASH):
        raise ValueError("现有目录模块与本版不同，已保留原文件。")
    files = {}
    if not mod.exists() or not chat.exists():
        with archive(HOST_URL, HOST_HASH, host) as source:
            files[chat] = source.read("桂/Chat.Client.dll")
            files[mod] = source.read("桂/mod.dll")
    if not catalog.exists():
        with archive(PACKAGE_URL, PACKAGE_HASH, package) as source:
            files[catalog] = source.read("OfContractsModule.dll")
    module = dict(entries[0]) if entries else {}
    module.update(id="ofsf_catalog", version="0.1.0", hash=CATALOG_HASH, priority=120, enabled=True)
    if entries:
        state["modules"][state["modules"].index(entries[0])] = module
    else:
        state["modules"].append(module)
    added = []
    try:
        for path, data in files.items():
            if not path.exists():
                atomic_write(path, data)
                added.append(path)
        atomic_write(manifest, json.dumps(state, ensure_ascii=False, indent=2).encode())
    except OSError:
        for path in reversed(added):
            path.unlink(missing_ok=True)
        raise


def inspect_client_mods(client):
    client = Path(client)
    melon = (client / "version.dll").is_file() and (client / "MelonLoader/net6/MelonLoader.dll").is_file()
    host = (client / "Mods/mod.dll").is_file() and (client / "UserLibs/Chat.Client.dll").is_file()
    catalog = (client / "Mods/cache/ofsf_catalog.dll").is_file()
    channel_mod = (client / "Mods/OFChannelLogin.dll").is_file()
    extra_mods = []
    mods_dir = client / "Mods"
    if mods_dir.is_dir():
        for dll in sorted(mods_dir.glob("*.dll")):
            if dll.name.lower() not in ("mod.dll", "ofchannellogin.dll"):
                extra_mods.append(dll.name)
    cache_modules = []
    manifest = client / "Mods/cache/manifest.json"
    if manifest.is_file():
        try:
            doc = json.loads(manifest.read_bytes())
            for row in doc.get("modules") or []:
                if isinstance(row, dict) and row.get("id") and row.get("enabled", True):
                    cache_modules.append(str(row["id"]))
        except (OSError, ValueError):
            pass
    dotnet_ok = False
    try:
        import channel_login
        exe, has_fxr = channel_login.find_dotnet_x64(client)
        dotnet_ok = bool(exe or has_fxr)
    except Exception:
        pass
    return {
        "clientExists": client.is_dir(),
        "clientDir": str(client),
        "modsDir": str(mods_dir),
        "melonReady": melon,
        "hostReady": host,
        "catalogReady": catalog,
        "channelModReady": channel_mod,
        "dotnetReady": dotnet_ok,
        "extraMods": extra_mods,
        "cacheModules": cache_modules,
        "installed": melon and host and catalog,
    }


def import_extra(client, file_path):
    """Install an extra MelonLoader .dll or mod .zip package into the isolated Client copy."""
    src = Path(file_path).resolve()
    if not src.is_file():
        raise ValueError("请选择有效的 Mod 文件（.dll 或 .zip）。")
    if src.stat().st_size > EXTRA_LIMIT:
        raise ValueError("所选 Mod 文件过大（上限 64 MiB）。")
    mods_dir = client / "Mods"
    libs_dir = client / "UserLibs"
    _check_no_reparse(client, [mods_dir, libs_dir])
    added = []
    suffix = src.suffix.lower()
    if suffix == ".dll":
        name = src.name
        if name.lower() == "ofchannellogin.dll":
            raise ValueError("OFChannelLogin.dll 由登陆器内置维护，请勿手动覆盖。")
        dest = mods_dir / name
        atomic_write(dest, src.read_bytes())
        added.append(f"Mods/{name}")
    elif suffix == ".zip":
        with zipfile.ZipFile(src, "r") as zf:
            members = [m for m in zf.infolist() if not m.is_dir()]
            if not members:
                raise ValueError("所选 ZIP 安装包为空。")
            for member in members:
                rel = PurePosixPath(member.filename.replace("\\", "/"))
                if rel.is_absolute() or ".." in rel.parts or ":" in member.filename:
                    raise ValueError("ZIP 包包含无效路径。")
                low_parts = [p.lower() for p in rel.parts]
                leaf = rel.name
                if not leaf or leaf.lower() == "ofchannellogin.dll":
                    continue
                if "userlibs" in low_parts and leaf.lower().endswith(".dll"):
                    dest = libs_dir / leaf
                    atomic_write(dest, zf.read(member))
                    added.append(f"UserLibs/{leaf}")
                elif leaf.lower() == "chat.client.dll":
                    dest = libs_dir / leaf
                    atomic_write(dest, zf.read(member))
                    added.append(f"UserLibs/{leaf}")
                elif leaf.lower().endswith(".dll"):
                    dest = mods_dir / leaf
                    atomic_write(dest, zf.read(member))
                    added.append(f"Mods/{leaf}")
                elif "userdata" in low_parts:
                    idx = low_parts.index("userdata")
                    sub = Path(*rel.parts[idx:])
                    dest = client / sub
                    atomic_write(dest, zf.read(member))
                    added.append(sub.as_posix())
        if not added:
            raise ValueError("所选 ZIP 中未找到可安装的 .dll 模块或 UserData 配置。")
    else:
        raise ValueError("仅支持导入 .dll 或 .zip 格式的 Mod 文件。")
    return added


def uninstall_mods(client, keep_loader=False):
    """Remove optional community mods while preserving the game copy and optional OFChannelLogin."""
    client = Path(client)
    removed = []
    for rel in ("Mods/mod.dll", "UserLibs/Chat.Client.dll", "Mods/cache/ofsf_catalog.dll"):
        target = client / rel
        if target.is_file():
            target.unlink()
            removed.append(rel)
    manifest = client / "Mods/cache/manifest.json"
    if manifest.is_file():
        try:
            state = json.loads(manifest.read_bytes())
            if isinstance(state, dict) and isinstance(state.get("modules"), list):
                new_mods = [m for m in state["modules"] if not (isinstance(m, dict) and m.get("id") == "ofsf_catalog")]
                if len(new_mods) != len(state["modules"]):
                    state["modules"] = new_mods
                    atomic_write(manifest, json.dumps(state, ensure_ascii=False, indent=2).encode())
        except (OSError, ValueError):
            pass
    # Only remove MelonLoader host if direct-login mode does not require it and no other DLLs remain.
    other_dlls = [
        p for p in (client / "Mods").glob("*.dll") if p.is_file()
    ] if (client / "Mods").is_dir() else []
    if not keep_loader and not other_dlls:
        for rel in ("version.dll", "dobby.dll"):
            target = client / rel
            if target.is_file():
                target.unlink()
                removed.append(rel)
        melon_dir = client / "MelonLoader"
        if melon_dir.is_dir() and not melon_dir.is_symlink():
            shutil.rmtree(melon_dir, ignore_errors=True)
            removed.append("MelonLoader/")
    return removed


def _resolve_client_home(form):
    import player_patch
    root = player_patch.ROOT
    prefs = player_patch.read(root / player_patch.PREFS, {})
    source_input = (form.get("source") or prefs.get("source") or "").strip()
    base_input = form.get("base", prefs.get("base", ""))
    if source_input:
        source = player_patch.installed_source(source_input)
        home = player_patch.choose_home(root, source, base_input)
    else:
        source = None
        home = Path(prefs.get("home", str(root))).resolve()
    return root, prefs, source, home


def apply(form):
    import player_patch
    from native_launch import changing, is_running
    from prepare_client import prepare

    action = form.get("action") or "install"
    root = player_patch.ROOT
    prefs = player_patch.read(root / player_patch.PREFS, {})

    if action == "status":
        try:
            _, _, _, home = _resolve_client_home(form)
        except ValueError:
            home = Path(prefs.get("home", str(root))).resolve()
        info = inspect_client_mods(home / "Client")
        info["ok"] = True
        return info

    if action == "uninstall":
        _, _, _, home = _resolve_client_home(form)
        client = home / "Client"
        if not client.is_dir():
            return {"ok": True, "removed": [], "status": inspect_client_mods(client)}
        with changing(home):
            if is_running(home):
                raise ValueError("游戏正在运行，请先退出游戏后再卸载 Mod。")
            keep_loader = bool(prefs.get("channelLogin")) or (client / "Mods/OFChannelLogin.dll").is_file()
            removed = uninstall_mods(client, keep_loader=keep_loader)
        return {"ok": True, "removed": removed, "status": inspect_client_mods(client)}

    source = player_patch.installed_source(form["source"])
    home = player_patch.choose_home(root, source, form.get("base"))
    old_home = Path(prefs.get("home", str(home))).resolve()
    if old_home != home and (old_home / "Client").is_dir():
        raise ValueError("请先清除原工作位置的游戏副本，再更换工作目录。")
    client = home / "Client"
    player_patch.stage(root, home)
    with changing(home):
        player_patch.own_work(home, create=True)
        if is_running(home):
            raise ValueError("请退出此游戏副本后再安装扩展。")
        port = player_patch.endpoints(home)["http"]
        prepare(source, home, f"http://127.0.0.1:{port}", progress=lambda *args, **kwargs: None, compact_only=True)
        import channel_login
        if not (client / "MelonLoader/net6/MelonLoader.dll").is_file() or not (client / "version.dll").is_file():
            if channel_login.BUNDLED.is_file():
                channel_login.ensure_loader_only(client)
            else:
                return {"ok": False, "code": "loader_required", "client": str(client / "launcher.exe")}
        else:
            channel_login.repair_runtime(client)

        # Ensure offline Cpp2IL / UnityDependencies and Loader.cfg are also ready so first Mod launch succeeds smoothly.
        channel_login.ensure_generator_dependencies(client)
        channel_login.ensure_loader_config(client)

        if action == "import-extra":
            added = import_extra(client, form["file"])
            channel_login.ensure_il2cpp_assemblies(client)
            return {"ok": True, "added": added, "status": inspect_client_mods(client)}

        if form.get("offline") and not form.get("host") and not all((client / name).is_file() for name in ("Mods/mod.dll", "UserLibs/Chat.Client.dll")):
            raise ValueError("首次离线安装还需选择上游的 mod.zip。")
        install(client, form.get("package"), form.get("host"))

        # Ensure 64-bit .NET 6.0 runtime (auto-downloading portable Microsoft runtime if missing) and pre-generate Il2Cpp assemblies.
        dotnet_missing = False
        try:
            channel_login.ensure_dotnet_runtime(client, allow_download=True)
            channel_login.ensure_il2cpp_assemblies(client)
        except ValueError:
            dotnet_exe, has_fxr = channel_login.find_dotnet_x64(client)
            dotnet_missing = not (dotnet_exe or has_fxr)
            if not dotnet_missing:
                raise

        # Sync %LOCALAPPDATA%\OF_SF\mod-catalog.json if a realm endpoint is known.
        origin = form.get("publicTls") or prefs.get("publicTls") or ""
        ca_file = form.get("caFile") if "caFile" in form else prefs.get("caFile", "")
        if origin:
            write_catalog_config(origin, ca_file)

    status = inspect_client_mods(client)
    return {
        "ok": True,
        "dotnetMissing": dotnet_missing,
        "status": status,
    }


if __name__ == "__main__":
    try:
        result = apply(json.loads(sys.stdin.buffer.read(16385)))
    except (OSError, KeyError, TypeError, ValueError, zipfile.BadZipFile) as error:
        result = {"ok": False, "message": str(error)}
    print(json.dumps(result, ensure_ascii=True))
