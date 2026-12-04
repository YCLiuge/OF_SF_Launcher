"""Exercise CN 1.1.12 dual-channel launcher policies (TapTap native/direct, BiliBili direct) and Steam rejection."""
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

    # Smart defaults in channel_login_enabled.
    assert launcher.channel_login_enabled({}, {}, None, tap) is True
    assert launcher.channel_login_enabled({}, {}, None, bili) is True
    assert launcher.channel_login_enabled({}, {}, None, steam) is True
    assert launcher.channel_login_enabled({"channelLogin": False, "channelLoginManual": True}, {}, None, tap) is False
    assert launcher.channel_login_enabled({"channelLogin": False, "channelLoginManual": True}, {}, None, bili) is False

    # Manually disabling direct mode on TapTap/BiliBili, or attempting any launch on Steam/unknown, blocks cleanly before touching workspace.
    for source, detail, enable in (
        (tap, "官服", False),
        (bili, "B 站", False),
        (steam, "暂不支持 Steam", False),
        (steam, "暂不支持 Steam", True),
        (unknown, "无法确认", False),
        (absent, "无法确认", False),
    ):
        pref = {
            "source": str(source),
            "publicTls": realm,
            "caFile": "",
            "channelLogin": enable,
            "channelLoginManual": True,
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
            with patch.object(sys, "argv", ["player_patch", "check-launch"]), \
                 patch.object(sys, "stdin", fixture_input({"source": str(ch_src)})), \
                 redirect_stdout(StringIO()) as output:
                launcher.main()
                assert "登录" in output.getvalue() or "直连" in output.getvalue()
        for ch_src, detail, ch_flag in (
            (tap, "官服", False),
            (bili, "B 站", False),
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

    # Verify launcher.launch command flags for TapTap native/direct vs BiliBili direct.
    observed = []

    def run_child(command, **kwargs):
        assert json.loads(kwargs["input"]) == account
        observed.append(list(command))
        return subprocess.CompletedProcess(command, 0)

    with patch.object(launcher, "endpoints", return_value={"http": 18881, "game": 11033}), \
         patch.object(launcher, "is_running", return_value=False), \
         patch.object(launcher, "changing"), \
         patch.object(launcher, "stop_gateway"), \
         patch.object(launcher, "ascii_home", side_effect=lambda path: (path, None)) as ascii_path, \
         patch.object(launcher.subprocess, "run", side_effect=run_child):
        tap_prefs = {"source": str(tap), "publicTls": realm, "caFile": "", "display": "window",
                     "channelLogin": False, "channelLoginManual": False}
        tap_direct_prefs = {"source": str(tap), "publicTls": realm, "caFile": "", "display": "window",
                            "channelLogin": True, "channelLoginManual": True}
        bili_prefs = {"source": str(bili), "publicTls": realm, "caFile": "", "display": "window",
                      "channelLogin": True, "channelLoginManual": False}
        launcher.launch(home, tap_prefs, account, False)
        launcher.launch(home, tap_direct_prefs, account, False)
        launcher.launch(home, bili_prefs, account, True)

    assert ascii_path.call_count == 3
    assert all(call.args == (home.absolute(),) for call in ascii_path.call_args_list)
    assert "--private-channel-login" in observed[0]
    assert "--private-channel-login" in observed[1]
    assert "--private-channel-login" in observed[2] and observed[2][3] == "relaunch"
    for cmd in observed:
        assert account["ticket"] not in " ".join(cmd)

    preparation_before_auth(root, tap, bili, realm)
    direct_handoff(root, tap, "taptap", realm, local, dict(account))
    direct_handoff(root, bili, "bilibili", realm, local, dict(account))
    revision_follows_source(root, tap, realm, local)
    cleanup_keeps_unrelated_mods(root)
    print("PASS dual-channel launch policies (TapTap & BiliBili MelonLoader direct default, Steam rejected), ticket handoff, and gateway revision.")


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
    root_patch = {"source": str(tap), "publicTls": realm}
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
        ensure = mocks.enter_context(patch.object(channel_login, "ensure"))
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
        ensure.assert_called_once_with(client)

        (client / ".of-private-client.json").write_bytes(b"{}")
        (home / "client-config.json").write_bytes(b"{}")
        for name in ("version.dll", "MelonLoader/net6/MelonLoader.dll", "Mods/OFChannelLogin.dll"):
            file = client / name
            file.parent.mkdir(exist_ok=True, parents=True)
            file.touch()
        with patch.object(channel_login, "generated_assemblies_present", return_value=True):
            setup(root_patch)
        assert prepare.call_count == stage.call_count == 1, "an existing TapTap direct runtime was prepared twice"

        direct_patch = dict(root_patch, source=str(bili))
        with patch.object(channel_login, "generated_assemblies_present", return_value=False):
            setup(direct_patch)
        assert prepare.call_count == stage.call_count == 2, "an unprepared direct login must finish setup before authentication"
        assert ensure.call_count == 2
        with patch.object(channel_login, "generated_assemblies_present", return_value=True):
            setup(direct_patch)
        assert prepare.call_count == stage.call_count == 2, "an existing BiliBili runtime was prepared twice"


def direct_handoff(root, source, expected_channel, realm, local, account):
    import channel_login
    import native_launch as native

    calls = []
    home = root / ("direct-" + expected_channel)
    home.mkdir()
    game = home / "Client" / "launcher.exe"
    pid = 5201
    pending_ticket = "ofh_" + "b" * 43

    def prepare_ticket(url, path, method, payload):
        assert (url, path, method) == (local, "/local/v1/accounts/prepare", "POST")
        assert payload == {"slot": account["slot"], "ticket": account["ticket"]}
        calls.append("prepare-ticket")
        return {"ok": True, "pending": pending_ticket}

    def launch_game(command, *, env, cwd, **kwargs):
        assert Path(command[0]) == game and cwd == game.parent
        assert env["OF_SF_SLOT"] == account["slot"]
        assert env["OF_SF_TICKET"] == pending_ticket
        assert env["OF_SF_CHANNEL"] == expected_channel
        assert "OF_SF_LOGIN" not in env
        calls.append("open")
        return SimpleNamespace(pid=pid, poll=lambda: None)

    args = ["native_launch", "launch", "--source", str(source), "--home", str(home),
            "--endpoint", local, "--public-tls", realm, "--account-stdin",
            "--private-channel-login", "--compact-only"]
    with ExitStack() as mocks:
        mocks.enter_context(patch.object(sys, "argv", args))
        mocks.enter_context(patch.object(sys, "stdin", fixture_input(dict(account))))
        mocks.enter_context(patch.object(native, "recent"))
        mocks.enter_context(patch.object(native, "prepare", return_value={}))
        mocks.enter_context(patch.object(native, "is_running", return_value=False))
        mocks.enter_context(patch.object(channel_login, "ensure", side_effect=lambda *_: calls.append("prepare-runtime")))
        mocks.enter_context(patch.object(native, "local_start", side_effect=lambda *_, **__: calls.append("gateway")))
        mocks.enter_context(patch.object(native, "preflight", side_effect=lambda *_: calls.append("preflight")))
        mocks.enter_context(patch.object(native.subprocess, "Popen", side_effect=launch_game))
        mocks.enter_context(patch.object(native, "json_call", side_effect=prepare_ticket))
        mocks.enter_context(patch.object(native.time, "sleep"))
        native.main()

    assert calls == ["prepare-runtime", "gateway", "preflight", "prepare-ticket", "open"], calls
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
