"""Launch the retail client copy with the player's chosen realm."""
import argparse
import contextlib
import ctypes
import errno
import hashlib
import http.client
import ipaddress
import json
import msvcrt
import os
from pathlib import Path
import re
import socket
import ssl
import subprocess
import sys
import time
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parent))
from channel_policy import DIRECT_LOGIN_REQUIRED_ERRORS, for_build, requires_direct_login, unsupported_build_reason
from native_endpoint import validate_endpoint
from prepare_client import ASSEMBLY, BUILD, LAUNCHER, channel_records, plain_path, prepare, save, sha, short_text
from realm_addresses import recent, ssh_address


def verify_channel_source(source):
    version = short_text(Path(source) / "version")
    reason = unsupported_build_reason(version)
    if reason is not None:
        raise ValueError(reason)
    channel = for_build(version)
    if channel is None:
        raise ValueError("无法确认客户端渠道版本。请在「设置 → 原游戏目录」选择 TapTap 或 B 站国服 1.1.12 客户端目录。")
    return channel


def verify_channel_mode(source, *, private_channel=False):
    channel = verify_channel_source(source)
    if requires_direct_login(channel) and not private_channel:
        raise ValueError(DIRECT_LOGIN_REQUIRED_ERRORS[channel.name])
    return channel


def retire_channel_login(client):
    from channel_login import remove_default

    remove_default(client)
    if (client / "Mods/OFChannelLogin.dll").exists():
        raise ValueError("游戏副本的 Mods 目录中存在未识别的 OFChannelLogin.dll，请先将其移开后再使用原版登录。")


LAUNCH_STAGE_TIMEOUT = 30
# Resource preflight also uses the initial account ticket's lifetime before reservation.
LAUNCH_TICKET_TIMEOUT = 60
# A launcher upgrade must restart gateways started with the previous environment.
GATEWAY_CONFIG_REVISION = b"preselected-realm-v5"
LOGIN_LOG_LIMIT = 128 * 1024
LOGIN_LOG_MARKERS = (
    (b"[OFChannelLogin] Game gateway login requested.", "gateway"),
    (b"[OFChannelLogin] No realm ticket in environment", "missing-session"),
    (b"[OFChannelLogin] Could not install:", "component-error"),
    (b"[OFChannelLogin] Could not prepare SDK state:", "component-error"),
    (b"[OFChannelLogin] Login callback failed:", "attempt-error"),
    (b"[OFChannelLogin] Direct LoginYield failed:", "attempt-error"),
    (b"[OFChannelLogin] Direct gateway session prepared for bilibili.", "bilibili-ready"),
    (b"[OFChannelLogin] Realm ticket installed for channel:", "initializing"),
)


def remote_pending_ticket(url, account):
    """Reserve a single-use realm launch ticket through the local loopback gateway."""
    try:
        receipt = json_call(
            url,
            "/local/v1/accounts/prepare",
            "POST",
            {"slot": account["slot"], "ticket": account["ticket"]},
            timeout=LAUNCH_TICKET_TIMEOUT,
        )
    except TimeoutError:
        raise ValueError(f"等待区服启动凭证超过 {LAUNCH_TICKET_TIMEOUT} 秒，请重新登录再试。") from None
    except RealmHttpError as error:
        if error.status < 500:
            raise ValueError("区服没有接受本次启动凭证。请重新登录区服后再启动游戏。") from None
        raise ValueError("获取区服启动凭证时连接中断。请重新登录区服后再启动游戏。") from None
    except (OSError, http.client.HTTPException):
        raise ValueError("获取区服启动凭证时连接中断。请重新登录区服后再启动游戏。") from None
    except RealmResponseError:
        raise ValueError("本机网关未确认区服启动凭证。请重新登录区服后再启动游戏。") from None
    pending = receipt.get("pending") if isinstance(receipt, dict) else None
    if not isinstance(pending, str) or not pending.startswith(("oft_", "ofh_")) or receipt.get("ok") is not True:
        raise ValueError("本机登录服务未返回有效的区服启动票据，请重新登录后重试。")
    return pending


def _login_log_checkpoint(file, size):
    sample_size = min(size, 256)
    file.seek(0)
    header = file.read(sample_size)
    file.seek(size - sample_size)
    return header, file.read(sample_size)


def recent_login_log(log):
    """Remember which log bytes existed before this game was launched."""
    try:
        with log.open("rb") as file:
            current = os.fstat(file.fileno())
            return current, _login_log_checkpoint(file, current.st_size)
    except FileNotFoundError:
        return None
    except OSError:
        # If the old log is locked, don't treat its existing bytes as current output.
        try:
            return log.stat(), None
        except FileNotFoundError:
            return None
        except OSError:
            return None, None


def realm_start_state(log, previous):
    try:
        with log.open("rb") as file:
            current = os.fstat(file.fileno())
            earliest = max(0, current.st_size - LOGIN_LOG_LIMIT)
            if previous is not None:
                old, checkpoint = previous
                if old is None:
                    return "log-unreadable"
                # A rewritten log can retain both the same file identity and its opening banner.
                if (
                    os.path.samestat(old, current)
                    and current.st_size >= old.st_size
                    and (checkpoint is None or checkpoint == _login_log_checkpoint(file, old.st_size))
                ):
                    earliest = max(earliest, old.st_size)
            file.seek(earliest)
            data = file.read(current.st_size - earliest)
    except FileNotFoundError:
        return "waiting"
    except OSError:
        return "log-unreadable"
    if not data:
        return "waiting"
    index, state = max((data.rfind(marker), state) for marker, state in LOGIN_LOG_MARKERS)
    return state if index >= 0 else "log-active"


def wait_for_realm_start(proc, log, previous):
    deadline = time.monotonic() + LAUNCH_STAGE_TIMEOUT
    while True:
        state = realm_start_state(log, previous)
        if state == "missing-session":
            raise ValueError("本次游戏未收到区服登录会话。请关闭游戏白框，再从本启动器重新登录区服。")
        if state == "component-error":
            raise ValueError("游戏的区服登录组件启动失败。请退出游戏，再从本启动器登录以重新检查组件。")
        if proc.poll() is not None:
            if state == "attempt-error":
                raise ValueError("区服登录初始化报错后游戏退出。请查看本次游戏启动日志。")
            raise ValueError("游戏在连接区服前退出。请在「设置」检查游戏客户端和 .NET 6.0 运行环境后重试。")
        if state == "gateway":
            return
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        time.sleep(min(0.25, remaining))
    if state == "bilibili-ready":
        raise ValueError(f"B 站客户端已初始化 OF_SF 区服会话，{LAUNCH_STAGE_TIMEOUT} 秒内还未发起区服连接。如果一直停在登录页，请退出游戏后再从 OF_SF 启动器连接。")
    if state == "initializing":
        raise ValueError(f"游戏已启动，{LAUNCH_STAGE_TIMEOUT} 秒内还未发起区服连接。首次加载可继续等候。如果一直停在白框，请退出游戏后再试。")
    if state == "attempt-error":
        raise ValueError(f"游戏日志记录了区服登录初始化错误，{LAUNCH_STAGE_TIMEOUT} 秒内未确认区服连接。请退出游戏并查看本次游戏启动日志。")
    if state == "log-unreadable":
        raise ValueError("启动器无法读取或核对本次游戏启动日志。若游戏停在白框，请先退出游戏。")
    if state == "log-active":
        raise ValueError(f"游戏已写入本次启动日志，但 {LAUNCH_STAGE_TIMEOUT} 秒内未记录区服登录组件启动。若游戏停在白框，请先退出游戏。")
    raise ValueError(f"游戏窗口已启动，{LAUNCH_STAGE_TIMEOUT} 秒内未确认区服登录组件加载。若出现白框，请先退出游戏，再从本启动器重新登录区服。")


@contextlib.contextmanager
def changing(home):
    home.mkdir(parents=True, exist_ok=True)
    with (home / ".launcher.lock").open("a+b") as owner:
        owner.seek(0)
        try:
            msvcrt.locking(owner.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            raise ValueError("另一份登陆器正在准备客户端文件，请稍候。") from None
        try:
            yield
        finally:
            owner.seek(0)
            msvcrt.locking(owner.fileno(), msvcrt.LK_UNLCK, 1)


class RealmHttpError(ValueError):
    def __init__(self, status, code=""):
        super().__init__("服务器未提供所需区服接口（HTTP %d）。" % status)
        self.status, self.code = status, code


class RealmResponseError(ValueError):
    pass


def json_call(url, path, method, body=None, *, timeout=None, headers=None, connect_timeout=None):
    u = urlsplit(url)
    cls = http.client.HTTPSConnection if u.scheme == "https" else http.client.HTTPConnection
    extra = {"context": ssl.create_default_context()} if u.scheme == "https" else {}
    if timeout is None:
        timeout = 20 if path == "/local/v1/accounts/attach" else 4
    c = cls(u.hostname, u.port, timeout=timeout, **extra)
    try:
        if connect_timeout is not None:
            c.timeout = connect_timeout
            c.connect()
            c.timeout = timeout
            c.sock.settimeout(timeout)
        payload = (json.dumps(body).encode("utf8") if body is not None else b"{}") if method == "POST" else None
        request_headers = {"Content-Type": "application/json", "Connection": "close", **(headers or {})}
        c.request(method, path, body=payload, headers=request_headers)
        response = c.getresponse()
        raw = response.read(65537)
        if response.status != 200:
            code = ""
            if len(raw) <= 65536:
                try:
                    error = json.loads(raw)
                    if isinstance(error, dict):
                        code = error.get("error", "")
                except (ValueError, RecursionError):
                    pass
            raise RealmHttpError(response.status, code)
        if len(raw) > 65536:
            raise RealmResponseError("区服响应超出大小限制。")
        try:
            return json.loads(raw)
        except (ValueError, RecursionError):
            raise RealmResponseError("区服返回了无法识别的响应。") from None
    finally:
        c.close()


def loopback(host):
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def is_running(home, *, conservative=False):
    try:
        pid = int((home / ".launcher.pid").read_text().strip())
    except (ValueError, OSError):
        return False
    import ctypes.wintypes as wt

    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
    k.OpenProcess.restype = wt.HANDLE
    k.QueryFullProcessImageNameW.argtypes = [wt.HANDLE, wt.DWORD, wt.LPWSTR, ctypes.POINTER(wt.DWORD)]
    k.CloseHandle.argtypes = [wt.HANDLE]
    h = k.OpenProcess(0x1000, False, pid)
    if not h:
        return conservative and ctypes.get_last_error() != 87  # ERROR_INVALID_PARAMETER: PID no longer exists.
    try:
        k.GetExitCodeProcess.argtypes = [wt.HANDLE, ctypes.POINTER(wt.DWORD)]
        code = wt.DWORD()
        if not k.GetExitCodeProcess(h, ctypes.byref(code)):
            return conservative
        if code.value != 259:
            return False
        buf = ctypes.create_unicode_buffer(32768)
        n = wt.DWORD(len(buf))
        if not k.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(n)):
            return conservative
        return Path(buf.value).resolve() == (home / "Client/launcher.exe").resolve()
    finally:
        k.CloseHandle(h)


def close_player(home):
    """Ask only the live, launcher-owned Unity window to close. Never force-terminate it."""
    if not is_running(home):
        return
    import ctypes.wintypes as wt

    pid = int((home / ".launcher.pid").read_text().strip())
    user = ctypes.WinDLL("user32", use_last_error=True)
    proc = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
    user.EnumWindows.argtypes = [proc, wt.LPARAM]
    user.GetWindowThreadProcessId.argtypes = [wt.HWND, ctypes.POINTER(wt.DWORD)]
    user.GetWindow.argtypes = [wt.HWND, wt.UINT]
    user.GetWindow.restype = wt.HWND
    user.IsWindowVisible.argtypes = [wt.HWND]
    user.PostMessageW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
    sent = []

    @proc
    def visit(window, unused):
        owner = wt.DWORD()
        user.GetWindowThreadProcessId(window, ctypes.byref(owner))
        if owner.value == pid and user.IsWindowVisible(window) and not user.GetWindow(window, 4):
            kind = ctypes.create_unicode_buffer(128)
            title = ctypes.create_unicode_buffer(128)
            user.GetClassNameW(window, kind, len(kind))
            user.GetWindowTextW(window, title, len(title))
            if kind.value != "UnityWndClass" and title.value != "开放空间":
                return True
            if user.PostMessageW(window, 0x10, 0, 0):
                sent.append(True)
                return False
        return True

    user.EnumWindows(visit, 0)
    if sent:
        for _ in range(120):
            if not is_running(home):
                return
            time.sleep(0.1)
    raise ValueError("请先在游戏窗口确认退出，再重新应用连接设置。")


def remote_settings(args):
    if getattr(args, "public_tls", None):
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "OverField-Server" / "app"))
        from player_tls_channels import player_address

        if args.remote_ssh or args.remote_profile or args.local_server:
            raise ValueError("公开区服地址只能单独使用。")
        if args.action in ("launch", "relaunch") and not args.account_stdin:
            raise ValueError("请先登录所选区服的独立账号。")
        return {
            "publicTls": player_address(args.public_tls),
            "caFile": str(args.ca_file.resolve()) if args.ca_file else None,
        }
    target = (args.remote_ssh or "").strip()
    if not target:
        if args.remote_profile or args.remote_ssh_port or args.remote_pair_first:
            raise ValueError("远端配置缺少 SSH 目标地址。")
        return {}
    target, port = ssh_address(target, args.remote_ssh_port)
    if getattr(args, "account_stdin", False) or (
        not args.remote_profile and getattr(args, "action", "launch") in ("prepare", "bookmark")
    ):
        return {"remoteSsh": target, "remoteSshPort": port, "remotePairFirst": False}
    if not args.remote_profile:
        raise ValueError("请先登录该 SSH 区服账号，或选择服主导出的个人档案。")
    if not args.remote_profile.is_file() or args.remote_profile.stat().st_size > 16384:
        raise ValueError("请选择服主导出的区服个人档案 JSON。")
    profile = args.remote_profile.resolve()
    try:
        public = json.loads(profile.read_bytes())
        if public.get("realm") != "overfield-local-v1" or not re.fullmatch(r"ofp_[0-9a-f]{32}", public.get("slot", "")):
            raise ValueError()
    except (AttributeError, TypeError, ValueError):
        raise ValueError("所选文件与远端区服个人档案格式不匹配。") from None
    return {
        "remoteSsh": target,
        "remoteProfile": str(profile),
        "remoteSshPort": port,
        "remotePairFirst": bool(args.remote_pair_first),
        "slot": public["slot"],
    }


def realm_state(home, remote):
    if not remote:
        return home / "State" / "realm"
    alias = (
        [remote["publicTls"], "tls-native"]
        if "publicTls" in remote
        else [remote["remoteSsh"], remote["remoteSshPort"], remote.get("slot", "native-accounts")]
    )
    label = hashlib.sha256(json.dumps(alias).encode()).hexdigest()[:20]
    return home / "State" / ("remote-" + label)


def managed_game_port():
    value = os.getenv("OF_LOCAL_GAME_PORT", "11033")
    if not value.isascii() or not value.isdigit() or not 1 <= int(value) <= 65535:
        raise ValueError("本机玩法端口须在 1 到 65535 之间。")
    return int(value)


class GatewayPortUnavailable(ValueError):
    def __init__(self, port):
        super().__init__(f"本机端口 {port} 已被系统保留或被其他程序占用。")
        self.port = port


def _bind_gateway_port(listener, host, port):
    if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
    try:
        listener.bind((host, port))
    except OSError as error:
        if error.errno in (errno.EACCES, errno.EADDRINUSE) or getattr(error, "winerror", None) in (10013, 10048):
            raise GatewayPortUnavailable(port) from error
        raise


def allocate_gateway_ports():
    with socket.socket() as dispatch, socket.socket() as gameplay:
        for listener in (dispatch, gameplay):
            _bind_gateway_port(listener, "127.0.0.1", 0)
        return {"http": dispatch.getsockname()[1], "game": gameplay.getsockname()[1]}


def _check_gateway_ports(host, http_port, game_port):
    with socket.socket() as dispatch, socket.socket() as gameplay:
        _bind_gateway_port(dispatch, host, http_port)
        _bind_gateway_port(gameplay, host, game_port)


def revision(server, url, state, remote, account_native=False, *, client_source=None, private_channel=False,
             game_port=None):
    game_port = managed_game_port() if game_port is None else game_port
    version = hashlib.sha256()
    app = server / "app"
    for file in sorted([*app.rglob("*.py"), *(app / "client_builds").glob("*.json")]):
        version.update(file.relative_to(app).as_posix().encode("utf8"))
        version.update(file.read_bytes())
    version.update((server / "of.py").read_bytes())
    source = [str(client_source.resolve()), short_text(client_source / "version")] if client_source else None
    version.update(GATEWAY_CONFIG_REVISION)
    version.update(
        json.dumps(
            [url, str(state.resolve()), remote, account_native, game_port, source, bool(private_channel)],
            sort_keys=True,
        ).encode()
    )
    return version.hexdigest()[:32]


def endpoint_status(url):
    try:
        # Winsock can spend seconds probing a closed loopback port. Only shorten
        # the dial; a listener that accepted us still gets its full reply budget.
        reply = json_call(url, "/healthz", "GET", connect_timeout=0.35)
    except (ConnectionError, TimeoutError):
        return {}
    except (RealmHttpError, RealmResponseError, http.client.HTTPException):
        raise GatewayPortUnavailable(urlsplit(url).port or 80) from None
    if (not isinstance(reply, dict) or reply.get("service") != "overfield-local-v1"
            or reply.get("nativeBuild") != "online-pc-1.1.12"):
        raise GatewayPortUnavailable(urlsplit(url).port or 80)
    return reply


def stop_owned(server, state_dir, marker, old):
    url = old["url"]
    if not loopback(urlsplit(url).hostname):
        raise ValueError("本机服务状态记录中的监听地址无效。")
    status = endpoint_status(url)
    if not status:
        return
    if not old.get("tag") or status.get("nativeSession") != old["tag"]:
        raise GatewayPortUnavailable(urlsplit(url).port or 80)
    state = Path(old["state"]).resolve()
    if state.parent != state_dir.resolve() or not re.fullmatch(r"(?:realm|remote-[a-f0-9]{20})", state.name):
        raise ValueError("本机区服状态路径不匹配。")
    subprocess.run(
        [sys.executable, "-B", str(server / "of.py"), "--state", str(state), "stop"],
        cwd=server,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=subprocess.CREATE_NO_WINDOW,
        check=True,
        timeout=6,
    )
    active = state.with_name(f".{state.name}.active")
    for _ in range(60):
        if not active.exists() and not endpoint_status(url):
            return
        time.sleep(0.15)
    raise ValueError("上一场游戏会话仍在收尾保存，请稍后再试。")


def local_start(home, tools, src, url, remote, account_native=False, private_channel=False, *, game_port=None):
    channel = verify_channel_mode(src, private_channel=private_channel)
    version = channel.build
    record = next((row for row in channel_records() if row["build"] == version), None)
    assembly = plain_path(src / "GameAssembly.dll")
    launcher = plain_path(src / "launcher.exe")
    if record is not None and for_build(version) is not None:
        expected_assembly = record["files"]["GameAssembly.dll"]
        expected_launcher = record["files"]["launcher.exe"]
    elif version == BUILD:
        expected_assembly = ASSEMBLY
        expected_launcher = LAUNCHER
    else:
        expected_assembly = expected_launcher = None
    if (
        expected_assembly is None
        or not assembly.is_file()
        or not launcher.is_file()
        or sha(assembly) != expected_assembly
        or sha(launcher) != expected_launcher
    ):
        raise ValueError("客户端核心执行文件校验不通过，请确认原游戏安装目录完整且未被篡改。")

    endpoint = urlsplit(url)
    bind_host = endpoint.hostname or ""
    if endpoint.scheme != "http" or not loopback(bind_host):
        raise ValueError("自动运行的本机登录服务必须使用 http://127.0.0.1:端口。")
    http_port = endpoint.port or 80
    game_port = managed_game_port() if game_port is None else game_port
    if http_port == game_port:
        raise GatewayPortUnavailable(http_port)
    state = realm_state(home, remote)
    state.parent.mkdir(exist_ok=True)
    marker = state.parent / "frontend.json"
    desired = revision(tools, url, state, remote, account_native, client_source=src,
                       private_channel=private_channel, game_port=game_port)
    previous = json.loads(marker.read_bytes()) if marker.exists() else {}
    if previous and (previous.get("tag") != desired or previous.get("url") != url):
        try:
            stop_owned(tools, state.parent, marker, previous)
        except GatewayPortUnavailable:
            if previous["url"] == url:
                raise
    status = endpoint_status(url)
    if status:
        if status.get("nativeSession") == desired:
            return
        raise GatewayPortUnavailable(http_port)
    _check_gateway_ports(bind_host, http_port, game_port)
    # Use the same realm-ticket auth as the one-click server, independent of inherited settings.
    env = {key: value for key, value in os.environ.items() if not key.upper().startswith("OF_")}
    env.update(
        OF_BIND=bind_host,
        OF_GAME_HOST="127.0.0.1",
        OF_CLIENT_ROOT=str(src),
        OF_HTTP_PORT=str(http_port),
        OF_HTTP_HOSTS="localhost,127.0.0.1," + bind_host,
        OF_DISPATCH_URL=url,
        OF_GAME_PORT=str(game_port),
        OF_STAGE_DIAGNOSTICS="1",
        OF_NATIVE_SESSION=desired,
        OF_NATIVE_PICKER="launcher",
        OF_ACCOUNT_REGISTRATION="open",
        OF_PRIVATE_CLIENT_EXE=str((src / "launcher.exe").resolve()),
    )
    if account_native:
        env["OF_ACCOUNT_NATIVE"] = "1"
    if remote.get("publicTls"):
        if not account_native:
            raise ValueError("公开区服须使用本服注册的独立账号登录。")
        env.update(OF_PLAYER_REALM_TLS=remote["publicTls"], OF_REMOTE_ACCOUNT_NATIVE="1")
        if remote.get("caFile"):
            env["OF_PLAYER_REALM_CA"] = remote["caFile"]
    elif remote:
        env["OF_REMOTE_SSH_TARGET"] = remote["remoteSsh"]
        if account_native:
            env["OF_REMOTE_ACCOUNT_NATIVE"] = "1"
        else:
            env["OF_REMOTE_PROFILE"] = remote["remoteProfile"]
            env["OF_REMOTE_PAIR_FIRST"] = "1" if remote["remotePairFirst"] else "0"
        isolated_ssh = os.environ.get("OF_REMOTE_SSH_CONFIG")
        if isolated_ssh:
            env["OF_REMOTE_SSH_CONFIG"] = isolated_ssh
        if remote["remoteSshPort"]:
            env["OF_REMOTE_SSH_PORT"] = str(remote["remoteSshPort"])
    proc = subprocess.Popen(
        [sys.executable, "-B", str(tools / "of.py"), "--state", str(state), "start"],
        env=env,
        cwd=tools,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=subprocess.CREATE_NO_WINDOW,
        close_fds=True,
    )
    try:
        for _ in range(120):
            if proc.poll() is not None:
                # A port can become occupied between the initial check and the gateway bind.
                _check_gateway_ports(bind_host, http_port, game_port)
                raise ValueError("本机区服网关启动失败，请检查区服配置与客户端资源完整性。")
            status = endpoint_status(url)
            if status:
                if status.get("nativeSession") != desired:
                    raise ValueError("派发端口上的服务与本次启动配置不一致。")
                save(marker, {"tag": desired, "url": url, "state": str(state)})
                return
            time.sleep(0.25)
        raise ValueError("等待本机区服网关就绪超时，请重试。")
    except BaseException:
        if remote.get("publicTls") and proc.poll() is None:
            proc.terminate()
            proc.wait(timeout=5)
        raise


def preflight(url):
    # The first region query can build the selected realm's resource pack.
    if not loopback(urlsplit(url).hostname):
        raise ValueError("客户端仅支持通过本机回环网关接入远端区服。")
    deadline = time.monotonic() + LAUNCH_STAGE_TIMEOUT
    timeout = LAUNCH_STAGE_TIMEOUT
    for attempt in range(3):
        try:
            info = json_call(url, "/dispatch/region_info", "POST", timeout=timeout,
                             headers={"X-OF-Refresh-Resource-Plan": "1"})
            break
        except TimeoutError:
            raise ValueError(f"准备区服游戏资源超过 {LAUNCH_STAGE_TIMEOUT} 秒，请稍后重试。") from None
        except RealmHttpError as error:
            if error.code == "resource_tls_invalid":
                raise ValueError("读取区服资源时连接校验未通过，请粘贴服主发来的最新联机地址。") from None
            if error.code == "resource_plan_invalid":
                raise ValueError("区服的资源方案未通过校验。请检查客户端版本或联系服主核对资源版本。") from None
            if error.code == "resource_prepare_error":
                raise ValueError("本机网关处理区服资源时发生异常。请检查启动日志中的资源准备记录。") from None
            if error.status != 503:
                raise
            failure = "所选区服的游戏资源暂时无法准备（HTTP 503）。请稍后再连接。"
        except (ConnectionError, http.client.IncompleteRead, http.client.BadStatusLine):
            failure = "准备区服游戏资源时，本机网关连接中断。请稍后再连接。"
        except RealmResponseError:
            raise ValueError("本机网关返回了无法识别的区服资源响应。请重新打开启动器后再连接。") from None
        # The gateway can return 503 when the selected realm's resource reads briefly fail.
        # Retry discovery before requesting a one-time account ticket, within the same deadline.
        if attempt == 2 or deadline - time.monotonic() <= 0.5:
            raise ValueError(failure) from None
        time.sleep(0.4)
        timeout = deadline - time.monotonic()
        if timeout <= 0:
            raise ValueError(f"准备区服游戏资源超过 {LAUNCH_STAGE_TIMEOUT} 秒，请稍后重试。") from None
    port = info.get("gate_tcp_port") if isinstance(info, dict) else None
    if isinstance(port, str) and re.fullmatch(r"[0-9]{1,5}", port):
        port = int(port)
    if (
        not isinstance(info, dict)
        or not info.get("status")
        or not info.get("is_server_open")
        or not isinstance(info.get("gate_tcp_ip"), str)
        or type(port) is not int
        or not 0 < port < 65536
    ):
        raise ValueError("区服未返回可用的玩法网关，请确认区服已开放。")
    if not loopback(info["gate_tcp_ip"]):
        raise ValueError("客户端仅支持通过本机回环网关接入远端区服。")
    return info


def display_arguments(mode):
    if mode == "game":
        return ["-window-mode", "borderless"]
    if mode == "borderless":
        return ["-window-mode", "borderless", "-screen-fullscreen", "1"]
    if mode == "window":
        return ["-screen-fullscreen", "0", "-screen-width", "1280", "-screen-height", "720"]
    raise ValueError("请选择有效的游戏显示模式。")


def main():
    if sys.stdout:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    if sys.stderr:
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=("prepare", "launch", "bookmark", "relaunch"))
    parser.add_argument("--home", type=Path, required=True)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--endpoint", required=True)
    parser.add_argument("--managed-ports", action="store_true")
    parser.add_argument("--local-server", action="store_true")
    parser.add_argument("--account-stdin", action="store_true")
    parser.add_argument("--private-channel-login", action="store_true")
    parser.add_argument("--progress", action="store_true")
    parser.add_argument("--public-tls")
    parser.add_argument("--ca-file", type=Path)
    parser.add_argument("--compact-only", action="store_true")
    parser.add_argument("--display", choices=("game", "borderless", "window"), default="game")
    parser.add_argument("--remote-ssh")
    parser.add_argument("--remote-profile", type=Path)
    parser.add_argument("--remote-ssh-port", type=int)
    parser.add_argument("--remote-pair-first", action="store_true")
    args = parser.parse_args()
    progress = None
    if args.progress:
        from channel_login import launcher_progress

        progress = launcher_progress

    def report(stage, message):
        if progress:
            if args.action in ("launch", "relaunch"):
                message = f"launch:{stage}:{message}"
            progress(message)
        else:
            print(message, flush=True)

    def resource_report(message, **_):
        report("resources", message)

    remote = remote_settings(args)
    home = args.home.absolute()
    url = validate_endpoint(args.endpoint)
    src = args.source.absolute()
    if args.local_server and not loopback(urlsplit(url).hostname):
        raise ValueError("连接远程区服时请取消勾选「在本机运行区服」。")
    if not loopback(urlsplit(url).hostname):
        raise ValueError("远端玩法服务须通过本机回环网关接入，请填写回环派发地址。")
    if args.action == "prepare":
        verify_channel_source(src)
    elif args.action in ("launch", "relaunch"):
        verify_channel_mode(src, private_channel=bool(args.private_channel_login))
    account = None
    if args.account_stdin:
        if args.action not in ("launch", "relaunch") or (not remote and not args.local_server):
            raise ValueError("请在本机或远端区服模式下使用区服账号启动。")
        raw = sys.stdin.buffer.read(8193)
        if len(raw) > 8192:
            raise ValueError("区服登录会话无效，请重新登录。")
        try:
            account = json.loads(raw)
        except ValueError:
            raise ValueError("区服登录会话无效，请重新登录。") from None
        if not isinstance(account, dict) or not isinstance(account.get("ticket"), str) or not 16 <= len(account["ticket"]) <= 2048:
            raise ValueError("区服登录会话无效，请重新登录。")
        if remote and not re.fullmatch(r"ofp_[0-9a-f]{32}", str(account.get("slot", ""))):
            raise ValueError("区服账号会话信息不完整，请重新登录。")
    if args.action in ("launch", "relaunch") and args.private_channel_login and account is None:
        raise ValueError("请先在 OF_SF 登陆器登录区服账号，再进入游戏。")
    with changing(home):
        if args.action == "bookmark":
            recent(home, url, args.local_server, remote)
            print("服务器地址已保存，下次启动可直接选择。")
            return
        if args.action == "relaunch" and is_running(home):
            close_player(home)
        if is_running(home):
            raise ValueError("游戏客户端正在运行，请先在游戏内正常退出后再试。")
        private_channel = bool(account is not None and args.private_channel_login)

        def configure_copy(endpoint):
            meta = prepare(src, home, endpoint, progress=resource_report, compact_only=args.compact_only)
            for key in ("remoteSsh", "remoteProfile", "remoteSshPort", "remotePairFirst", "publicTls", "caFile"):
                meta.pop(key, None)
            meta.update({k: v for k, v in remote.items() if k != "slot" and v is not None})
            meta["localServer"] = bool(args.local_server and not remote)
            if args.action in ("launch", "relaunch"):
                meta["privateAccountLogin"] = account is not None
                meta["privateChannelLogin"] = private_channel
            save(home / "client-config.json", meta)

        resource_report("正在复核游戏副本…")
        configure_copy(url)
        if args.action == "prepare":
            recent(home, url, args.local_server, remote)
            print("区服地址已保存：" + url)
            return
        client = home / "Client"
        if private_channel:
            from channel_login import ensure, startup_components_available

            ensure(client, progress=resource_report if progress else None)
            if not startup_components_available(client):
                raise ValueError("OF_SF 区服启动组件未就绪，游戏尚未打开。请在启动器设置中检查客户端和运行环境。")
        else:
            retire_channel_login(client)
            if (client / "version.dll").is_file():
                from channel_login import repair_runtime

                repair_runtime(client, progress=resource_report if progress else None)
        game = client / "launcher.exe"
        child_env = {key: value for key, value in os.environ.items() if not key.upper().startswith("OF_SF_")}
        if (client / "version.dll").is_file():
            from channel_login import DOTNET_MISSING_MSG, find_dotnet_root, set_dotnet_child_runtime
            from windows_paths import ascii_directory

            runtime_home = ascii_directory(home)
            game = runtime_home / "Client/launcher.exe"
            bundle_dir = runtime_home / "State/dotnet-bundle"
            bundle_dir.mkdir(parents=True, exist_ok=True)
            child_env["DOTNET_BUNDLE_EXTRACT_BASE_DIR"] = str(bundle_dir)
            child_env["NO_COLOR"] = "1"
            _, dotnet_root = find_dotnet_root(client, require_net6=True)
            if dotnet_root is not None:
                set_dotnet_child_runtime(child_env, dotnet_root)
            elif private_channel:
                raise ValueError(DOTNET_MISSING_MSG)
            cur_temp = child_env.get("TEMP", "")
            if not cur_temp or not cur_temp.isascii() or not Path(cur_temp).is_dir():
                temp_dir = runtime_home / "State/temp"
                temp_dir.mkdir(parents=True, exist_ok=True)
                child_env["TEMP"] = child_env["TMP"] = str(temp_dir)
        if args.local_server or remote:
            resource_report("正在启动本机区服连接服务…" if remote else "正在启动本机区服…")
            game_port = managed_game_port()
            replacement = None
            for attempt in range(3):
                try:
                    local_start(
                        home, home / "OverField-Server", client, url, remote,
                        account_native=account is not None, private_channel=private_channel, game_port=game_port,
                    )
                    break
                except GatewayPortUnavailable as error:
                    if not args.managed_ports or attempt == 2:
                        raise
                    resource_report(f"本机端口 {error.port} 暂不可用，正在重新分配…")
                    replacement = allocate_gateway_ports()
                    url = f"http://127.0.0.1:{replacement['http']}"
                    game_port = replacement["game"]
                    configure_copy(url)
            if replacement is not None:
                save(home / "player-ports.json", replacement)
        recent(home, url, args.local_server, remote)
        resource_report("正在同步区服的资源清单…")
        preflight(url)
        if private_channel and remote:
            resource_report("正在等待区服签发游戏启动凭证…")
            account["ticket"] = remote_pending_ticket(url, account)
        report("client", "区服连接已就绪，正在启动游戏客户端…")
        if private_channel:
            if not re.fullmatch(r"(?:oft|ofh)_[A-Za-z0-9_-]{43}", account["ticket"]):
                raise ValueError("区服启动票据格式无效，请重新登录区服账号。")
            channel = verify_channel_source(src).name
            child_env.update(
                OF_SF_SLOT=account["slot"],
                OF_SF_TICKET=account["ticket"],
                OF_SF_NICKNAME=str(account.get("nickname", "")),
                OF_SF_CHANNEL=channel,
                NO_PROXY="127.0.0.1,localhost,::1",
                no_proxy="127.0.0.1,localhost,::1",
            )
            report("client", "已启用区服直连票据，正在直接进入游戏…")
        login_log = client / "MelonLoader/Latest.log"
        previous_log = recent_login_log(login_log) if private_channel else None
        proc = subprocess.Popen(
            [str(game), *display_arguments(args.display)],
            cwd=game.parent,
            close_fds=True,
            env=child_env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        if progress:
            report("client", "游戏进程已启动，正在等待客户端连接区服…")
        if account is not None and not private_channel:
            try:
                payload = {"ticket": account["ticket"], "pid": proc.pid}
                if remote:
                    payload["slot"] = account["slot"]
                receipt = json_call(url, "/local/v1/accounts/attach", "POST", payload)
                if receipt.get("ok") is not True:
                    raise ValueError("未能完成游戏进程绑定。")
            except (OSError, ValueError, http.client.HTTPException):
                (home / ".launcher.pid").write_text(str(proc.pid), encoding="ascii")
                raise ValueError("本机连接服务未确认账号与游戏进程绑定，请先退出游戏后重新登录再试。") from None
            finally:
                account.clear()
            print("区服账号已绑定至当前游戏进程。", flush=True)
        elif account is not None:
            account.clear()
        (home / ".launcher.pid").write_text(str(proc.pid), encoding="ascii")
        if private_channel:
            wait_for_realm_start(proc, login_log, previous_log)
            print("游戏窗口已打开，正在连接所选区服。", flush=True)
        else:
            time.sleep(0.45)
            if proc.poll() is not None:
                raise ValueError("游戏客户端启动后立即退出，请检查是否已有游戏实例正在运行。")
            print("游戏窗口已打开。", flush=True)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError, http.client.HTTPException) as exc:
        print(str(exc), file=sys.stderr)
        sys.exit(1)
