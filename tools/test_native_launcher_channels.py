"""Exercise CN 1.1.12 realm login, legacy settings, and unsupported channel handling."""
import argparse
from contextlib import ExitStack, nullcontext, redirect_stdout
from hashlib import sha256
from io import BytesIO, StringIO, TextIOWrapper
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch


MELON_HOST_FILES = (
    "version.dll",
    "MelonLoader/net6/MelonLoader.dll",
    "MelonLoader/net6/Il2CppInterop.Generator.dll",
    "MelonLoader/Dependencies/Il2CppAssemblyGenerator/Il2CppAssemblyGenerator.dll",
    "MelonLoader/Dependencies/SupportModules/Il2Cpp.dll",
)


def client_source(path, build):
    path.mkdir()
    (path / "version").write_text(build + "\n", encoding="utf-8")
    return path


def invalid(action, detail):
    try:
        action()
    except ValueError as error:
        assert detail in str(error), str(error)
    else:
        raise AssertionError("The unsupported login proceeded")


def fixture_input(data):
    return TextIOWrapper(BytesIO(json.dumps(data).encode("utf-8")), encoding="utf-8")


def run(root):
    from channel_policy import BILIBILI, STEAM_BUILD, TAPTAP
    import native_launch as native
    import player_patch as launcher

    root.mkdir(exist_ok=True)
    tap = client_source(root / "tap", TAPTAP.build)
    bili = client_source(root / "bili", BILIBILI.build)
    steam = client_source(root / "steam", STEAM_BUILD)
    unknown = client_source(root / "unknown", "2026-10-24-12-00-59")
    absent = root / "no-source"
    home = root / "untouched"
    realm = "https://localhost:18443"
    local = "http://127.0.0.1:18881"
    account = {"slot": "ofp_" + "1" * 32, "ticket": "oft_" + "a" * 43, "nickname": "双端测试"}

    # Both TapTap and BiliBili now require MelonLoader direct mode (official channel servers shut down); Steam is rejected in all modes.
    assert native.verify_channel_mode(tap, private_channel=True) is TAPTAP
    assert native.verify_channel_mode(bili, private_channel=True) is BILIBILI

    invalid(lambda: native.verify_channel_mode(tap, private_channel=False), "官服")
    invalid(lambda: native.verify_channel_mode(bili, private_channel=False), "B 站")
    invalid(lambda: native.verify_channel_mode(steam, private_channel=False), "暂不支持 Steam")
    invalid(lambda: native.verify_channel_mode(steam, private_channel=True), "暂不支持 Steam")
    for bad in (unknown, absent):
        invalid(lambda: native.verify_channel_mode(bad, private_channel=False), "无法确认")
        invalid(lambda: native.verify_channel_mode(bad, private_channel=True), "无法确认")

    # Unsupported sources must be rejected before allocating ports or launching a child.
    for source, detail in (
        (steam, "暂不支持 Steam"),
        (unknown, "无法确认"),
        (absent, "无法确认"),
    ):
        pref = {
            "source": str(source),
            "publicTls": realm,
            "caFile": "",
        }
        with patch.object(launcher, "endpoints", side_effect=AssertionError("allocated a gateway port")), \
             patch.object(launcher.subprocess, "run", side_effect=AssertionError("started a launcher child")):
            for relaunch in (False, True):
                invalid(lambda: launcher.launch(home, pref, account, relaunch), detail)

    with patch.object(launcher, "known_root"), \
         patch.object(launcher, "installed_source", side_effect=lambda path: Path(path)), \
         patch.object(launcher, "stage", side_effect=AssertionError("staged a client")), \
         patch.object(launcher, "endpoints", side_effect=AssertionError("allocated a gateway port")), \
         patch.object(launcher, "launch", side_effect=AssertionError("started the game")):
        for ch_src in (tap, bili):
            legacy = {"source": str(ch_src), "channelLogin": False, "channelLoginManual": True}
            with patch.object(sys, "argv", ["player_patch", "check-launch"]), \
                 patch.object(sys, "stdin", fixture_input(legacy)), \
                 redirect_stdout(StringIO()) as output:
                launcher.main()
                assert "直连" in output.getvalue()
        for ch_src, detail, ch_flag in (
            (steam, "暂不支持 Steam", False),
            (steam, "暂不支持 Steam", True),
        ):
            with patch.object(sys, "argv", ["player_patch", "check-launch"]), \
                 patch.object(sys, "stdin", fixture_input({"source": str(ch_src), "channelLogin": ch_flag, "channelLoginManual": True})):
                invalid(launcher.main, detail)
        older_build = launcher.RecognizedChannelError("已识别旧版 B 站客户端")
        with patch.object(launcher, "installed_source", side_effect=older_build):
            with patch.object(sys, "argv", ["player_patch", "check-launch"]), \
                 patch.object(sys, "stdin", fixture_input({"source": str(bili)})):
                invalid(launcher.main, "旧版 B 站")
    assert not home.exists()

    for action in ("launch", "relaunch"):
        args = ["native_launch", action, "--source", str(tap), "--home", str(home),
                "--endpoint", local, "--local-server", "--private-channel-login"]
        with patch.object(sys, "argv", args), \
             patch.object(native, "changing", side_effect=AssertionError("prepared a workspace without login")):
            invalid(native.main, "先在 OF_SF 登陆器登录区服账号")

    # Legacy off preferences must still hand off a realm login on both supported channels.
    observed = []

    def run_child(command, **kwargs):
        assert json.loads(kwargs["input"]) == account
        observed.append(list(command))
        return subprocess.CompletedProcess(command, 0)

    with patch.object(launcher, "endpoints", return_value={"http": 18881, "game": 11033}), \
         patch.object(launcher, "is_running", return_value=False), \
         patch.object(launcher, "changing"), \
         patch.object(launcher, "stop_gateway"), \
         patch.object(launcher.subprocess, "run", side_effect=run_child):
        tap_prefs = {"source": str(tap), "publicTls": realm, "caFile": "", "display": "window",
                     "channelLogin": False, "channelLoginManual": True}
        tap_direct_prefs = {"source": str(tap), "publicTls": realm, "caFile": "", "display": "window",
                            "channelLogin": True, "channelLoginManual": True}
        bili_prefs = {"source": str(bili), "publicTls": realm, "caFile": "", "display": "window",
                      "channelLogin": False, "channelLoginManual": True}
        launcher.launch(home, tap_prefs, account, False)
        launcher.launch(home, tap_direct_prefs, account, False)
        launcher.launch(home, bili_prefs, account, True)

    assert all(Path(cmd[cmd.index("--home") + 1]) == home.absolute() for cmd in observed)
    assert "--private-channel-login" in observed[0]
    assert "--private-channel-login" in observed[1]
    assert "--managed-ports" in observed[1] and "--managed-ports" in observed[2]
    assert "--private-channel-login" in observed[2] and observed[2][3] == "relaunch"
    for cmd in observed:
        assert account["ticket"] not in " ".join(cmd)

    preparation_before_auth(root, tap, bili, realm)
    launch_stage_timeout(local, account)
    resource_preflight_retries(local)
    realm_start_diagnostics(root)
    direct_handoff(root, tap, "taptap", realm, local, dict(account), blocked_port=50320)
    direct_handoff(root, bili, "bilibili", realm, local, dict(account))
    gateway_keeps_official_verifier_disabled(root)
    revision_follows_source(root, tap, realm, local)
    cleanup_keeps_unrelated_mods(root)
    print("PASS dual-channel launch policies (TapTap & BiliBili MelonLoader direct default, Steam rejected), ticket handoff, and gateway revision.")


def launch_stage_timeout(url, account):
    import native_launch as native

    with patch.object(native.http.client, "HTTPConnection") as connection:
        connection.return_value.getresponse.side_effect = TimeoutError("timed out")
        invalid(lambda: native.preflight(url), "准备区服游戏资源超过 30 秒")
        invalid(lambda: native.remote_pending_ticket(url, account), "等待区服启动凭证超过 60 秒")
        assert native.endpoint_status(url) == {}
        assert [call.kwargs["timeout"] for call in connection.call_args_list] == [30, 60, 4]
        connection.return_value.connect.assert_called_once()
        connection.return_value.sock.settimeout.assert_called_once_with(4)

    with patch.object(native, "json_call", side_effect=ConnectionRefusedError) as request:
        assert native.endpoint_status(url) == {}
        request.assert_called_once_with(url, "/healthz", "GET", connect_timeout=0.35)

    with patch.object(native, "json_call", side_effect=native.RealmHttpError(404)):
        invalid(lambda: native.endpoint_status(url), "本机端口")


def resource_preflight_retries(url):
    import native_launch as native

    ok = {"status": True, "is_server_open": True, "gate_tcp_ip": "127.0.0.1", "gate_tcp_port": 11033}
    unavailable = SimpleNamespace(status=503, read=lambda size: b'{"message":"Private resource plan unavailable"}')
    success = SimpleNamespace(status=200, read=lambda size: json.dumps(ok).encode())
    with patch.object(native.http.client, "HTTPConnection") as connection, \
         patch.object(native.time, "monotonic", side_effect=[100, 110, 110.5]), patch.object(native.time, "sleep"):
        connection.return_value.getresponse.side_effect = [unavailable, success]
        assert native.preflight(url) == ok
        assert [call.kwargs["timeout"] for call in connection.call_args_list] == [30, 19.5]
        assert [call.args[:2] for call in connection.return_value.request.call_args_list] == [
            ("POST", "/dispatch/region_info"), ("POST", "/dispatch/region_info")]
        assert all(call.kwargs["headers"]["X-OF-Refresh-Resource-Plan"] == "1"
                   for call in connection.return_value.request.call_args_list)

    with patch.object(native, "json_call", side_effect=native.RealmHttpError(503)) as request, \
         patch.object(native.time, "monotonic", return_value=100), patch.object(native.time, "sleep"):
        invalid(lambda: native.preflight(url), "所选区服的游戏资源暂时无法准备（HTTP 503）")
        assert request.call_count == 3

    with patch.object(native, "json_call", side_effect=native.RealmHttpError(503)) as request, \
         patch.object(native.time, "monotonic", side_effect=[100, 129.8]):
        invalid(lambda: native.preflight(url), "所选区服的游戏资源暂时无法准备（HTTP 503）")
        request.assert_called_once()

    with patch.object(native, "json_call", side_effect=native.RealmHttpError(404)) as request:
        invalid(lambda: native.preflight(url), "HTTP 404")
        request.assert_called_once()

    disconnected = native.http.client.RemoteDisconnected("Remote end closed connection without response")
    with patch.object(native, "json_call", side_effect=[disconnected, ok]) as request, \
         patch.object(native.time, "monotonic", return_value=100), patch.object(native.time, "sleep"):
        assert native.preflight(url) == ok and request.call_count == 2

    with patch.object(native, "json_call", side_effect=disconnected) as request, \
         patch.object(native.time, "monotonic", return_value=100), patch.object(native.time, "sleep"):
        invalid(lambda: native.preflight(url), "本机网关连接中断")
        assert request.call_count == 3

    with patch.object(native, "json_call", side_effect=native.RealmHttpError(422, "resource_plan_invalid")) as request:
        invalid(lambda: native.preflight(url), "资源方案未通过校验")
        request.assert_called_once()

    account = {"slot": "test-only-slot", "ticket": "test-only-ticket"}
    for error in (disconnected, native.RealmHttpError(503, "remote_prepare_transport")):
        with patch.object(native, "json_call", side_effect=error) as request:
            invalid(lambda: native.remote_pending_ticket(url, account), "获取区服启动凭证时连接中断")
            request.assert_called_once()


def realm_start_diagnostics(root):
    import native_launch as native

    log = root / "Latest.log"
    log.write_bytes(b"old startup\n[OFChannelLogin] Game gateway login requested.\n")
    previous = native.recent_login_log(log)
    assert native.realm_start_state(log, previous) == "waiting"
    with log.open("ab") as file:
        file.write(b"new work, no handoff\n")
    assert native.realm_start_state(log, previous) == "log-active"
    proc = SimpleNamespace(poll=lambda: None)
    with patch.object(native.time, "monotonic", side_effect=[0, 1, 30]), patch.object(native.time, "sleep"):
        invalid(lambda: native.wait_for_realm_start(proc, log, previous), "未记录区服登录组件启动")
    with patch.object(Path, "open", side_effect=PermissionError):
        locked = native.recent_login_log(log)
        assert native.realm_start_state(log, locked) == "log-unreadable"
        with patch.object(native.time, "monotonic", side_effect=[0, 30]):
            invalid(lambda: native.wait_for_realm_start(proc, log, locked), "无法读取或核对本次游戏启动日志")
    assert native.realm_start_state(log, locked) == "waiting"
    log.write_bytes(b"new startup\n[OFChannelLogin] No realm ticket in environment; stock channel login stays active.\n")
    invalid(lambda: native.wait_for_realm_start(proc, log, previous), "未收到区服登录会话")
    log.write_bytes(b"new startup\n[OFChannelLogin] Could not prepare SDK state: test error\n")
    invalid(lambda: native.wait_for_realm_start(proc, log, previous), "组件启动失败")
    log.write_bytes(b"new startup\n[OFChannelLogin] Realm ticket installed for channel: taptap.\n")
    with patch.object(native.time, "monotonic", side_effect=[0, 1, 30]), patch.object(native.time, "sleep"):
        invalid(lambda: native.wait_for_realm_start(proc, log, previous), "30 秒内还未发起区服连接")
    log.write_bytes(b"new startup\n[OFChannelLogin] Direct gateway session prepared for bilibili.\n")
    with patch.object(native.time, "monotonic", side_effect=[0, 1, 30]), patch.object(native.time, "sleep"):
        invalid(lambda: native.wait_for_realm_start(proc, log, previous), "B 站客户端已初始化 OF_SF 区服会话")
    gateway = b"[OFChannelLogin] Game gateway login requested.\n"
    failed = b"[OFChannelLogin] Could not install: fixture\n"
    exited = SimpleNamespace(poll=lambda: 1)
    log.write_bytes(b"new startup\n" + gateway + failed)
    invalid(lambda: native.wait_for_realm_start(exited, log, previous), "组件启动失败")
    log.write_bytes(b"new startup\n" + gateway)
    native.wait_for_realm_start(proc, log, previous)
    invalid(lambda: native.wait_for_realm_start(exited, log, previous), "连接区服前退出")

    # A pre-existing log may be inaccessible even to stat() before launch.
    with patch.object(Path, "open", side_effect=PermissionError), patch.object(Path, "stat", side_effect=PermissionError):
        unreadable = native.recent_login_log(log)
    assert native.realm_start_state(log, unreadable) == "log-unreadable"

    # Match the real log's append, truncate and replace cases even if the header is reused.
    banner = b"fixture shared log header".ljust(256, b" ") + b"\n"
    log.write_bytes(banner + b"old data " * 64)
    previous = native.recent_login_log(log)
    log.write_bytes(banner + failed + b"more output " * 64)
    assert native.realm_start_state(log, previous) == "component-error"

    log.write_bytes(banner + b"old data " * 64)
    previous = native.recent_login_log(log)
    replacement = log.with_suffix(".new")
    replacement.write_bytes(banner + gateway + b"more output " * 64)
    replacement.replace(log)
    assert native.realm_start_state(log, previous) == "gateway"


def gateway_keeps_official_verifier_disabled(root):
    import native_launch as native
    from channel_policy import TAPTAP

    home = root / "gateway-env"
    (home / "State").mkdir(parents=True)
    tools = root / "gateway-server"
    tools.mkdir()
    (tools / "of.py").write_text("# stub\n", encoding="utf-8")
    url = "http://127.0.0.1:18881"
    remote = {"publicTls": "https://realm.example"}
    source = client_source(root / "gateway-source", TAPTAP.build)
    assembly = b"fixture-assembly"
    launcher = b"fixture-launcher"
    (source / "GameAssembly.dll").write_bytes(assembly)
    (source / "launcher.exe").write_bytes(launcher)
    record = {
        "build": TAPTAP.build,
        "files": {
            "GameAssembly.dll": sha256(assembly).hexdigest(),
            "launcher.exe": sha256(launcher).hexdigest(),
        },
    }
    captured = {}

    state = native.realm_state(home, remote)
    marker = state.parent / "frontend.json"
    with patch.object(native, "GATEWAY_CONFIG_REVISION", b"preselected-realm-v4"):
        old_tag = native.revision(tools, url, state, remote, True, client_source=source, private_channel=True)
    previous = {"url": url, "state": str(state), "tag": old_tag}
    native.save(marker, previous)

    def start(command, *, env, **kwargs):
        captured.update(env)
        return SimpleNamespace(pid=731, poll=lambda: None)

    def status(url):
        if not captured:
            return {}
        return {"nativeSession": captured["OF_NATIVE_SESSION"]}

    with patch.object(native, "channel_records", return_value=(record,)), \
         patch.object(native, "endpoint_status", side_effect=status), \
         patch.object(native, "stop_owned") as stop, \
         patch.object(native, "_check_gateway_ports") as verify_ports, \
         patch.object(native.subprocess, "Popen", side_effect=start) as spawned, \
         patch.object(native.time, "sleep"), \
         patch.dict(os.environ, {"OF_QUICKSDK_VERIFY_URL": "stale", "OF_QUICKSDK_CREATE_PLAYERS": "1"}):
        native.local_start(
            home,
            tools,
            source,
            url,
            remote,
            account_native=True,
            private_channel=True,
        )
        # A healthy owned gateway already holds both ports.
        native.local_start(home, tools, source, url, remote, account_native=True, private_channel=True)
    stop.assert_called_once_with(tools, state.parent, marker, previous)
    verify_ports.assert_called_once_with("127.0.0.1", 18881, native.managed_game_port())
    spawned.assert_called_once()
    assert captured["OF_NATIVE_SESSION"] != old_tag
    assert json.loads(marker.read_bytes())["tag"] == captured["OF_NATIVE_SESSION"]
    assert "OF_QUICKSDK_VERIFY_URL" not in captured
    assert "OF_QUICKSDK_CREATE_PLAYERS" not in captured
    assert captured["OF_ACCOUNT_NATIVE"] == "1"
    assert captured["OF_PLAYER_REALM_TLS"] == "https://realm.example"


def native_handoff(root, source, realm, local, account):
    import channel_login
    import native_launch as native

    for action in ("launch", "relaunch"):
        calls = []
        home = root / ("retail-" + action)
        home.mkdir()
        game = home / "Client" / "launcher.exe"
        pid = 4201

        def launch_game(command, *, env, cwd, **kwargs):
            assert Path(command[0]) == game and cwd == game.parent
            assert not any(key.upper().startswith("OF_SF_") for key in env)
            assert env["OF_TEST_KEEP"] == "ordinary-environment"
            calls.append("open")
            return SimpleNamespace(pid=pid, poll=lambda: None)

        def bind(url, path, method, payload):
            assert (url, path, method) == (local, "/local/v1/accounts/attach", "POST")
            assert payload == {"ticket": account["ticket"], "slot": account["slot"], "pid": pid}
            calls.append("attach")
            return {"ok": True}

        args = ["native_launch", action, "--source", str(source), "--home", str(home),
                "--endpoint", local, "--public-tls", realm, "--account-stdin", "--compact-only"]
        with ExitStack() as mocks:
            mocks.enter_context(patch.object(sys, "argv", args))
            mocks.enter_context(patch.object(sys, "stdin", fixture_input(dict(account))))
            mocks.enter_context(patch.dict(os.environ, {"OF_SF_SLOT": "stale", "OF_SF_TICKET": "stale",
                              "OF_SF_CHANNEL": "stale", "OF_TEST_KEEP": "ordinary-environment"}))
            mocks.enter_context(patch.object(native, "recent"))
            mocks.enter_context(patch.object(native, "prepare", return_value={}))
            mocks.enter_context(patch.object(native, "is_running",
                                             side_effect=[True, False] if action == "relaunch" else [False]))
            mocks.enter_context(patch.object(native, "close_player", side_effect=lambda *_: calls.append("close")))
            mocks.enter_context(patch.object(channel_login, "remove_default", side_effect=lambda *_: calls.append("clean")))
            mocks.enter_context(patch.object(native, "local_start", side_effect=lambda *_, **__: calls.append("gateway")))
            mocks.enter_context(patch.object(native, "preflight", side_effect=lambda *_: calls.append("preflight")))
            mocks.enter_context(patch.object(native.subprocess, "Popen", side_effect=launch_game))
            mocks.enter_context(patch.object(native, "json_call", side_effect=bind))
            mocks.enter_context(patch.object(native.time, "sleep"))
            native.main()

        expected = ["clean", "gateway", "preflight", "open", "attach"]
        assert calls == (["close"] + expected if action == "relaunch" else expected), calls
        assert (home / ".launcher.pid").read_text(encoding="ascii") == str(pid)
        config = json.loads((home / "client-config.json").read_bytes())
        assert config["privateAccountLogin"] is True and config["privateChannelLogin"] is False


def preparation_before_auth(root, tap, bili, realm):
    import channel_login
    import player_patch as launcher
    import prepare_client

    home = (root / "setup").resolve()
    client = home / "Client"
    client.mkdir(parents=True)
    local_mod = client / "Mods/cache/ofsf_catalog.dll"
    local_mod.parent.mkdir(parents=True)
    local_mod.write_bytes(b"locally rebuilt Mod")
    manifest = local_mod.with_name("manifest.json")
    manifest.write_bytes(b'{"modules":[{"id":"ofsf_catalog","hash":"local metadata"}]}')
    root_patch = {"source": str(tap), "publicTls": realm, "channelLogin": False, "channelLoginManual": True}
    ready = {"sharedBytes": 0, "privateBytes": 0}
    with ExitStack() as mocks:
        mocks.enter_context(patch.object(launcher, "ROOT", home))
        mocks.enter_context(patch.object(launcher, "known_root"))
        install = mocks.enter_context(patch.object(launcher, "installed_source", side_effect=Path))
        mocks.enter_context(patch.object(launcher, "choose_home", return_value=home))
        stage = mocks.enter_context(patch.object(launcher, "stage"))
        mocks.enter_context(patch.object(launcher, "changing", side_effect=lambda *_: nullcontext()))
        mocks.enter_context(patch.object(launcher, "own_work"))
        mocks.enter_context(patch.object(launcher, "is_running", return_value=False))
        mocks.enter_context(patch.object(launcher, "endpoints", return_value={"http": 18881}))
        prepare = mocks.enter_context(patch.object(prepare_client, "prepare_installed", return_value=ready))
        ensure = mocks.enter_context(patch.object(channel_login, "ensure_loader_only"))
        mocks.enter_context(patch.object(channel_login, "ensure", side_effect=AssertionError("preparation synced the login Mod")))
        progress = mocks.enter_context(patch.object(channel_login, "launcher_progress"))
        mocks.enter_context(patch.object(launcher, "retire_channel_login"))
        mocks.enter_context(patch.object(sys, "argv", ["player_patch", "prepare-launch"]))
        mocks.enter_context(redirect_stdout(StringIO()))

        def setup(prefs):
            with patch.object(sys, "stdin", fixture_input(prefs)):
                launcher.main()

        setup(root_patch)
        install.assert_called_once_with(str(tap))
        prepare.assert_called_once()
        stage.assert_called_once()
        ensure.assert_called_once_with(client, progress=None)
        saved = json.loads((home / launcher.PREFS).read_bytes())
        assert saved["channelLogin"] is True and saved["channelLoginManual"] is False
        assert saved["publicTls"] == realm
        progress.assert_not_called()

        (client / ".of-private-client.json").write_bytes(b"{}")
        (home / "client-config.json").write_bytes(b"{}")
        for name in MELON_HOST_FILES:
            file = client / name
            file.parent.mkdir(exist_ok=True, parents=True)
            file.write_bytes(b"runtime fixture")
        with patch.object(channel_login, "generated_assemblies_present", return_value=True):
            setup(dict(root_patch, progress=True))
        assert prepare.call_count == stage.call_count == 1, "an existing TapTap direct runtime was prepared twice"
        assert progress.call_count == 2
        assert all(event.args[0].startswith("launch:environment:") for event in progress.call_args_list)
        progress.reset_mock()

        direct_patch = dict(root_patch, source=str(bili))
        with patch.object(channel_login, "generated_assemblies_present", return_value=False):
            setup(dict(direct_patch, progress=True))
        assert prepare.call_count == stage.call_count == 2, "an unprepared direct login must finish setup before authentication"
        assert ensure.call_count == 2
        ensure.call_args.kwargs["progress"]("runtime")
        assert progress.call_count == 3
        assert all(event.args[0].startswith("launch:environment:") for event in progress.call_args_list)
        with patch.object(channel_login, "generated_assemblies_present", return_value=True):
            setup(direct_patch)
        assert prepare.call_count == stage.call_count == 2, "an existing BiliBili runtime was prepared twice"
        assert not (client / "Mods/OFChannelLogin.dll").exists()
        assert local_mod.read_bytes() == b"locally rebuilt Mod"
        assert manifest.read_bytes() == b'{"modules":[{"id":"ofsf_catalog","hash":"local metadata"}]}'


def direct_handoff(root, source, expected_channel, realm, local, account, *, blocked_port=None):
    import channel_login
    import native_launch as native
    import windows_paths

    calls = []
    stages = []
    home = root / ("direct-" + expected_channel)
    home.mkdir()
    game = home / "Client" / "launcher.exe"
    game.parent.mkdir()
    for name in (*MELON_HOST_FILES, "Mods/OFChannelLogin.dll"):
        component = game.parent / name
        component.parent.mkdir(exist_ok=True, parents=True)
        component.write_bytes(b"fixture")
    dotnet_root = home / "dotnet"
    runtime_home = root / ("runtime-" + expected_channel)
    runtime_game = runtime_home / "Client/launcher.exe"
    pid = 5201
    pending_ticket = "ofh_" + "b" * 43
    replacement = {"http": 59031, "game": 59032}
    effective_url = f"http://127.0.0.1:{replacement['http']}" if blocked_port else local

    def start_gateway(home, server, client, url, remote, *, game_port, **flags):
        calls.append("gateway")
        if game_port == blocked_port:
            assert url == local
            raise native.GatewayPortUnavailable(game_port)
        assert url == effective_url
        if blocked_port:
            assert game_port == replacement["game"]

    def preflight(url):
        assert url == effective_url
        calls.append("preflight")

    def prepare_ticket(url, path, method, payload, *, timeout):
        assert (url, path, method) == (effective_url, "/local/v1/accounts/prepare", "POST")
        assert payload == {"slot": account["slot"], "ticket": account["ticket"]}
        assert timeout == 60
        calls.append("prepare-ticket")
        return {"ok": True, "pending": pending_ticket}

    def launch_game(command, *, env, cwd, **kwargs):
        assert stages[-1] == ["launch", "client"]
        assert Path(command[0]) == runtime_game and cwd == runtime_game.parent
        assert env["DOTNET_BUNDLE_EXTRACT_BASE_DIR"] == str(runtime_home / "State/dotnet-bundle")
        assert env["OF_SF_SLOT"] == account["slot"]
        assert env["OF_SF_TICKET"] == pending_ticket
        assert env["OF_SF_CHANNEL"] == expected_channel
        assert "OF_SF_LOGIN" not in env
        assert env["DOTNET_ROOT_X64"] == env["DOTNET_ROOT"] == str(dotnet_root)
        calls.append("open")
        return SimpleNamespace(pid=pid, poll=lambda: None)

    def prepare_runtime(_, *, progress):
        calls.append("prepare-runtime")
        progress("runtime")

    args = ["native_launch", "launch", "--source", str(source), "--home", str(home),
            "--endpoint", local, "--public-tls", realm, "--account-stdin",
            "--private-channel-login", "--compact-only", "--progress"]
    if blocked_port:
        args.append("--managed-ports")
        native.save(home / "player-ports.json", {"http": 18881, "game": blocked_port})
    with ExitStack() as mocks:
        if blocked_port:
            mocks.enter_context(patch.dict(os.environ, {"OF_LOCAL_GAME_PORT": str(blocked_port)}))
        mocks.enter_context(patch.object(sys, "argv", args))
        mocks.enter_context(patch.object(sys, "stdin", fixture_input(dict(account))))
        mocks.enter_context(patch.object(native, "recent"))
        prepare = mocks.enter_context(patch.object(native, "prepare", side_effect=lambda _, __, url, **kw: {"url": url}))
        mocks.enter_context(patch.object(native, "is_running", return_value=False))
        mocks.enter_context(patch.object(channel_login, "ensure", side_effect=prepare_runtime))
        mocks.enter_context(patch.object(channel_login, "launcher_progress",
                                         side_effect=lambda message: stages.append(message.split(":", 2)[:2])))
        mocks.enter_context(patch.object(channel_login, "find_dotnet_root", return_value=(dotnet_root / "dotnet.exe", dotnet_root)))
        mocks.enter_context(patch.dict(os.environ, {"DOTNET_ROOT_X64": str(home / "stale-sdk")}))
        gate = mocks.enter_context(patch.object(native, "local_start", side_effect=start_gateway))
        allocate = mocks.enter_context(patch.object(native, "allocate_gateway_ports", return_value=replacement))
        alias = mocks.enter_context(patch.object(windows_paths, "ascii_directory", return_value=runtime_home))
        wait_for_start = mocks.enter_context(patch.object(native, "wait_for_realm_start"))
        mocks.enter_context(patch.object(native, "preflight", side_effect=preflight))
        mocks.enter_context(patch.object(native.subprocess, "Popen", side_effect=launch_game))
        mocks.enter_context(patch.object(native, "json_call", side_effect=prepare_ticket))
        mocks.enter_context(patch.object(native.time, "sleep"))
        native.main()
        resource_count = 6 if blocked_port else 5
        assert stages == [["launch", stage] for stage in ["resources"] * resource_count + ["client"] * 3], stages
        expected_endpoints = [local, effective_url] if blocked_port else [local]
        assert [call.args[2] for call in prepare.call_args_list] == expected_endpoints
        config = json.loads((home / "client-config.json").read_bytes())
        assert config["url"] == effective_url
        if blocked_port:
            allocate.assert_called_once()
            assert json.loads((home / "player-ports.json").read_bytes()) == replacement
        else:
            allocate.assert_not_called()
        for name, remove in (("version.dll", True), ("Mods/OFChannelLogin.dll", False)):
            component = game.parent / name
            if remove:
                component.unlink()
            else:
                component.write_bytes(b"")
            with patch.object(sys, "stdin", fixture_input(dict(account))):
                invalid(native.main, "区服启动组件未就绪")
            component.write_bytes(b"fixture")

    launches = 2 if blocked_port else 1
    expected = ["prepare-runtime", *(["gateway"] * launches), "preflight", "prepare-ticket", "open",
                "prepare-runtime", "prepare-runtime"]
    assert calls == expected, calls
    assert gate.call_count == launches
    assert gate.call_args.args[:3] == (home, home / "OverField-Server", game.parent)
    alias.assert_called_once_with(home)
    assert wait_for_start.call_args.args[1:] == (game.parent / "MelonLoader/Latest.log", None)
    config = json.loads((home / "client-config.json").read_bytes())
    assert config["privateAccountLogin"] is True and config["privateChannelLogin"] is True


def revision_follows_source(root, tap, realm, local):
    from channel_policy import BILIBILI, TAPTAP
    import native_launch as native

    server = root / "server"
    server.mkdir()
    (server / "of.py").write_text("# test\n", encoding="utf-8")
    other = client_source(root / "copy", TAPTAP.build)
    args = (server, local, root / "state", {"publicTls": realm}, True)
    original = native.revision(*args, client_source=tap, private_channel=False)
    assert native.revision(*args, client_source=tap, private_channel=False) == original
    assert native.revision(*args, client_source=tap, private_channel=True) != original
    assert native.revision(*args, client_source=other, private_channel=False) != original
    (tap / "version").write_text(BILIBILI.build, encoding="utf-8")
    assert native.revision(*args, client_source=tap, private_channel=False) != original


def cleanup_keeps_unrelated_mods(root):
    import channel_login
    from native_launch import retire_channel_login

    data = b"synthetic known retired module"
    modules = root / "retired" / "Mods"
    modules.mkdir(parents=True)
    legacy = modules / "OFChannelLogin.dll"
    custom = modules / "OtherMod.dll"
    custom.write_bytes(b"fixture user content")
    legacy.write_bytes(data)
    with patch.object(channel_login, "LEGACY_MOD_SHA256", (sha256(data).hexdigest(),)):
        retire_channel_login(modules.parent)
    assert not legacy.exists() and custom.read_bytes() == b"fixture user content"
    legacy.write_bytes(b"unknown customization")
    invalid(lambda: retire_channel_login(modules.parent), "未识别")
    assert legacy.read_bytes() == b"unknown customization" and custom.is_file()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--launcher-checkout", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--server-checkout", type=Path, default=Path(__file__).resolve().parents[2] / "OF_SF")
    args = parser.parse_args()
    launcher_dir, server_dir = args.launcher_checkout.resolve(), args.server_checkout.resolve()
    sys.path[:0] = [
        str(path)
        for path in (
            launcher_dir / "client_tools",
            server_dir / "client_tools",
            server_dir / "OverField-Server/app",
            server_dir / "OverField-Server/app/upstream",
        )
    ]
    with TemporaryDirectory(prefix="of-native-channel-test-") as tmp:
        run(Path(tmp))
