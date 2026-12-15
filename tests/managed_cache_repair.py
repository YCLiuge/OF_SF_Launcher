"""Exercise signed stock-cache repair with dummy binaries and a loopback publisher."""

import _winapi
import argparse
from hashlib import sha256
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import stat
from tempfile import TemporaryDirectory
import threading
import time

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, utils

from interop_seed import fixture, prepare as prepare_stock, write
from verify import certificate, loopback_ports, run


def verify(exe, openssl, root):
    source, kit, *_ = fixture(root)
    context, pin, _ = certificate(openssl, root, "publisher")
    key = ec.generate_private_key(ec.SECP256R1())
    public = key.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    files = {"Mods/mod.dll": b"test host", "ManagedModules/main.dll": b"test logic",
             "UserLibs/Chat.Client.dll": b"test library", "Resources/demo/sound.ogg": b"test media"}
    objects = {sha256(data).hexdigest(): data for data in files.values()}
    records = [dict(path=path, sha256=sha256(data).hexdigest(), size=len(data), type=kind)
               for (path, data), kind in zip(files.items(), ("host", "module", "data", "media"), strict=True)]
    records[1]["module_id"] = "logic_main"
    now = int(time.time())
    manifest = json.dumps(dict(schema=1, realm="fixture", channel="stable", sequence=1, release_id="first",
                               host_abi="overfield-melon-net6-1ff9d52-ofsf-v1", issued_at=now, expires_at=now + 600,
                               objects=records)).encode()
    r, s = utils.decode_dss_signature(key.sign(manifest, ec.ECDSA(hashes.SHA256())))
    signature = (r.to_bytes(32, "big") + s.to_bytes(32, "big")).hex()
    region = json.dumps({"realm": "overfield-local-v1", "modContent": {
        "sameOrigin": True, "publicKey": public.hex(), "realm": "fixture", "channel": "stable",
    }}).encode()
    published = dict(objects)

    class Publisher(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_GET(self):
            if self.path == "/local/v1/region":
                data = region
            elif self.path == "/mod/v1/realms/fixture/channels/stable/current":
                data = manifest
            else:
                data = published.get(self.path.removeprefix("/mod/v1/objects/"))
                if data is None:
                    self.send_error(404)
                    return
            self.send_response(200)
            self.send_header("Content-Length", str(len(data)))
            if data is manifest:
                self.send_header("X-OF-Signature", signature)
            self.end_headers()
            self.wfile.write(data)

    with ThreadingHTTPServer(("127.0.0.1", 0), Publisher) as server:
        server.socket = context.wrap_socket(server.socket, server_side=True)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        config = dict(entry=str(source / "launcher.exe"), kit=str(kit),
                      realm=f"https://localhost:{server.server_port}#ofsf={pin}")
        request = write(root / "managed-input.json", json.dumps(config).encode())

        def prepare(failure=""):
            result, _ = run(exe, root / "result.json", "--test-prepare-managed-stock", request)
            assert not list((root / "stock-clients").rglob("*.tmp"))
            if failure:
                assert not result["ok"] and failure in result["error"], result
                return
            assert result["ok"], result
            assert result["digest"] == sha256(manifest).hexdigest(), result["managedStatus"]
            client = Path(result["entry"]).parent
            assert client.is_relative_to(root / "stock-clients") and not client.samefile(source)
            for name, data in files.items():
                assert (client / name).read_bytes() == data, name
            assert (client / "manifest.json").read_bytes() == manifest
            assert (client / "manifest.sig").read_text() == signature
            return client

        try:
            client = prepare()
            custom = write(client / "Mods/custom.dll", b"third party")
            original = write(source / "Mods/mod.dll", b"retail mod")
            host = client / "Mods/mod.dll"
            logic = client / "ManagedModules/main.dll"
            unchanged = logic.stat().st_mtime_ns
            host.unlink()
            assert prepare() == client
            assert logic.stat().st_mtime_ns == unchanged
            home, _ = prepare_stock(exe, root, source, kit)
            ordinary = home / "Client"
            assert ordinary != client and (home / ".stock-ready").exists()
            local_mod = write(ordinary / "Mods/mod.dll", b"ordinary mod")
            for name in (*files, "manifest.json", "manifest.sig"):
                path = client / name
                path.write_bytes(bytes(path.stat().st_size))
            prepare()
            media = client / "Resources/demo/sound.ogg"
            media.unlink()
            media.parent.rmdir()
            prepare()

            # A bad object unrelated to the missing file must prevent publication.
            digest = records[-1]["sha256"]
            published[digest] = bytes(len(objects[digest]))
            (root / "mod-content/objects" / digest).write_bytes(published[digest])
            host.unlink()
            prepare("客户端准备失败")
            assert not host.exists()
            published[digest] = objects[digest]
            prepare()

            # Both the network and cached signatures are invalid: no repair.
            host.unlink()
            good, signature = signature, "00" * 64
            [cached] = (root / "mod-content/subscriptions").glob("*/releases/*.json")
            cached.write_text(json.dumps({**json.loads(cached.read_bytes()), "signature": signature}))
            prepare("校验失败")
            assert not host.exists()
            signature = good
            prepare()

            host.write_bytes(b"bad")
            with host.open("rb"):
                prepare("客户端准备失败")
                assert host.read_bytes() == b"bad"
            host.chmod(stat.S_IREAD)
            try:
                prepare("客户端准备失败")
                assert host.read_bytes() == b"bad"
            finally:
                host.chmod(stat.S_IWRITE)
            prepare()
            host.unlink()
            host.hardlink_to(original)
            prepare("客户端准备失败")
            assert host.samefile(original)
            host.unlink()
            prepare()

            mods = client / "Mods"
            parked = mods.rename(client / "parked")
            _winapi.CreateJunction(str(source / "Mods"), str(mods))
            try:
                prepare("客户端准备失败")
                assert not (source / "Mods/OFChannelLogin.dll").exists()
            finally:
                mods.rmdir()
                parked.rename(mods)
            prepare()

            for name in ("OFChannelLogin.dll", "OFRetailRoute.dll"):
                active = mods / name
                expected = active.read_bytes()
                active.write_bytes(bytes(len(expected)))
                prepare()
                assert active.read_bytes() == expected
                active.unlink()
                prepare()
                assert active.read_bytes() == expected
            assert custom.read_bytes() == b"third party" and original.read_bytes() == b"retail mod"
            assert local_mod.read_bytes() == b"ordinary mod"

            # Exercise a framed alternate entry for both the download and the live Mod session.
            class FramedPublisher(Publisher):
                def parse_request(self):
                    if self.raw_requestline == b"OF-SF/1 ACCOUNT\n":
                        self.raw_requestline = self.rfile.readline(65537)
                    return super().parse_request()

            server.RequestHandlerClass = FramedPublisher
            directory = json.loads(region)
            directory["modContent"].update(module="logic_main", sessionSameOrigin=True)
            region = json.dumps(directory).encode()
            config.update(realm=f"https://127.0.0.1:{loopback_ports()[0]}#ofsf={pin}",
                          backup=f"https://127.0.0.1:{server.server_port}#ofsf={pin}")
            request.write_text(json.dumps(config))
            redirected = prepare()
            result = json.loads((root / "result.json").read_bytes())
            assert result["sessionUrl"] == f"wss://127.0.0.1:{server.server_port}/mod/v1/session", result
            assert result["sessionPin"] == pin
            # Changing only the usable backup must not fork this invitation's subscription.
            with ThreadingHTTPServer(("127.0.0.1", 0), FramedPublisher) as second:
                second.socket = context.wrap_socket(second.socket, server_side=True)
                other = threading.Thread(target=second.serve_forever, daemon=True)
                other.start()
                try:
                    config["backup"] = f"https://127.0.0.1:{second.server_port}#ofsf={pin}"
                    request.write_text(json.dumps(config))
                    assert prepare() == redirected
                    result = json.loads((root / "result.json").read_bytes())
                    assert result["sessionUrl"] == f"wss://127.0.0.1:{second.server_port}/mod/v1/session"
                finally:
                    second.shutdown()
                    other.join()
        finally:
            server.shutdown()
            thread.join()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", type=Path, required=True)
    parser.add_argument("--openssl", type=Path, required=True)
    args = parser.parse_args()
    with TemporaryDirectory(dir=Path(__file__).resolve().parents[1] / "artifacts") as work:
        verify(args.exe.resolve(strict=True), args.openssl.resolve(strict=True), Path(work))
    print("Signed cache repair, locks, links and stock module refresh passed.")
