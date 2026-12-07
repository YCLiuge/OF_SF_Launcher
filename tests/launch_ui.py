"""Hold each TLS response while observing the real launcher progress controls."""
import json
import subprocess
import threading
import uuid

from home_ui import put, text, user, wait, window_for
from verify import Handler, Server


class PausedRealm(Handler):
    def release(self, stage):
        assert self.server.gates[stage].wait(8), stage

    def do_GET(self):
        self.release("connect")
        super().do_GET()

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if self.path.endswith("/login"):
            self.release("login")
            if body["password"] == "rejected fixture":
                self.respond(401, {"code": "invalid_credentials"})
                return
        elif self.path.endswith("/launch"):
            self.release("ticket")
        else:
            self.respond(404, {})
            return
        self.respond(200, {"realm": "overfield-local-v1", "slot": "ofp_" + "a" * 32,
                           "ticket": "oft_" + "b" * 43, "nickname": "风铃"})


def verify_launch_ui(exe, temporary, context, certificate, capture=None):
    state = temporary / "启动进度"
    state.mkdir()
    with Server([context]) as server:
        server.RequestHandlerClass = PausedRealm
        server.gates = {key: threading.Event() for key in ("connect", "login", "ticket")}
        entry = {"id": str(uuid.uuid4()), "name": "开放空间 · 本地分支", "mode": "ofsf",
                 "realm": f"https://localhost:{server.server_port}", "certificate": str(certificate),
                 "entry": str(exe), "workingDirectory": str(state),
                 "arguments": ["--test-record", "UI", str(state / "game.json")]}
        (state / "instances.json").write_text(json.dumps({"schemaVersion": 1, "selected": entry["id"],
                                                          "instances": [entry]}), encoding="utf-8")
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        startup = subprocess.STARTUPINFO()
        startup.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        startup.wShowWindow = 0
        proc = subprocess.Popen([exe, "--state-dir", state], startupinfo=startup)
        try:
            home = wait(lambda: window_for(proc.pid, "开放空间 · OF Launcher"), "首页未打开")
            field = lambda id: user.GetDlgItem(home, id)
            bar, status = field(226), field(219)
            def stage(phrase, completed):
                wait(lambda: phrase in text(status), phrase)
                assert user.GetWindowLongW(bar, -16) & 0x10000000  # WS_VISIBLE
                assert user.SendMessageW(bar, 0x0408, 0, 0) == completed  # PBM_GETPOS

            put(field(400), "风铃小队")
            put(field(401), "rejected fixture")
            user.PostMessageW(home, 0x111, 1, field(1))
            stage("连接区服", 0)
            server.gates["connect"].set()
            stage("验证账号", 1)
            server.gates["login"].set()
            stage("区服拒绝了账号或密码", 1)
            assert user.SendMessageW(bar, 0x0411, 0, 0) == 2  # PBM_GETSTATE / PBST_ERROR
            put(field(401), "synthetic progress password")
            user.PostMessageW(home, 0x111, 1, field(1))
            stage("申请游戏票据", 2)
            if capture:
                capture(home)
            server.gates["ticket"].set()
            stage("游戏进程已启动", 4)
            wait(lambda: (state / "game.json").exists(), "子进程回执未生成")

            user.PostMessageW(home, 0x10, 0, 0)
            assert proc.wait(timeout=5) == 0
        finally:
            for gate in server.gates.values():
                gate.set()
            if proc.poll() is None:
                proc.terminate()
                proc.wait(timeout=5)
            server.shutdown()
            thread.join()
