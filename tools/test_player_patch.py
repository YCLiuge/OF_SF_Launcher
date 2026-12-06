"""Verify the player ZIP in a new profile using loopback TLS, synthetic accounts and local fixtures."""
import argparse
from contextlib import ExitStack
import hashlib
import json
import os
from pathlib import Path
import shutil
import socket
import ssl
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
import zipfile


def three_ports():
    with ExitStack() as stack:
        sockets=[stack.enter_context(socket.socket()) for _ in range(3)]
        for sock in sockets: sock.bind(("127.0.0.1",0))
        return [s.getsockname()[1] for s in sockets]


def wait_ready(get, child):
    for _ in range(180):
        try:
            if get():
                return
        except (ConnectionError,TimeoutError):
            pass
        if child.poll() is not None:
            raise AssertionError("isolated service exited: "+str(child.returncode))
        time.sleep(.1)
    raise TimeoutError("isolated test service")


def lan_gateway_case(temp, command, quiet, register):
    from unittest.mock import patch
    import ssl
    import private_account_api as accounts
    from local_game_wire import encode, receive
    from local_identity import LocalIdentity
    from network.msg_id import MsgId
    from player_connection import connect, fingerprint
    from player_tls_channels import PlayerTlsChannels
    from proto import net_pb2 as pb
    from remote_password import RemotePassword
    from test_launcher_window import ip_certificate

    certificate, key = ip_certificate(temp, "full-lan-gateway")
    port = three_ports()[0]
    address = f"https://127.0.0.1:{port}"
    realm = {"publicTls": address, "caFile": str(certificate)}
    gate = subprocess.Popen(command + ["player-gateway", "--listen", "127.0.0.1", "--port", str(port),
                                      "--cert", str(certificate), "--key", str(key)], **quiet)
    try:
        wait_ready(lambda: accounts.request(realm, "GET", "/local/v1/region")[0] == 200, gate)
        digest = fingerprint(ssl.PEM_cert_to_DER_cert(certificate.read_text("ascii")))
        invitation = f"https://localhost:{port}#ofsf={digest}"
        for case, entered, nickname in (("lan", address, "局域网玩家"), ("invite", invitation, "邀请玩家")):
            profile = temp / f"full-{case}-profile"
            profile.mkdir()
            with patch.dict(os.environ, LOCALAPPDATA=str(profile)):
                learned = connect(profile, {"address": entered})
            assert learned["ok"] and Path(learned["connectionCaFile"]).name == f"of-leaf-{digest}.pem"
            account = dict(username=f"联机测试账号{case}", password="fixture-test-password")
            assert register("register", nickname=nickname, **account)["ok"]
            transport = {"publicTls": learned["publicTls"], "caFile": learned["connectionCaFile"]}
            logged = accounts.handle({"action": "login", "server": transport, **account})
            assert logged["ok"] and logged["nickname"] == nickname
            remote = RemotePassword(LocalIdentity(temp / f"full-{case}-player.sqlite"),
                                    PlayerTlsChannels(transport["publicTls"], transport["caFile"]), 18881, 11033)
            grant = remote.reserve(logged["slot"], logged["ticket"])
            with remote.connect(grant) as player:
                player.stream.sendall(encode(MsgId.PlayerLoginReq, b"", 2))
                header, body = receive(player.stream)
                assert header.msg_id == MsgId.PlayerLoginRsp
                assert pb.PlayerLoginRsp.FromString(body).player_name == nickname
    finally:
        gate.terminate()
        gate.wait(10)
    print("PASS LAN IP and complete invitation through account and gameplay TLS", flush=True)


def source_cases(temp):
    temp=temp.resolve()
    import hashlib
    from unittest.mock import patch as mock
    import prepare_client as clients
    import player_patch

    assets = {"launcher.exe":b"retail", "GameAssembly.dll":b"assembly",
              "launcher_Data/data.unity3d":b"original"}
    manifest = b"verified test manifest"
    checksum = lambda value: hashlib.sha256(value).hexdigest()

    def install(root):
        for name, content in assets.items():
            (root/name).parent.mkdir(parents=True,exist_ok=True)
            (root/name).write_bytes(content)
        (root/"version").write_text(clients.BUILD,encoding="ascii")
        folder=root/clients.MANIFEST_DIR
        folder.mkdir(parents=True)
        (folder/"PackageManifest_DefaultPackage.version").write_text(clients.PATCH,encoding="ascii")
        (folder/("PackageManifest_DefaultPackage_"+clients.PATCH+".bytes")).write_bytes(manifest)
        return root

    def denied(action,word):
        try:
            action()
        except ValueError as error:
            assert word in str(error), error
        else:
            raise AssertionError("Incompatible game was accepted")

    with mock.multiple(clients,LAUNCHER=checksum(assets["launcher.exe"]),ASSEMBLY=checksum(assets["GameAssembly.dll"]),
                       KNOWN_SOURCE=checksum(assets["launcher_Data/data.unity3d"]),MANIFESTS={clients.PATCH:checksum(manifest)}):
        library=temp/"channel"
        games=library/"Data/download/games"
        game=install(games/"11113/install")
        unrelated=install(games/"42/install")
        (unrelated/"GameAssembly.dll").write_bytes(b"different game")
        (library/"launcher.exe").write_bytes(b"channel program")
        ignored=install(games/"900/cache/install")
        for folder in (library,library/"Data",library/"Data/download",games,game.parent,game):
            assert clients.installed_source(folder)==game
        assert ignored.is_dir()
        second=install(games/"100/install")
        denied(lambda:clients.installed_source(library),"多份")
        (second/"version").write_text("2025-03-21-17-15-05",encoding="ascii")
        denied(lambda:clients.installed_source(second),"2025-03-21")
        denied(lambda:clients.installed_source(unrelated),"GameAssembly.dll")
        # A measured channel build can be reported before a private login is available.
        observed=install(temp/"fixture-channel")
        channel_build="2025-12-31-23-59-59"
        (observed/"version").write_text(channel_build,encoding="ascii")
        report={"id":"fixture","build":channel_build,"channel":"样本渠道","publisher_version":"1.2.3",
                "files":{path:checksum(body) for path,body in assets.items()}}
        with mock.object(clients,"channel_records",return_value=(report,)):
            denied(lambda:clients.installed_source(observed),"已识别样本渠道 1.2.3")
            from native_launch import local_start
            scratch=temp/"uncreated-adapter"
            denied(lambda:local_start(scratch,scratch,observed,"http://127.0.0.1:18881",{}),"无法确认客户端渠道")
            assert not scratch.exists()

            (observed/"GameAssembly.dll").write_bytes(b"different")
            denied(lambda:clients.installed_source(observed),channel_build)
        assert not (observed/".of-private-client.json").exists()

        assert clients.installed_source(library)==game

        tap=temp/"TapTap"
        retail=install(tap/"PC Games/176228")
        assert clients.installed_source(tap)==clients.installed_source(retail.parent)==retail
        steam=temp/"SteamLibrary"
        folder=steam/"steamapps"; steam_game=install(folder/"common/Fixture OverField")
        acf=folder/("appmanifest_"+str(clients.STEAM_APP_ID)+".acf")
        acf.write_text('"AppState"\n{\n "appid" "3879660"\n "installdir" "Fixture OverField"\n}',encoding="utf8")
        assert clients.installed_source(steam)==clients.installed_source(folder)==steam_game
        (steam_game/"version").write_text("2026-10-24-12-00-58",encoding="ascii")
        denied(lambda:clients.installed_source(steam),"暂不支持 Steam")
        denied(lambda:clients.installed_source(steam_game),"暂不支持 Steam")
        (steam_game/"version").write_text(clients.BUILD,encoding="ascii")
        acf.write_text('"appid" "3879660"\n"installdir" "../elsewhere"',encoding="utf8")
        denied(lambda:clients.installed_source(steam),"没有找到")
        if os.name=="nt":
            import _winapi
            def link(where,target):_winapi.CreateJunction(str(target),str(where))
        else:
            def link(where,target):where.symlink_to(target,target_is_directory=True)
        alias=temp/"linked"; link(alias,game)
        denied(lambda:clients.installed_source(alias),"实体目录")
        junction=games/"1234"; link(junction,second.parent)
        denied(lambda:clients.installed_source(junction/"install"),"实体目录")
        assert clients.installed_source(library)==game
        # Skip alias entries before the temp tree is later removed.
        for alias in (alias,junction):
            alias.rmdir() if os.name=="nt" else alias.unlink()

        chosen=(game/clients.MANIFEST_DIR/("PackageManifest_DefaultPackage_"+clients.PATCH+".bytes"))
        chosen.write_bytes(b"unverified")
        denied(lambda:clients.prepare(game,temp/"uncreated","http://127.0.0.1:18881",compact_only=True),"资源清单")
        assert not (temp/"uncreated").exists()
        owned=temp/"existing";(owned/"Client").mkdir(parents=True)
        wrong=temp/"another game";wrong.mkdir()
        denied(lambda:clients.prepare(wrong,owned,"http://127.0.0.1:18881"),"经过校验")
        source=game/"launcher_Data/data.unity3d"; source.write_bytes(b"altered")
        chosen.write_bytes(manifest)
        denied(lambda:clients.installed_source(game),"data.unity3d")
        # Public player actions must reject the selected game before copying, saving or launching.
        import io
        payload=json.dumps({"source":str(game)}).encode()
        for action in ("save","prepare","launch","relaunch"):
            with mock.object(player_patch,"known_root"),mock.object(player_patch,"read",return_value={}),mock.object(sys,"argv",["patch",action]), \
                 mock.object(sys,"stdin",io.TextIOWrapper(io.BytesIO(payload))), \
                 mock.object(player_patch,"stage",side_effect=AssertionError("unexpected staged files")), \
                 mock.object(player_patch,"launch",side_effect=AssertionError("unexpected launch")):
                denied(player_patch.main,"data.unity3d")


def windows_drive_cases(temp, launcher):
    from unittest.mock import patch
    import windows_paths

    workspace = temp / "中文游戏副本"
    workspace.mkdir()
    local_app_data = temp / "Private AppData"
    payload = workspace / "probe.txt"
    payload.write_text("keep", encoding="ascii")
    with patch.dict(os.environ, {"LOCALAPPDATA": str(local_app_data)}), \
         patch.object(windows_paths, "_ascii_existing", side_effect=lambda path: path if str(path).isascii() else None):
        alias = windows_paths.ascii_directory(workspace)
        assert str(alias).isascii() and alias.is_junction() and alias.samefile(workspace)
        assert alias.parent.stat().st_dev == workspace.stat().st_dev
        assert windows_paths.ascii_directory(workspace) == alias
        assert (alias / payload.name).read_text(encoding="ascii") == "keep"

    moved, unrelated = temp / "旧版游戏副本", temp / "其他映射"
    for saved in (workspace, moved, unrelated):
        saved.mkdir(exist_ok=True)
        launcher.save(saved / launcher.STAMP, {"product": launcher.RUN_NAME})
        launcher.save(saved / launcher.MANIFEST, {"version": 1, "files": {}})
        launcher.own_work(saved, create=True)
    (moved / "State").mkdir()
    launcher.save(moved / "State/frontend.json", {"state": "W:\\State\\realm"})
    raw = "\\??\\" + str(workspace)
    old_mapping = "\\??\\" + str(moved)
    devices = {"Z:": raw, "Y:": "\\Device\\LanmanRedirector\\network", "X:": "\\??\\" + str(unrelated), "W:": old_mapping,
               workspace.drive: "\\Device\\HarddiskVolume10"}
    with patch.object(launcher, "dos_device", side_effect=lambda drive: devices.get(drive, "")), \
         patch.object(launcher, "stop_gateway"), \
         patch.object(launcher, "remove_exact_dos_mapping", return_value=True) as unmap:
        with patch.object(launcher, "is_running", return_value=True):
            assert launcher.repair_legacy_drives(workspace, {}) == []
            unmap.assert_not_called()
        with patch.object(launcher, "is_running", return_value=False):
            assert launcher.repair_legacy_drives(workspace, {}) == ["Z:", "W:"]
            assert [call.args for call in unmap.call_args_list] == [("Z:", raw), ("W:", old_mapping)]
    assert workspace.is_dir() and payload.read_text(encoding="ascii") == "keep"
    print("PASS ASCII junction, stale launcher mapping recovery, active game and unrelated drive exclusion", flush=True)


def inside(root, temp):
    server=root/"OverField-Server"
    sys.path[:0]=[str(root/"client_tools"),str(server/"app"),str(server/"app/upstream")]
    import player_patch as patch
    if os.name == "nt":
        windows_drive_cases(temp, patch)
    from native_launch import display_arguments,json_call, is_running
    assert display_arguments("game")==["-window-mode","borderless"]
    assert display_arguments("borderless")==["-window-mode","borderless","-screen-fullscreen","1"]
    assert display_arguments("window")==["-screen-fullscreen","0","-screen-width","1280","-screen-height","720"]
    import base64
    import struct
    from native_endpoint import BLOCK, ROW, _align, _emit_blocks, templates
    for tpl in templates():
        if tpl.get("skip_table") and tpl.get("cdn_at",-1) < 0:
            continue
        table, payload, _ = _emit_blocks(tpl, "http://127.0.0.1:53082")
        starts, cur = [], 0
        for n, _, _ in table:
            starts.append(cur)
            cur += n
        raw_Check = {int(k): bytearray(base64.b64decode(v)) for k, v in tpl["raw_blocks"].items()}
        # Re-run on decoded blocks to verify exact Unity InitConfigAsset binary layout.
        _, _, new_meta = _emit_blocks(tpl, "http://127.0.0.1:53082")
        # Extract decompressed block containing InitConfigAsset from payload or raw:
        abs_off = tpl["file_base"] + tpl["config_file_offset"]
        bi = next(i for i in payload if starts[i] <= abs_off < starts[i] + 131072)
        # Verify using _emit_blocks directly on a synthetic uncompressed copy:
        uncompressed_tpl = dict(tpl)
        meta_raw = bytearray(base64.b64decode(tpl["metadata"]))
        cnt, = struct.unpack_from(">I", meta_raw, 16)
        for idx in range(cnt):
            n, p, fl = BLOCK.unpack_from(meta_raw, 20 + idx * BLOCK.size)
            BLOCK.pack_into(meta_raw, 20 + idx * BLOCK.size, n, p, fl & ~63)
        uncompressed_tpl["metadata"] = base64.b64encode(meta_raw).decode("ascii")
        _, u_payload, _ = _emit_blocks(uncompressed_tpl, "http://127.0.0.1:53082")
        buf = u_payload[bi]
        rel_off = abs_off - starts[bi]
        if tpl.get("skip_table"):
            expected_len = len(base64.b64decode(tpl["object_bytes"]))
        else:
            # Read updated pid=2813 length from uncompressed blocks
            def read_region(start, size):
                out = bytearray()
                for k, bdata in u_payload.items():
                    l, r = max(start, starts[k]), min(start + size, starts[k] + len(bdata))
                    if l < r:
                        out.extend(bdata[l - starts[k]:r - starts[k]])
                return bytes(out)
            expected_len = None
            for idx in range(tpl["records"]):
                pid, _, length, _ = ROW.unpack(read_region(tpl["table_at"] + idx * ROW.size, ROW.size))
                if pid == 2813:
                    expected_len = length
                    break
            assert expected_len is not None
        obj_bytes = buf[rel_off:rel_off + expected_len]
        # Walk Unity serialized fields of InitConfigAsset (m_Name + Debug ConfigProperty + Release ConfigProperty)
        pos = 28  # ScriptableObject header before m_Name
        def read_u_str(b, p):
            ln, = struct.unpack_from("<I", b, p)
            s = b[p + 4:p + 4 + ln].decode("ascii")
            return s, p + 4 + _align(ln, 4)
        m_name, pos = read_u_str(obj_bytes, pos)
        assert m_name == "InitConfigAsset"
        def read_config_prop(b, p):
            p += 4  # int/bool
            _, p = read_u_str(b, p)
            p += 4  # port
            _, p = read_u_str(b, p)
            p += 4  # flag
            login_srv, p = read_u_str(b, p)
            _, p = read_u_str(b, p)
            p += 4  # 10000
            _, p = read_u_str(b, p)
            p += 60  # 15 int32/bool fields before YooAssetMode
            yoo_mode, = struct.unpack_from("<I", b, p)
            p += 4
            cdn_addr, p = read_u_str(b, p)
            _, p = read_u_str(b, p)  # FallBackCDNAddress
            p += 16  # 4 bool/int flags
            prog_ver, p = read_u_str(b, p)
            p += 8  # IsVerifyProgramVersion + AccountType
            return (login_srv, yoo_mode, cdn_addr, prog_ver), p
        _, pos = read_config_prop(obj_bytes, pos)
        (login_srv, yoo_mode, cdn_addr, prog_ver), pos = read_config_prop(obj_bytes, pos)
        assert pos == expected_len, (pos, expected_len)
        assert login_srv == "http://127.0.0.1:53082"
        assert yoo_mode == 2, yoo_mode
        assert cdn_addr == "http://127.0.0.1:53082/Resources"
        assert prog_ver.startswith("2026-10-21-")
    from unittest.mock import patch as mock_patch
    import channel_login
    from channel_login import ensure as ensure_channel_login, remove_default as remove_channel_login
    if channel_login.BUNDLED_DOTNET.is_file():
        client = temp.resolve() / "offline-runtime" / "Client"
        client.mkdir(parents=True)
        cache = client.parent / "dotnet" / channel_login.DOTNET6_VERSION
        assert channel_login.digest(channel_login.BUNDLED_DOTNET, "sha512") == channel_login.DOTNET6_SHA512
        with (
            mock_patch.object(channel_login, "_dotnet_candidates", return_value=(cache,)),
            mock_patch.object(channel_login.urllib.request, "build_opener", side_effect=AssertionError("unexpected download")),
        ):
            started = time.perf_counter()
            exe, runtime_root, installed = channel_login.ensure_dotnet_runtime(client, allow_download=False)
            install_seconds = time.perf_counter() - started
            assert installed and runtime_root == cache and exe.is_file()
            with mock_patch.object(channel_login, "_download_dotnet6_zip", side_effect=AssertionError("runtime was extracted again")):
                started = time.perf_counter()
                assert channel_login.ensure_dotnet_runtime(client, allow_download=False) == (exe, runtime_root, False)
                reuse_seconds = time.perf_counter() - started
        child_env = os.environ.copy()
        channel_login.set_dotnet_child_runtime(child_env, runtime_root)
        runtimes = subprocess.check_output([str(exe), "--list-runtimes"], env=child_env, timeout=15)
        assert f"Microsoft.NETCore.App {channel_login.DOTNET6_VERSION}".encode("ascii") in runtimes
        print(f"PASS packaged offline .NET installation ({install_seconds:.2f} s) and reuse ({reuse_seconds:.3f} s)", flush=True)
    mod_clean_dir = temp / "mod-clean-check"
    mod_clean_dir.mkdir()
    (mod_clean_dir / "launcher.exe").write_bytes(b"exe")
    (mod_clean_dir / "GameAssembly.dll").write_bytes(b"asm")
    ensure_channel_login(mod_clean_dir)
    assert (mod_clean_dir / "version.dll").is_file() and (mod_clean_dir / "Mods/OFChannelLogin.dll").is_file()
    gen_base = mod_clean_dir / "MelonLoader/Dependencies/Il2CppAssemblyGenerator"
    cpp2il_bin = gen_base / "Cpp2IL/Cpp2IL.exe"
    assert cpp2il_bin.is_file() and channel_login.digest(cpp2il_bin) == channel_login.CPP2IL_SHA256
    assert (gen_base / "Cpp2IL/Plugins/Cpp2IL.Plugin.StrippedCodeRegSupport.dll").is_file()
    unity_deps = gen_base / "UnityDependencies"
    assert channel_login._unity_deps_ready(unity_deps)
    with mock_patch.object(channel_login, "write_atomic", side_effect=AssertionError("complete offline components were rewritten")):
        assert not channel_login.ensure_generator_dependencies(mod_clean_dir)
    unity_core = unity_deps / "UnityEngine.CoreModule.dll"
    correct_unity = unity_core.read_bytes()
    unity_core.write_bytes(bytes([correct_unity[0] ^ 1]) + correct_unity[1:])
    assert not channel_login._unity_deps_ready(unity_deps)
    assert "force_offline_generation = true" in (mod_clean_dir / "UserData/Loader.cfg").read_text(encoding="utf-8")
    cpp2il_bin.write_bytes(b"truncated-cpp2il-exe")
    stale_temp = gen_base / "Cpp2IL/Cpp2IL_Temp/locked.dll"
    stale_temp.parent.mkdir(parents=True, exist_ok=True)
    stale_temp.write_bytes(b"stale")
    os.chmod(stale_temp, 0o444)
    (mod_clean_dir / "UserData/Loader.cfg").write_text(channel_login.LEGACY_LOADER_CFG, encoding="utf-8")
    with mock_patch("urllib.request.urlopen", side_effect=AssertionError("offline repair contacted network")):
        channel_login.repair_runtime(mod_clean_dir)
    assert channel_login.digest(cpp2il_bin) == channel_login.CPP2IL_SHA256
    assert unity_core.read_bytes() == correct_unity and channel_login._unity_deps_ready(unity_deps)
    assert not (gen_base / "Cpp2IL/Cpp2IL_Temp").exists()
    assert "force_offline_generation = true" in (mod_clean_dir / "UserData/Loader.cfg").read_text(encoding="utf-8")
    assert remove_channel_login(mod_clean_dir) is True
    assert not (mod_clean_dir / "version.dll").exists() and not (mod_clean_dir / "MelonLoader").exists() and not (mod_clean_dir / "Mods").exists()
    ensure_channel_login(mod_clean_dir)
    (mod_clean_dir / "Mods/mod.dll").write_bytes(b"user-mod")
    remove_channel_login(mod_clean_dir)
    assert not (mod_clean_dir / "Mods/OFChannelLogin.dll").exists()
    assert (mod_clean_dir / "version.dll").is_file() and (mod_clean_dir / "Mods/mod.dll").is_file()
    login_module = mod_clean_dir / "Mods/OFChannelLogin.dll"
    legacy_module = b"fixture for a known old launcher build"
    login_module.write_bytes(legacy_module)
    old_digest = hashlib.sha256(legacy_module).hexdigest()
    with mock_patch.object(channel_login, "LEGACY_MOD_SHA256", (old_digest,)):
        assert remove_channel_login(mod_clean_dir)
    assert not login_module.exists() and (mod_clean_dir / "Mods/mod.dll").read_bytes() == b"user-mod"
    login_module.write_bytes(legacy_module)
    channel_login.sync_module(mod_clean_dir)
    assert channel_login.digest(login_module) == channel_login.MOD_SHA256
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from test_native_launcher_channels import run as test_native_channels
    test_native_channels(temp / "native-channel-policies")
    import private_account_api as accounts
    from player_tls_channels import player_address, PlayerTlsChannels
    from local_game_wire import encode, receive
    from local_identity import LocalIdentity
    from network.msg_id import MsgId
    from proto import net_pb2 as pb
    from remote_password import RemotePassword
    sys.path.insert(0,str(Path(__file__).resolve().parent))
    from test_player_save_import import privacy,over_tls
    source_cases(temp/"source-fixture")
    archive=privacy(accounts,temp/"backup-fixture")

    print("Checking packaged UI and separate client staging",flush=True)
    if os.name=="nt":
        assert subprocess.run([str(root/patch.EXE),"--check-ui"],check=False,timeout=12).returncode==0
        assert subprocess.run([str(root/patch.EXE),"--realm-picker","--check-ui"],check=False,timeout=12).returncode==0
        assert subprocess.run([str(root/patch.EXE),"--reconnect","--check-ui"],check=False,timeout=12).returncode==0
    for bad in ("http://127.0.0.1:18443","https://user@host","https://host/x","https://host:0","https://host?x=1"):
        try:player_address(bad)
        except ValueError:pass
        else:raise AssertionError("invalid public address accepted")
    assert player_address("https://Example.Org:443/")=="https://example.org"
    source=temp/"Original"
    source.mkdir()
    (source/"launcher.exe").write_bytes(b"official-fixture")
    fixture=source/"static.bundle"
    fixture.write_bytes(os.urandom(200))
    original=fixture.read_bytes()
    base=temp/"Selected storage"
    base.mkdir()
    home=patch.choose_home(root,source,str(base))
    patch.stage(root,home)
    assert (home/patch.EXE).is_file() and (home/"OverField-Server/runtime-win64/python.exe").is_file()
    patch.own_work(home,True)
    client=home/"Client";client.mkdir()
    os.link(fixture,client/"static.bundle")
    log=client/"private-channel.log";log.write_bytes(b"");log.chmod(0o400)
    stamp={"instance":"1"*32,"source":str(source)}
    patch.save(client/".of-private-client.json",stamp)
    patch.save(home/"client-config.json",stamp)
    unrelated=home/"personal.txt";unrelated.write_text("keep")
    patch.uninstall(home)
    assert not client.exists() and unrelated.read_text()=="keep" and fixture.read_bytes()==original and not is_running(home)
    # Same-directory support: launcher placed inside source, extracted directly into source, or base == source.
    in_game_launcher = source / "OF_SF 登陆器"
    in_game_launcher.mkdir()
    assert patch.choose_home(in_game_launcher, source, "") == in_game_launcher.resolve()
    assert patch.choose_home(source, source, "") == (source / patch.RUN_NAME).resolve()
    expected_run_name = patch.RUN_NAME
    if json.loads((root / patch.STAMP).read_bytes()).get("channel") == "experimental":
        expected_run_name += "-experimental"
        assert home.name == expected_run_name and not (base / patch.RUN_NAME).exists()
    assert patch.choose_home(root, source, str(source)) == (source / expected_run_name).resolve()
    bad_data_dir = source / "launcher_Data" / "sub"
    bad_data_dir.mkdir(parents=True)
    try:
        patch.choose_home(bad_data_dir, source, "")
    except ValueError:
        pass
    else:
        raise AssertionError("accepted launcher_Data subdir as home")
    same_dir_home = patch.choose_home(root, source, str(source))
    patch.stage(root, same_dir_home)
    patch.own_work(same_dir_home, True)
    (same_dir_home / "Client").mkdir()
    os.link(fixture, same_dir_home / "Client/static.bundle")
    same_stamp = {"instance": "3" * 32, "source": str(source)}
    patch.save(same_dir_home / "Client/.of-private-client.json", same_stamp)
    patch.save(same_dir_home / "client-config.json", same_stamp)
    patch.uninstall(same_dir_home)
    assert not (same_dir_home / "Client").exists() and (source / "launcher.exe").is_file() and fixture.read_bytes() == original
    shutil.rmtree(same_dir_home)
    shutil.rmtree(source / "launcher_Data")
    in_game_launcher.rmdir()
    # A fresh ZIP extracted over unrelated files must not claim or remove them.
    (home/"State").mkdir()
    try:patch.uninstall(home)
    except ValueError:pass
    else:raise AssertionError("accepted unrelated workspace")
    assert (home/"State").is_dir()

    cert,key=temp/"test-ca.pem",temp/"test-key.pem"
    ssl_tool=shutil.which("openssl")
    if not ssl_tool: raise RuntimeError("test fixture requires OpenSSL")
    settings=temp/"openssl-test.cnf"
    settings.write_text("[req]\ndistinguished_name=dn\n[dn]\nCN=localhost\n",encoding="ascii")
    subprocess.run([ssl_tool,"req","-config",str(settings),"-newkey","rsa:2048","-nodes","-x509","-days","1","-subj","/CN=localhost",
                    "-addext","subjectAltName=DNS:localhost","-addext","basicConstraints=critical,CA:TRUE",
                    "-addext","keyUsage=critical,digitalSignature,keyCertSign",
                    "-keyout",str(key),"-out",str(cert)],check=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    http,game,public=three_ports()
    addr="https://localhost:"+str(public)
    config={"publicTls":addr,"caFile":str(cert)}
    def private(action,**fields):
        # Seed this isolated realm through its loopback operator endpoint. Public registration is tested separately.
        route={"url":"http://127.0.0.1:"+str(http)} if action=="register" else config
        return accounts.handle({"action":action,"server":route,**fields})
    env={k:v for k,v in os.environ.items() if not k.startswith("OF_")}
    env.update(OF_ACCOUNT_REGISTRATION="open", OF_HTTP_PORT=str(http),OF_GAME_PORT=str(game))
    state=temp/"realm-state"
    command=[sys.executable,"-B",str(server/"of.py"),"--state",str(state)]
    quiet={"cwd":server,"env":env,"stdout":subprocess.DEVNULL,"stderr":subprocess.DEVNULL}
    backend=subprocess.Popen(command+["start"],**quiet)
    try:
        wait_ready(lambda:json_call("http://127.0.0.1:"+str(http),"/healthz","GET"),backend)
        gate=subprocess.Popen(command+["player-gateway","--listen","127.0.0.1","--port",str(public),"--cert",str(cert),"--key",str(key)],**quiet)
        try:
            wait_ready(lambda:private("maintenance").get("ok"),gate)
            for bad in ({"publicTls":addr},{"publicTls":"https://127.0.0.1:"+str(public),"caFile":str(cert)}):
                try:accounts.request(bad,"GET","/local/v1/region")
                except ssl.SSLCertVerificationError:pass
                else:raise AssertionError("untrusted TLS server or hostname accepted")
            from test_launcher_window import trust_cases, exercise_window
            trust_cases(root, temp, addr, cert)
            from player_connection import inspect_catalog
            import of_contracts
            catalog = state / of_contracts.CONTENT_FILE
            catalog.write_text(json.dumps({"contract_version":of_contracts.VERSION,"items":[
                {"kind":"guide","id":"test.fish","title":"钓鱼","text":"在水边准备钓具。"}]},ensure_ascii=False),
                encoding="utf-8")
            assert inspect_catalog(addr,str(cert))==1
            catalog.write_bytes(b"{}")
            assert inspect_catalog(addr,str(cert)) is None
            catalog.unlink()
            assert inspect_catalog(addr,str(cert))==0
            if os.name=="nt":
                exercise_window(root, temp, cert, key)
            assert accounts.handle({"server":config,"action":"register","username":"captcha_test","password":"public-qa-password","nickname":""})["code"]=="captcha_required"
            who=dict(username="发行业务UP",password="single-use-test-password")
            assert private("register",nickname="测试玩家",**who)["ok"]
            logged=private("login",**who)
            assert logged["ok"] and logged["nickname"]=="测试玩家"
            nick_taken=accounts.handle({"server":config,"action":"check-nickname","nickname":"测试玩家"})
            assert nick_taken["ok"] and nick_taken["available"] is False and nick_taken["code"]=="nickname_taken"
            nick_self=accounts.handle({"server":config,"action":"check-nickname","direct":True,"nickname":"测试玩家","slot":logged["slot"]})
            assert nick_self["ok"] and nick_self["available"] is True
            nick_free=accounts.handle({"server":config,"action":"check-nickname","direct":True,"nickname":"全新队长名"})
            assert nick_free["ok"] and nick_free["available"] is True
            nick_bad=accounts.handle({"server":config,"action":"check-nickname","direct":True,"nickname":"x"*20})
            assert nick_bad["ok"] and nick_bad["available"] is False and nick_bad["code"]=="invalid_nickname"
            assert private("gifts")["ok"]
            assert accounts.request(config,"GET","/private/plaza")[0]==200
            local=LocalIdentity(temp/"player.sqlite")
            remote=RemotePassword(local,PlayerTlsChannels(addr,str(cert)),18881,11033)
            grant=remote.reserve(logged["slot"],logged["ticket"])
            try:remote.reserve(logged["slot"],logged["ticket"])
            except ValueError:pass
            else:raise AssertionError("private ticket was reusable")
            with remote.connect(grant) as player:
                conn=player.stream
                conn.sendall(encode(MsgId.PlayerLoginReq,b"",2))
                header,body=receive(conn)
                login=pb.PlayerLoginRsp.FromString(body)
                assert header.msg_id==MsgId.PlayerLoginRsp and login.player_name=="测试玩家"
                conn.sendall(encode(MsgId.PlayerMainDataReq,b"",3))
                for _ in range(128):
                    header,body=receive(conn)
                    if header.msg_id==MsgId.PlayerMainDataRsp:
                        main=pb.PlayerMainDataRsp.FromString(body)
                        assert main.player_id==1000001 and main.player_name=="测试玩家"
                        break
                else:raise AssertionError("missing role data over public game TLS")
            # Reconnect this authenticated role through the same packaged game adapter.
            sys.path.insert(0,str(Path(__file__).resolve().parent))
            from test_player_remote_features import run as features
            resumed=remote.resume(grant)
            assert resumed.slot==grant.slot and resumed.resume_token!=grant.resume_token
            print("Checking same-role TLS reconnect and authenticated native gameplay",flush=True)
            features(remote,resumed,state,config,accounts)
            print("Checking private backup preview, apply and undo",flush=True)
            over_tls(accounts,private,config,archive,who,state)
            assert accounts.request(config,"GET","/private/maintenance")[0]==200
            print("Checking OFChannelLogin remote publicTls prepare, entry and same-role reconnect",flush=True)
            from native_launch import GatewayPortUnavailable, local_start, remote_pending_ticket, stop_owned
            from prepare_client import BUILD, MANIFEST_DIR
            front_home=temp/"中文路径启动器"
            front_client=front_home/"Client"
            (front_client/MANIFEST_DIR).mkdir(parents=True)
            (front_client/"version").write_text(BUILD,encoding="ascii")
            (front_client/"launcher.exe").write_bytes(b"launcher")
            (front_client/"GameAssembly.dll").write_bytes(b"assembly")
            (front_client/"launcher_Data").mkdir(exist_ok=True)
            (front_client/"launcher_Data/data.unity3d").write_bytes(b"data")
            (front_client/".of-private-client.json").write_text('{"instance":"'+'2'*32+'"}',encoding="utf-8")
            front_http,front_game,_=three_ports()
            front_url="http://127.0.0.1:"+str(front_http)
            real_popen=subprocess.Popen
            def popen_no_bundles(args_list,**kw):
                if kw.get("env") is not None:
                    child_env=dict(kw["env"])
                    child_env.pop("OF_CLIENT_ROOT",None)
                    assert "OF_QUICKSDK_VERIFY_URL" not in child_env
                    assert "OF_QUICKSDK_CREATE_PLAYERS" not in child_env
                    kw["env"]=child_env
                return real_popen(args_list,**kw)
            fake_record={"build":BUILD,"files":{"GameAssembly.dll":hashlib.sha256(b"assembly").hexdigest(),"launcher.exe":hashlib.sha256(b"launcher").hexdigest()}}
            with mock_patch("native_launch.channel_records",return_value=(fake_record,)), \
                 mock_patch("native_launch.subprocess.Popen",side_effect=popen_no_bundles), \
                 mock_patch.dict(os.environ,{"OF_LOCAL_GAME_PORT":str(front_game)}):
                with socket.socket() as occupied:
                    if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
                        occupied.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
                    occupied.bind(("127.0.0.1", front_game))
                    occupied.listen()
                    try:
                        local_start(front_home,server,front_client,front_url,config,account_native=True,private_channel=True)
                    except GatewayPortUnavailable as error:
                        assert error.port == front_game
                    else:
                        raise AssertionError("The launcher accepted an occupied gameplay port")
                local_start(front_home,server,front_client,front_url,config,account_native=True,private_channel=True)
                try:
                    ch_login=private("login",**who)
                    assert ch_login["ok"]
                    pending=remote_pending_ticket(front_url,{"slot":ch_login["slot"],"ticket":ch_login["ticket"]})
                    assert pending.startswith("ofh_")
                    with socket.create_connection(("127.0.0.1",front_game),timeout=8) as gs:
                        gs.sendall(encode(MsgId.VerifyLoginTokenReq,pb.VerifyLoginTokenReq(sdk_uid=ch_login["slot"],login_token=pending).SerializeToString(),1))
                        vh,vb=receive(gs)
                        assert vh.msg_id==MsgId.VerifyLoginTokenRsp and pb.VerifyLoginTokenRsp.FromString(vb).status==pb.StatusCode_OK
                        gs.sendall(encode(MsgId.PlayerLoginReq,b"",2))
                        lh,lb=receive(gs)
                        assert lh.msg_id==MsgId.PlayerLoginRsp and pb.PlayerLoginRsp.FromString(lb).status==pb.StatusCode_OK
                        gs.sendall(encode(MsgId.PlayerMainDataReq,b"",3))
                        got_main=got_scene=False
                        for _ in range(128):
                            mh,mb=receive(gs)
                            if mh.msg_id==MsgId.PlayerMainDataRsp:got_main=True
                            elif mh.msg_id==MsgId.SceneDataNotice:got_scene=True
                            if got_main and got_scene:break
                        assert got_main and got_scene
                    time.sleep(0.25)
                    with socket.create_connection(("127.0.0.1",front_game),timeout=8) as gs2:
                        gs2.sendall(encode(MsgId.VerifyLoginTokenReq,pb.VerifyLoginTokenReq(sdk_uid=ch_login["slot"],login_token=pending).SerializeToString(),1))
                        vh2,vb2=receive(gs2)
                        assert vh2.msg_id==MsgId.VerifyLoginTokenRsp and pb.VerifyLoginTokenRsp.FromString(vb2).status==pb.StatusCode_OK
                        gs2.sendall(encode(MsgId.PlayerLoginReq,pb.PlayerLoginReq(is_reconnect=True).SerializeToString(),2))
                        lh2,lb2=receive(gs2)
                        re_rsp=pb.PlayerLoginRsp.FromString(lb2)
                        assert lh2.msg_id==MsgId.PlayerLoginRsp and re_rsp.status==pb.StatusCode_OK and re_rsp.reconnect_success
                        for _ in range(64):
                            rh,_=receive(gs2)
                            if rh.msg_id==MsgId.SceneDataNotice:break
                        gs2.sendall(encode(MsgId.PlayerOfflineReq,b"",3))
                        for _ in range(256):
                            oh,_=receive(gs2)
                            if oh.msg_id==MsgId.PlayerOfflineRsp:break
                        else:
                            raise AssertionError("missing PlayerOfflineRsp")
                    with socket.create_connection(("127.0.0.1",front_game),timeout=8) as gs3:
                        gs3.sendall(encode(MsgId.VerifyLoginTokenReq,pb.VerifyLoginTokenReq(sdk_uid=ch_login["slot"],login_token=pending).SerializeToString(),1))
                        vh3,vb3=receive(gs3)
                        assert pb.VerifyLoginTokenRsp.FromString(vb3).status==pb.StatusCode_FAIL
                finally:
                    marker=front_home/"State/frontend.json"
                    if marker.is_file():
                        stop_owned(server,front_home/"State",marker,json.loads(marker.read_bytes()))
            lan_gateway_case(temp, command, quiet, private)
        finally:
            gate.terminate();gate.wait(10)
    finally:
        if backend.poll() is None:
            subprocess.run(command+["stop"],**quiet,check=True)
            backend.wait(12)
    print("PASS packaged WPF launcher and in-game picker, cross-folder staging, guarded uninstall and retained original, TLS trust/hostname, registration/login/one-use ticket, gifts/plaza, UID 1000001, GM chat/announcement, nickname, photo upload/search and stripped image metadata, player-owned import preview/apply/undo over TLS.")


def verify(archive):
    with TemporaryDirectory(prefix="of-player-qa-") as name:
        test=Path(name);root=test/"Player package"
        with zipfile.ZipFile(archive) as src:
            keys=src.namelist()
            assert len(keys)==len(set(keys))
            assert not any(part in ("/"+key+"/") for key in keys for part in ("/Client/","/.git/","/__pycache__/"))
            allowed_bundles={
                "OverField-Server/resources/operator/phone-case-previews.bundle",
                "OverField-Server/resources/operator/role-portraits.bundle",
                "OverField-Server/resources/operator/role-portrait-cards.bundle",
                "OverField-Server/resources/operator/role-portrait-102003.bundle",
                "OverField-Server/resources/operator/role-portrait-102004.bundle",
                "OverField-Server/resources/operator/role-portrait-103001.bundle",
                "OverField-Server/resources/operator/role-portrait-202003.bundle",
                "OverField-Server/resources/operator/role-portrait-302001.bundle",
                "OverField-Server/resources/operator/role-portrait-402001.bundle",
                "OverField-Server/resources/operator/role-portrait-403003.bundle",
                "OverField-Server/resources/operator/zongzi-wheel.bundle",
            }
            assert not any(p not in allowed_bundles and p.lower().endswith((".bundle",".unity3d",".sqlite",".sqlite3",".log",".pem",".key",".pfx",".pcap",".db",".dmp",".iso")) for p in keys)
            src.extractall(root)
        required_channel_files = {
            "client_tools/channel_login/OFChannelLogin.dll",
            "client_tools/channel_login/ChannelLoginMod.cs",
            "client_tools/channel_login/OFChannelLogin.csproj",
        }
        assert required_channel_files.issubset(set(keys))
        assert (root/"client_tools/channel_policy.py").read_bytes() == (
            root/"OverField-Server/app/channel_policy.py").read_bytes()
        info=json.loads((root/"player-files.json").read_bytes())
        assert set(keys)==set(info["files"])|{".of-player-patch.json","player-files.json"}
        for rel,expected in info["files"].items():
            assert hashlib.sha256((root/rel).read_bytes()).hexdigest()==expected,rel
        binary=root/"OverField-Server/runtime-win64/python.exe"
        mod = subprocess.run([str(binary), "-B", str(root/"client_tools/player_mod.py")],
                             input=json.dumps({"source": str(test/"no-install")}).encode(), capture_output=True, check=True)
        assert json.loads(mod.stdout)["ok"] is False
        command=[str(binary),"-B",str(Path(__file__).resolve()),"--inside",str(root),str(test)]
        with subprocess.Popen(command) as worker:
            try:
                status=worker.wait(timeout=240)
            except subprocess.TimeoutExpired:
                if os.name=="nt":
                    subprocess.run(["taskkill","/PID",str(worker.pid),"/T","/F"],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
                if worker.poll() is None:worker.kill()
                raise
            if status:raise subprocess.CalledProcessError(status,command)


if __name__=="__main__":
    cli=argparse.ArgumentParser()
    cli.add_argument("--inside",nargs=2,type=Path)
    cli.add_argument("--archive",type=Path)
    cli.add_argument("--server-checkout",type=Path,help="OF_SF source tree for the shared import UI test")
    options=cli.parse_args()
    if options.server_checkout:os.environ["OF_SF_SERVER_CHECKOUT"]=str(options.server_checkout.resolve())
    if options.inside:inside(*options.inside)
    else:verify(options.archive)
