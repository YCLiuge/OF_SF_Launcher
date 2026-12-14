"""Hold each TLS response while observing the real launcher progress controls."""
import json
import os
import shutil
import subprocess
import threading
import uuid

from home_ui import put, text, user, wait, window_for
from verify import Handler, Server, fixture_resources, loopback_ports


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
        env = os.environ | {"OF_LAUNCHER_UPDATE_FEED": str(state / "offline.json")}
        def start():
            return subprocess.Popen([exe, "--state-dir", state], env=env, startupinfo=startup)
        proc = start()
        journal = state / "latest-launch.json"
        def log_window():
            assert user.IsWindowEnabled(field(232))
            user.PostMessageW(home, 0x111, 232, field(232))
            view = wait(lambda: window_for(proc.pid, "启动日志"), "启动日志窗口未打开")
            return view, user.GetDlgItem(view, 233)

        def check_log(phrase):
            wait(lambda: phrase in text(report), "日志缺少 " + phrase)
            visible = text(report)
            saved = journal.read_text(encoding="utf-8")
            for secret in ("风铃", "fixture", "synthetic", "localhost", entry["id"], "ofp_", "oft_",
                           "启动进度", "leaked-marker", "ofsf=", "C:\\", "D:\\"):
                assert secret not in visible, "viewer leaked private launch data"
                if secret != "leaked-marker":
                    assert secret not in saved, "journal leaked private launch data"
            assert user.IsWindowEnabled(user.GetDlgItem(view, 234))
            assert user.IsWindowEnabled(user.GetDlgItem(view, 235))
            return visible
        try:
            home = wait(lambda: window_for(proc.pid, "开放空间 · OF Launcher"), "首页未打开")
            field = lambda id: user.GetDlgItem(home, id)
            bar, status = field(226), field(219)
            view, report = log_window()
            assert "还没有启动记录" in text(report)
            assert not user.IsWindowEnabled(user.GetDlgItem(view, 234))
            user.PostMessageW(view, 0x10, 0, 0)
            wait(lambda: not window_for(proc.pid, "启动日志"), "日志窗口未关闭")
            def stage(phrase, completed):
                wait(lambda: phrase in text(status), phrase)
                assert user.GetWindowLongW(bar, -16) & 0x10000000  # WS_VISIBLE
                assert user.SendMessageW(bar, 0x0408, 0, 0) == completed  # PBM_GETPOS

            put(field(400), "风铃小队")
            put(field(401), "rejected fixture")
            user.PostMessageW(home, 0x111, 1, field(1))
            stage("连接区服", 0)
            view, report = log_window()  # must keep processing worker completion while visible
            check_log("连接区服")
            server.gates["connect"].set()
            stage("验证账号", 1)
            server.gates["login"].set()
            stage("区服拒绝了账号或密码", 1)
            assert user.SendMessageW(bar, 0x0411, 0, 0) == 2  # PBM_GETSTATE / PBST_ERROR
            failed = check_log("启动失败")
            assert "验证账号" in failed and "验证码" in failed
            put(field(401), "synthetic progress password")
            user.PostMessageW(home, 0x111, 1, field(1))
            stage("申请游戏票据", 2)
            assert "启动失败" not in check_log("申请游戏票据")
            if capture:
                capture(home)
            server.gates["ticket"].set()
            stage("游戏进程已启动", 4)
            wait(lambda: (state / "game.json").exists(), "子进程回执未生成")
            assert "游戏进程已启动" in check_log("已交接给游戏")

            user.PostMessageW(home, 0x10, 0, 0)
            assert proc.wait(timeout=5) == 0

            # Local files are not trusted for display or sharing. Reopen the
            # last attempt with bogus free-form fields, plus a real gateway status.
            saved = json.loads(journal.read_text(encoding="utf-8"))
            saved.update(version="leaked-marker", trace="leaked-marker", status="repaired",
                         checked=11, missing=0, corrupt=1, repaired=1)
            journal.write_text(json.dumps(saved), encoding="utf-8")
            proc = start()
            home = wait(lambda: window_for(proc.pid, "开放空间 · OF Launcher"), "重开启动器失败")
            view, report = log_window()
            restored = check_log("本次已恢复")
            assert "已交接给游戏" in restored and "随包资源 11" in restored
            user.PostMessageW(home, 0x10, 0, 0)
            assert proc.wait(timeout=5) == 0
            saved.update(status="fallback", repaired=0)
            journal.write_text(json.dumps(saved), encoding="utf-8")
            proc = start()
            home = wait(lambda: window_for(proc.pid, "开放空间 · OF Launcher"), "重开启动器失败")
            view, report = log_window()
            fallback = check_log("已切回原版清单")
            assert "还原角色" in fallback and "本次已恢复" not in fallback
            put(field(203), "")
            user.PostMessageW(home, 0x111, 1, field(1))
            invalid = check_log("启动失败")
            assert "完整复制" in invalid and "本次已恢复" not in invalid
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


def verify_gateway_log_ui(exe, temporary, context, pin, kit):
    """Make a real gateway report a missing manifest, then a ready one for the next run."""
    state = temporary / "gateway-log"
    client = state / "private-player-folder"
    client.mkdir(parents=True)
    game = client / "community.exe"
    shutil.copyfile(exe, game)
    dispatch, port = loopback_ports()
    receipt = state / "receipt.json"
    with Server([context]) as server:
        entry = {"id": str(uuid.uuid4()), "name": "private-client-name", "mode": "ofsf",
                 "entry": str(game), "workingDirectory": str(client), "compatibility": str(kit),
                 "dispatchPort": dispatch, "gamePort": port, "portMode": "fixed", "channel": "taptap",
                 "realm": f"https://localhost:{server.server_port}#ofsf={pin}",
                 "arguments": ["--test-record", "gateway", str(receipt)]}
        (state / "instances.json").write_text(json.dumps({"schemaVersion": 1, "selected": entry["id"],
                                                         "instances": [entry]}), encoding="utf-8")
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        startup = subprocess.STARTUPINFO()
        startup.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        startup.wShowWindow = 0
        env = os.environ | {"OF_LAUNCHER_UPDATE_FEED": str(state / "offline.json")}
        proc = subprocess.Popen([exe, "--state-dir", state], startupinfo=startup, env=env)
        try:
            home = wait(lambda: window_for(proc.pid, "开放空间 · OF Launcher"), "首页未打开")
            field = lambda key: user.GetDlgItem(home, key)
            put(field(400), "private-user")
            put(field(401), "private-password")
            user.PostMessageW(home, 0x111, 232, field(232))
            view = wait(lambda: window_for(proc.pid, "启动日志"), "未打开日志")
            report = user.GetDlgItem(view, 233)
            for success in (False, True):
                if success:
                    fixture_resources(client)
                user.PostMessageW(home, 0x111, 1, field(1))
                outcome = "已交接给游戏" if success else "启动失败"
                wait(lambda: outcome in text(report), "兼容网关启动结果不符", 30)
                visible = text(report)
                saved = (state / "latest-launch.json").read_text(encoding="utf-8")
                assert "网关资源检查" in visible
                assert all(value not in visible + saved for value in
                           (pin, entry["id"], entry["name"], "private-", "ofh_", "localhost", "receipt.json"))
                if success:
                    assert "检查失败" not in visible
                    assert "使用本机清单" in visible and "未加载随包还原资源" in visible
                    wait(receipt.exists, "未启动合成客户端")
                else:
                    assert "检查失败" in visible and not receipt.exists()
            user.PostMessageW(home, 0x10, 0, 0)
            assert proc.wait(timeout=5) == 0
        finally:
            if proc.poll() is None:
                proc.terminate()
                proc.wait(timeout=5)
            server.shutdown()
            thread.join()
            # The gateway can finish closing SQLite after its launcher exits.
            def released():
                import _winapi
                realm = state / "realm-state"
                if any(realm.rglob("*.active")):
                    return False
                for db in realm.rglob("game.sqlite"):
                    try:
                        handle = _winapi.CreateFile(str(db), _winapi.GENERIC_READ, 0, 0,
                                                    _winapi.OPEN_EXISTING, 0, 0)
                    except PermissionError:
                        return False
                    _winapi.CloseHandle(handle)
                return True
            wait(released, "临时网关未释放本次测试状态", 10)
