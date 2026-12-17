"""Loopback C++ broker and the actual PC candidate DLLs on portable .NET 6."""
import argparse
import base64
import hashlib
import json
from pathlib import Path
import secrets
import shutil
import ssl
import subprocess
import sys
import tempfile
import threading

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
sys.dont_write_bytecode = True
sys.path[:0] = [str(REPO / "tests"), str(HERE.parent)]
from verify import Handler, Server, run
from build_relay import base, MEDIA

MODULE = "test-module"
SLOT = "ofp_" + "a" * 32
RESUME = "ofr_" + "b" * 43
SUBPROTOCOL = "ofsf.mod.player.v1"


class Account(Handler):
    def parse_request(self):
        self.framed = self.raw_requestline == b"OF-SF/1 ACCOUNT\n"
        return super().parse_request()

    def do_POST(self):
        assert self.framed
        value = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        assert value == dict(slot=SLOT, resume=RESUME, module_id=MODULE)
        if self.path == "/local/v1/accounts/mod-revoke":
            self.server.trace.append("REVOKE")
            self.respond(200, dict(revoked=True))
            return
        assert self.path == "/local/v1/accounts/mod-bind"
        self.server.trace.append("GRANT")
        self.server.epoch += 1
        self.server.ticket = secrets.token_bytes(32)
        self.respond(200, dict(ticket=self.server.ticket.hex(), session_generation=str(self.server.epoch)))

    def read_frame(self):
        op, size = self.rfile.read(2)
        assert op == 0x82 and size & 0x80
        size &= 127
        if size == 126:
            size = int.from_bytes(self.rfile.read(2), "big")
        assert size <= 16384
        mask = self.rfile.read(4)
        return bytes(v ^ mask[i % 4] for i, v in enumerate(self.rfile.read(size)))

    def send_frame(self, data):
        assert len(data) <= 16384
        size = bytes([len(data)]) if len(data) < 126 else b"\x7e" + len(data).to_bytes(2, "big")
        self.wfile.write(b"\x82" + size + data)

    def receive(self, name):
        verb, value = self.read_frame().decode().split(" ", 1)
        assert verb == name and value.endswith("\n")
        self.server.trace.append(name)
        return json.loads(value)

    def ok(self, **body):
        self.send_frame(b"OK " + json.dumps(body, ensure_ascii=False).encode() + b"\n")

    def do_GET(self):
        if self.framed:
            assert self.path == "/local/v1/region"
            self.server.trace.append("REGION")
            return super().do_GET()
        assert self.path == "/mod/v1/session"
        assert self.headers["Sec-WebSocket-Protocol"] == SUBPROTOCOL
        key = self.headers["Sec-WebSocket-Key"] + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
        accept = base64.b64encode(hashlib.sha1(key.encode("ascii")).digest()).decode()
        self.wfile.write(("HTTP/1.1 101 Switching Protocols\r\nConnection: Upgrade\r\nUpgrade: websocket\r\n"
                          f"Sec-WebSocket-Accept: {accept}\r\nSec-WebSocket-Protocol: {SUBPROTOCOL}\r\n\r\n").encode())
        assert self.read_frame() == bytes([8, 1, 34, 34, 10, 32]) + self.server.ticket
        self.server.trace.append("OPEN")
        channel = 127 + self.server.epoch
        self.send_frame(bytes([10, 7, 8, 1, 42, 3, 8, channel, 1]))
        self.send_frame(b'WELCOME {"server":"local","maxLine":131072}\n')
        hello = self.receive("HELLO")
        assert hello["nick"] == "测试角色"
        self.ok(id=hello["id"], nick=hello["nick"], sessionId="test", channels=[str(channel)])
        emoji = self.receive("EMOJI")
        assert emoji["name"] == "[mod-emoji:v2:n:]" and emoji["hash"] == self.server.image and emoji["channel"] == str(channel)
        self.ok(id=emoji["id"])
        request = self.receive("SCREEN")
        assert request["channel"] == str(channel) and request["action"] == "snapshot"
        self.ok(id=request["id"], screen=dict(
            channel=str(channel), version=7, exists=True, ownerId="android", ownerName="安卓房主",
            bvid="BV1ab23cd45E", page=2, positionMs=5125, isPlaying=True, serverTimeMs=1797120000000,
            placement=dict(x=1.5, y=2.25, z=-3, yaw=92.5, width=4)))


def exercise(args, work):
    runtime = args.stock / "dotnet/shared/Microsoft.NETCore.App/6.0.36"
    dotnet = Path(shutil.which("dotnet")).resolve(strict=True)
    sdk = subprocess.check_output([dotnet, "--version"], text=True).strip()
    csc = dotnet.parent / "sdk" / sdk / "Roslyn/bincore/csc.dll"
    child = work / "LauncherCheck.dll"
    lines = ["-nologo", "-target:exe", "-nostdlib+", "-nullable:enable", "-langversion:latest",
             f'-out:"{child}"', f'"{HERE / "LauncherCheck.cs"}"', f'"{HERE / "WatchMedia.cs"}"']
    lines.extend(f'-r:"{p}"' for p in base.assemblies(runtime))
    rsp = work / "compile.rsp"
    rsp.write_text("\n".join(lines), encoding="utf-8")
    subprocess.run([dotnet, csc, "@" + str(rsp)], check=True)
    child.with_suffix(".runtimeconfig.json").write_text(json.dumps({"runtimeOptions": {
        "tfm": "net6.0", "framework": {"name": "Microsoft.NETCore.App", "version": runtime.name}}}), encoding="ascii")
    subprocess.run([args.stock / "dotnet/dotnet.exe", child, args.source, args.stock], check=True, timeout=20)
    if args.media_check:
        subprocess.run(["cl.exe", "/nologo", "/std:c++17", "/EHsc", HERE / "WatchMedia.cpp",
                        "ole32.lib", "mf.lib", "mfuuid.lib", "mfplat.lib", "mfreadwrite.lib"],
                       cwd=work, check=True, timeout=60)
        subprocess.run([work / "WatchMedia.exe"], cwd=work, check=True, timeout=45)
        subprocess.run([args.stock / "dotnet/dotnet.exe", child, args.source, args.stock, "media"],
                       cwd=work, check=True, timeout=60)
    if args.metadata_only:
        return

    # Self-signed TLS leaf with the same EKU requirements as PlayerTls.
    key, cert, ini = work / "tls.key", work / "tls.pem", work / "openssl.cnf"
    ini.write_text("[req]\ndistinguished_name=dn\n[dn]\n", encoding="ascii")
    subprocess.run([args.openssl, "req", "-config", ini, "-x509", "-newkey", "rsa:2048", "-nodes",
                    "-days", "1", "-subj", "/CN=localhost", "-addext", "subjectAltName=DNS:localhost",
                    "-addext", "extendedKeyUsage=serverAuth", "-keyout", key, "-out", cert],
                   check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    pin = hashlib.sha256(ssl.PEM_cert_to_DER_cert(cert.read_text(encoding="ascii"))).hexdigest()
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(cert, key)
    with Server([ctx]) as server:
        sticker = args.source / "Resources/emoji/Miao.jpg"
        server.image = hashlib.sha256(sticker.read_bytes()).hexdigest() if sticker.is_file() else MEDIA["Resources/emoji/test_smile.png"][1]
        server.RequestHandlerClass = Account
        server.trace = []
        server.epoch = 0
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            port = server.server_port
            path = work / "input.json"
            result = work / "child.txt"
            config = dict(realm=f"https://localhost:{port}#ofsf={pin}", slot=SLOT, resume=RESUME, module=MODULE,
                          wss=f"wss://localhost:{port}/mod/v1/session", entry=str(args.stock / "dotnet/dotnet.exe"),
                          arguments=[str(child), str(args.source), str(args.stock), pin, server.image, str(result)])
            path.write_text(json.dumps(config), encoding="utf-8")
            report, _ = run(args.launcher, work / "receipt.json", "--test-mod-control", path, timeout=55)
            outcome = result.read_text(encoding="utf-8") if result.is_file() else "no child result"
            assert report["ok"] and outcome == "PASS", (report, outcome, server.trace)
            assert server.trace == ["REGION"] + ["GRANT", "OPEN", "HELLO", "EMOJI", "SCREEN"] * 2 + ["REVOKE"]
            print("PASS actual C++ broker, portable .NET 6, mod.dll and collectible Logic.dll", server.trace)
        finally:
            server.shutdown()
            thread.join()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", required=True, type=Path, help="Reviewed source folder containing Mods and ManagedModules")
    parser.add_argument("--launcher", default=REPO / "artifacts/release-0.7.18/test/OFLauncher.exe", type=Path)
    parser.add_argument("--stock", default=REPO / "artifacts/release-0.7.18/publish/OFLauncher-0.7.18-Windows-x64/stock-client", type=Path)
    parser.add_argument("--openssl", default="openssl")
    parser.add_argument("--metadata-only", action="store_true")
    parser.add_argument("--media-check", action="store_true",
                        help="Use x64 MSVC and Windows Media Foundation to test generated H.264/AAC over loopback")
    args = parser.parse_args()
    args.source = args.source.resolve(strict=True)
    args.stock = args.stock.resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="relay-launch-", dir=REPO / "Temporary") as temp:
        exercise(args, Path(temp))
