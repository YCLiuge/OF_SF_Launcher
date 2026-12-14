"""Check managed launch decisions with a synthetic stock folder and a rejecting loopback realm."""

import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import threading
import time

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, utils

from home_ui import put, text, user, wait, window_for
from interop_seed import fixture, STOCK_ID
from verify import Handler, Server, certificate, run


def verify(exe, openssl, root):
    source, kit, *_ = fixture(root)
    launcher = shutil.copy2(exe, root / "OFLauncher.exe")
    tls, pin, _ = certificate(openssl, root, "choice")
    key = ec.generate_private_key(ec.SECP256R1())
    public = key.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    payload = b"non-executable managed fixture"
    obj = dict(sha256=sha256(payload).hexdigest(), size=len(payload))
    now = int(time.time())
    manifest = json.dumps(dict(
        schema=1, realm="fixture", channel="stable", release_id="one", sequence=1,
        issued_at=now, expires_at=now + 600, host_abi="overfield-melon-net6-1ff9d52-ofsf-v1",
        objects=[dict(obj, type="host", path="Mods/mod.dll"),
                 dict(obj, type="module", path="ManagedModules/logic.dll", module_id="logic_main")]
    )).encode()
    r, s = utils.decode_dss_signature(key.sign(manifest, ec.ECDSA(hashes.SHA256())))
    signature = (r.to_bytes(32, "big") + s.to_bytes(32, "big")).hex()

    class Realm(Handler):
        def do_GET(self):
            if self.path == "/local/v1/region":
                self.server.regions += 1
                directory = {"realm": "overfield-local-v1", "region_name": "secret-region"}
                if self.server.publish:
                    directory["modContent"] = dict(sameOrigin=True, publicKey=public.hex(),
                                                   realm="fixture", channel="stable")
                self.respond(200, directory)
                return
            if self.path.endswith("/current"):
                data = manifest
            elif self.path.endswith(obj["sha256"]):
                data = payload
            else:
                self.respond(404, {})
                return
            self.send_response(200)
            self.send_header("Content-Length", str(len(data)))
            if data == manifest:
                self.send_header("X-OF-Signature", signature if self.server.signed else "00" * 64)
            self.end_headers()
            self.wfile.write(data)

        def do_POST(self):
            self.rfile.read(int(self.headers["Content-Length"]))
            self.server.account_requests.append(self.path)
            self.respond(401, {"code": "invalid_credentials"})  # Never issue a game ticket.

    with Server([tls]) as server:
        server.RequestHandlerClass = Realm
        server.publish = server.signed = False
        server.regions = 0
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        settings = root / "instances.json"
        entry = dict(id=STOCK_ID, name="secret-instance", mode="exe", channel="taptap", managedMod=True,
                     entry=str(source / "launcher.exe"), workingDirectory=str(source), arguments=[],
                     compatibility=str(kit), realm=f"https://localhost:{server.server_port}#ofsf={pin}")
        settings.write_text(json.dumps(dict(schemaVersion=1, selected=STOCK_ID, instances=[entry])), encoding="utf-8")
        startup = subprocess.STARTUPINFO()
        startup.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        startup.wShowWindow = 0
        env = os.environ | {"OF_LAUNCHER_UPDATE_FEED": str(root / "offline.json")}
        journal = root / "latest-launch.json"
        ordinary = root / "stock-clients" / STOCK_ID / ".stock-ready"
        def open_launcher():
            return subprocess.Popen([launcher, "--state-dir", root], env=env, startupinfo=startup)

        def controls():
            home = wait(lambda: window_for(proc.pid, "开放空间 · OF Launcher"), "home")
            field = lambda key: user.GetDlgItem(home, key)
            put(field(400), "secret_user")
            put(field(401), "secret_password")
            user.PostMessageW(home, 0x111, 232, field(232))
            view = wait(lambda: window_for(proc.pid, "启动日志"), "log")
            return home, user.GetDlgItem(view, 233)

        proc = open_launcher()
        try:
            home, report = controls()

            def launch():
                user.PostMessageW(home, 0x111, 1, user.GetDlgItem(home, 1))

            def check(expected, managed, failure):
                wait(lambda: expected in text(report), expected)
                def matching():
                    if journal.exists():
                        raw = journal.read_text(encoding="utf-8")
                        state = json.loads(raw)
                        if state.get("managed") == managed and state.get("modFailure") == failure:
                            return raw
                raw = wait(matching, "journal mode")
                state = json.loads(raw)
                assert state["modMode"] != 5  # Never promote a legacy preference to an actual mode.
                for private in ("secret", "localhost", pin, signature, STOCK_ID, "ofsf=", "oft_", str(root)):
                    assert private not in raw + text(report)

            def choose(button):
                dialog = wait(lambda: window_for(proc.pid, "选择启动方式"), "missing mode choice")
                assert not user.IsWindowEnabled(home)
                user.SendMessageW(dialog, 0x0400 + 102, button, 0)  # TDM_CLICK_BUTTON

            launch()
            check("等待选择启动方式", 0, 1)
            assert not ordinary.exists() and not server.account_requests
            choose(2)  # cancel
            check("已取消", 0, 1)
            assert not ordinary.exists() and not server.account_requests

            server.publish = True
            request = root / "request.json"
            request.write_text(json.dumps(dict(entry=entry["entry"], kit=str(kit), realm=entry["realm"])))
            response, _ = run(launcher, root / "response.json", "--test-prepare-managed-stock", request)
            assert not response["ok"] and "校验失败" in response["error"] and not ordinary.exists()
            launch()
            check("同步或校验失败", 0, 2)
            assert not ordinary.exists() and not server.account_requests
            choose(11)  # continue once, despite the invalid signature
            check("启动失败", 0, 2)
            assert "仅本次使用普通模式" in text(report) and ordinary.exists()
            assert json.loads(settings.read_bytes())["instances"][0]["managedMod"] is True
            assert len(server.account_requests) == 1

            launch()
            check("等待选择启动方式", 0, 2)
            assert len(server.account_requests) == 1
            server.signed = True
            choose(4)  # retry with a valid release, no optional live-session URL
            check("启动失败", 1, 0)
            assert "普通模式" not in text(report) and "受管 Mod" in text(report)
            assert len(server.account_requests) == 2
            assert list((root / "stock-clients").glob("managed-*/Client/Mods/mod.dll"))

            server.signed = False
            launch()
            check("已验证缓存", 1, 0)
            wait(lambda: "启动失败" in text(report), "cached authentication")
            assert len(server.account_requests) == 3
            assert all(path.endswith("/login") for path in server.account_requests)
            user.PostMessageW(home, 0x10, 0, 0)
            assert proc.wait(timeout=5) == 0

            # A 0.7.16 journal stores only the checkbox. Don't imply that its Mod ran.
            old = json.loads(journal.read_bytes())
            del old["modMode"], old["modFailure"]
            journal.write_text(json.dumps(old))
            entry["managedMod"] = False
            settings.write_text(json.dumps(dict(schemaVersion=1, selected=STOCK_ID, instances=[entry])))
            proc = open_launcher()
            home, report = controls()
            assert "实际模式未记录" in text(report)
            before = server.regions
            launch()
            check("普通模式", 0, 0)
            wait(lambda: "启动失败" in text(report), "ordinary authentication")
            assert len(server.account_requests) == 4 and server.regions == before + 1
            assert "受管 Mod" not in text(report)
            user.PostMessageW(home, 0x10, 0, 0)
            assert proc.wait(timeout=5) == 0
        finally:
            if proc.poll() is None:
                proc.terminate()
                proc.wait(timeout=5)
            server.shutdown()
            thread.join()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", type=Path, required=True)
    parser.add_argument("--openssl", type=Path, required=True)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[1] / "artifacts") as scratch:
        verify(args.exe.resolve(strict=True), args.openssl.resolve(strict=True), Path(scratch))
    print("Managed choice passed cancellation, ordinary, retry, cache, noninteractive failure and sanitized logs.")
