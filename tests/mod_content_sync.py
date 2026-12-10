"""Exercise optional signed content sync against a disposable HTTPS publisher."""

import argparse
from hashlib import sha256
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
import time

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, utils

from verify import certificate, run


def verify(exe, openssl, folder):
    context, pin, root = certificate(openssl, folder, "content")
    key = ec.generate_private_key(ec.SECP256R1())
    public = key.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    now = int(time.time())
    payload = b"signed fixture object"
    signed = dict(schema=1, realm="fixture", channel="stable", sequence=1, release_id="first",
                  host_abi="fixture-v1", issued_at=now, expires_at=now + 600,
                  objects=[dict(sha256=sha256(payload).hexdigest(), size=len(payload), type="data", path="data/test")])
    state = {"signature_valid": True, "object": payload, "requests": 0}

    class Content(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_GET(self):
            signature = None
            if self.path == "/local/v1/region":
                result = json.dumps({"realm": "overfield-local-v1", "modContent": {
                    "origin": origin, "publicKey": public.hex(), "realm": "fixture", "channel": "stable",
                }}).encode()
            elif self.path == "/mod/v1/realms/fixture/channels/stable/current":
                result = json.dumps(signed, indent=2).encode()
                r, s = utils.decode_dss_signature(key.sign(result, ec.ECDSA(hashes.SHA256())))
                signature = (r.to_bytes(32, "big") + s.to_bytes(32, "big")).hex() if state["signature_valid"] else "00" * 64
            elif self.path.startswith("/mod/v1/objects/"):
                state["requests"] += 1
                result = state["object"]
            else:
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header("Content-Length", str(len(result)))
            if signature:
                self.send_header("X-OF-Signature", signature)
            self.end_headers()
            self.wfile.write(result)

    with ThreadingHTTPServer(("127.0.0.1", 0), Content) as server:
        server.socket = context.wrap_socket(server.socket, server_side=True)
        origin = f"https://localhost:{server.server_port}"
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            cache = folder / "cache"
            report = folder / "result.json"

            def sync(address=origin + "#ofsf=" + pin, ca="-", instance="one"):
                result, _ = run(exe, report, "--test-sync-mod-content", address, ca, instance, cache)
                return result

            assert sync()["ok"] and state["requests"] == 1
            [pointer] = (cache / "mod-content/subscriptions").glob("*/current.json")
            first = pointer.read_bytes()
            signed.update(release_id="conflict")
            assert not sync()["ok"] and pointer.read_bytes() == first
            signed.update(sequence=2, release_id="second")
            state["signature_valid"] = False
            assert not sync()["ok"] and pointer.read_bytes() == first
            state["signature_valid"] = True
            saved = dict(signed["objects"][0])
            signed["objects"][0]["sha256"] = sha256(bytes(len(payload))).hexdigest()
            assert not sync()["ok"] and pointer.read_bytes() == first
            state["object"] = bytes(len(payload))
            assert sync(origin, root)["ok"] and json.loads(pointer.read_bytes())["sequence"] == 2
            signed["objects"][0] = saved
            signed.update(sequence=3, expires_at=now - 1)
            assert not sync()["ok"] and json.loads(pointer.read_bytes())["sequence"] == 2
            signed.update(sequence=1, release_id="first", expires_at=now + 600)
            assert not sync()["ok"]
            assert sync(instance="two")["ok"] and state["requests"] == 3
            assert not sync(origin + "#ofsf=" + "0" * 64)["ok"]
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
    print("Signed Mod content sync passed signature, object, retry, rollback, expiry, cache, instance and TLS checks.")
