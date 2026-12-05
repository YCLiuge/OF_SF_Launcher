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
    limit = EXTRA_LIMIT if local else LIMIT
    with stream:
        if not local and not stream.geturl().startswith("https://"):
            raise ValueError("下载连接必须使用 HTTPS。")
        data = stream.read(limit + 1)
    if len(data) > limit:
        raise ValueError(f"Mod 安装包过大（上限 {limit // (1024 * 1024)} MiB）。")
    if not local and digest(data) != expected:
        raise ValueError("下载的 Mod 安装包 SHA-256 不匹配。")
    return zipfile.ZipFile(io.BytesIO(data))


def atomic_write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as output:
            if isinstance(data, bytes):
                output.write(data)
            else:
                shutil.copyfileobj(data, output, length=1024 * 1024)
        os.replace(name, path)
    finally:
        Path(name).unlink(missing_ok=True)


def _check_no_reparse(client, paths):
    checked = set()
    for path in paths:
        for part in (path, *path.parents):
            if part == client.parent or part in checked:
                break
            checked.add(part)
            try:
                info = part.lstat()
            except FileNotFoundError:
                continue
            if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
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


def _archive_members(request):
    url, expected, local, members = request
    contents = {}
    with archive(url, expected, local) as source:
        for path, name in members.items():
            try:
                member = source.getinfo(name)
            except KeyError:
                filename = PurePosixPath(name).name
                if not local:
                    raise ValueError(f"Mod 安装包缺少 {filename}。") from None
                matches = [
                    entry for entry in source.infolist()
                    if not entry.is_dir()
                    and PurePosixPath(entry.filename.replace("\\", "/")).name.casefold() == filename.casefold()
                ]
                if len(matches) != 1:
                    raise ValueError(f"本地 Mod 安装包需要包含一份 {filename}。") from None
                member = matches[0]
            if member.file_size > EXTRA_LIMIT:
                raise ValueError(f"Mod 安装包里的 {path.name} 过大（上限 64 MiB）。")
            contents[path] = source.read(member)
    return contents


def install(client, package=None, host=None):
    paths = [
        client / "Mods/mod.dll",
        client / "UserLibs/Chat.Client.dll",
        client / "Mods/cache/ofsf_catalog.dll",
        client / "Mods/cache/manifest.json",
    ]
    mod, chat, catalog, manifest = paths
    _check_no_reparse(client, paths)
    host_members = {path: "桂/" + path.name for path in (mod, chat) if not path.is_file()}
    try:
        with manifest.open("rb") as stream:
            previous_manifest = stream.read(2 * 1024 * 1024 + 1)
    except FileNotFoundError:
        previous_manifest = None
    if previous_manifest is not None and len(previous_manifest) > 2 * 1024 * 1024:
        raise ValueError("本机模块清单过大。")
    state = json.loads(previous_manifest) if previous_manifest is not None else {"modules": []}
    if not isinstance(state, dict) or not isinstance(state.get("modules"), list) or not all(isinstance(row, dict) for row in state["modules"]):
        raise ValueError("已有模块清单格式错误。")
    entries = [row for row in state["modules"] if row.get("id") == "ofsf_catalog"]
    if len(entries) > 1:
        raise ValueError("已有清单包含重复的目录模块。")
    requests = []
    if host_members:
        requests.append((HOST_URL, HOST_HASH, host, host_members))
    if not catalog.is_file():
        requests.append((PACKAGE_URL, PACKAGE_HASH, package, {catalog: "OfContractsModule.dll"}))
    if len(requests) == 2 and not (host or package):
        from concurrent.futures import ThreadPoolExecutor

        with ThreadPoolExecutor(max_workers=2) as downloads:
            contents = list(downloads.map(_archive_members, requests))
    else:
        contents = [_archive_members(request) for request in requests]
    if entries:
        # The local catalog can be replaced independently of the launcher.
        manifest_changed = "hash" in entries[0]
        entries[0].pop("hash", None)
    else:
        manifest_changed = True
        state["modules"].append({"id": "ofsf_catalog", "version": "0.1.0", "priority": 120, "enabled": True})
    added = []
    try:
        for files in contents:
            for path, data in files.items():
                if not path.exists():
                    atomic_write(path, data)
                    added.append(path)
        if manifest_changed:
            atomic_write(manifest, json.dumps(state, ensure_ascii=False, indent=2).encode("utf-8"))
    except OSError:
        for path in reversed(added):
            path.unlink(missing_ok=True)
        raise


def inspect_client_mods(client, dotnet_environment=None):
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
            rows = doc.get("modules") if isinstance(doc, dict) else None
            if isinstance(rows, list):
                for row in rows:
                    if isinstance(row, dict) and row.get("id") and row.get("enabled", True):
                        cache_modules.append(str(row["id"]))
        except (OSError, ValueError):
            pass
    dotnet_ok = bool(dotnet_environment and dotnet_environment.get("dotnetReady"))
    if dotnet_environment is None:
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
        with src.open("rb") as stream:
            atomic_write(dest, stream)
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
                if ("userlibs" in low_parts and leaf.lower().endswith(".dll")) or leaf.lower() == "chat.client.dll":
                    dest = libs_dir / leaf
                elif leaf.lower().endswith(".dll"):
                    dest = mods_dir / leaf
                elif "userdata" in low_parts:
                    idx = low_parts.index("userdata")
                    dest = client.joinpath(*rel.parts[idx:])
                else:
                    continue
                with zf.open(member) as stream:
                    atomic_write(dest, stream)
                added.append(dest.relative_to(client).as_posix())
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


def _resolve_client_home(form, root, prefs, *, status_only=False):
    import player_patch
    source_input = (form.get("source") or prefs.get("source") or "").strip()
    base_input = form.get("base", prefs.get("base", ""))
    saved_home = Path(prefs.get("home") or root).resolve()
    if not source_input:
        return saved_home
    if (status_only and prefs.get("home") and source_input == prefs.get("source")
            and (base_input or "") == (prefs.get("base") or "")
            and player_patch.choose_home(root, source_input, base_input) == saved_home):
        return saved_home
    source = player_patch.installed_source(source_input)
    return player_patch.choose_home(root, source, base_input)


def apply(form, progress=None):
    import player_patch
    from native_launch import changing, is_running
    from prepare_client import prepare_installed

    action = form.get("action") or "install"
    update = progress or (lambda message: None)
    root = player_patch.ROOT
    prefs = player_patch.read(root / player_patch.PREFS, {})

    if action == "status":
        try:
            home = _resolve_client_home(form, root, prefs, status_only=True)
        except ValueError:
            home = Path(prefs.get("home", str(root))).resolve()
        client = home / "Client"
        environment = None
        if form.get("includeEnvironment"):
            import channel_login
            try:
                environment = channel_login.dotnet_environment({"client": str(client)})
            except (OSError, ValueError) as error:
                environment = {"ok": False, "dotnetReady": False, "message": str(error)}
        info = inspect_client_mods(client, environment)
        if environment is not None:
            info["dotnetEnvironment"] = environment
        info["ok"] = True
        return info

    if action == "uninstall":
        home = _resolve_client_home(form, root, prefs)
        client = home / "Client"
        if not client.is_dir():
            return {"ok": True, "removed": [], "status": inspect_client_mods(client)}
        with changing(home):
            if is_running(home):
                raise ValueError("游戏正在运行，请先退出游戏后再卸载 Mod。")
            keep_loader = bool(prefs.get("channelLogin")) or (client / "Mods/OFChannelLogin.dll").is_file()
            removed = uninstall_mods(client, keep_loader=keep_loader)
        return {"ok": True, "removed": removed, "status": inspect_client_mods(client)}

    update("正在校验原版游戏和准备副本…")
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
        prepare_installed(source, home, f"http://127.0.0.1:{port}",
                          progress=lambda message, **kwargs: update(message), compact_only=True)
        import channel_login
        loader_present = (client / "MelonLoader/net6/MelonLoader.dll").is_file() and (client / "version.dll").is_file()
        if not loader_present and not channel_login.BUNDLED.is_file():
            return {"ok": False, "code": "loader_required", "client": str(client / "launcher.exe")}
        update("正在检查 MOD 加载器和运行环境…")
        channel_login.ensure_loader_only(client, progress=progress)

        if action == "import-extra":
            update("正在导入本地 MOD 文件…")
            added = import_extra(client, form["file"])
            return {"ok": True, "added": added, "status": inspect_client_mods(client)}

        if (form.get("offline") and not form.get("host")
                and not all((client / name).is_file() for name in ("Mods/mod.dll", "UserLibs/Chat.Client.dll"))):
            raise ValueError("首次离线安装还需选择包含 mod.dll 和 Chat.Client.dll 的 ZIP。")
        update("正在读取 Mod 安装包…")
        install(client, form.get("package"), form.get("host"))

        # Full clients check .NET while preparing Il2Cpp. Small test clients do not need Il2Cpp.
        dotnet_missing = False
        if not channel_login._is_real_il2cpp_client(client):
            try:
                channel_login.ensure_dotnet_runtime(client, allow_download=True)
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


def _report_progress(message):
    print("OF_PROGRESS " + json.dumps(message, ensure_ascii=True), file=sys.stderr, flush=True)


if __name__ == "__main__":
    try:
        form = json.loads(sys.stdin.buffer.read(16385))
        result = apply(form, progress=_report_progress if form.get("progress") is True else None)
    except (OSError, KeyError, TypeError, ValueError, zipfile.BadZipFile) as error:
        result = {"ok": False, "message": str(error)}
    print(json.dumps(result, ensure_ascii=True))
