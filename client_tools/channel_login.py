"""Install the MelonLoader host, offline Il2Cpp generator dependencies, and OF_SF channel-login mod."""
import hashlib
import http.client
import io
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import urllib.request
from urllib.parse import urlsplit
import zipfile

from windows_paths import ascii_directory

HERE = Path(__file__).resolve().parent
MOD = HERE / "channel_login" / "OFChannelLogin.dll"
BUNDLED = HERE / "channel_login" / "MelonLoader.x64.zip"
OFFLINE_GEN_ZIP = HERE / "channel_login" / "Il2CppGeneratorOffline.zip"
MELONLOADER_URL = "https://github.com/LavaGang/MelonLoader/releases/download/v0.7.3/MelonLoader.x64.zip"
MELONLOADER_SHA256 = "5b2b2f3d1cd42b59ec886c5bdc2663edae87a0097a4f4a8f58c0965a99dda416"
OFFLINE_GEN_SHA256 = "627009ed3746f11289e8f0c845d6c4b1a319cadcf185b1c96666473de8145de4"
VERSION_DLL_SHA256 = "0ce7a4e530c7f83f172a2c44aed45eedb3bdcf06b83760f143a0fba6885fa929"
MOD_SHA256 = "fa67eaaad383ee0623e52938c55516ec22c33a030b61a34372c1bb2cd1f04ec5"
LEGACY_MOD_SHA256 = (
    "7366d7a4b3804602c3ebadcc4422c26561df5cfd6c2c6ffd0d65c19adb7c7669",  # r14
    "5f7c04f9b70a0a815f4939b227b0d5e10fa855c88435f604ae1753425e17ea93",  # r15
    "64431c7f6b0ea7104959a4499bcfc83c5161eb76dea3f058a091d7b4caa04f2c",  # initial r16 build
    "337dbbec7821f5e944d980b23a9c9c57fcd1bdaab7e84fc4225c4bc13cd4d490",  # local launch ticket build
    "96f94800ea7137bf10c426bb791141444f8c261ab7523b2a85a25e69ad215b04",  # player initialization candidate
    "d7be83b97e68c3b6f172cd1725f181bdfe969079e091c2c6b512e250678fce31",  # TapTap-only candidate
    "57b223496baceb560d62116b6f1af8cffcbe4206d6d6dbda1cbb894c9a043e9a",  # r16 v1.0.2 candidate
    "629dbd609524be152307700dc6dcf1d8707481052505b873543e9e533840fbb8",  # r16 v1.0.3a candidate
    "8a5f1f7c645fb5efe498b9abe5f60608b5098270c6771332ef05b056fbf104a9",  # r16 v1.0.3b candidate
    "f87e0e7bd1ecfb53405a5d9fdeb28f9aab0d6aded2283359bce1bcda40ce7368",  # r16 v1.0.4 candidate
    "fb9d6c287a197db3daf7205d184c1879c96c4c327dfa24488f30d1851034e100",  # r16 v1.0.5 candidate
    "8cad75d9e7f1ef02ce439504ca0918659c4ccce0cb210e1312999d467851d58a",  # retired previous build
    "f67e84bd6506c184b208da23eedefee68b1178f63cf76ba47e18b8ff5a2126a3",  # retired previous build
)
CPP2IL_SHA256 = "663fb432433b4371fd1ee0ebc321a8fff2a9aac5ac4230c843f9e03ddee4e04c"
CPP2IL_SCRS_SHA256 = "2cc4f8c66541f18b4daed5410149ee7859c3190454d30bda5ccd0895d2989ee6"
INTEROP_GEN_SHA256 = "790fb5d7967daf6782618f2a3ba12947c5b5434bc1542280d3423c2d6fc38b33"
INTEROP_GEN_CFG_SHA256 = "ec90df72c69bb4788924ac4569085efbfab3bec675ba756e7c8b9ee62fcaf4da"
MOD_VERSION = "0.7.3"
UNITY_VERSION = "2021.3.45"
DUMPER_VERSION = "2022.1.0-pre-release.21"
UNITY_DEPS_COUNT = 64
UNITY_DEPS_BYTES = 4749824
# SHA-256 of the sorted lowercase names (NUL terminated) and binary SHA-256 digests of the bundled DLLs.
UNITY_DEPS_SHA256 = "ce51c506b9bae5c32ba443dda6496a7012846321cb3e6de69f5cf2b5b915aad0"
REQUIRED_INTEROP_FILES = (
    "Assembly-CSharp.dll",
    "Il2Cppmscorlib.dll",
    "UnityEngine.CoreModule.dll",
    "MethodAddressToToken.db",
)

LEGACY_LOADER_CFG = (
    "[loader]\n"
    "debug_mode = false\n"
    "disable_start_screen = true\n"
    "capture_player_logs = false\n"
    "\n[console]\n"
    "hide_console = true\n"
    "hide_warnings = true\n"
)

OFFLINE_UNITYENGINE_CFG = (
    "\n[unityengine]\n"
    "force_offline_generation = true\n"
    f'force_il2cpp_dumper_version = "{DUMPER_VERSION}"\n'
)

DEFAULT_LOADER_CFG = LEGACY_LOADER_CFG + OFFLINE_UNITYENGINE_CFG

AV_BLOCKED_MSG = (
    "安全软件拦截或删除了 Cpp2IL.exe（区服直连与 Mod 加载所需的本地解析组件）。"
    "请核对安全软件的拦截记录，确认使用完整登陆器后重试。"
)

DOTNET6_VERSION = "6.0.36"
BUNDLED_DOTNET = HERE / "channel_login" / f"dotnet-runtime-{DOTNET6_VERSION}-win-x64.zip"
DOTNET6_URL = "https://builds.dotnet.microsoft.com/dotnet/Runtime/6.0.36/dotnet-runtime-6.0.36-win-x64.zip"
DOTNET6_SHA512 = "935db5c6cee19f2c016e67168bfae7b491044735de76c673abb3b125dd325fd5e779d7efe12ba80178d46689ae70a25e558a3fa846417d44c5f4ca256e7f4bf2"
DOTNET6_MAX_BYTES = 64 * 1024 * 1024
DOTNET_MISSING_MSG = (
    "未检测到可用的 64 位 .NET 6.0 运行时。"
    "请在「设置 → 渠道登录与运行环境」补全 .NET 6.0，或安装 Microsoft .NET 6.0 Runtime (x64)。"
)


def launcher_progress(message):
    if sys.stderr is not None:
        print("OF_PROGRESS " + json.dumps(message, ensure_ascii=True), file=sys.stderr, flush=True)


def digest(path, algorithm="sha256"):
    with Path(path).open("rb") as source:
        return hashlib.file_digest(source, algorithm).hexdigest()


def safe_name(name):
    rel = PurePosixPath(name)
    if rel.is_absolute() or ".." in rel.parts or "\\" in name or ":" in name:
        raise ValueError("MelonLoader archive contains an invalid path.")
    return rel


def _require_https(url):
    parsed = urlsplit(url)
    if (parsed.scheme != "https" or not parsed.hostname or parsed.username is not None
            or parsed.password is not None or parsed.fragment):
        raise ValueError("组件下载地址必须使用无账号信息的 HTTPS 链接。")


class _HttpsRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        try:
            _require_https(newurl)
            return super().redirect_request(req, fp, code, msg, headers, newurl)
        finally:
            # urllib otherwise drains the whole redirect body before following it.
            fp.close()


def _verified_zip(source, *, label, max_bytes, algorithm, checksum, deadline=None, progress=None, source_label=""):
    content = io.BytesIO()
    hasher = hashlib.new(algorithm)
    amount = 0
    last_progress = 0
    archive_size = getattr(source, "length", None) if deadline is not None else None
    if archive_size is not None and archive_size > max_bytes:
        raise ValueError(f"{label} 安装包超过预期大小。")
    read = source.read1 if deadline is not None else source.read
    while True:
        if deadline is not None and time.monotonic() >= deadline:
            raise TimeoutError(f"{label} 下载超过允许时限。")
        chunk = read(256 * 1024)
        if not chunk:
            break
        amount += len(chunk)
        if amount > max_bytes:
            raise ValueError(f"{label} 安装包超过预期大小。")
        content.write(chunk)
        hasher.update(chunk)
        if progress and amount - last_progress >= 4 * 1024 * 1024:
            downloaded = f"{amount / 1024**2:.1f} MiB"
            total = f" / {archive_size / 1024**2:.1f} MiB" if archive_size else ""
            progress(f"正在从{source_label}下载 {label}（{downloaded}{total}）…")
            last_progress = amount
    if hasher.hexdigest() != checksum:
        hash_name = "SHA-512" if algorithm == "sha512" else "SHA-256"
        raise ValueError(f"{label} 安装包 {hash_name} 校验不匹配。")
    content.seek(0)
    return zipfile.ZipFile(content)


def _download_package(official_url, mirror_variable, *, progress=None, **verification):
    mirror_url = os.environ.get(mirror_variable, "").strip()
    sources = [(official_url, "官方来源", 30, 600)]
    if mirror_url and mirror_url != official_url:
        sources.insert(0, (mirror_url, "玩家配置的镜像", 8, 75))
    opener = urllib.request.build_opener(_HttpsRedirect())
    label = verification["label"]
    for url, source_label, timeout, budget in sources:
        if progress:
            progress(f"正在从{source_label}下载 {label}…")
        try:
            _require_https(url)
            request = urllib.request.Request(url, headers={"User-Agent": "OF-SF-Launcher"})
            deadline = time.monotonic() + budget
            with opener.open(request, timeout=timeout) as response:
                _require_https(response.geturl())
                return _verified_zip(response, **verification, deadline=deadline,
                                     progress=progress, source_label=source_label)
        except (OSError, ValueError, http.client.HTTPException, zipfile.BadZipFile) as error:
            if url == official_url:
                if isinstance(error, ValueError):
                    raise
                raise ValueError(f"无法从官方来源下载并验证 {label}，请检查网络后重试。") from error
            if progress:
                progress(f"镜像下载或校验失败，正在切换 {label} 官方来源…")


def download(local_zip, *, progress=None):
    verification = {"label": "MelonLoader", "max_bytes": 32 * 1024 * 1024,
                    "algorithm": "sha256", "checksum": MELONLOADER_SHA256}
    if local_zip:
        with Path(local_zip).open("rb") as source:
            return _verified_zip(source, **verification)
    return _download_package(MELONLOADER_URL, "OF_SF_MELONLOADER_MIRROR", progress=progress, **verification)


def _strip_zone_identifier(path):
    if os.name != "nt":
        return
    try:
        os.unlink(str(path) + ":Zone.Identifier")
    except OSError:
        pass


def _make_writable(path):
    try:
        os.chmod(path, stat.S_IWRITE | stat.S_IREAD)
    except OSError:
        pass


def _rmtree_best_effort(path):
    target = Path(path)
    if not target.exists() or target.is_symlink():
        return
    def _onexc(func, name, exc):
        _make_writable(name)
        try:
            func(name)
        except OSError:
            pass
    shutil.rmtree(target, onexc=_onexc)


def write_atomic(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        _make_writable(path)
    fd, name = tempfile.mkstemp(dir=path.parent, prefix=".of-channel-")
    try:
        with os.fdopen(fd, "wb") as output:
            output.write(data)
        os.replace(name, path)
        _strip_zone_identifier(path)
    finally:
        Path(name).unlink(missing_ok=True)


def melon_host_ready(client):
    """Check the MelonLoader files required by the game runtime."""
    required = (
        client / "version.dll",
        client / "MelonLoader/net6/MelonLoader.dll",
        client / "MelonLoader/net6/Il2CppInterop.Generator.dll",
        client / "MelonLoader/Dependencies/Il2CppAssemblyGenerator/Il2CppAssemblyGenerator.dll",
        client / "MelonLoader/Dependencies/SupportModules/Il2Cpp.dll",
    )
    return all(item.is_file() and item.stat().st_size > 0 for item in required)


def startup_components_available(client):
    """Check that the prepared game copy still has its required startup files."""
    module = client / "Mods/OFChannelLogin.dll"
    try:
        return melon_host_ready(client) and module.is_file() and module.stat().st_size > 0
    except OSError:
        return False


def _ensure_melon_host(client, local_zip=None, *, offline=False, progress=None):
    melon = client / "MelonLoader" / "net6" / "MelonLoader.dll"
    version = client / "version.dll"
    installed = False
    if not melon_host_ready(client):
        if local_zip is None and BUNDLED.is_file():
            local_zip = BUNDLED
        if offline and not local_zip:
            raise ValueError("离线安装还需要选择 MelonLoader.x64.zip。")
        archive = download(local_zip, progress=progress)
        if progress:
            progress("正在解包并部署 MelonLoader…")
        with archive:
            for member in archive.infolist():
                name = safe_name(member.filename)
                if name.name == "":
                    continue
                if name.as_posix() == "version.dll":
                    if not version.is_file() or version.stat().st_size == 0:
                        write_atomic(version, archive.read(member))
                elif name.parts[0] == "MelonLoader":
                    target = client.joinpath(*name.parts)
                    if member.is_dir():
                        target.mkdir(parents=True, exist_ok=True)
                    else:
                        write_atomic(target, archive.read(member))
        installed = True
    if not melon.is_file():
        raise ValueError("MelonLoader 安装不完整，请重新安装。")
    return installed


def _unity_deps_ready(unity_dir):
    total = 0
    dlls = {}
    try:
        with os.scandir(unity_dir) as entries:
            for entry in entries:
                name = entry.name.lower() if os.name == "nt" else entry.name
                if not name.endswith(".dll"):
                    continue
                try:
                    info = entry.stat()
                except FileNotFoundError:
                    continue
                if stat.S_ISREG(info.st_mode):
                    key = name.lower()
                    if key in dlls:
                        return False
                    total += info.st_size
                    dlls[key] = entry.path
    except (FileNotFoundError, NotADirectoryError):
        return False
    if len(dlls) != UNITY_DEPS_COUNT or total != UNITY_DEPS_BYTES:
        return False
    contents = hashlib.sha256()
    try:
        for name, path in sorted(dlls.items()):
            contents.update(name.encode("utf-8") + b"\0")
            contents.update(bytes.fromhex(digest(path)))
    except FileNotFoundError:
        return False
    return contents.hexdigest() == UNITY_DEPS_SHA256


def ensure_generator_dependencies(client):
    """Verify and repair offline Cpp2IL, StrippedCodeRegSupport, UnityDependencies, and OFInteropGen."""
    gen_dir = client / "MelonLoader/Dependencies/Il2CppAssemblyGenerator"
    gen_dir.mkdir(parents=True, exist_ok=True)

    # Clean stale or partial temp/archive artifacts that break MelonLoader's Setup/Execute.
    for stale_dir in (
        gen_dir / "Cpp2IL/Cpp2IL_Temp",
        gen_dir / "Cpp2IL/cpp2il_out",
        gen_dir / "Il2CppInterop/Il2CppAssemblies",
    ):
        _rmtree_best_effort(stale_dir)
    for stale_zip in (*gen_dir.glob("Cpp2IL_*.zip"), *gen_dir.glob("UnityDependencies_*.zip")):
        _make_writable(stale_zip)
        stale_zip.unlink(missing_ok=True)

    cpp2il_exe = gen_dir / "Cpp2IL/Cpp2IL.exe"
    scrs_dll = gen_dir / "Cpp2IL/Plugins/Cpp2IL.Plugin.StrippedCodeRegSupport.dll"
    interop_dll = gen_dir / "OFInteropGen/OFInteropGen.dll"
    interop_cfg = gen_dir / "OFInteropGen/OFInteropGen.runtimeconfig.json"
    unity_dir = gen_dir / "UnityDependencies"

    pinned_ok = (
        cpp2il_exe.is_file() and digest(cpp2il_exe) == CPP2IL_SHA256
        and scrs_dll.is_file() and digest(scrs_dll) == CPP2IL_SCRS_SHA256
        and interop_dll.is_file() and digest(interop_dll) == INTEROP_GEN_SHA256
        and interop_cfg.is_file() and digest(interop_cfg) == INTEROP_GEN_CFG_SHA256
    )
    unity_ok = _unity_deps_ready(unity_dir)
    if pinned_ok and unity_ok:
        return False

    if not OFFLINE_GEN_ZIP.is_file():
        return False
    raw = OFFLINE_GEN_ZIP.read_bytes()
    if hashlib.sha256(raw).hexdigest() != OFFLINE_GEN_SHA256:
        raise ValueError("登陆器内置的 Il2Cpp 离线生成组件包校验失败，请重新解压完整登陆器。")

    if not unity_ok and unity_dir.exists():
        _rmtree_best_effort(unity_dir)

    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            for member in archive.infolist():
                if member.is_dir():
                    continue
                rel = safe_name(member.filename)
                if rel.parts[0] == "UnityDependencies" and unity_ok:
                    continue
                target = gen_dir.joinpath(*rel.parts)
                data = archive.read(member)
                if not target.is_file() or target.stat().st_size != len(data) or target.read_bytes() != data:
                    write_atomic(target, data)
    except PermissionError as error:
        raise ValueError(AV_BLOCKED_MSG) from error
    except OSError as error:
        if getattr(error, "winerror", None) in (5, 225, 32):
            raise ValueError(AV_BLOCKED_MSG) from error
        raise

    if not cpp2il_exe.is_file() or digest(cpp2il_exe) != CPP2IL_SHA256:
        raise ValueError(AV_BLOCKED_MSG)
    return True


def ensure_loader_config(client):
    config = client / "UserData/Loader.cfg"
    config.parent.mkdir(parents=True, exist_ok=True)
    if not config.is_file():
        write_atomic(config, DEFAULT_LOADER_CFG.encode("utf-8"))
        return
    existing = config.read_text(encoding="utf-8", errors="replace").replace("\r\n", "\n")
    if existing.strip() == LEGACY_LOADER_CFG.strip():
        write_atomic(config, DEFAULT_LOADER_CFG.encode("utf-8"))
    elif "[unityengine]" not in existing.lower():
        updated = existing.rstrip("\n") + "\n" + OFFLINE_UNITYENGINE_CFG
        write_atomic(config, updated.encode("utf-8"))


def _read_config_hash(cfg_path):
    if not cfg_path.is_file():
        return ""
    text = cfg_path.read_text(encoding="utf-8", errors="replace")
    match = re.search(r'(?m)^\s*GameAssemblyHash\s*=\s*"([0-9A-Fa-f]{128})"\s*$', text)
    return match.group(1).upper() if match else ""


def _write_generator_config(cfg_path, game_assembly_hash="", old_files=()):
    quoted_files = ", ".join(f'"{name}"' for name in old_files)
    body = (
        "[Il2CppAssemblyGenerator]\n"
        f'GameAssemblyHash = "{game_assembly_hash}"\n'
        f'UnityVersion = "{UNITY_VERSION}"\n'
        f'DumperVersion = "{DUMPER_VERSION}"\n'
        f'DumperSCRSVersion = "{DUMPER_VERSION}"\n'
        f"OldFiles = [ {quoted_files} ]\n"
    )
    write_atomic(cfg_path, body.encode("utf-8"))


def _assemblies_complete(assemblies_dir):
    try:
        for name in REQUIRED_INTEROP_FILES:
            info = (assemblies_dir / name).stat()
            if not stat.S_ISREG(info.st_mode) or not info.st_size:
                return False
    except (FileNotFoundError, NotADirectoryError):
        return False
    return True


def _is_x64_binary(path):
    if os.name != "nt":
        return path.is_file()
    try:
        with path.open("rb") as binary:
            header = binary.read(64)
            if len(header) != 64 or header[:2] != b"MZ":
                return False
            binary.seek(int.from_bytes(header[60:64], "little"))
            return binary.read(6) == b"PE\0\0\x64\x86"
    except OSError:
        return False


def _has_supported_fxr(dotnet_root):
    fxr_root = Path(dotnet_root) / "host/fxr"
    if not fxr_root.is_dir():
        return False
    for entry in fxr_root.iterdir():
        head = entry.name.split(".", 1)[0]
        if head.isdigit() and int(head) >= 6 and _is_x64_binary(entry / "hostfxr.dll"):
            return True
    return False


def _has_net6_shared_runtime(dotnet_root):
    """MelonLoader 0.7.3 pins Microsoft.NETCore.App 6.0.0 with LatestMinor rollForward."""
    shared = Path(dotnet_root) / "shared/Microsoft.NETCore.App"
    if not shared.is_dir():
        return False
    return any(
        re.fullmatch(r"6\.0\.\d+", entry.name)
        and _is_x64_binary(entry / "coreclr.dll")
        and _is_x64_binary(entry / "hostpolicy.dll")
        and all((entry / name).is_file() for name in ("System.Private.CoreLib.dll", "Microsoft.NETCore.App.deps.json"))
        for entry in shared.iterdir()
    )


def _portable_dotnet_dir(client=None):
    """Store portable .NET 6.0 beside Client (inside launcher home) so Client cleanups keep it cached."""
    launcher_root = HERE.parent.resolve()
    if client is not None:
        client = Path(client).resolve()
        if client.name.lower() == "client":
            return client.parent / "dotnet"
    return launcher_root / "dotnet"


def _dotnet_candidates(client):
    if client is not None:
        cpath = Path(client)
        yield cpath / "dotnet"
        yield cpath / "MelonLoader/Dependencies/dotnet"
        cache = _portable_dotnet_dir(client)
        yield cache / DOTNET6_VERSION
        yield cache
    cache = _portable_dotnet_dir()
    yield cache / DOTNET6_VERSION
    yield cache
    for env_key in ("DOTNET_ROOT_X64", "DOTNET_ROOT", "DOTNET_ROOT(x64)"):
        val = os.environ.get(env_key, "").strip()
        if val and "program files (x86)" not in val.casefold():
            yield Path(val)
    prog_files = os.environ.get("ProgramW6432") or os.environ.get("ProgramFiles") or r"C:\Program Files"
    yield Path(prog_files) / "dotnet"

    if os.name == "nt":
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\dotnet\Setup\InstalledVersions\x64") as key:
                install_loc, _ = winreg.QueryValueEx(key, "InstallLocation")
            if install_loc:
                yield Path(install_loc)
        except OSError:
            pass

    which_dotnet = shutil.which("dotnet")
    if which_dotnet and "program files (x86)" not in which_dotnet.casefold():
        yield Path(which_dotnet).resolve().parent


def find_dotnet_root(client=None, *, require_net6=True):
    """Return (dotnet_exe_or_None, dotnet_root_or_None) for a usable x64 .NET runtime."""
    seen = set()
    fxr_only_root = None
    for root in _dotnet_candidates(client):
        try:
            resolved = root.resolve()
        except OSError:
            continue
        if resolved in seen or not resolved.is_dir():
            continue
        seen.add(resolved)
        if not _has_supported_fxr(resolved):
            continue
        if require_net6 and not _has_net6_shared_runtime(resolved):
            continue
        exe = resolved / ("dotnet.exe" if os.name == "nt" else "dotnet")
        if _is_x64_binary(exe):
            return exe, resolved
        if fxr_only_root is None:
            fxr_only_root = resolved
    return None, fxr_only_root


def find_dotnet_x64(client):
    """Locate a 64-bit .NET 6.0 host (dotnet.exe or portable hostfxr) usable by MelonLoader."""
    exe, root = find_dotnet_root(client, require_net6=True)
    return exe, (root is not None)


def set_dotnet_child_runtime(env, root):
    env.update(DOTNET_ROOT=str(root), DOTNET_ROOT_X64=str(root), DOTNET_MULTILEVEL_LOOKUP="0")
    env.pop("DOTNET_ROOT(x86)", None)


def _download_dotnet6_zip(local_zip=None, *, allow_download=True, progress=None):
    verification = {"label": ".NET 6.0 运行时", "max_bytes": DOTNET6_MAX_BYTES,
                    "algorithm": "sha512", "checksum": DOTNET6_SHA512}
    if local_zip:
        with Path(local_zip).open("rb") as source:
            return _verified_zip(source, **verification)
    if BUNDLED_DOTNET.is_file():
        if progress:
            progress("正在校验内置 .NET 6.0 运行时…")
        try:
            with BUNDLED_DOTNET.open("rb") as source:
                return _verified_zip(source, **verification)
        except (OSError, ValueError, zipfile.BadZipFile) as error:
            if not allow_download:
                raise ValueError("内置 .NET 6.0 运行时安装包无效，请重新获取完整登陆器。") from error
            if progress:
                progress("内置 .NET 6.0 运行时校验失败，正在尝试联网补全…")
    if not allow_download:
        raise ValueError(DOTNET_MISSING_MSG)
    return _download_package(DOTNET6_URL, "OF_SF_DOTNET6_MIRROR", progress=progress, **verification)


def ensure_dotnet_runtime(client=None, *, local_zip=None, allow_download=True, progress=None):
    """Reuse an existing x64 .NET 6 runtime or deploy the verified portable package."""
    exe, root = find_dotnet_root(client, require_net6=True)
    if root is not None:
        return exe, root, False
    if not allow_download and not local_zip and not BUNDLED_DOTNET.is_file():
        raise ValueError(DOTNET_MISSING_MSG)

    dest = _portable_dotnet_dir(client) / DOTNET6_VERSION
    dest.parent.mkdir(parents=True, exist_ok=True)
    exe_name = "dotnet.exe" if os.name == "nt" else "dotnet"
    with tempfile.TemporaryDirectory(prefix=".dotnet-", dir=dest.parent) as work:
        staging = Path(work) / "runtime"
        staging.mkdir()
        with _download_dotnet6_zip(local_zip=local_zip, allow_download=allow_download, progress=progress) as archive:
            if progress:
                progress("正在解包并部署 .NET 6.0 运行时…")
            for member in archive.infolist():
                rel = safe_name(member.filename)
                if not rel.parts:
                    continue
                target = staging.joinpath(*rel.parts)
                if member.is_dir():
                    target.mkdir(parents=True, exist_ok=True)
                else:
                    target.parent.mkdir(parents=True, exist_ok=True)
                    # The private staging directory is published atomically after validation.
                    with archive.open(member) as source, target.open("wb") as output:
                        shutil.copyfileobj(source, output, 256 * 1024)
        if not (_is_x64_binary(staging / exe_name) and _has_supported_fxr(staging) and _has_net6_shared_runtime(staging)):
            raise ValueError("解压后的 .NET 6.0 运行时不完整。")
        try:
            os.rename(staging, dest)
        except OSError:
            exe, root = find_dotnet_root(client, require_net6=True)
            if root is not None:
                return exe, root, False
            if dest.exists():
                raise ValueError(f"便携 .NET 6.0 目录已存在但不可用（{dest}）。请检查目录或安装微软官方运行时。") from None
            raise
    return dest / exe_name, dest, True


def dotnet_environment(request, *, install=False, progress=None):
    client = request.get("client")
    if "source" in request:
        from player_patch import ROOT, choose_home, installed_source, stage

        source = request["source"]
        home = choose_home(ROOT, installed_source(source), request.get("base")) if source else ROOT
        if install and home != ROOT and not home.exists():
            stage(ROOT, home)
        client = home / "Client"
    if install:
        from native_launch import changing

        with changing(_portable_dotnet_dir(client).parent):
            _, root, downloaded = ensure_dotnet_runtime(client, local_zip=request.get("zip"), progress=progress)
    else:
        _, root = find_dotnet_root(client)
        downloaded = False
    caches = (_portable_dotnet_dir(client), _portable_dotnet_dir())
    return {
        "ok": True,
        "dotnetReady": root is not None,
        "dotnetRoot": str(root) if root else "",
        "dotnetVersion": DOTNET6_VERSION,
        "portable": root is not None and any(root in (cache, cache / DOTNET6_VERSION) for cache in caches),
        "downloaded": downloaded,
    }


def _is_real_il2cpp_client(client):
    asm = client / "GameAssembly.dll"
    meta = client / "launcher_Data/il2cpp_data/Metadata/global-metadata.dat"
    return asm.is_file() and meta.is_file() and asm.stat().st_size >= 1024 * 1024


def generated_assemblies_present(client):
    """Cheap preflight to decide whether a launch needs setup before issuing a ticket."""
    if not _is_real_il2cpp_client(client):
        return True
    config = client / "MelonLoader/Dependencies/Il2CppAssemblyGenerator/Config.cfg"
    return bool(_read_config_hash(config)) and _assemblies_complete(client / "MelonLoader/Il2CppAssemblies")


def ensure_il2cpp_assemblies(client, *, progress=None):
    """Ensure Il2CppAssemblies are valid or pre-generated cleanly before launching Unity."""
    gen_dir = client / "MelonLoader/Dependencies/Il2CppAssemblyGenerator"
    cfg_path = gen_dir / "Config.cfg"
    assemblies_dir = client / "MelonLoader/Il2CppAssemblies"

    if not _is_real_il2cpp_client(client):
        if not cfg_path.is_file():
            _write_generator_config(cfg_path)
        return False

    current_hash = digest(client / "GameAssembly.dll", "sha512").upper()
    if progress:
        progress("正在检查 .NET 6.0 运行时…")
    if _read_config_hash(cfg_path) == current_hash and _assemblies_complete(assemblies_dir):
        ensure_dotnet_runtime(client, allow_download=True, progress=progress)
        return False

    dotnet_exe, dotnet_root, _ = ensure_dotnet_runtime(client, allow_download=True, progress=progress)
    if dotnet_exe is None and dotnet_root is None:
        raise ValueError(DOTNET_MISSING_MSG)
    if dotnet_exe is None:
        # Portable hostfxr without dotnet CLI: write clean tool versions so MelonLoader runs offline without downloading.
        _write_generator_config(cfg_path)
        return False

    work_client = ascii_directory(client.parent) / client.name if client.name.isascii() else ascii_directory(client)
    work_gen = work_client / "MelonLoader/Dependencies/Il2CppAssemblyGenerator"
    cpp2il_exe = work_gen / "Cpp2IL/Cpp2IL.exe"
    interop_dll = work_gen / "OFInteropGen/OFInteropGen.dll"
    unity_deps = work_gen / "UnityDependencies"
    net6_dir = work_client / "MelonLoader/net6"
    dumped_dir = work_gen / "Cpp2IL/cpp2il_out"
    stage_out = work_gen / "Il2CppInterop/Il2CppAssemblies"
    bundle_dir = work_gen / "Cpp2IL_Bundle"
    temp_dir = work_gen / "Temp"

    if not cpp2il_exe.is_file() or not interop_dll.is_file():
        raise ValueError(AV_BLOCKED_MSG)

    _rmtree_best_effort(dumped_dir)
    _rmtree_best_effort(stage_out)
    bundle_dir.mkdir(parents=True, exist_ok=True)
    temp_dir.mkdir(parents=True, exist_ok=True)

    env = dict(os.environ)
    env.update(
        NO_COLOR="1",
        DOTNET_BUNDLE_EXTRACT_BASE_DIR=str(bundle_dir),
        TEMP=str(temp_dir),
        TMP=str(temp_dir),
        DOTNET_CLI_TELEMETRY_OPTOUT="1",
        DOTNET_NOLOGO="1",
    )
    set_dotnet_child_runtime(env, dotnet_root)

    cpp2il_cmd = [
        str(cpp2il_exe),
        "--game-path", str(work_client),
        "--exe-name", "launcher",
        "--output-as", "dummydll",
        "--use-processor", "attributeanalyzer", "attributeinjector",
        "--output-to", str(dumped_dir),
    ]
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    if progress:
        progress("正在解析游戏程序集。首次安装需要生成与当前游戏版本匹配的文件…")
    cpp2il_res = None
    for attempt in range(3):
        try:
            cpp2il_res = subprocess.run(
                cpp2il_cmd,
                cwd=str(cpp2il_exe.parent),
                env=env,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                creationflags=creationflags,
                timeout=300,
            )
            break
        except FileNotFoundError as error:
            raise ValueError(AV_BLOCKED_MSG) from error
        except PermissionError as error:
            raise ValueError(AV_BLOCKED_MSG) from error
        except OSError as error:
            winerr = getattr(error, "winerror", None)
            if winerr == 32 and attempt < 2:
                time.sleep(1.5)
                continue
            if winerr in (5, 225, 193, 32):
                raise ValueError(AV_BLOCKED_MSG) from error
            raise ValueError(f"无法启动 Cpp2IL 组件（{error}）。请检查目录权限与杀毒软件拦截记录。") from error

    if cpp2il_res.returncode != 0:
        _rmtree_best_effort(dumped_dir)
        if not cpp2il_exe.is_file():
            raise ValueError(AV_BLOCKED_MSG)
        tail = "\n".join((cpp2il_res.stderr or cpp2il_res.stdout or "").strip().splitlines()[-4:]).strip()
        raise ValueError(
            "Cpp2IL 解析客户端程序集失败"
            + (f"：{tail}" if tail else "。请检查安全软件白名单或磁盘剩余空间。")
        )

    try:
        if progress:
            progress("正在生成游戏互操作程序集…")
        interop_cmd = [
            str(dotnet_exe), "exec", str(interop_dll),
            str(net6_dir),
            str(work_client / "GameAssembly.dll"),
            str(dumped_dir),
            str(unity_deps),
            str(stage_out),
        ]
        interop_res = subprocess.run(
            interop_cmd,
            cwd=str(work_gen),
            env=env,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            creationflags=creationflags,
            timeout=300,
        )
        if interop_res.returncode != 0 or not _assemblies_complete(stage_out):
            tail = "\n".join((interop_res.stderr or interop_res.stdout or "").strip().splitlines()[-4:]).strip()
            raise ValueError(
                "生成 Il2Cpp 互操作程序集失败"
                + (f"：{tail}" if tail else "。请确认已安装 64 位 .NET 6.0+ 桌面运行时。")
            )

        assemblies_dir.mkdir(parents=True, exist_ok=True)
        produced = sorted(p.name for p in stage_out.iterdir() if p.is_file())
        expected = {name.casefold() if os.name == "nt" else name for name in produced}
        for name in produced:
            dst_file = assemblies_dir / name
            if dst_file.is_file():
                _make_writable(dst_file)
            os.replace(stage_out / name, dst_file)
        for existing in assemblies_dir.iterdir():
            name = existing.name.casefold() if os.name == "nt" else existing.name
            if name not in expected and existing.is_file():
                _make_writable(existing)
                existing.unlink(missing_ok=True)

        _write_generator_config(cfg_path, game_assembly_hash=current_hash, old_files=produced)
    finally:
        _rmtree_best_effort(dumped_dir)
        _rmtree_best_effort(stage_out)

    return True


def _prepare_runtime(client, progress):
    if progress:
        progress("正在校验 MelonLoader 的离线生成组件…")
    ensure_loader_config(client)
    ensure_generator_dependencies(client)
    return ensure_il2cpp_assemblies(client, progress=progress)


def ensure_loader_only(client, local_zip=None, *, offline=False, progress=None):
    """Install/repair MelonLoader host and offline Cpp2IL environment without adding OFChannelLogin.dll."""
    client = Path(client).absolute()
    if not (client / "launcher.exe").is_file() or not (client / "GameAssembly.dll").is_file():
        raise ValueError("客户端副本目录不完整，请先准备游戏副本。")
    installed = _ensure_melon_host(client, local_zip, offline=offline, progress=progress)
    generated = _prepare_runtime(client, progress)
    return {"ok": True, "installed": installed, "generated": generated, "version": MOD_VERSION}


def repair_runtime(client, *, progress=None):
    """Self-heal an existing MelonLoader installation (corrupted Cpp2IL, stale temp, missing assemblies) prior to launch."""
    client = Path(client).absolute()
    if (not (client / "version.dll").is_file()
            or not (client / "launcher.exe").is_file()
            or not (client / "GameAssembly.dll").is_file()):
        return False
    _ensure_melon_host(client, progress=progress)
    return _prepare_runtime(client, progress)


def sync_module(client):
    """Refresh the managed login module before spawning any client that loads it."""
    mod = client / "Mods" / "OFChannelLogin.dll"
    data = MOD.read_bytes()
    if hashlib.sha256(data).hexdigest() != MOD_SHA256:
        raise ValueError("登陆器内置的渠道登录模块校验失败。")
    if not mod.is_file() or digest(mod) != MOD_SHA256:
        write_atomic(mod, data)


def ensure(client, local_zip=None, *, offline=False, progress=None):
    client = Path(client).absolute()
    result = ensure_loader_only(client, local_zip, offline=offline, progress=progress)
    sync_module(client)
    return result


def _has_files(folder):
    return folder.is_dir() and any(item.is_file() for item in folder.rglob("*"))


def remove_default(client):
    """Remove auto-installed OFChannelLogin and unused MelonLoader when mod-free mode is active."""
    client = Path(client).absolute()
    if not client.is_dir():
        return False
    removed = False
    mod = client / "Mods" / "OFChannelLogin.dll"
    if mod.is_file() and digest(mod) in (MOD_SHA256, *LEGACY_MOD_SHA256):
        _make_writable(mod)
        mod.unlink(missing_ok=True)
        removed = True
    mods_dir = client / "Mods"
    if mods_dir.is_dir() and not any(mods_dir.iterdir()):
        mods_dir.rmdir()
    if any(_has_files(client / name) for name in ("Mods", "Plugins", "UserLibs")):
        return removed
    version = client / "version.dll"
    if not removed or not version.is_file() or digest(version) != VERSION_DLL_SHA256:
        return removed
    _make_writable(version)
    version.unlink(missing_ok=True)
    melon_dir = client / "MelonLoader"
    if melon_dir.is_dir() and not melon_dir.is_symlink():
        _rmtree_best_effort(melon_dir)
        removed = True
    userdata = client / "UserData"
    if userdata.is_dir():
        for cfg in ("Loader.cfg", "MelonPreferences.cfg"):
            (userdata / cfg).unlink(missing_ok=True)
    for empty_name in ("Mods", "Plugins", "UserLibs", "UserData"):
        folder = client / empty_name
        if folder.is_dir() and not any(folder.iterdir()):
            folder.rmdir()
    return removed


if __name__ == "__main__":
    try:
        request = json.loads(sys.stdin.buffer.read(8193) or b"{}")
        action = request.get("action") or "ensure"
        progress = launcher_progress if request.get("progress") is True else None
        if action in ("check-env", "install-dotnet"):
            result = dotnet_environment(request, install=action == "install-dotnet", progress=progress)
        else:
            result = ensure(request["client"], request.get("zip"), offline=bool(request.get("offline")),
                            progress=progress)
    except (OSError, ValueError, KeyError, TypeError, zipfile.BadZipFile) as error:
        result = {"ok": False, "message": str(error)}
    print(json.dumps(result, ensure_ascii=True))
