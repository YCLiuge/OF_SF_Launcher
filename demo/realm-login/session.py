"""Run one private, loopback-only login demonstration with the existing launcher."""
import argparse
import ctypes
from ctypes import wintypes
import http.client
import json
import os
from pathlib import Path
import re
import shutil
import socket
import subprocess
import time


class DemoError(Exception):
    """An error safe to display in the demonstration window."""


class Cancelled(Exception):
    pass


class ProcessWatch:
    """An open Windows handle keeps the identity stable if the PID is recycled."""
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]

    def __init__(self, pid):
        self.handle = self.kernel.OpenProcess(0x00100000, False, pid)
        if not self.handle and ctypes.get_last_error() != 87:  # Process already exited.
            raise ctypes.WinError(ctypes.get_last_error())

    def alive(self):
        return bool(self.handle) and self.kernel.WaitForSingleObject(self.handle, 0) == 258

    def close(self):
        if self.handle:
            self.kernel.CloseHandle(self.handle)
            self.handle = None


def emit(events, stage, **fields):
    with events.open("a", encoding="utf-8") as output:
        output.write(json.dumps(dict(stage=stage, **fields), ensure_ascii=False) + "\n")


def register(dispatch):
    # This fixed identity also belongs to OFLauncher's --test-online entry point.
    body = dict(username="launcher_fixture", password="a synthetic test credential", nickname="测试队长")
    connection = http.client.HTTPConnection("127.0.0.1", dispatch, timeout=8)
    try:
        connection.request("POST", "/local/v1/accounts/register", json.dumps(body).encode(),
                           {"Content-Type": "application/json"})
        reply = connection.getresponse()
        if reply.status not in (200, 201) or not json.loads(reply.read(65536)).get("created"):
            raise DemoError("本机区服没有创建演示角色。")
    finally:
        connection.close()
    return body["nickname"]


def run(args):
    session = args.session.resolve()
    session.mkdir(exist_ok=True)
    events = (args.events or session / "events.jsonl").resolve()
    if events.exists() and events.stat().st_size:
        raise DemoError("请为每次演示使用新的会话目录。")
    events.touch()
    release = args.release.resolve()
    runtime = release / "OverField-Server"
    world = session / "world"
    config, receipt = session / "request.json", session / "result.json"
    game_client = Path(__file__).resolve().with_name("game_client.py")
    launcher = release / "OFLauncher.exe"
    python = runtime / "runtime-win64/pythonw.exe"
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(("OF_", "OFSF_", "PG"))}
    env.update(OF_ACCOUNT_REGISTRATION="open", OFSF_REQUIRE_ACCOUNT_CHALLENGE="0")
    owner = game = None
    own_world = host_attempted = False
    clean = True
    code = 1

    def check_cancel():
        if (session / "cancel").exists() or (owner is not None and not owner.alive()):
            raise Cancelled()

    def invoke(mode, request, failure):
        config.write_text(json.dumps(request), encoding="utf-8")
        receipt.unlink(missing_ok=True)
        result = subprocess.run([launcher, mode, config, receipt], cwd=session, env=env,
                                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                creationflags=subprocess.CREATE_NO_WINDOW, timeout=240 if mode == "--test-host" else 60)
        if result.returncode or not receipt.is_file():
            raise DemoError(failure)
        data = json.loads(receipt.read_bytes())
        if not data.get("ok"):
            raise DemoError(failure)
        return data

    def host(action):
        return invoke("--test-host", dict(action=action, kit=str(release / "host"), world=str(world),
                                          listen="127.0.0.1", port=port),
                      "本机实验区服启动失败。请检查便携包和临时目录的可用空间。" if action == "start"
                      else "实验区服尚未完成停服。")

    try:
        emit(events, "starting")
        if args.owner_pid:
            owner = ProcessWatch(args.owner_pid)
        check_cancel()
        if not all(p.is_file() for p in (launcher, python, game_client, release / "host/of-game-server.exe",
                                          release / "host/postgres/bin/pg_ctl.exe")):
            raise DemoError("缺少演示所需组件。请选择完整的启动器便携包。")
        world.mkdir()  # Accept only a fresh directory; cleanup is restricted to this one world.
        own_world = True
        with socket.socket(socket.AF_INET) as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
        host_attempted = True
        result = host("start")
        invite = result.get("invite", "")
        if (not result.get("running") or result.get("listen") != "127.0.0.1" or
                not re.fullmatch(rf"https://127\.0\.0\.1:{port}#ofsf=[0-9a-fA-F]{{64}}", invite)):
            raise DemoError("实验区服的本机地址或证书不符合预期。")
        emit(events, "realm", port=port)
        check_cancel()
        record = json.loads((world / "rust-host.json").read_bytes())
        if record.get("databaseMode") != "private":
            raise DemoError("实验区服未使用独立数据库。")
        nickname = register(record["dispatchPort"])
        emit(events, "account", nickname=nickname)
        check_cancel()
        args_game = ["-I", "-B", str(game_client), "--runtime", str(runtime),
                     "--ca", str(world / "certs/127.0.0.1.crt"), "--events", str(events)]
        if args.invalid_ticket:
            args_game.append("--invalid-ticket")
        request = dict(entry=str(python), kit="", dispatch=18881, game=11033, realm=invite,
                       nickname=nickname, birthday="2001-01-15", arguments=args_game)
        launched = invoke("--test-online", request, "启动器未能完成区服登录和游戏交接。")
        game = ProcessWatch(int(launched["pid"]))
        deadline = time.monotonic() + 50
        while game.alive() and time.monotonic() < deadline:
            check_cancel()
            time.sleep(.1)
        if game.alive():
            raise DemoError("等待演示客户端的区服响应超时。")
        stages = [json.loads(line)["stage"] for line in events.read_bytes().splitlines() if line]
        if "error" not in stages:
            expected = "rejected" if args.invalid_ticket else "scene"
            if expected not in stages:
                raise DemoError("演示客户端退出前未收到预期的区服响应。")
            code = 0
    except Cancelled:
        emit(events, "cancelled")
    except (OSError, ValueError, KeyError, subprocess.SubprocessError, http.client.HTTPException, DemoError) as exc:
        emit(events, "error", message=str(exc) if isinstance(exc, DemoError)
             else "本机登录实验中断。请检查组件、磁盘空间和目录权限后重试。")
    finally:
        if host_attempted:
            clean = False
            for _ in range(3):
                try:
                    stopped = host("stop")
                    if not stopped.get("active", True) and not (world / "private-postgres/data/postmaster.pid").exists():
                        clean = True
                        break
                except (OSError, ValueError, DemoError, subprocess.SubprocessError):
                    pass
                time.sleep(1)
        if game is not None:
            # On cancellation the client's socket unblocks when the private realm stops.
            deadline = time.monotonic() + 15
            while game.alive() and time.monotonic() < deadline:
                time.sleep(.1)
            clean = clean and not game.alive()
            game.close()
        if owner is not None:
            owner.close()
        if clean and own_world:
            try:
                if world.resolve(strict=True) == session / "world":
                    shutil.rmtree(world)
                else:
                    clean = False
            except OSError:
                clean = False
        if not clean:
            emit(events, "error", message="实验区服或临时文件尚未完成清理，已保留本次会话目录。")
        emit(events, "closed", clean=clean)
    return code if clean else 1


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--release", type=Path, required=True)
    parser.add_argument("--session", type=Path, required=True)
    parser.add_argument("--events", type=Path)
    parser.add_argument("--owner-pid", type=int)
    parser.add_argument("--invalid-ticket", action="store_true")
    raise SystemExit(run(parser.parse_args()))
