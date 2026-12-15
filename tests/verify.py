"""Exercise the release executable against disposable local fixtures."""

import argparse
from contextlib import contextmanager
import ctypes
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import math
import os
from pathlib import Path
import shutil
import socket
import ssl
import subprocess
from tempfile import TemporaryDirectory
import threading
import time
import uuid
from urllib.request import urlopen, Request


def run(exe, result, *arguments, timeout=25):
    started = time.perf_counter_ns()
    process = subprocess.run([str(exe), *map(str, arguments), str(result)], timeout=timeout)
    elapsed = (time.perf_counter_ns() - started) / 1_000_000
    data = json.loads(result.read_text(encoding="utf-8"))
    assert process.returncode == (0 if data.get("ok", True) else 1), data
    return data, elapsed


def invite_fixture(exe, temporary):
    # Pure parser tests. The sample address is never contacted.
    origin = "https://103.45.137.51:41578"
    pin = "7ffe4631eefc89a9252f1173d1b7e6b36ae0994da5c9eb9d18a64ca198a3ec36"
    link = f"{origin}#ofsf={pin}"
    markdown = f"[{link}]({link})"
    report = temporary / "invite.json"
    for invite, ca, count in ((link, "-", 4), (origin, "-", 1), (link[:-1] + "0", "-", 1),
                              (link, "custom.pem", 1), (link.replace("41578", "41579"), "-", 1),
                              ("http://127.0.0.1:18881", "-", 1)):
        result, _ = run(exe, report, "--test-route-count", invite, ca)
        assert result["ok"] and result["count"] == count, result
    split = link[:21] + "\u200b\u2060" + link[21:]
    for value in (link, markdown, f'"{markdown}"', f" “{markdown}” ", f"<{link}>",
                  f"[加入区服](<{link}>)", f"`{link}`", f"\ufeff\u200b{split}\u00a0",
                  f"「『{markdown}』」。", f"[{link}]　 (<{split}>)", f"[<{link}>] ({link})"):
        result, _ = run(exe, report, "--test-parse-realm", value)
        assert result["ok"] and (result["origin"], result["pin"]) == (origin, pin), result
    for value in (f"[{link}](https://localhost:41578#ofsf={pin})", f"[{link}]({origin})",
                  f"[{link}]({link[:-1]}0)", f"[邀请]({link.replace('https:', 'http:')})",
                  f"[邀请]({link[:-1]})", markdown[:-1], f"[{link}](file:///invite)",
                  f"[{link}] (https://localhost:41578#ofsf={pin})", f"[另一台.example]({link})",
                  "https://localhost:65536", "https://localhost:+18443", "https://localhost:abc",
                  "http://103.45.137.51:18881", "http://player.example:18881", "http://0.0.0.0:18881",
                  f"http://192.168.1.20:18881#ofsf={pin}", "http://127.0.0.1:18881/local/v1/region"):
        result, _ = run(exe, report, "--test-parse-realm", value)
        assert not result["ok"], (value, result)
    for value, expected in (("server.example", "https://server.example:18443"),
                            ("[::1]:41578", "https://[::1]:41578"),
                            ("http://192.168.1.20", "http://192.168.1.20:18881"),
                            ("HTTP://10.9.0.4:18882/", "http://10.9.0.4:18882"),
                            ("http://localhost:18881", "http://127.0.0.1:18881"),
                            ("http://[fd00::1]", "http://[fd00::1]:18881"),
                            ("[局域网](http://172.16.0.2:18882)", "http://172.16.0.2:18882")):
        result, _ = run(exe, report, "--test-parse-realm", value)
        assert result["ok"] and result["origin"] == expected and not result["pin"], result


def client_path_fixture(exe, temporary, cross_volume=False):
    report = temporary / "client-path.json"
    profile = str(uuid.UUID(int=42))
    short = temporary / "stock" / profile / "Client"
    deep = temporary / ("portable-" + "x" * 52) / ".of-launcher-clients" / profile / "Client"
    hash_file = (Path("launcher_Data/yoo/DefaultPackage/ManifestFiles") /
                 "PackageManifest_DefaultPackage_2026-10-21-14-05-50.hash")
    payload = b"a" * 32
    for client in (short, deep):
        (client / "MelonLoader").mkdir(parents=True)
        (client / "launcher.exe").touch()
        (client / "version.dll").touch()
        (client.parent / ".stock-ready").write_text("1\n", encoding="ascii")
        manifest = Path("\\\\?\\" + str(client / hash_file))
        manifest.parent.mkdir(parents=True)
        manifest.write_bytes(payload)

    path, _ = run(exe, report, "--test-client-path", short / "launcher.exe", temporary, "stock")
    assert path["ok"] and Path(path["entry"]) == short / "launcher.exe", path
    assert Path(path["workingDirectory"]) == short, path

    original = deep / "launcher.exe"
    assert str(original).isascii() and len(str(deep / hash_file)) >= 260, original
    custom, _ = run(exe, report, "--test-client-path", original, temporary)
    assert custom["ok"] and Path(custom["entry"]) == original, custom
    path, _ = run(exe, report, "--test-client-path", original, temporary, "stock", profile)
    assert path["ok"], path
    alias = Path(path["entry"])
    assert alias != original and alias.samefile(original), path
    assert Path(path["workingDirectory"]) == alias.parent, path
    manifest = alias.parent / hash_file
    assert len(str(manifest)) < 260 and manifest.read_bytes() == payload, manifest
    repeated, _ = run(exe, report, "--test-client-path", original, temporary, "stock", profile)
    assert Path(repeated["entry"]) == alias, repeated
    relocated = temporary / (("玩家目录" * 17) + "新位置") / "Client" / "launcher.exe"
    relocated.parent.mkdir(parents=True)
    relocated.touch()
    updated, _ = run(exe, report, "--test-client-path", relocated, temporary, "stock", profile)
    new_entry = Path(updated["entry"])
    assert updated["ok"] and new_entry != alias and new_entry.samefile(relocated) and alias.samefile(original), updated

    if not cross_volume:
        return
    with TemporaryDirectory(prefix="of-path-") as scratch:
        state = Path(scratch)
        assert state.drive.casefold() != temporary.drive.casefold() and str(state).isascii(), state
        portable = temporary / "portable"
        portable.mkdir()
        runner = portable / exe.name
        shutil.copyfile(exe, runner)
        cross = temporary / ("中文游戏" * 18) / "Client"
        cross.mkdir(parents=True)
        entry = cross / "launcher.exe"
        entry.touch()
        long_name = "\\\\?\\" + str(cross / hash_file)
        source = Path(long_name)
        source.parent.mkdir(parents=True)
        source.write_bytes(payload)
        short_name = ctypes.create_unicode_buffer(260)
        length = ctypes.windll.kernel32.GetShortPathNameW(str(entry), short_name, len(short_name))
        if 0 < length < len(short_name) and short_name.value.isascii() and len(str(Path(short_name.value).parent / hash_file)) < 260:
            return  # The fallback is only needed when Windows cannot supply a short name.
        result, _ = run(runner, report, "--test-client-path", entry, state, "stock")
        assert result["ok"], result
        short_entry = Path(result["entry"])
        if short_entry.drive.casefold() == state.drive.casefold():
            assert short_entry.parents[2].samefile(state), result
        else:
            assert short_entry.parents[2].samefile(portable), result
            assert not list(state.glob(".of-client-*")), "failed junction attempt left an alias behind"
        assert short_entry.samefile(entry), result
        assert Path(result["workingDirectory"]) == short_entry.parent, result
        manifest = short_entry.parent / hash_file
        assert len(str(manifest)) < 260 and manifest.read_bytes() == payload, manifest

        (cross / "game-work").mkdir()
        config = cross / "of-launch.json"
        config.write_text(json.dumps({"schemaVersion": 1, "entry": entry.name, "workingDirectory": "game-work"}), encoding="utf-8")
        result, _ = run(runner, report, "--test-client-path", config, state, "stock")
        assert result["ok"], result
        workdir = Path(result["workingDirectory"])
        assert workdir == Path(result["entry"]).parent / "game-work" and workdir.samefile(cross / "game-work"), result


def launch_fixture(exe, temporary, runs):
    game = temporary / "魔改分支 空格"
    game.mkdir()
    (game / "Mods").mkdir()
    mod = game / "Mods" / "player.dll"
    mod.write_bytes(b"user-owned DLL contents")
    shutil.copyfile(exe, game / "community.exe")
    assert not (game / ".of-private-client.json").exists()
    manifest = game / "of-launch.json"
    out = temporary / "game-start.json"
    recording = temporary / "game-receipt.json"
    arguments = ["汉字 空格", "", 'a"b', "ending\\", "x & y"]
    base = dict(schemaVersion=1, entry="community.exe", workingDirectory=".", mode="exe")
    doc = dict(base, arguments=["--test-record", *arguments, str(recording)])
    manifest.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
    times = []
    for index in range(runs):
        if index:
            recording.unlink()
        data, _ = run(exe, out, "--test-launch", manifest)
        assert data["ok"], data
        times.append(data["microseconds"] / 1000)
        deadline = time.monotonic() + 5
        while not recording.exists() and time.monotonic() < deadline:
            time.sleep(0.02)
        receipt = json.loads(recording.read_text(encoding="utf-8"))
        assert Path(receipt["cwd"]) == game, receipt
        assert receipt["arguments"] == arguments, receipt
        if index == 0:
            mod.write_bytes(b"modified by player between launches")
    assert mod.read_bytes() == b"modified by player between launches"
    data, _ = run(exe, out, "--test-import-client", manifest)
    assert data["ok"] and Path(data["entry"]) == game / "community.exe"
    legacy = temporary / "player-settings.json"
    endpoint = "https://lan.example:18443"
    legacy.write_text(json.dumps({"home": str(game), "publicTls": endpoint}), encoding="utf-8")
    (game / "player-ports.json").write_text('{"http": 18940, "game": 11034}', encoding="utf-8")
    data, _ = run(exe, out, "--test-import-client", legacy)
    assert data["ok"] and data["realm"] == endpoint and data["dispatchPort"] == 18940
    assert data["mode"] == "ofsf" and Path(data["kit"]) == game / "OverField-Server"
    for entry in ("../other.exe", "C:relative.exe", "../community.exe", ".. /community.exe", "x./community.exe",
                  "NUL.exe", "COM¹.exe", "files/NUL/entry.exe", "missing.exe", "bad\u0000.exe"):
        manifest.write_text(json.dumps(dict(base, entry=entry)), encoding="utf-8")
        data, _ = run(exe, out, "--test-launch", manifest)
        assert not data["ok"], (entry, data)
    return times


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def parse_request(self):
        if self.raw_requestline == b"OF-SF/1 ACCOUNT\n":
            self.raw_requestline = self.rfile.readline(65537)
        return super().parse_request()

    def respond(self, status, data):
        payload = json.dumps(data).encode()
        self.send_response(status)
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(payload)

    def do_GET(self):
        self.respond(200, {"realm": "overfield-local-v1", "region_name": "Local fixture",
                           "account_features": ["first_launch_wait_v1"]})

    def do_POST(self):
        value = self.rfile.read(int(self.headers["Content-Length"]))
        if not value:
            return
        body = json.loads(value)
        if self.path == "/local/v1/accounts/launch" and body.get("prepare") == "oft_" + "b" * 43:
            self.server.launch_requests += 1
            self.respond(200, {"realm": "overfield-local-v1", "slot": "ofp_" + "a" * 32,
                               "pending": "ofh_" + "c" * 43, "expires_in": 90})
        else:
            self.server.account_requests.append(body)
            self.respond(200, {"realm": "overfield-local-v1", "slot": "ofp_" + "a" * 32,
                               "ticket": "oft_" + "b" * 43, "nickname": "Fixture"})


class Server(ThreadingHTTPServer):
    def __init__(self, contexts):
        super().__init__(("127.0.0.1", 0), Handler)
        self.contexts = contexts
        self.accepted = 0
        self.account_requests = []
        self.launch_requests = 0

    def get_request(self):
        raw, address = super().get_request()
        context = self.contexts[min(self.accepted, len(self.contexts) - 1)]
        self.accepted += 1
        raw.settimeout(6)
        try:
            return context.wrap_socket(raw, server_side=True), address
        except OSError:
            raw.close()
            raise


def certificate(openssl, temporary, label):
    key = temporary / f"{label}.key"
    cert = temporary / f"{label}.pem"
    config = temporary / "openssl.cnf"
    config.write_text("[req]\ndistinguished_name=dn\n[dn]\n", encoding="ascii")
    process = subprocess.run([str(openssl), "req", "-config", str(config), "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
                    "-subj", "/CN=localhost", "-addext", "subjectAltName=DNS:localhost,IP:127.0.0.1",
                    "-keyout", str(key), "-out", str(cert)], stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
    if process.returncode:
        raise RuntimeError(process.stderr)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(cert, key)
    raw = ssl.PEM_cert_to_DER_cert(cert.read_text(encoding="ascii"))
    return context, hashlib.sha256(raw).hexdigest(), cert


def route_fixture(exe, temporary, alpha, beta, pin):
    """A secondary may handle a public probe failure, never a rejected peer or a lost POST."""
    folder = temporary / "route-test"
    folder.mkdir()
    entry = folder / "fixture.exe"
    shutil.copyfile(exe, entry)
    config, report, receipt = (folder / name for name in ("login.json", "result.json", "receipt.json"))

    class Maintenance(Handler):
        def do_GET(self):
            self.respond(503, {"code": "realm_maintenance"})

    class DroppedPost(Handler):
        def do_POST(self):
            self.server.account_requests.append(self.rfile.read(int(self.headers["Content-Length"])))
            self.close_connection = True

    @contextmanager
    def endpoint(context, handler=Handler):
        with Server([context]) as server:
            server.RequestHandlerClass = handler
            thread = threading.Thread(target=server.serve_forever, args=(0.05,), daemon=True)
            thread.start()
            try:
                yield server
            finally:
                server.shutdown()
                thread.join()

    def invite(port):
        return f"https://127.0.0.1:{port}#ofsf={pin}"

    def start(primary, backup):
        settings = dict(entry=str(entry), kit="", dispatch=18881, game=11033,
                        realm=invite(primary), backup=invite(backup),
                        arguments=["--test-record", "route", str(receipt)], waitGame=True)
        config.write_text(json.dumps(settings), encoding="utf-8")
        result, _ = run(exe, report, "--test-online", config)
        return result

    with endpoint(alpha) as spare, socket.socket() as closed:
        closed.bind(("127.0.0.1", 0))
        down = closed.getsockname()[1]
        single, _ = run(exe, report, "--test-probe", invite(down), "-")
        assert not single["ok"] and "12029" in single["error"], single
        with socket.socket() as other_down:
            other_down.bind(("127.0.0.1", 0))
            result = start(down, other_down.getsockname()[1])
            assert not result["ok"] and "线路均无法连接" in result["error"], result
            assert_progress(result, 4, [1], False)
        with endpoint(beta) as untrusted:
            result = start(untrusted.server_port, spare.server_port)
            assert not result["ok"] and "指纹" in result["error"] and spare.accepted == 0, result
        with endpoint(alpha, Maintenance) as busy:
            result = start(busy.server_port, spare.server_port)
            assert not result["ok"] and "维护" in result["error"] and spare.accepted == 0 and not busy.account_requests, result
        with endpoint(alpha, DroppedPost) as lost:
            result = start(lost.server_port, spare.server_port)
            assert not result["ok"] and len(lost.account_requests) == 1 and spare.accepted == 0, result
        result = start(down, spare.server_port)
        assert result["ok"] and result["via"] == invite(spare.server_port).split("#")[0], result
        assert json.loads(receipt.read_text(encoding="utf8"))["gameTicketPresent"]
        assert len(spare.account_requests) == 2  # One login, one ticket.
        with endpoint(alpha) as primary:
            receipt.unlink()
            result = start(primary.server_port, spare.server_port)
            assert result["ok"] and result["via"] == invite(primary.server_port).split("#")[0], result
            assert len(primary.account_requests) == 2 and len(spare.account_requests) == 2
        # A TCP listener alone is insufficient. Simulate an ingress hanging at TLS.
        with socket.socket() as stalled:
            stalled.bind(("127.0.0.1", 0))
            stalled.listen()
            receipt.unlink()
            started = time.monotonic()
            result = start(stalled.getsockname()[1], spare.server_port)
            assert time.monotonic() - started < 7, "TLS probe exceeded its budget"
            assert result["ok"] and result["via"] == invite(spare.server_port).split("#")[0], result
            assert len(spare.account_requests) == 4 and receipt.exists()


def network_fixture(exe, temporary, openssl):
    alpha, pin, root = certificate(openssl, temporary, "alpha")
    beta, _, wrong_root = certificate(openssl, temporary, "beta")
    route_fixture(exe, temporary, alpha, beta, pin)
    bundle = temporary / "ca-bundle.pem"
    bundle.write_bytes(b"\xef\xbb\xbf\n " + wrong_root.read_bytes() + b"\n" + root.read_bytes())
    der = temporary / "root.cer"
    der.write_bytes(ssl.PEM_cert_to_DER_cert(root.read_text(encoding="ascii")))
    from launch_ui import verify_launch_ui
    verify_launch_ui(exe, temporary, alpha, root)
    report = temporary / "network.json"
    for contexts, tests in (
        ([alpha], [("--test-probe", pin, "-", True), ("--test-account", pin, "-", True),
                   ("--test-probe", "0" * 64, "-", False), ("--test-probe", None, root, True),
                   ("--test-account", None, bundle, True), ("--test-account", None, der, True),
                   ("--test-account", pin, root, True), ("--test-account", pin, wrong_root, False),
                   ("--test-account", "0" * 64, root, False),
                   ("--test-account", None, wrong_root, False), ("--test-probe", None, "-", False)]),
        ([alpha, beta], [("--test-account", pin, "-", False)]),
    ):
        with Server(contexts) as server:
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            initial = f"https://localhost:{server.server_port}"
            try:
                for command, expected_pin, authority, expected in tests:
                    before = len(server.account_requests)
                    url = initial + ("#ofsf=" + expected_pin if expected_pin else "")
                    result, _ = run(exe, report, command, url, authority)
                    assert result["ok"] is expected, (command, authority, expected, result)
                    assert len(server.account_requests) == before + int(expected and command == "--test-account"), result
                if len(contexts) == 1:
                    pinned = f"{initial}#ofsf={pin}"
                    copied = f'"[{pinned}]({pinned})"'
                    result, _ = run(exe, report, "--test-account", copied, "-")
                    assert result["ok"] and result["authenticated"], result
                    wrong = f"{initial}#ofsf={'0' * 64}"
                    count = len(server.account_requests)
                    result, _ = run(exe, report, "--test-account", f"[{wrong}]({wrong})", "-")
                    assert not result["ok"] and len(server.account_requests) == count, result
                    # A rejected certificate must stop the progress bar before credentials or a game ticket are sent.
                    entry = temporary / "client-for-certificate-rejection.exe"
                    entry.touch()
                    config = temporary / "failed-connection.json"
                    config.write_text(json.dumps({"entry": str(entry), "kit": "", "dispatch": 18881, "game": 11033,
                        "realm": initial + "#ofsf=" + "0" * 64, "arguments": []}), encoding="utf-8")
                    failed, _ = run(exe, report, "--test-online", config)
                    assert not failed["ok"], failed
                    assert_progress(failed, 4, [1], False)
            finally:
                server.shutdown()
                thread.join()

    class BusyRealm(Handler):
        def do_POST(self):
            if self.server.account_requests:
                self.send_response(429)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            time.sleep(6.2)
            super().do_POST()

    with Server([alpha]) as server:
        server.RequestHandlerClass = BusyRealm
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        address = f"https://localhost:{server.server_port}#ofsf={pin}"
        try:
            slow, _ = run(exe, report, "--test-account", address, "-")
            assert slow["ok"] and slow["authenticated"] and len(server.account_requests) == 1, slow
            limited, _ = run(exe, report, "--test-account", address, "-")
            assert not limited["ok"] and limited["error"] == "rate_limited", limited
        finally:
            server.shutdown()
            thread.join()


def p95(values):
    return round(sorted(values)[math.ceil(0.95 * len(values)) - 1], 2)


def assert_progress(result, total, steps, completed):
    expected = [{"step": step, "total": total, "complete": False} for step in steps]
    if completed:
        expected.append({"step": total, "total": total, "complete": True})
    assert result["progress"] == expected, result


def loopback_ports():
    with socket.socket() as left, socket.socket() as right:
        left.bind(("127.0.0.1", 0))
        right.bind(("127.0.0.1", 0))
        return left.getsockname()[1], right.getsockname()[1]


def fixture_resources(fixture):
    installed = fixture / "launcher_Data" / "StreamingAssets" / "yoo" / "DefaultPackage"
    installed.mkdir(parents=True)
    (fixture / "version").write_text("community-test", encoding="utf-8-sig")
    (installed / "PackageManifest_DefaultPackage.version").write_text("custom", encoding="utf-8-sig")
    active = fixture / "launcher_Data/yoo/DefaultPackage/ManifestFiles"
    active.mkdir(parents=True)
    (active / "PackageManifest_DefaultPackage.version").write_text("interrupted", encoding="ascii")
    (active / "PackageManifest_DefaultPackage_interrupted.bytes").write_bytes(b"partial cache")
    (active / "PackageManifest_DefaultPackage_interrupted.hash").write_bytes(
        hashlib.md5(b"complete original manifest").hexdigest().encode("ascii"))
    changed = b"different bytes installed by the community author"
    (installed / "PackageManifest_DefaultPackage_custom.bytes").write_bytes(changed)
    (installed / "PackageManifest_DefaultPackage_custom.hash").write_bytes(b"custom-hash")
    (installed / "custom.bundle").write_bytes(changed)
    return changed


def gateway_fixture(kit, temporary, script=None):
    fixture = temporary / "魔改分支 空格"
    changed = fixture_resources(fixture)
    dispatch, game = loopback_ports()
    origin = f"http://127.0.0.1:{dispatch}"
    environment = {name: value for name, value in os.environ.items() if not name.upper().startswith("OF_")}
    environment.update(OF_BIND="127.0.0.1", OF_GAME_HOST="127.0.0.1", OF_HTTP_PORT=str(dispatch),
                       OF_GAME_PORT=str(game), OF_DISPATCH_URL=origin, OF_ACCOUNT_NATIVE="1",
                       OF_PRIVATE_CLIENT_EXE=str(fixture / "community.exe"),
                       OF_LAUNCHER_ASSET_DIR=str(fixture), OF_LAUNCHER_CHANNEL="taptap",
                       OF_NATIVE_SESSION="local-launcher-fixture")
    if script is None:
        script = Path(__file__).resolve().parents[1] / "compat" / "legacy_gateway.py"
    with subprocess.Popen([str(kit / "runtime-win64" / "python.exe"), "-I", "-B", str(script), str(kit),
                           str(temporary / "fake-realm-state"), str(os.getpid()), str(temporary / "lease.json")],
                          cwd=kit, env=environment, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          creationflags=subprocess.CREATE_NO_WINDOW) as process:
        try:
            deadline = time.monotonic() + 12
            while True:
                if process.poll() is not None:
                    raise RuntimeError(process.stderr.read().decode("utf-8", errors="replace"))
                if time.monotonic() > deadline:
                    raise TimeoutError("Bundled OF_SF gateway did not start")
                try:
                    with urlopen(origin + "/healthz", timeout=0.4) as reply:
                        if json.load(reply).get("nativeSession") == environment["OF_NATIVE_SESSION"]:
                            break
                except OSError:
                    time.sleep(0.05)
            for prefix in ("", "/private-game"):
                routes = origin + prefix + "/dispatch/"
                with urlopen(Request(routes + "get_login_url_list", data=b"{}"), timeout=3) as reply:
                    login_urls = json.load(reply)
                    assert login_urls == {"LoginUrlList": []}, login_urls
                with urlopen(Request(routes + "client_hot_update", data=b"{}"), timeout=3) as reply:
                    update = json.load(reply)
                    assert update["currentVersion"] == "community-test_custom"
                    assert update["hotOssUrl"] == origin + "/Resources"
                with urlopen(Request(routes + "region_info", data=b"{}"), timeout=3) as reply:
                    region = json.load(reply)
                    assert region["gate_tcp_ip"] == "127.0.0.1" and region["gate_tcp_port"] == game, region
                    assert region["currentVersion"] == update["currentVersion"], region
            with urlopen(origin + "/Resources/community-test/PackageManifest_DefaultPackage.version", timeout=3) as reply:
                assert reply.read() == b"custom"
            for leaf in ("PackageManifest_DefaultPackage_custom.bytes", "custom.bundle"):
                with urlopen(origin + "/Resources/community-test/" + leaf, timeout=3) as reply:
                    assert reply.read() == changed
        finally:
            if process.poll() is None:
                process.terminate()
                process.communicate(timeout=5)


def online_fixture(exe, kit, temporary, openssl):
    context, pin, root = certificate(openssl, temporary, "end-to-end")
    from launch_ui import verify_gateway_log_ui
    verify_gateway_log_ui(exe, temporary, context, pin, kit)
    launcher = temporary / "launcher"
    launcher.mkdir()
    binary = launcher / "Launcher.exe"
    shutil.copyfile(exe, binary)
    fixture = temporary / "登录测试 魔改分支"
    fixture.mkdir()
    shutil.copyfile(exe, fixture / "community.exe")
    dispatch, game = loopback_ports()
    with Server([context]) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            receipt = temporary / "online-receipt.json"
            config = temporary / "online-input.json"
            settings = {"entry": str(fixture / "community.exe"), "kit": str(kit),
                "dispatch": dispatch, "game": game, "realm": f"https://localhost:{server.server_port}#ofsf={pin}",
                "arguments": ["--test-record", "linked", str(receipt)]}
            config.write_text(json.dumps(settings), encoding="utf-8")
            for key, label in (("dispatch", "派发"), ("game", "游戏")):
                # A bound socket with no listener reproduces a Windows excluded port
                # without changing the system TCP configuration. This client has fixed ports.
                with socket.socket() as unavailable:
                    unavailable.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
                    unavailable.bind(("127.0.0.1", settings[key]))
                    blocked, _ = run(binary, temporary / "online.json", "--test-online", config)
                assert not blocked["ok"] and str(settings[key]) in blocked["error"] and label in blocked["error"], blocked
                assert_progress(blocked, 5, [1, 2, 3], False)
                assert server.launch_requests == 0 and not receipt.exists()

            incomplete, _ = run(binary, temporary / "online.json", "--test-online", config)
            assert not incomplete["ok"] and "资源清单" in incomplete["error"], incomplete
            assert_progress(incomplete, 5, [1, 2, 3], False)
            assert server.launch_requests == 0 and not receipt.exists()
            with socket.socket() as probe:
                assert probe.connect_ex(("127.0.0.1", dispatch)) != 0
            fixture_resources(fixture)

            entry = Path(settings["entry"])
            for compatibility_host in (False, True):
                if compatibility_host:
                    receipt.unlink()
                    # The CA-only login must hand over the verified peer to the packaged gateway.
                    settings.pop("backup")
                    settings["realm"] = f"https://localhost:{server.server_port}"
                    settings["certificate"] = str(root)
                    config.write_text(json.dumps(settings), encoding="utf-8")
                    # The fixture links this Windows DLL itself. Use the normal system copy beside it.
                    shutil.copyfile(Path(os.environ["SystemRoot"]) / "System32/version.dll", fixture / "version.dll")
                    (fixture / "MelonLoader").mkdir()
                else:
                    # The local game gateway must request its launch ticket on the selected backup.
                    settings["realm"] = f"https://127.0.0.1:{loopback_ports()[0]}#ofsf={pin}"
                    settings["backup"] = f"https://127.0.0.1:{server.server_port}#ofsf={pin}"
                    config.write_text(json.dumps(settings), encoding="utf-8")
                result, _ = run(binary, temporary / "online.json", "--test-online", config)
                assert result["ok"], result
                assert result["via"] == settings.get("backup", settings["realm"]).split("#")[0], result
                assert_progress(result, 5, range(1, 6), True)
                deadline = time.monotonic() + 5
                while not receipt.exists() and time.monotonic() < deadline:
                    time.sleep(0.02)
                data = json.loads(receipt.read_text(encoding="utf-8"))
                actual_entry = Path(data["entry"])
                assert Path(data["cwd"]).samefile(fixture) and data["gameTicketPresent"], data
                assert data["launcherGamePort"] == str(game), data
                assert data["arguments"] == ["linked"] and actual_entry.samefile(entry), data
                if compatibility_host:
                    assert str(actual_entry).isascii(), data
                else:
                    assert actual_entry == entry, data
                assert len(server.account_requests) == 4 + compatibility_host
                assert server.launch_requests == 1 + compatibility_host
                deadline = time.monotonic() + 8
                while time.monotonic() < deadline:
                    try:
                        with socket.create_connection(("127.0.0.1", dispatch), 0.4):
                            time.sleep(0.10)
                    except OSError:
                        break
                else:
                    raise AssertionError("Launcher-owned bridge did not exit after its game")
        finally:
            server.shutdown()
            thread.join()


@contextmanager
def isolated_postgres(temporary, pg_bin):
    # Always initialise a new cluster. The operator's database URI is never used by this fixture.
    data = temporary / "pgdata"
    password = uuid.uuid4().hex
    pwfile = temporary / "test-password"
    pwfile.write_text(password, encoding="ascii")
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    ctl = [str(pg_bin / "pg_ctl.exe"), "-D", str(data), "-w"]
    try:
        subprocess.run([pg_bin / "initdb.exe", "-D", data, "--no-locale", "--encoding=UTF8", "-U", "launcher_test",
                        "--auth=scram-sha-256", "--pwfile", pwfile], check=True, stdout=subprocess.DEVNULL)
    finally:
        pwfile.unlink(missing_ok=True)
    subprocess.run([*ctl, "-l", str(temporary / "pg.log"), "-o", f"-h 127.0.0.1 -p {port}", "start"],
                   check=True, stdout=subprocess.DEVNULL)
    try:
        yield f"postgresql://launcher_test:{password}@127.0.0.1:{port}/postgres"
    finally:
        subprocess.run([*ctl, "stop", "-m", "fast"], check=True, stdout=subprocess.DEVNULL)


def host_fixture(exe, kit, temporary, pg_bin, gateway_kit, protocol_kit):
    with isolated_postgres(temporary, pg_bin) as dsn:
        return exercise_rust_host(exe, kit, temporary, dsn, gateway_kit, protocol_kit)


def exercise_rust_host(exe, kit, temporary, dsn, gateway_kit, protocol_kit):
    world = temporary / "局域网存档"
    config = temporary / "host-input.json"
    output = temporary / "host-receipt.json"

    def command(action, **settings):
        config.write_text(json.dumps(dict(kit=str(kit), world=str(world), action=action, **settings)), encoding="utf-8")
        child_env = dict(os.environ, OFSF_DATABASE_URL=dsn, OF_ACCOUNT_REGISTRATION="open",
                         OFSF_REQUIRE_ACCOUNT_CHALLENGE="0")
        for name in ("OFSF_OPERATOR_DATABASE_URL", "OFSF_ADMIN_INITIAL_PASSWORD", "OF_CLIENT_ROOT", "OFSF_MODS"):
            child_env.pop(name, None)
        start = time.perf_counter()
        process = subprocess.run([exe, "--test-host", config, output], env=child_env, timeout=105)
        data = json.loads(output.read_text(encoding="utf-8"))
        assert process.returncode == (0 if data["ok"] else 1), data
        return data, (time.perf_counter() - start) * 1000

    status, _ = command("status")
    assert status["ok"] and not status["active"], status
    address = status["addresses"][0]
    with socket.socket() as probe:
        probe.bind((address, 0))
        port = probe.getsockname()[1]
    rejected, _ = command("start", listen="0.0.0.0", port=port)
    assert not rejected["ok"], rejected
    assert_progress(rejected, 2, [1], False)
    try:
        started, wall = command("start", listen=address, port=port)
        assert started["ok"] and started["running"] and started["listen"] == address, started
        assert_progress(started, 2, [1, 2], True)
        invite = started["invite"]
        assert invite.startswith(f"https://{address}:{port}#ofsf="), started
        state = world / "rust-host.json"
        saved = json.loads(state.read_text(encoding="utf-8"))
        assert {saved["dispatchPort"], saved["adminPort"]}.isdisjoint({18881, 11033, port})
        assert Path(saved["binary"]).name == "of-game-server.exe"
        assert dsn not in state.read_text(encoding="utf-8")
        attached, _ = command("start", listen=address, port=port)
        assert attached["invite"] == invite, attached
        assert_progress(attached, 2, [1], True)
        second = json.loads(state.read_text(encoding="utf-8"))
        assert second["pid"] == saved["pid"] and second["created"] == saved["created"]

        checked, _ = run(exe, output, "--test-probe", invite, "-")
        assert checked["ok"], checked
        challenge, _ = run(exe, output, "--test-challenge", invite)
        assert challenge["ok"] and challenge["imageBytes"] > 32, challenge
        invalid_pin, _ = run(exe, output, "--test-probe", invite.split("#")[0] + "#ofsf=" + "0" * 64, "-")
        assert not invalid_pin["ok"], invalid_pin

        body = {"username": "launcher_fixture", "password": "a synthetic test credential", "nickname": "测试队长"}
        endpoint = f"http://127.0.0.1:{saved['dispatchPort']}/local/v1/accounts/register"
        with urlopen(Request(endpoint, data=json.dumps(body).encode(), headers={"Content-Type": "application/json"}), timeout=6) as response:
            assert json.load(response)["created"]
        from registration_ui import verify_rust_registration
        verify_rust_registration(exe, temporary, invite)
        client = temporary / "rust-fixture-game"
        shutil.copytree(protocol_kit / "runtime-win64", client)
        fixture_resources(client)
        modes = ["direct", "bridge", "direct-http", "bridge-http"] if gateway_kit else ["direct", "direct-http"]
        for mode in modes:
            bridged = mode.startswith("bridge")
            target = f"http://127.0.0.1:{saved['dispatchPort']}" if mode.endswith("-http") else invite
            receipt = temporary / f"{mode}-game-receipt.json"
            dispatch, game = loopback_ports()
            arguments = ["-B", str(Path(__file__).resolve().with_name("native_game.py")), str(protocol_kit),
                         str(world / "certs" / f"{address}.crt"), str(receipt)]
            if bridged:
                arguments += ["--bridge-port", str(game)]
            config.write_text(json.dumps({"entry": str(client / "python.exe"),
                "kit": str(gateway_kit) if bridged else "", "dispatch": dispatch, "game": game,
                "realm": target, "nickname": body["nickname"], "birthday": "2001-01-15",
                "arguments": arguments}), encoding="utf-8")
            fake_secrets = dict.fromkeys(("OFSF_DATABASE_URL", "OFSF_OPERATOR_DATABASE_URL", "OFSF_ADMIN_INITIAL_PASSWORD",
                                          "OF_ADMIN_TOKEN"), "host-only-synthetic-sentinel")
            completed = subprocess.run([exe, "--test-online", config, output], env=dict(os.environ, **fake_secrets), timeout=45)
            joined = json.loads(output.read_text(encoding="utf-8"))
            assert completed.returncode == 0, joined
            assert joined["ok"], joined
            total = 5 if bridged else 4
            assert_progress(joined, total, range(1, total + 1), True)
            deadline = time.monotonic() + 30
            while not receipt.exists() and time.monotonic() < deadline:
                time.sleep(0.02)
            data = json.loads(receipt.read_text(encoding="utf-8"))
            assert data["entered"] and data["nickname"] == body["nickname"], data
        if gateway_kit:
            from save_roundtrip import verify_save_roundtrip
            verify_save_roundtrip(exe, temporary, invite, saved["dispatchPort"], gateway_kit)
            from home_ui import verify_home_forms
            verify_home_forms(exe, temporary, invite)
        stopped, _ = command("stop")
        assert stopped["ok"] and not stopped["active"], stopped
        restarted, _ = command("start", listen=address, port=port)
        assert restarted["invite"] == invite, restarted
        login, _ = run(exe, output, "--test-account", invite, "-")
        assert login["ok"] and login["authenticated"], login
    finally:
        stopped, _ = command("stop", port=port)
        assert stopped["ok"] and not stopped["active"], stopped
    with socket.socket() as probe:
        probe.settimeout(0.5)
        assert probe.connect_ex((address, port)) != 0
    return {"engine": "rust", "storage": "disposable PostgreSQL", "persisted_account": True,
            "personal_save_roundtrip": bool(gateway_kit), "rust_game_entry": modes,
            "interface": "lan_ipv4" if address != "127.0.0.1" else "loopback", "start_ms": round(wall, 2)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", type=Path, default=Path("artifacts/Release-test/OFLauncher.exe"))
    parser.add_argument("--openssl", type=Path)
    parser.add_argument("--gateway-kit", type=Path)
    parser.add_argument("--host-kit", type=Path, help="Extracted Rust native server release or built OF_SF_Rebuild source tree")
    parser.add_argument("--pg-bin", type=Path, help="PostgreSQL bin directory with initdb and pg_ctl for the disposable host test")
    parser.add_argument("--protocol-kit", type=Path, help="Original OF_SF/OverField-Server checkout with tests/test_game_realm.py")
    parser.add_argument("--cross-volume", action="store_true", help="check NTFS junctions on a second local volume")
    parser.add_argument("--runs", type=int, default=15)
    args = parser.parse_args()
    if not 2 <= args.runs <= 100:
        parser.error("--runs must be between 2 and 100")
    exe = args.exe.resolve(strict=True)
    gateway_kit = args.gateway_kit.resolve(strict=True) if args.gateway_kit else None
    parent = Path(__file__).resolve().parents[1] / "artifacts"
    parent.mkdir(exist_ok=True)
    temporary = parent / ("verify-" + uuid.uuid4().hex)
    temporary.mkdir()
    try:
        from resource_overlay import verify as verify_overlay
        verify_overlay(temporary / "overlay")
        invite_fixture(exe, temporary)
        client_path_fixture(exe, temporary, args.cross_volume)
        launches = launch_fixture(exe, temporary, args.runs)
        ui = []
        ui_initialization = []
        for _ in range(args.runs):
            data, wall = run(exe, temporary / "ui.json", "--benchmark-ui")
            ui.append(wall)
            ui_initialization.append(data["microseconds"] / 1000)
        if args.openssl:
            network_fixture(exe, temporary, args.openssl.resolve(strict=True))
        if gateway_kit:
            if (gateway_kit / "app/hidden_characters.py").is_file():
                subprocess.run([gateway_kit / "runtime-win64/python.exe", "-I", "-B",
                                Path(__file__).with_name("resource_overlay.py"), "--wire"], check=True, timeout=15)
            gateway_fixture(gateway_kit, temporary)
            if args.openssl:
                online_fixture(exe, gateway_kit, temporary, args.openssl.resolve(strict=True))
        host = None
        if args.host_kit:
            kit = args.host_kit.resolve(strict=True)
            pg_bin = args.pg_bin or kit / ".local" / "pg" / "bin"
            protocol = args.protocol_kit or kit.parent / "OF_SF" / "OverField-Server"
            host = host_fixture(exe, kit, temporary, pg_bin.resolve(strict=True), gateway_kit, protocol.resolve(strict=True))
        print(json.dumps({"runs": args.runs, "size_bytes": exe.stat().st_size,
                          "ui_initialization_p95_ms": p95(ui_initialization), "ui_process_wall_p95_ms": p95(ui),
                          "manifest_to_pid_p95_ms": p95(launches),
                          "loopback_tls_tests": bool(args.openssl), "bundled_gateway_test": bool(args.gateway_kit),
                          "account_to_spawn_test": bool(args.openssl and args.gateway_kit), "host_test": host}))
    finally:
        checked = temporary.resolve(strict=True)
        if checked.parent != parent.resolve(strict=True) or not checked.name.startswith("verify-"):
            raise RuntimeError("Unexpected fixture location")
        shutil.rmtree(checked)


if __name__ == "__main__":
    main()
