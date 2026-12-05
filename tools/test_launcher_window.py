"""Exercise the shipped WPF controls and player trust path against isolated local test realms."""
from contextlib import ExitStack, contextmanager
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import itertools
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import ssl
import socket
import subprocess
import sys
from threading import Thread
import time
from unittest.mock import patch


def certificate_pin(path):
    return hashlib.sha256(ssl.PEM_cert_to_DER_cert(path.read_text("ascii"))).hexdigest()


def trust_cases(root, temp, address, certificate):
    from player_connection import connect, is_lan_ip, parse_address, probe
    from player_tls_channels import PlayerTlsChannels, entered_address
    for value,want in (("example.org","https://example.org:18443"),("https://example.org","https://example.org:18443"),
                       ("localhost:443","https://localhost"),("::1","https://[::1]:18443"),("[::1]:1324","https://[::1]:1324")):
        assert entered_address(value)==want
    for bad in ("http://localhost","https://x:0","x:65536","https://user@x","host/path","https://x?",""):
        try:entered_address(bad)
        except ValueError:pass
        else:raise AssertionError(bad)
    for host in ("10.0.0.1", "172.16.0.1", "172.31.255.254", "192.168.1.2", "127.0.0.1", "::1", "fd00::20"):
        assert is_lan_ip(entered_address(host)), host
    for host in ("localhost", "realm.lan", "8.8.8.8", "100.64.0.1", "172.15.255.254", "172.32.0.1", "2001:4860::1"):
        assert not is_lan_ip(entered_address(host)), host
    fingerprint = certificate_pin(certificate)
    invite = address + "#ofsf=" + fingerprint
    assert parse_address(address) == (address, "")
    assert parse_address(address + "#ofsf=" + fingerprint.upper()) == (address, fingerprint)
    for bad in (address + "#ofsf=", address + "#ofsf=" + "g" * 64,
                address + "#other=" + fingerprint, invite + "#other", invite + "?x=1",
                address + "/other#ofsf=" + fingerprint, address + "?foo=bar#ofsf=" + fingerprint):
        try:parse_address(bad)
        except ValueError:pass
        else:raise AssertionError(bad)
    scratch=temp/"empty trust profile";scratch.mkdir()
    with patch.dict(os.environ,LOCALAPPDATA=str(scratch)):
        assert probe(scratch, {"address":address}) == {"ok":False, "code":"invite_required"}
        assert not (scratch/"player-settings.json").exists()
        result=connect(scratch,{"address":address})
        assert result["code"]=="invite_required" and "fingerprint" not in result
        assert connect(scratch, {"address": address, "fingerprint": fingerprint, "renew": True})["code"]=="invite_required"
        bad_invite = address + "#ofsf=" + "0" * 64
        assert connect(scratch, {"address": bad_invite})["code"] == "invite_mismatch"
        assert probe(scratch, {"address": bad_invite})["code"] == "invite_mismatch"
        discovered = probe(scratch, {"address": invite})
        assert discovered["ok"] and discovered["publicTls"]==address and discovered["caFile"]==""
        assert discovered["nicknameCheck"] is False and "lines" not in discovered
        assert not (scratch/"player-settings.json").exists() and not (scratch/"OF_SF/Certificates").exists()
        wrong_host = invite.replace("localhost", "127.0.0.1")
        assert connect(scratch, {"address": wrong_host})["code"]=="invite_mismatch"
        assert not (scratch/"player-settings.json").exists() and not (scratch/"OF_SF/Certificates").exists()
        result=connect(scratch,{"address":invite})
        assert result["ok"] and Path(result["caFile"]).name=="of-leaf-"+fingerprint+".pem"
        assert result["publicTls"]==address
        before = (scratch/"player-settings.json").read_bytes()
        assert b"#ofsf=" not in before
        saving = json.loads(before)
        assert saving["inviteFingerprint"] == fingerprint
        assert saving["servers"][0]["inviteFingerprint"] == fingerprint
        assert result["inviteFingerprint"] == fingerprint
        observed = probe(scratch, {"address":address})
        assert observed["ok"] and observed["latencyMs"] > 0 and observed["nicknameCheck"] is True
        with patch("player_connection._probe_region", return_value=(200, {"realm":"another-service"}, 1, b"")) as check:
            assert probe(scratch, {"address":address}) == {"ok":False, "code":"wrong_realm"}
            check.assert_called_once_with(address, result["caFile"])
        assert (scratch/"player-settings.json").read_bytes() == before
        from player_connection import inspect_catalog
        with patch("player_connection.inspect_catalog", side_effect=AssertionError("Ordinary login read the catalog")):
            with patch.object(PlayerTlsChannels, "verified_socket", autospec=True,
                              side_effect=PlayerTlsChannels.verified_socket) as tls:
                assert connect(scratch,{"address":address})["inviteFingerprint"] == fingerprint
                assert tls.call_count == 1
        assert connect(scratch,{"address":address,"inspectCatalog":True})["catalogItems"] == 0
        assert inspect_catalog(address, str(certificate)) == 0
    import player_connection
    assert player_connection.public_root_path().is_file()
    isolated = temp/"no system CAs"
    isolated.mkdir()
    with patch.object(ssl, "create_default_context", side_effect=lambda: ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)):
        assert connect(isolated, {"address":address})["code"]=="invite_required"
        with patch.object(player_connection, "PUBLIC_ROOT", certificate), patch.object(player_connection, "PUBLIC_ROOT_SHA256", fingerprint):
            result = connect(isolated, {"address":address})
            assert result["ok"] and Path(result["caFile"]) == certificate.resolve()
            try: connect(isolated,{"address":address.replace("localhost","127.0.0.1")})
            except ssl.SSLCertVerificationError: pass
            else: raise AssertionError("Bundled CA accepted the wrong hostname")
        with patch.object(player_connection, "PUBLIC_ROOT", certificate):
            try: player_connection.public_root_path()
            except ValueError: pass
            else: raise AssertionError("Changed bundled root accepted")
    print("PASS system and bundled public roots, public invitations, existing pins and wrong hostname",flush=True)


def ip_certificate(temp, name):
    cert, key = temp / (name + ".pem"), temp / (name + ".key")
    subprocess.run(["openssl", "req", "-config", str(temp / "openssl-test.cnf"),
                    "-newkey", "rsa:2048", "-nodes", "-x509", "-days", "1", "-subj", "/CN=localhost",
                    "-addext", "subjectAltName=DNS:localhost,IP:127.0.0.1", "-addext", "basicConstraints=critical,CA:TRUE",
                    "-keyout", str(key), "-out", str(cert)], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return cert, key


def lan_pin_cases(temp, endpoint, cert, key, wrong_ip_cert, wrong_ip_key):
    from player_connection import connect, probe
    from private_account_api import request

    profile = temp / "lan-pin-profile"
    profile.mkdir()
    preferences = profile / "player-settings.json"
    cert_cache = profile / "OF_SF/Certificates"
    with patch.dict(os.environ, LOCALAPPDATA=str(profile)), endpoint(cert, key) as server:
        address = f"https://127.0.0.1:{server.server_port}"
        form = {"address": address}
        assert probe(profile, form) == {"ok": False, "code": "lan_unseen"}
        assert not server.requests and not preferences.exists() and not cert_cache.exists()
        assert connect(profile, {**form, "caFile": str(wrong_ip_cert)})["code"] == "trust_changed"
        server.metadata = {"realm": "different-realm"}
        assert connect(profile, form)["code"] == "wrong_realm"
        assert not preferences.exists() and not cert_cache.exists()

        server.metadata = {}
        result = connect(profile, form)
        assert result["ok"] and result["lanCertificate"] is True
        pin = Path(result["connectionCaFile"])
        digest = certificate_pin(cert)
        assert pin.is_file() and pin.name == "of-leaf-" + digest + ".pem"
        assert Path(json.loads(preferences.read_bytes())["caFile"]) == pin
        assert probe(profile, form)["ok"] and connect(profile, form)["lanCertificate"] is True
        server.metadata = {"realm_id": "a" * 32, "public_endpoints": [address, "https://public.invalid:18443"]}
        assert [line["publicTls"] for line in probe(profile, form)["lines"]] == [address]
        server.metadata = {}

        rotated, rotated_key = ip_certificate(temp, "lan-rotation")
        server.test_context.load_cert_chain(rotated, rotated_key)
        requests_before = list(server.requests)
        assert connect(profile, form)["code"] == "trust_changed"
        try:
            request({"publicTls": address, "caFile": str(pin)}, "POST", "/local/v1/accounts/login", {"password": "fixture-only"})
        except ssl.SSLCertVerificationError:
            pass
        else:
            raise AssertionError("the account request accepted a different LAN certificate")
        assert server.requests == requests_before
        renewed = connect(profile, {"address": address + "#ofsf=" + certificate_pin(rotated)})
        assert renewed["ok"] and renewed["lanCertificate"] is True and Path(renewed["connectionCaFile"]) != pin

    with patch.dict(os.environ, LOCALAPPDATA=str(profile)), endpoint(wrong_ip_cert, wrong_ip_key) as server:
        address = f"https://127.0.0.1:{server.server_port}"
        saved = preferences.read_bytes()
        try:
            connect(profile, {"address": address})
        except ssl.SSLCertVerificationError:
            pass
        else:
            raise AssertionError("LAN trust accepted a certificate with no matching IP SAN")
        assert not server.requests and preferences.read_bytes() == saved
    print("PASS first-use LAN trust, rejection of the wrong realm and SAN, and pinned certificate rotation", flush=True)


def public_invite_cases(temp, endpoint, cert, key, replacement_cert, replacement_key):
    from player_connection import connect, probe

    profile = temp / "public-invite-profile"
    profile.mkdir()
    preferences = profile / "player-settings.json"
    pin_home = profile / "OF_SF/Certificates"
    with patch.dict(os.environ, LOCALAPPDATA=str(profile)), endpoint(cert, key) as server:
        address = f"https://localhost:{server.server_port}"
        replacement_invite = address + "#ofsf=" + certificate_pin(replacement_cert)
        valid = address + "#ofsf=" + certificate_pin(cert)
        for action in (probe, connect):
            assert action(profile, {"address": replacement_invite, "caFile": str(cert)})["code"] == "invite_mismatch"
            assert server.requests == [] and not pin_home.exists() and not preferences.exists()

        assert connect(profile, {"address": address, "caFile": str(cert)})["ok"]
        saved = preferences.read_bytes()
        server.metadata = {"realm": "different-realm"}
        assert connect(profile, {"address": valid})["code"] == "wrong_realm"
        assert preferences.read_bytes() == saved and not pin_home.exists()

        server.metadata = {}
        pinned = connect(profile, {"address": valid})
        old_pin = Path(pinned["connectionCaFile"])
        assert pinned["ok"] and old_pin.is_file()
        frozen = preferences.read_bytes()
        server.test_context.load_cert_chain(replacement_cert, replacement_key)
        before = list(server.requests)
        assert probe(profile, {"address": address})["code"] == "trust_changed"
        assert connect(profile, {"address": valid})["code"] == "invite_mismatch"
        assert server.requests == before and preferences.read_bytes() == frozen
        renewed = connect(profile, {"address": replacement_invite})
        assert renewed["ok"] and Path(renewed["connectionCaFile"]) != old_pin
        updated = preferences.read_bytes()
        assert b"#ofsf=" not in updated
        saved = json.loads(updated)
        assert saved["publicTls"] == address and saved["inviteFingerprint"] == certificate_pin(replacement_cert)
        assert [row["inviteFingerprint"] for row in saved["servers"]] == [saved["inviteFingerprint"]]
    print("PASS public invitation leaf pinning, rejection before HTTP, wrong realm, and invitation-only rotation", flush=True)


def legacy_domain_cases(temp, endpoint, cert, key):
    from player_connection import PUBLIC_ROOT, connect, probe

    profile = temp / "legacy-domain"
    profile.mkdir()
    with endpoint(cert, key, delay=7.25) as server, ThreadPoolExecutor(max_workers=2) as workers:
        address = f"https://localhost:{server.server_port}"
        form = {"address": address, "caFile": str(cert)}
        observed = workers.submit(probe, profile, form)
        verified = workers.submit(connect, profile, form)
        assert observed.result()["latencyMs"] >= 7250
        assert verified.result()["publicTls"] == address
        assert "inviteFingerprint" not in json.loads((profile / "player-settings.json").read_bytes())

    expected = (200, {"realm": "overfield-local-v1"}, 1, ssl.PEM_cert_to_DER_cert(cert.read_text("ascii")))
    for action in (probe, connect):
        with patch("player_connection._probe_region", side_effect=(ssl.SSLCertVerificationError(), expected)) as read:
            assert action(profile, {"address": address, "caFile": str(PUBLIC_ROOT)})["ok"]
            assert [call.args[1] for call in read.call_args_list] == [str(PUBLIC_ROOT), ""]
        with patch("player_connection._probe_region", side_effect=ssl.SSLCertVerificationError()) as read:
            assert action(profile, {"address": address, "caFile": str(cert)})["code"] == "trust_changed"
            read.assert_called_once_with(address, str(cert))
        with patch("player_connection._probe_region", side_effect=(socket.gaierror(), expected)) as read:
            assert action(profile, {"address": address, "caFile": str(cert)})["ok"]
            assert read.call_count == 2
        with patch("player_connection._probe_region", side_effect=socket.gaierror()) as read:
            assert action(profile, {"address": address, "caFile": str(cert)})["code"] == "dns_failed"
            assert read.call_count == 2
    print("PASS older HTTPS domains with slow replies, one DNS retry, bundled public CA recovery, and strict custom CA", flush=True)


def line_probe_cases(temp, certificate, key, untrusted_certificate, untrusted_key):
    from player_connection import connect, probe

    class Endpoint(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def handle(self):
            try:
                preface = self.rfile.readline(64)
            except (ConnectionResetError, ConnectionAbortedError):
                return  # Fingerprint discovery and rejection send no application protocol data.
            if preface == b"OF-SF/1 ACCOUNT\n":
                super().handle()

        def parse_request(self):
            if not super().parse_request():
                return False
            self.server.requests.append((self.command, self.path, dict(self.headers.items())))
            return True

        def do_GET(self):
            time.sleep(self.server.delay)
            doc = {"realm": "overfield-local-v1", "account_features": ["nickname_check_v1"]}
            if self.server.ports is not None:
                doc["public_ports"] = self.server.ports
            doc.update(self.server.metadata)
            data = json.dumps(doc).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    @contextmanager
    def endpoint(cert, tls_key, delay=0):
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(cert, tls_key)
        with ThreadingHTTPServer(("127.0.0.1", 0), Endpoint) as server:
            server.delay = delay
            server.ports = None
            server.metadata = {}
            server.requests = []
            server.test_context = context
            server.socket = context.wrap_socket(server.socket, server_side=True)
            thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)
            thread.start()
            try:
                yield server
            finally:
                server.shutdown()
                thread.join(5)

    profile = temp / "line-probe-profile"
    profile.mkdir()
    config = profile / "player-settings.json"
    config.write_bytes(b'{"servers": []}\n')
    with ExitStack() as stack:
        source = stack.enter_context(endpoint(certificate, key, delay=1.4))
        fast = stack.enter_context(endpoint(certificate, key))
        unrelated = stack.enter_context(endpoint(certificate, key))
        untrusted = stack.enter_context(endpoint(untrusted_certificate, untrusted_key))
        offline = stack.enter_context(socket.socket())
        offline.bind(("127.0.0.1", 0))
        ports = [source.server_port, fast.server_port, unrelated.server_port, untrusted.server_port, offline.getsockname()[1]]
        source.ports = ports
        fast.ports = list(reversed(ports))
        unrelated.ports = [source.server_port, unrelated.server_port]
        untrusted.ports = ports

        address = f"https://localhost:{source.server_port}"
        form = {"address": address, "caFile": str(certificate), "password": "fixture-unused-password"}
        result = probe(profile, form)
        assert result["ok"] and result["nicknameCheck"] and result["publicTls"] == address, result
        assert result["publicPorts"] == sorted(ports), result
        assert [line["port"] for line in result["lines"]] == sorted(ports), result
        lines = {line["port"]: line for line in result["lines"]}
        assert all(line["publicTls"] == f"https://localhost:{port}" for port, line in lines.items()), lines
        assert {port for port, line in lines.items() if line["status"] == "online"} == {source.server_port, fast.server_port}, lines
        assert all(lines[port]["status"] == "unavailable" and lines[port].get("latencyMs") is None for port in ports[2:]), lines
        assert result["latencyMs"] == lines[source.server_port]["latencyMs"] >= 1300, lines
        assert 0 < lines[fast.server_port]["latencyMs"] < lines[source.server_port]["latencyMs"], lines
        assert not untrusted.requests
        assert len(fast.requests) == len(unrelated.requests) == 1

        source.delay = 0
        for metadata in (None, [], [source.server_port], [fast.server_port, True], [fast.server_port] * 2,
                         [fast.server_port, 65536], [fast.server_port, *range(20000, 20008)]):
            source.ports = metadata
            old = probe(profile, form)
            assert old["ok"] and set(old) == {"ok", "latencyMs", "publicTls", "caFile", "nicknameCheck"}, old
        assert len(fast.requests) == len(unrelated.requests) == 1

        source.ports = fast.ports = [fast.server_port]
        outside_group = probe(profile, form)
        assert outside_group["publicPorts"] == [fast.server_port], outside_group
        assert {line["port"] for line in outside_group["lines"] if line["status"] == "online"} == {source.server_port, fast.server_port}, outside_group

        moved = connect(profile, {**form, "address": f"https://localhost:{unrelated.server_port}",
                                  "expectedLine": result["lineProof"]})
        assert moved["ok"] is False and moved["code"] == "line_group_changed", moved
        for method, route, headers in source.requests + fast.requests + unrelated.requests:
            assert (method, route) == ("GET", "/local/v1/region")
            assert not {field.lower() for field in headers}.intersection({"authorization", "cookie", "proxy-authorization"})
            assert headers.get("Content-Length", "0") == "0"
            assert form["password"] not in json.dumps(headers)
    assert config.read_bytes() == b'{"servers": []}\n'

    # Two different authorities for the same gateway, and a separate realm
    # whose public metadata deliberately duplicates the selected realm's list.
    gateway_cert, gateway_key = ip_certificate(temp, "lines")
    lan_pin_cases(temp, endpoint, gateway_cert, gateway_key, untrusted_certificate, untrusted_key)
    public_invite_cases(temp, endpoint, certificate, key, untrusted_certificate, untrusted_key)
    legacy_domain_cases(temp, endpoint, certificate, key)
    with ExitStack() as stack:
        origin = stack.enter_context(endpoint(gateway_cert, gateway_key, delay=1.2))
        fast = stack.enter_context(endpoint(gateway_cert, gateway_key))
        other_realm = stack.enter_context(endpoint(gateway_cert, gateway_key))
        seed = f"https://localhost:{origin.server_port}"
        alternate = f"https://127.0.0.1:{fast.server_port}"
        impostor = f"https://localhost:{other_realm.server_port}"
        group = {"realm_id": "1" * 32, "public_endpoints": [seed, alternate, impostor]}
        origin.metadata = fast.metadata = group
        other_realm.metadata = {**group, "realm_id": "2" * 32}
        form = {"address": seed, "caFile": str(gateway_cert)}
        found = probe(profile, form)
        lines = {line["publicTls"]: line for line in found["lines"]}
        assert lines[alternate]["latencyMs"] < lines[seed]["latencyMs"]
        assert lines[impostor]["status"] == "unavailable"
        from_alternate = probe(profile, {**form, "address": alternate})
        assert from_alternate["lineProof"] == found["lineProof"]
        assert {line["publicTls"] for line in from_alternate["lines"] if line["status"] == "online"} == {seed, alternate}
        selected = {**form, "address": alternate, "expectedLine": found["lineProof"]}
        with patch.dict(os.environ, LOCALAPPDATA=str(temp / "line-certificate-profile")):
            verified = connect(profile, selected)
            assert verified["ok"] and Path(verified["connectionCaFile"]).name.startswith("of-leaf-")
            assert json.loads(config.read_bytes())["caFile"] == str(gateway_cert)
            fast.metadata = {**group, "public_endpoints": [seed, alternate]}
            updated = connect(profile, selected)
            assert updated["ok"] and updated["lineProof"]["endpoints"] == sorted([seed, alternate])
            fast.metadata = {**group, "realm_id": "3" * 32}
            assert connect(profile, selected)["code"] == "line_group_changed"
            # The actual account transport must keep the verified TLS leaf after the check.
            from private_account_api import request
            fast.test_context.load_cert_chain(untrusted_certificate, untrusted_key)
            previous = len(fast.requests)
            try:
                request({"publicTls": alternate, "caFile": verified["connectionCaFile"]}, "POST", "/local/v1/accounts/login", {"password": "fixture-only"})
            except ssl.SSLCertVerificationError:
                pass
            else:
                raise AssertionError("changed line certificate was allowed to reach account transport")
            assert len(fast.requests) == previous
    print("PASS TLS line measurements, cross-host same-realm validation, immutable login trust, and old server schema", flush=True)


def compile_probe(root):
    framework=Path(os.environ["WINDIR"])/"Microsoft.NET/Framework64/v4.0.30319"
    wpf=framework/"WPF"
    binary=root/"launcher-window-qa.exe"
    subprocess.run([str(framework/"csc.exe"),"/nologo","/platform:x64","/target:exe","/out:"+str(binary),
                    "/r:System.Windows.Forms.dll","/r:System.Xaml.dll",
                    *("/r:"+str(wpf/(name+".dll")) for name in ("WindowsBase","PresentationCore","PresentationFramework")),
                    str(Path(__file__).with_suffix(".cs"))],check=True)
    return binary


def exercise_window(root,temp,cert,key):
    from local_identity import LocalIdentity
    from realm_accounts import AccountService, AccountError
    import player_captcha
    identity=LocalIdentity(temp/"wpf-accounts.sqlite")
    accounts=AccountService(identity)
    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*args):pass
        def handle(self):
            try:
                preface=self.rfile.readline(64)
            except (ConnectionResetError, ConnectionAbortedError):
                return  # A certificate-only probe may close without opening an account channel.
            if preface==b"OF-SF/1 ACCOUNT\n":
                super().handle()
        def reply(self,status,data):
            blob=json.dumps(data).encode()
            self.send_response(status);self.send_header("Content-Type","application/json")
            self.send_header("Content-Length",str(len(blob)));self.end_headers();self.wfile.write(blob)
        def do_GET(self):
            self.reply(200,{"realm":"overfield-local-v1","account_features":["captcha_lookup_v1","password_change_v1","nickname_check_v1"]})
        def do_POST(self):
            body=json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            try:
                result=self.server.accounts.request(self.path,body,"127.0.0.1","127.0.0.1",True,True,gateway_source="window-fixture")
                if self.path.rsplit("/",1)[-1] in ("login","register"):
                    result.update(import_ticket="ofi_"+"a"*43,import_expires_in=300)
                self.reply(200,result)
            except AccountError as error:self.reply(error.status,{"error":error.code})
    context=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER);context.load_cert_chain(cert,key)
    with ThreadingHTTPServer(("127.0.0.1",0),Handler) as http, ThreadingHTTPServer(("127.0.0.1",0),Handler) as second_http:
        http.accounts=accounts
        second_http.accounts=AccountService(LocalIdentity(temp/"wpf-other-realm.sqlite"))
        second_http.socket=context.wrap_socket(second_http.socket,server_side=True)
        other_work=Thread(target=second_http.serve_forever,daemon=True);other_work.start()
        alternate="https://localhost:"+str(second_http.server_port)
        http.socket=context.wrap_socket(http.socket,server_side=True)
        work=Thread(target=http.serve_forever,daemon=True);work.start()
        url="https://localhost:"+str(http.server_port)
        prefs=root/"player-settings.json"
        original=prefs.read_bytes() if prefs.is_file() else None
        source=temp/"Original"
        (source/"version").write_text("2026-10-21-14-05-50\n",encoding="ascii")
        prefs.write_text(json.dumps({"source":str(source),"base":"","publicTls":url,"caFile":str(cert),
                         "channelLogin":False,"channelLoginManual":True,"autoUpdate":False,
                         "servers":[{"publicTls":url,"caFile":str(cert)},{"publicTls":alternate,"caFile":str(cert)}]}),encoding="utf8")
        try:
            rotation=temp/"rotation-profile";rotation.mkdir()
            with patch.dict(os.environ, LOCALAPPDATA=str(rotation)):
                from player_connection import connect
                invite=url+"#ofsf="+certificate_pin(cert)
                assert connect(rotation,{"address":invite})["ok"]
                second,key2=temp/"rotation.pem",temp/"rotation.key"
                subprocess.run(["openssl","req","-config",str(temp/"openssl-test.cnf"),"-newkey","rsa:2048","-nodes","-x509","-days","1","-subj","/CN=localhost",
                                "-addext","subjectAltName=DNS:localhost","-addext","basicConstraints=critical,CA:TRUE","-addext","keyUsage=critical,digitalSignature,keyCertSign",
                                "-keyout",str(key2),"-out",str(second)],check=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
                context.load_cert_chain(second,key2)
                assert connect(rotation,{"address":url})["code"]=="trust_changed"
                assert connect(rotation,{"address":invite})["code"]=="invite_mismatch"
                assert connect(rotation,{"address":url+"#ofsf="+certificate_pin(second)})["ok"]
                context.load_cert_chain(cert,key)
            line_probe_cases(temp, cert, key, second, key2)
            legacy = connect(rotation,{"address":url,"caFile":str(cert),"inspectCatalog":True})
            assert legacy["ok"] and "catalogItems" not in legacy
            binary=compile_probe(root)
            # Only this in-process test issuer uses deterministic challenge text. The binary and player CLI are unmodified.
            answers=itertools.cycle("23456")
            probe_env = {**os.environ, "OF_TEST_OTHER_REALM": alternate,
                         "OF_TEST_REALM_INVITE": url + "#ofsf=" + certificate_pin(cert)}
            if os.environ.get("OF_TEST_LAUNCHER_LOCAL") == "1":
                with socket.socket() as listener:
                    listener.bind(("0.0.0.0", 0))
                    probe_env["OF_TEST_UI_LOCAL_PORT"] = str(listener.getsockname()[1])
            try:
                with patch.object(player_captcha.secrets,"choice",side_effect=lambda choices:next(answers)):
                    subprocess.run([str(binary)],check=True,timeout=180,env=probe_env)
            finally:
                if "OF_TEST_UI_LOCAL_PORT" in probe_env and (root/"LocalServer/local-server.json").is_file():
                    subprocess.run([sys.executable, "-B", str(root/"client_tools/player_local_server.py")],
                                   input=b'{"action":"stop"}',check=True,capture_output=True,timeout=45)
            import private_account_api
            transport={"publicTls":url,"caFile":str(cert)}
            def verify_password(password):
                return private_account_api.handle({"action":"login","server":transport,"username":"本地测试OwO","password":password})
            assert verify_password("window-test-password")["code"]=="invalid_credentials"
            assert verify_password("\U0001f680"*128)["ok"]
        finally:
            if original is None:prefs.unlink(missing_ok=True)
            else:prefs.write_bytes(original)
            http.shutdown();work.join(5);second_http.shutdown();other_work.join(5)
