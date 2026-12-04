"""Exercise the packaged gateway's resource discovery and one-use ticket transport."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Thread
import time
from zipfile import ZipFile


REGION = "/dispatch/region_info"
UPDATE = "/dispatch/client_hot_update"
PLAZA = "/private/plaza"
CAPABILITIES = "/local/v1/region"
PREPARE = "/local/v1/accounts/prepare"
RESERVE = "/local/v1/accounts/launch"
SLOT = "ofp_" + "a" * 32
TICKET = "oft_" + "Z" * 43
SLOW_TICKET = "oft_" + "Y" * 43
SLOW_PENDING = "ofh_" + "P" * 43
SLOW_CAPABILITIES_SECONDS = 18.5
REFRESH = {"X-OF-Refresh-Resource-Plan": "1"}


@contextmanager
def serving(server):
    # Wait for request threads so the final response diagnostics have flushed.
    server.daemon_threads = False
    thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02})
    thread.start()
    try:
        yield server.server_port
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


class Upstream(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass

    def reply(self, status, payload):
        data = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        self.server.requests.append(("GET", self.path))
        attempt = self.server.requests.count(("GET", self.path))
        if self.path == PLAZA:
            if attempt == 1 or not self.server.plaza_available:
                self.reply(503, {})
                return
            # The inherited socket timeout must be updated before reading.
            time.sleep(0.18)
            self.reply(200, {})
        elif self.path == CAPABILITIES:
            if attempt > 2:
                # Exceed both the previous login budget and the normal public-read budget.
                time.sleep(SLOW_CAPABILITIES_SECONDS)
            if attempt > 1:
                self.reply(200, {"realm": "overfield-local-v1", "account_features": ["first_launch_wait_v1"]})
            # The first credential-free request loses its connection before the reply.
        else:
            self.reply(404, {})

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.requests.append(("POST", self.path))
        self.server.reservations.append(body)
        if body.get("prepare") == SLOW_TICKET:
            self.reply(200, {"realm": "overfield-local-v1", "slot": SLOT, "pending": SLOW_PENDING, "expires_in": 90})
        # The upstream may already have consumed the ticket. Close without replying.


def post(port, path, body=None, *, headers=None, timeout=60):
    conn = HTTPConnection("127.0.0.1", port, timeout=timeout)
    try:
        conn.request("POST", path, json.dumps(body or {}), {"Content-Type": "application/json", **(headers or {})})
        result = conn.getresponse()
        return result.status, json.loads(result.read())
    finally:
        conn.close()


def exercise(server_root, state):
    sys.path[:0] = [str(server_root / part) for part in ("app", "app/upstream", "vendor/win64", "vendor/common")]
    from game_dispatch import BUILD, NOVEMBER_PATCH, PATCH, GameDispatch
    from local_identity import LocalIdentity
    from player_tls_channels import PlayerTlsChannels
    from private_profiles import create_profile_server
    from realm_maintenance import SelectedFeed
    from remote_password import RemotePassword
    from stage_diagnostics import StageDiagnostics

    class AssetsFixture:
        selected = PATCH

        def select_plaza(self, plan):
            assert plan == {}, plan
            return self.selected

    class UpstreamChannels(PlayerTlsChannels):
        def __init__(self):
            self.connect_timeouts = []

        @contextmanager
        def open(self, port, *, timeout=12):
            self.connect_timeouts.append(timeout)
            with socket.create_connection(("127.0.0.1", port), timeout=timeout) as channel:
                channel.settimeout(0.06)
                yield channel

    state.mkdir()
    identity = LocalIdentity(state / "identity.sqlite3")
    upstream = ThreadingHTTPServer(("127.0.0.1", 0), Upstream)
    upstream.requests = []
    upstream.reservations = []
    upstream.plaza_available = True
    diagnostics = StageDiagnostics(state)
    channels = UpstreamChannels()
    with serving(upstream) as upstream_port:
        remote = RemotePassword(identity, channels, upstream_port, 11033)
        frontend = create_profile_server(identity, port=0)
        frontend.stages = diagnostics
        frontend.remote_password = remote
        dispatch = GameDispatch(f"http://127.0.0.1:{frontend.server_port}", "127.0.0.1", 11033)
        dispatch.assets = AssetsFixture()
        dispatch.maintenance = SelectedFeed(remote)
        frontend.game_dispatch = dispatch
        with serving(frontend) as port:
            with ThreadPoolExecutor(max_workers=2) as concurrent:
                first, second = concurrent.map(lambda _: post(port, REGION), range(2))
            region_status, region = first
            assert region_status == 200 and region["currentVersion"] == f"{BUILD}_{PATCH}", region
            assert second == first
            assert upstream.requests == [("GET", PLAZA), ("GET", PLAZA)], upstream.requests

            upstream.plaza_available = False
            with dispatch.resource_plan_lock:
                assert post(port, REGION, timeout=2) == first
                update_status, update = post(port, UPDATE, timeout=2)
            assert update_status == 200 and update["currentVersion"] == region["currentVersion"], update
            assert upstream.requests == [("GET", PLAZA), ("GET", PLAZA)], upstream.requests

            assert post(port, REGION, headers=REFRESH) == (
                503, {"status": False, "error": "resource_plan_unavailable"})
            assert post(port, REGION) == first

            upstream.plaza_available = True
            dispatch.assets.selected = NOVEMBER_PATCH
            refresh_status, refreshed = post(port, REGION, headers=REFRESH)
            assert refresh_status == 200 and refreshed["currentVersion"] == f"{BUILD}_{NOVEMBER_PATCH}", refreshed
            assert post(port, REGION) == (refresh_status, refreshed)
            assert post(port, UPDATE)[1]["currentVersion"] == refreshed["currentVersion"]

            build, _, version, resource_url, prepared = dispatch.resource_plan
            dispatch.resource_plan = (build, time.monotonic() - 1, version, resource_url, prepared)
            upstream.plaza_available = False
            assert post(port, REGION) == (503, {"status": False, "error": "resource_plan_unavailable"})

            assert post(port, PREPARE, {"slot": SLOT, "ticket": TICKET}) == (503, {"error": "remote_prepare_transport"})
            slow_status, slow = post(port, PREPARE, {"slot": SLOT, "ticket": SLOW_TICKET})
            assert (slow_status, slow.get("pending")) == (200, SLOW_PENDING), slow

    assert upstream.requests == [("GET", PLAZA)] * 7 + [("GET", CAPABILITIES), ("GET", CAPABILITIES),
                                ("POST", RESERVE), ("GET", CAPABILITIES), ("POST", RESERVE)], upstream.requests
    assert channels.connect_timeouts == [6] * 7 + [15] * 5, channels.connect_timeouts
    assert upstream.reservations == [{"slot": SLOT, "prepare": TICKET}, {"slot": SLOT, "prepare": SLOW_TICKET}]
    log = diagnostics.auth.read_text(encoding="ascii")
    public_log = diagnostics.path.read_text(encoding="ascii")
    assert all(value not in content for value in (SLOT, TICKET, SLOW_TICKET, SLOW_PENDING) for content in (log, public_log))
    events = [json.loads(line) for line in log.splitlines()]
    statuses = [row["http_result"] for row in events if "http_result" in row]
    assert [(row["stage"], row["status"]) for row in statuses] == [
        ("region_info", 200), ("region_info", 200), ("region_info", 200), ("hot_update", 200),
        ("region_info", 503), ("region_info", 200), ("region_info", 200), ("region_info", 200),
        ("hot_update", 200), ("region_info", 503), ("ticket_prepare", 503), ("ticket_prepare", 200)], statuses
    login = [row["login"] for row in events if "login" in row]
    assert [(row["stage"], row["result"]) for row in login] == [
        ("ticket_prepare", "transport"), ("ticket_prepare", "ok")], login
    assert login[1]["elapsed_ms"] >= int(SLOW_CAPABILITIES_SECONDS * 1000), login
    print("PASS cached Unity dispatch, explicit resource refresh, slow ticket discovery, unreplayed reservation and redacted diagnostics")


def verify(archive):
    with TemporaryDirectory(prefix="ofsf-launcher-transport-") as folder:
        scratch = Path(folder)
        with ZipFile(archive) as bundle:
            members = [member for member in bundle.namelist() if member.startswith("OverField-Server/")]
            bundle.extractall(scratch, members=members)
        server = scratch / "OverField-Server"
        env = {name: value for name, value in os.environ.items() if not name.startswith("OF_")}
        env["OF_STAGE_DIAGNOSTICS"] = "1"
        subprocess.run([str(server / "runtime-win64/python.exe"), "-B", str(Path(__file__).resolve()),
                        "--inside", str(server), str(scratch / "isolated-state")], check=True, timeout=60, env=env)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--archive", type=Path)
    mode.add_argument("--inside", nargs=2, type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.inside:
        exercise(*args.inside)
    else:
        verify(args.archive)
