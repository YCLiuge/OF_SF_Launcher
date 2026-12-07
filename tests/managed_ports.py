"""Exercise a managed player's fixed Unity route against a disposable loopback realm."""
import argparse
from contextlib import ExitStack
import hashlib
import json
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time

from verify import Server, assert_progress, certificate, run


def read(path):
    return json.loads(path.read_bytes())


def write(path, data):
    path.write_text(json.dumps(data), encoding="utf-8")


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def copy_player(exe, player, root):
    home = root / "玩家包"
    client = home / "Client"
    # The test copies both Unity files; it never links or launches the player's game.
    for dest in (home / "ClientSettings/data.unity3d", client / "launcher_Data/data.unity3d"):
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(player / dest.relative_to(home), dest)
    tools = home / "client_tools"
    tools.mkdir()
    for name in ("native_endpoint.py", "native_endpoint_template.json.bz2", "native_endpoint_templates.json.bz2"):
        if (player / "client_tools" / name).is_file():
            shutil.copyfile(player / "client_tools" / name, tools / name)
    shutil.copyfile(exe, client / "launcher.exe")
    shutil.copyfile(player / "Client/version", client / "version")
    source = root / "原装游戏"
    source.mkdir()
    old = read(player / "player-ports.json")
    write(home / "player-ports.json", dict(old, keepFixtureField=True))
    realm_hint = "https://saved.example:22443#ofsf=" + "a" * 64
    for path in (home / "client-config.json", client / ".of-private-client.json"):
        actual = read(player / path.relative_to(home))
        metadata = {k: actual[k] for k in ("format", "instance", "layout", "url", "sha256")}
        write(path, dict(metadata, source=str(source), publicTls=realm_hint, keepFixtureField=True))
    preferences = home / "player-settings.json"
    write(preferences, dict(home=str(home), source=str(source), publicTls=realm_hint, caFile="fixture-ca.pem"))
    return home


def wait_for_bridge_exit(port):
    # The game's lease keeps the gateway alive briefly after the launcher test process exits.
    deadline = time.monotonic() + 8
    while time.monotonic() < deadline:
        try:
            with socket.create_connection(("127.0.0.1", port), 0.2):
                time.sleep(0.05)
        except OSError:
            return
    raise AssertionError("Managed bridge did not exit with its game")


def verify(exe, kit, player, openssl, root):
    home = copy_player(exe, player, root)
    client = home / "Client"
    game = client / "launcher.exe"
    baseline = home / "ClientSettings/data.unity3d"
    route = client / "launcher_Data/data.unity3d"
    ports_file, config, owner = home / "player-ports.json", home / "client-config.json", client / ".of-private-client.json"
    preferences = home / "player-settings.json"
    ports = read(ports_file)
    old_pair = ports["http"], ports["game"]
    original_prefs = preferences.read_bytes()
    realm_hint = read(preferences)["publicTls"]
    baseline_hash = digest(baseline)
    assert read(owner)["url"] == f"http://127.0.0.1:{old_pair[0]}"
    assert digest(route) == read(owner)["sha256"]

    ctx, pin, _ = certificate(openssl, root, "managed")
    receipt, output, request = (root / n for n in ("game.json", "online.json", "request.json"))
    with ExitStack() as stack:
        for port in old_pair:
            occupied = stack.enter_context(socket.socket())
            occupied.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            try:
                occupied.bind(("127.0.0.1", port))  # Reproduce an unavailable port without a listener.
            except OSError as exc:
                if exc.winerror not in (10013, 10048):  # Windows has already excluded or reserved it.
                    raise
        server = stack.enter_context(Server([ctx]))
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        stack.callback(thread.join)
        stack.callback(server.shutdown)
        write(request, dict(entry=str(game), kit=str(kit), dispatch=old_pair[0], game=old_pair[1],
                            realm=f"https://localhost:{server.server_port}#ofsf={pin}",
                            arguments=["--test-record", "managed", str(receipt)]))
        launch, _ = run(exe, output, "--test-online", request, timeout=90)
        assert launch["ok"], launch
        assert_progress(launch, 5, range(1, 6), True)
        assert len(server.account_requests) == server.launch_requests == 1
        deadline = time.monotonic() + 8
        while not receipt.exists() and time.monotonic() < deadline:
            time.sleep(0.05)
        spawned = read(receipt)
        assert spawned["gameTicketPresent"] and Path(spawned["cwd"]) == client, spawned
        current = read(ports_file)
        replacement = current["http"], current["game"]
        assert len(set(replacement)) == 2 and set(replacement).isdisjoint(old_pair), current
        assert current["keepFixtureField"]
        wait_for_bridge_exit(replacement[0])
        url = f"http://127.0.0.1:{replacement[0]}"
        expected = root / "expected.unity3d"
        subprocess.run([sys.executable, "-I", "-B", home / "client_tools/native_endpoint.py", baseline, expected, url],
                       check=True, stdout=subprocess.DEVNULL, timeout=60)
        route_hash = digest(expected)
        assert digest(route) == route_hash and digest(baseline) == baseline_hash
        for path in (config, owner):
            saved = read(path)
            assert saved["url"] == url and saved["sha256"] == route_hash
            assert saved["publicTls"] == realm_hint and saved["keepFixtureField"]
        assert preferences.read_bytes() == original_prefs
        watched = (ports_file, config, owner, route)
        before = [(p.stat().st_ino, p.stat().st_mtime_ns) for p in watched]
        again, _ = run(exe, output, "--test-gateway-ports", game, kit)
        assert again["ok"] and (again["dispatchPort"], again["gamePort"]) == replacement, again
        # A previously saved instance can still name the old pair when the player re-opens the launcher.
        retry, _ = run(exe, output, "--test-online", request)
        assert retry["ok"] and server.launch_requests == 2, retry
        wait_for_bridge_exit(replacement[0])
        assert [(p.stat().st_ino, p.stat().st_mtime_ns) for p in watched] == before

        # Changing only the game port must preserve a player's modified Unity route.
        with route.open("ab") as stream:
            stream.write(b"community fixture")
        modified = digest(route)
        with socket.socket() as blocked_game:
            blocked_game.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            blocked_game.bind(("127.0.0.1", replacement[1]))
            game_only, _ = run(exe, output, "--test-gateway-ports", game, kit)
        assert game_only["ok"] and game_only["dispatchPort"] == replacement[0], game_only
        assert game_only["gamePort"] not in replacement and digest(route) == modified

        # The same modified route cannot be replaced by an automatic dispatch-port change.
        before = [p.read_bytes() for p in (config, owner, ports_file)]
        with socket.socket() as blocked_dispatch:
            blocked_dispatch.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            blocked_dispatch.bind(("127.0.0.1", replacement[0]))
            refused, _ = run(exe, output, "--test-gateway-ports", game, kit)
        assert not refused["ok"] and digest(route) == modified, refused
        assert [p.read_bytes() for p in (config, owner, ports_file)] == before
    print("Managed bridge passed: unavailable saved ports, regenerated Unity route, authenticated game launch, stable retry.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("exe", "kit", "player-home", "openssl"):
        parser.add_argument("--" + arg, required=True, type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="managed-ports-", dir=Path(__file__).resolve().parents[1] / "artifacts") as temp:
        verify(args.exe.resolve(strict=True), args.kit.resolve(strict=True), args.player_home.resolve(strict=True),
               args.openssl.resolve(strict=True), Path(temp))
