"""Native registration controls, lookup proof, and authoritative submit conflicts."""
import argparse
import base64
from contextlib import contextmanager
import ctypes
import json
from pathlib import Path
import struct
import subprocess
import tempfile
import threading
import time
import zlib

from home_ui import put, text, user, wait, window_for
from verify import Handler, Server, certificate


USERNAME, PASSWORD, REGISTER = 400, 401, 403
ANSWER, HINT = 407, 2702
user.IsWindowEnabled.argtypes = [ctypes.c_void_p]


def click(dialog, control):
    user.PostMessageW(dialog, 0x111, control, user.GetDlgItem(dialog, control))


@contextmanager
def opened(exe, state, invite):
    hidden = subprocess.STARTUPINFO()
    hidden.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    hidden.wShowWindow = 0
    process = subprocess.Popen([str(exe), "--state-dir", str(state)], startupinfo=hidden)
    try:
        home = wait(lambda: window_for(process.pid, "开放空间 · OF Launcher"), "首页未打开")
        wait(lambda: user.IsWindowEnabled(user.GetDlgItem(home, REGISTER)), "客户端发现未完成")
        put(user.GetDlgItem(home, 203), invite)
        click(home, REGISTER)
        form = wait(lambda: window_for(process.pid, "注册账号"), "未填账号密码时也应能打开注册")
        yield form, home, process.pid
    finally:
        if process.poll() is None:
            if "home" in locals():
                user.PostMessageW(home, 0x10, 0, 0)
            try:
                process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                process.terminate()
                process.wait(timeout=5)


def hint(form, phrase):
    wait(lambda: phrase in text(user.GetDlgItem(form, HINT)), "注册窗口未显示 " + phrase)


def verify_rust_registration(exe, temporary, invite):
    with opened(exe, temporary / "真实注册", invite) as (form, home, pid):
        put(user.GetDlgItem(form, USERNAME), "LAUNCHER_FIXTURE")
        hint(form, "已被使用")
        assert not user.IsWindowEnabled(user.GetDlgItem(form, 1))
        put(user.GetDlgItem(form, USERNAME), "ui_registration_fixture")
        hint(form, "可以注册")
        put(user.GetDlgItem(form, PASSWORD), "synthetic registration secret")
        click(form, 1)
        wait(lambda: window_for(pid, "注册账号") is None, "区服未接受新账号注册")
        assert text(user.GetDlgItem(home, USERNAME)) == "ui_registration_fixture"
        click(home, REGISTER)
        form = wait(lambda: window_for(pid, "注册账号"), "注册窗口未再打开")
        hint(form, "已被使用")
        click(form, 2)


def fixture_png():
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    ihdr = struct.pack(">IIBBBBB", 4, 2, 8, 0, 0, 0, 0)
    image = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(bytes(10))) + chunk(b"IEND", b"")
    return base64.b64encode(image).decode("ascii")


class RegistrationHandler(Handler):
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        action = self.path.rsplit("/", 1)[-1]
        username = body["username"]
        self.server.requests.append((action, body))
        if action == "lookup":
            if username in {"slow_name", "close_slow"}:
                self.server.gates[username].wait(timeout=8)
            if username == "requires_code" and body.get("answer") != "24680":
                return self.respond(428, {"code": "captcha_required"})
            if username == "legacy_name":
                return self.respond(404, {"code": "unknown_route"})
            if username == "network_error":
                return self.respond(503, {"code": "temporarily_unavailable"})
            return self.respond(200, {"exists": username in {"taken_name", "slow_name"},
                                      "account_proof": "p"*43, "expires_in": 120})
        if action == "challenge":
            assert body["purpose"] == "lookup"
            return self.respond(200, {"challenge_id": "fixture", "image_png": fixture_png(), "expires_in": 120})
        if action == "register":
            if username == "commit_slow":
                self.server.gates[username].wait(timeout=8)
            if username == "race_name":
                return self.respond(409, {"error": "username_taken"})
            valid = body.get("password") == "synthetic registration secret" and body.get("account_proof") == "p"*43
            if not valid:
                return self.respond(400, {"error": "invalid_request"})
            return self.respond(201, {"created": True, "realm": "overfield-local-v1", "slot": "ofp_" + "a"*32,
                                      "ticket": "oft_" + "b"*43, "nickname": "Fixture"})
        self.respond(404, {"code": "unknown_route"})


def verify_registration_ui(exe, directory, openssl, capture=None):
    context, pin, _ = certificate(openssl, directory, "registration")
    with Server([context]) as server:
        server.RequestHandlerClass = RegistrationHandler
        server.requests, server.gates = [], {name: threading.Event() for name in ("slow_name", "close_slow", "commit_slow")}
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        invite = f"https://localhost:{server.server_port}#ofsf={pin}"
        try:
            with opened(exe, directory / "页面测试", f'"[{invite}]({invite})"') as (form, home, pid):
                username = user.GetDlgItem(form, USERNAME)
                user.SendMessageW(username, 0x010D, 0, 0)  # WM_IME_STARTCOMPOSITION
                put(username, "ime_draft")
                time.sleep(.65)
                assert ("lookup", {"username": "ime_draft"}) not in server.requests
                user.SendMessageW(username, 0x010E, 0, 0)  # WM_IME_ENDCOMPOSITION
                put(username, "slow_name")
                wait(lambda: ("lookup", {"username": "slow_name"}) in server.requests, "缺少查重请求")
                put(username, "glade_player")
                server.gates["slow_name"].set()
                hint(form, "可以注册")
                if capture:
                    put(user.GetDlgItem(form, PASSWORD), "synthetic registration secret")
                    capture(form)
                put(username, "taken_name")
                hint(form, "已被使用")
                assert not user.IsWindowEnabled(user.GetDlgItem(form, 1))
                put(username, "network_error")
                hint(form, "temporarily_unavailable")
                assert text(user.GetDlgItem(form, 1)) == "检查账号"
                put(username, "legacy_name")
                hint(form, "提交注册时")
                put(username, "race_name")
                hint(form, "可以注册")
                put(user.GetDlgItem(form, PASSWORD), "synthetic registration secret")
                click(form, 1)
                hint(form, "已被使用")
                put(username, "requires_code")
                hint(form, "图片验证码")
                assert not user.IsWindowEnabled(user.GetDlgItem(form, 1))
                put(user.GetDlgItem(form, ANSWER), "24680")
                click(form, 1)
                hint(form, "可以注册")
                click(form, 1)
                wait(lambda: not window_for(pid, "注册账号"), "正确查重凭据注册失败")
                assert text(user.GetDlgItem(home, USERNAME)) == "requires_code"

                assert all("password" not in body for action, body in server.requests if action != "register")
                assert len([r for r in server.requests if r[0] == "register"]) == 2
                click(home, REGISTER)
                reopened = wait(lambda: window_for(pid, "注册账号"), "注册窗口未再打开")
                put(user.GetDlgItem(reopened, USERNAME), "commit_slow")
                hint(reopened, "可以注册")
                click(reopened, 1)
                wait(lambda: any(action == "register" and body["username"] == "commit_slow"
                                 for action, body in server.requests), "注册未到达区服")
                assert not user.IsWindowEnabled(user.GetDlgItem(reopened, 2))
                user.PostMessageW(reopened, 0x10, 0, 0)  # WM_CLOSE
                click(reopened, 2)
                click(reopened, 1)
                hint(reopened, "等待区服确认")
                server.gates["commit_slow"].set()
                wait(lambda: not window_for(pid, "注册账号"), "已确认注册未成功返回")
                assert len([1 for action, body in server.requests
                            if action == "register" and body["username"] == "commit_slow"]) == 1
                click(home, REGISTER)
                reopened = wait(lambda: window_for(pid, "注册账号"), "注册窗口未再打开")
                put(user.GetDlgItem(reopened, USERNAME), "close_slow")
                wait(lambda: ("lookup", {"username": "close_slow"}) in server.requests, "关闭前请求未发送")
                closing = time.monotonic()
                click(reopened, 2)
                wait(lambda: not window_for(pid, "注册账号"), "关闭被未完成查重阻塞")
                assert time.monotonic() - closing < 2
                assert not server.gates["close_slow"].is_set()
                server.gates["close_slow"].set()
        finally:
            for event in server.gates.values():
                event.set()
            server.shutdown()
            thread.join()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", type=Path, default=Path("artifacts/Release-test/OFLauncher.exe"))
    parser.add_argument("--openssl", type=Path, required=True)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(dir=Path("artifacts")) as temporary:
        verify_registration_ui(args.exe.resolve(strict=True), Path(temporary), args.openssl)
    print("Registration UI passed")
