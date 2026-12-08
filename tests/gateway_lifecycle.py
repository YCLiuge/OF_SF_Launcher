"""Exercise gateway cleanup with an actual player kit and disposable local game processes."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
from urllib.request import urlopen

from verify import Server, assert_progress, certificate, fixture_resources, loopback_ports, run


INSTANCE = "00000000-0000-0000-0000-000000000001"


def healthy(port, tag=None):
    try:
        with urlopen(f"http://127.0.0.1:{port}/healthz", timeout=0.3) as response:
            return json.load(response)["nativeSession"] if tag is None else json.load(response)["nativeSession"] == tag
    except OSError:
        return False


def wait(check, message, seconds=8):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if check():
            return
        time.sleep(0.05)
    raise AssertionError(message)


def assert_stopped(pair, active):
    wait(lambda: not active.exists(), "Gateway left an active session after the game exited")
    # Check the actual bind operation on both ports, not just the listener table.
    def available():
        with socket.socket() as dispatch, socket.socket() as game:
            for sock, port in zip((dispatch, game), pair):
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
                try:
                    sock.bind(("127.0.0.1", port))
                except OSError:
                    return False
        return True
    wait(available, "Gateway still owns a local port after the game exited")


def previous_gateway(kit, pair, state, lease, script):
    dispatch, game = pair
    environment = {name: value for name, value in os.environ.items()
                   if not name.upper().startswith(("OF_", "OFSF_", "PG"))}
    environment.update(OF_BIND="127.0.0.1", OF_GAME_HOST="127.0.0.1", OF_HTTP_PORT=str(dispatch),
                       OF_GAME_PORT=str(game), OF_DISPATCH_URL=f"http://127.0.0.1:{dispatch}",
                       OF_ACCOUNT_NATIVE="1", OF_PRIVATE_CLIENT_EXE=sys.executable,
                       OF_REMOTE_ACCOUNT_NATIVE="1", OF_PLAYER_REALM_TLS="https://127.0.0.1:1",
                       OF_LAUNCHER_ASSET_DIR=str(lease.parent), OF_LAUNCHER_CHANNEL="taptap",
                       OF_NATIVE_SESSION=lease.parent.name)
    return subprocess.Popen([kit / "runtime-win64/python.exe", "-I", "-B", script, kit, state, str(os.getpid()), lease],
                            cwd=kit, env=environment, creationflags=subprocess.CREATE_NO_WINDOW,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def verify(exe, kit, openssl, root, previous_script):
    context, pin, _ = certificate(openssl, root, "gateway-lifetime")
    pair = loopback_ports()
    fixture = root / "fixture-game"
    shutil.copytree(kit / "runtime-win64", fixture)
    game_entry = fixture / exe.name
    shutil.copyfile(exe, game_entry)
    fixture_resources(fixture)
    with Server([context]) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        origin = f"https://localhost:{server.server_port}"
        realm_key = hashlib.sha256(origin.encode()).hexdigest()
        state = root / "realm-state" / INSTANCE / realm_key
        active = state.with_name("." + realm_key + ".active")
        report, request, receipt = (root / file for file in ("launch.json", "request.json", "game-record.json"))
        base = dict(entry=str(game_entry), kit=str(kit), realm=f"{origin}#ofsf={pin}", dispatch=pair[0], game=pair[1])

        def launch(**settings):
            request.write_text(json.dumps(dict(base, **settings)), encoding="utf-8")
            return run(exe, report, "--test-online", request)[0]

        try:
            # The test launcher stays alive until its bridge exits. The test game exits immediately.
            result = launch(waitGatewayExit=True, arguments=["--test-record", "exit", str(receipt)])
            assert result["ok"] and json.loads(receipt.read_bytes())["gameTicketPresent"], result
            assert_stopped(pair, active)

            # Closing the launcher first leaves the gateway alive for the still-running game.
            die = root / "exit-game"
            hold = ("import sys,time; from pathlib import Path\n"
                    "marker=Path(sys.argv[1]); end=time.monotonic()+35\n"
                    "while not marker.exists() and time.monotonic()<end: time.sleep(.05)")
            deferred = launch(entry=str(fixture / "python.exe"), arguments=["-I", "-B", "-c", hold, str(die)])
            assert deferred["ok"], deferred
            try:
                current = healthy(pair[0])
                assert current and active.exists()
                blocked = launch(arguments=["--test-record", "blocked", str(receipt)])
                assert not blocked["ok"] and "上次网关尚未退出" in blocked["error"], blocked
                assert_progress(blocked, 5, [1, 2, 3], False)
                assert healthy(pair[0], current) and server.launch_requests == 2
            finally:
                die.touch()
            assert_stopped(pair, active)

            # Start a gateway still holding the same lock and ports, with no living game lease.
            old = root / "gateways" / INSTANCE / ("a" * 32)
            old.mkdir(parents=True)
            previous = previous_gateway(kit, pair, state, old / "game.json", previous_script)
            try:
                wait(lambda: active.exists() and healthy(pair[0], old.name), "Previous gateway didn't start")
                result = launch(waitGatewayExit=True, arguments=["--test-record", "restart", str(receipt)])
                assert result["ok"] and previous.wait(timeout=5) == 0, result
                assert server.launch_requests == 3
                assert json.loads(receipt.read_bytes())["arguments"] == ["restart"]
                assert_stopped(pair, active)
            finally:
                if previous.poll() is None:
                    previous.terminate()
                    previous.wait(timeout=5)
        finally:
            server.shutdown()
            thread.join()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for option in ("exe", "kit", "openssl"):
        parser.add_argument("--" + option, type=Path, required=True)
    parser.add_argument("--previous-script", type=Path,
                        default=Path(__file__).resolve().parents[1] / "compat/legacy_gateway.py")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="of-gateway-lifecycle-") as folder:
        verify(args.exe.resolve(strict=True), args.kit.resolve(strict=True), args.openssl.resolve(strict=True),
               Path(folder), args.previous_script.resolve(strict=True))
    print("Gateway lifecycle passed: game exits first, launcher exits first, live game survives restart, orphaned gateway stops.")
