"""Portable OF_SF player installation, local gateway lifecycle, and reversible settings."""
import argparse
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import shutil
import socket
import subprocess
import sys
import time
import uuid

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "client_tools"))
sys.path.insert(0, str(ROOT / "OverField-Server/app"))
from channel_policy import CHANNEL_INSPECT_NOTES, for_build, requires_direct_login
from native_launch import (
    changing,
    display_arguments,
    is_running,
    retire_channel_login,
    stop_owned,
    verify_channel_mode,
    verify_channel_source,
)
from player_tls_channels import player_address
from prepare_client import MANIFEST_DIR, RecognizedChannelError, installed_source, record_for_build, save, short_text

STAMP = ".of-player-patch.json"
PREFS = "player-settings.json"
MANIFEST = "player-files.json"
RUN_NAME = "OF_SF-Player-1.1.12"
EXE = "OF_SF 登陆器.exe"


def read(path, default=None):
    return json.loads(path.read_bytes()) if path.is_file() else default


def known_root(root):
    doc = read(root / STAMP, {})
    if doc.get("product") != "OF_SF-Player-1.1.12" or not (root / MANIFEST).is_file():
        raise ValueError("请先完整解压 OF_SF 登陆器后再运行。")


def regular_root(root):
    if root.is_symlink() or getattr(root, "is_junction", lambda: False)():
        raise ValueError("请将登陆器放在普通的实体文件夹中运行。")


def manifest_entries(root):
    known_root(root)
    data = read(root / MANIFEST)
    if not isinstance(data, dict) or data.get("version") != 1:
        raise ValueError("登陆器文件清单已损坏，请重新解压安装包。")
    for key, value in data["files"].items():
        rel = PurePosixPath(key)
        if (
            key != rel.as_posix()
            or rel.is_absolute()
            or ".." in rel.parts
            or any(ch in key for ch in "\\:")
            or not isinstance(value, str)
            or len(value) != 64
        ):
            raise ValueError("登陆器清单包含无效路径。")
        yield key, value


def digest(path):
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def choose_home(root, source, base):
    root = Path(root).resolve()
    source = Path(source).resolve()
    if not source.is_dir() or not (source / "launcher.exe").is_file():
        raise ValueError("请选择已安装的 1.1.12 客户端目录。")
    data_dir = source / "launcher_Data"
    if base:
        base = Path(base).resolve()
        if not base.is_dir():
            raise ValueError("所选副本存放目录不存在，请重新选择。")
        home = base / RUN_NAME
        if (
            base == root
            and root.stat().st_dev == source.stat().st_dev
            and root != source
            and not source.is_relative_to(root)
        ):
            home = root
    elif root == source or source.is_relative_to(root):
        home = root / RUN_NAME
    else:
        home = root
    if home == source or source.is_relative_to(home) or home.is_relative_to(data_dir):
        raise ValueError("副本存放位置不能选在原游戏的 launcher_Data 内，也不能直接作为原游戏目录的上级目录。")
    if home.parent.stat().st_dev != source.stat().st_dev:
        raise ValueError("请在「副本存放位置」选择与原游戏位于同一磁盘分区的文件夹，以便硬链接复用游戏资源。")
    regular_root(home)
    if home.exists() and home != root:
        if not (home / STAMP).is_file() or read(home / STAMP, {}).get("product") != "OF_SF-Player-1.1.12":
            raise ValueError("所选目录中已存在其他同名文件夹，请更换副本存放位置。")
    return home


def stage(root, home):
    known_root(root)
    if root == home:
        return
    if not home.is_dir():
        home.mkdir()
        save(home / STAMP, read(root / STAMP))
    for name, expected in manifest_entries(root):
        src, dst = root / name, home / name
        if not dst.resolve().is_relative_to(home) or dst.is_symlink():
            raise ValueError("工作目录包含非预期的符号链接。")
        if dst.is_file() and digest(dst) == expected:
            continue
        if digest(src) != expected:
            raise ValueError("登陆器文件校验失败，请重新解压完整安装包。")
        dst.parent.mkdir(parents=True, exist_ok=True)
        tmp = dst.with_name(".of-copy-" + uuid.uuid4().hex)
        try:
            shutil.copyfile(src, tmp)
            if digest(tmp) != expected:
                raise OSError("复制中的登陆器文件校验失败。")
            os.replace(tmp, dst)
        finally:
            tmp.unlink(missing_ok=True)
    save(home / MANIFEST, read(root / MANIFEST))


WORK_STAMP = ".of-player-work.json"
GENERATED = (
    "Client",
    ".client-preparing",
    "ClientSettings",
    "ClientSettingsPending",
    "State",
    "client-config.json",
    "server-addresses.json",
    "player-ports.json",
    ".launcher.pid",
    ".client-route.pending.json",
)


def own_work(home, create=False):
    stamp = read(home / WORK_STAMP, {})
    if stamp.get("product") == "OF_SF-Player-1.1.12" and len(stamp.get("instance", "")) == 32:
        return True
    if any((home / name).exists() for name in GENERATED):
        raise ValueError("该目录已包含其他程序的数据，请选择空的副本存放位置。")
    if create:
        save(home / WORK_STAMP, {"product": "OF_SF-Player-1.1.12", "instance": uuid.uuid4().hex})
    return False


def endpoints(home):
    path = home / "player-ports.json"
    current = read(path, {})
    if (
        all(type(current.get(k)) is int and 1024 <= current[k] <= 65535 for k in ("http", "game"))
        and current["http"] != current["game"]
    ):
        return current
    with socket.socket() as a, socket.socket() as b:
        a.bind(("127.0.0.1", 0))
        b.bind(("127.0.0.1", 0))
        current = dict(http=a.getsockname()[1], game=b.getsockname()[1])
    save(path, current)
    return current


def stop_gateway(home):
    marker = home / "State" / "frontend.json"
    data = read(marker)
    if data:
        stop_owned(home / "OverField-Server", marker.parent, marker, data)


def watcher(home, pid, drive=None):
    while (
        (home / ".launcher.pid").is_file()
        and (home / ".launcher.pid").read_text().strip() == str(pid)
        and is_running(home)
    ):
        time.sleep(1)
    for _ in range(45):
        try:
            with changing(home):
                stopped = not is_running(home)
                if stopped:
                    stop_gateway(home)
            if stopped:
                remove_subst(drive)
            return
        except (ValueError, OSError):
            time.sleep(1)


def remove_subst(drive):
    """Remove only the temporary drive this launcher created for an ASCII path."""
    if not drive:
        return
    try:
        subprocess.run(["subst", drive, "/D"], check=False, creationflags=subprocess.CREATE_NO_WINDOW)
    except (OSError, subprocess.SubprocessError):
        pass


def _is_subst_drive(drive):
    if os.name != "nt":
        return False
    import ctypes

    buf = ctypes.create_unicode_buffer(1024)
    if not ctypes.windll.kernel32.QueryDosDeviceW(drive, buf, len(buf)):
        return False
    return buf.value.startswith("\\??\\")


def ascii_home(home):
    """MelonLoader's native host cannot open UnityPlayer.dll under a non-ASCII path."""
    home = Path(home).absolute()
    if str(home).isascii():
        return home, None
    resolved = home.resolve()
    for letter in "ZYXWVUTSRQPONMLKJIHGFEDC":
        drive = letter + ":"
        root = Path(drive + "/")
        if root.exists():
            try:
                if (
                    _is_subst_drive(drive)
                    and root.resolve() == resolved
                    and ((root / STAMP).is_file() or (root / "Client/launcher.exe").is_file())
                ):
                    return root, drive
            except OSError:
                pass
            continue
        try:
            subprocess.run(["subst", drive, str(home)], check=True, creationflags=subprocess.CREATE_NO_WINDOW)
        except (OSError, subprocess.SubprocessError):
            continue
        if (root / STAMP).is_file() or (root / "Client/launcher.exe").is_file():
            return root, drive
        remove_subst(drive)
    raise ValueError("副本路径含中文字符且无法映射临时盘符，请将登陆器移至纯英文路径后重试。")


def channel_login_ready(home):
    client = Path(home) / "Client"
    return (
        (client / "version.dll").is_file()
        and (client / "MelonLoader/net6/MelonLoader.dll").is_file()
        and (client / "Mods/OFChannelLogin.dll").is_file()
    )


def requires_channel_login_mod(source):
    if not source:
        return False
    return requires_direct_login(for_build(short_text(Path(source) / "version")))


def channel_login_enabled(data, prefs, home=None, source=None):
    """Default all supported CN 1.1.12 channels (TapTap & BiliBili) to MelonLoader direct login."""
    manual = data.get("channelLoginManual")
    value = data.get("channelLogin")
    if manual is False and requires_channel_login_mod(source):
        return True
    if isinstance(value, bool):
        return value
    if prefs.get("channelLoginManual") is not True and requires_channel_login_mod(source):
        return True
    value = prefs.get("channelLogin")
    if isinstance(value, bool):
        return value
    return True


def launch(home, prefs, account, relaunch=False):
    source = prefs.get("source") or ""
    enabled = channel_login_enabled({}, prefs, home, source)
    verify_channel_mode(source, private_channel=enabled)
    real_home = Path(home).absolute()
    client_dir = real_home / "Client"
    melon_loaded = (client_dir / "version.dll").is_file()
    private_channel = bool(enabled)
    home, drive = ascii_home(real_home) if (enabled or melon_loaded) else (real_home, None)
    ports = endpoints(home)
    url = "http://127.0.0.1:" + str(ports["http"])
    python = home / "OverField-Server/runtime-win64/python.exe"
    command = [
        str(python),
        "-B",
        str(home / "client_tools/native_launch.py"),
        "relaunch" if relaunch else "launch",
        "--home",
        str(home),
        "--source",
        prefs["source"],
        "--endpoint",
        url,
        "--public-tls",
        prefs["publicTls"],
        "--compact-only",
        "--account-stdin",
        "--display",
        prefs.get("display", "game"),
    ]
    if private_channel:
        command.append("--private-channel-login")
    if prefs["caFile"]:
        command.extend(["--ca-file", prefs["caFile"]])
    env = dict(os.environ, OF_LOCAL_GAME_PORT=str(ports["game"]), PYTHONUTF8="1")
    env.update(OF_SF_REALM_URL=prefs["publicTls"], OF_SF_REALM_CA=prefs.get("caFile", ""))
    try:
        result = subprocess.run(
            command,
            input=json.dumps(account).encode(),
            env=env,
            cwd=home,
            check=False,
            stderr=subprocess.PIPE,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        if result.returncode:
            detail = (result.stderr or b"").decode("utf-8", errors="replace").strip()
            raise ValueError(detail or "启动未完成，请根据提示检查设置后重试。")
    finally:
        running = False
        try:
            running = is_running(home)
        except OSError:
            pass
        if running:
            pid = (home / ".launcher.pid").read_text().strip()
            watch_root = real_home.resolve()
            watch_py = watch_root / "OverField-Server/runtime-win64/python.exe"
            watch = [str(watch_py), "-B", str(watch_root / "client_tools/player_patch.py"), "watch", "--pid", pid]
            if drive:
                watch.extend(["--drive", drive])
            subprocess.Popen(
                watch,
                cwd=watch_root,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                close_fds=True,
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
        else:
            try:
                with changing(home):
                    stop_gateway(home)
            except (ValueError, OSError, subprocess.SubprocessError):
                pass
            finally:
                remove_subst(drive)


def remove_workspace_tree(dest):
    def retry(func, name, error):
        if not isinstance(error, PermissionError) or os.name != "nt" or not Path(name).is_file():
            raise error
        from private_channel_privacy import _unlink_readonly_windows

        _unlink_readonly_windows(Path(name))

    shutil.rmtree(dest, onexc=retry)


def uninstall(home):
    known_root(home)
    if not own_work(home):
        return
    if is_running(home):
        raise ValueError("游戏正在运行，请先从游戏菜单正常退出后再清除本机副本。")
    with changing(home):
        stop_gateway(home)
        config = read(home / "client-config.json", {})
        for child in ("Client", ".client-preparing"):
            dest = home / child
            if not dest.exists():
                continue
            regular_root(dest)
            stamp = read(dest / ".of-private-client.json", {})
            if not stamp.get("instance") or (child == "Client" and stamp["instance"] != config.get("instance")):
                raise ValueError("工作目录中的 Client 归属标识不匹配，已跳过删除以保护文件。")
        for child in ("Client", ".client-preparing", "ClientSettings", "ClientSettingsPending", "State"):
            dest = home / child
            if dest.exists():
                regular_root(dest)
                remove_workspace_tree(dest)
        for name in (
            "client-config.json",
            "server-addresses.json",
            "player-ports.json",
            ".launcher.pid",
            ".client-route.pending.json",
            PREFS,
        ):
            (home / name).unlink(missing_ok=True)
        (home / WORK_STAMP).unlink(missing_ok=True)


def can_defer_preparation(home, private_channel):
    """Decide whether to defer setup until launch. Launch still validates and repairs the copy."""
    client = home / "Client"
    if not (client / ".of-private-client.json").is_file() or not (home / "client-config.json").is_file():
        return False
    if not private_channel:
        return True
    from channel_login import find_dotnet_root, generated_assemblies_present

    return (
        channel_login_ready(home)
        and generated_assemblies_present(client)
        and (not (client / "GameAssembly.dll").is_file() or (client / "GameAssembly.dll").stat().st_size < 1024 * 1024 or find_dotnet_root(client, require_net6=True)[1] is not None)
    )


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "action",
        choices=("inspect", "check-launch", "prepare", "prepare-launch", "save", "launch", "relaunch", "uninstall", "watch"),
    )
    parser.add_argument("--pid", type=int)
    parser.add_argument("--drive")
    args = parser.parse_args()
    known_root(ROOT)
    if args.action == "watch":
        watcher(ROOT, args.pid, args.drive)
        return
    data = json.loads(sys.stdin.buffer.read(24577))
    prefs = read(ROOT / PREFS, {})
    if args.action in ("inspect", "check-launch"):
        selected = data.get("source")
        if not isinstance(selected, str) or not selected.strip():
            raise ValueError("请先选择游戏安装目录。")
        try:
            source = installed_source(selected)
        except RecognizedChannelError as recognized:
            if args.action == "check-launch":
                raise
            print(str(recognized))
            return
        if args.action == "check-launch":
            enabled = channel_login_enabled(data, prefs, None, source)
            channel = verify_channel_mode(source, private_channel=enabled)
            print(CHANNEL_INSPECT_NOTES[channel.name])
            return
        patch = short_text(source / MANIFEST_DIR / "PackageManifest_DefaultPackage.version")
        build = short_text(source / "version")
        record = record_for_build(build)
        label = (
            f"{record['channel']} {record.get('publisher_version') or record['build']}"
            if record
            else "TapTap 国服 PC 1.1.12"
        )
        channel = verify_channel_source(source)
        notes = CHANNEL_INSPECT_NOTES[channel.name]
        print(f"已核对 {label}（资源版本 {patch}）。{notes}")
        return
    if args.action == "uninstall":
        home = Path(prefs.get("home", str(ROOT))).resolve()
        allowed = {ROOT.resolve(), (ROOT / RUN_NAME).resolve()}
        if prefs.get("base"):
            allowed.add((Path(prefs["base"]).resolve() / RUN_NAME).resolve())
        if home not in allowed:
            raise ValueError("副本存放位置与已保存的设置不一致。")
        if home.exists() and (home / STAMP).is_file():
            uninstall(home)
        (ROOT / PREFS).unlink(missing_ok=True)
        print("已停止本机连接服务并清除隔离副本与连接设置，原版游戏与服务器存档不受影响。")
        return
    source = installed_source(data["source"])
    home = choose_home(ROOT, source, data.get("base", ""))
    enabled = channel_login_enabled(data, prefs, home, source)
    manual = bool(data.get("channelLoginManual", prefs.get("channelLoginManual", False)))
    if args.action in ("prepare", "prepare-launch", "launch", "relaunch"):
        verify_channel_mode(source, private_channel=enabled)
    else:
        verify_channel_source(source)
    address = player_address(data["publicTls"])
    ca_file = data.get("caFile", "").strip()
    if ca_file:
        ca = Path(ca_file).resolve()
        if not ca.is_file() or ca.stat().st_size > 1024 * 1024:
            raise ValueError("请选择服主提供的有效 PEM/CRT 证书文件。")
        ca_file = str(ca)
    old_home = Path(prefs.get("home", str(home))).resolve()
    if old_home != home and (old_home / "Client").is_dir():
        raise ValueError("更换副本存放位置前，请先点击「清除本机游戏副本」回收旧目录。")
    display = data.get("display", prefs.get("display", "game"))
    display_arguments(display)
    record = {
        "source": str(source),
        "base": str(data.get("base", "")),
        "home": str(home),
        "publicTls": address,
        "caFile": ca_file,
        "display": display,
        "channelLogin": enabled,
        "channelLoginManual": manual,
        "autoUpdate": bool(data.get("autoUpdate", prefs.get("autoUpdate", True))),
    }
    rows = [row for row in prefs.get("servers", []) if row.get("publicTls") != address]
    record["servers"] = [{"publicTls": address, "caFile": ca_file}, *rows[:23]]
    if args.action == "save":
        save(ROOT / PREFS, record)
        print("设置已保存。")
        return
    if args.action == "prepare-launch" and can_defer_preparation(home, enabled):
        print("已找到客户端副本，启动时将核对完整性。")
        return
    stage(ROOT, home)
    with changing(home):
        own_work(home, create=True)
    save(ROOT / PREFS, record)
    if home != ROOT:
        save(home / PREFS, record)
    if args.action in ("prepare", "prepare-launch"):
        from prepare_client import prepare_installed

        with changing(home):
            if is_running(home):
                print("当前游戏客户端正在运行。")
                return
            port = endpoints(home)["http"]
            result = prepare_installed(source, home, "http://127.0.0.1:" + str(port), compact_only=True)
            if enabled:
                from channel_login import ensure as ensure_channel_login

                ensure_channel_login(home / "Client")
            else:
                retire_channel_login(home / "Client")
        print(
            "客户端副本已就绪（硬链接复用 %.2f GiB，副本独立占用 %.2f GiB）。"
            % (result["sharedBytes"] / 2**30, result["privateBytes"] / 2**30)
        )
    else:
        launch(home, record, data["account"], args.action == "relaunch")


if __name__ == "__main__":
    if sys.stdout:
        sys.stdout.reconfigure(encoding="utf8", errors="replace")
    if sys.stderr:
        sys.stderr.reconfigure(encoding="utf8", errors="replace")
    try:
        main()
    except (OSError, ValueError, KeyError, RuntimeError, subprocess.SubprocessError) as error:
        print(str(error), file=sys.stderr)
        sys.exit(1)
