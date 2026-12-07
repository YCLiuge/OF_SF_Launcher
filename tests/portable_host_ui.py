"""Drive a clean portable install from the home window, then reconnect and stop it."""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import uuid
from urllib.request import ProxyHandler, build_opener

from home_ui import text, user, wait, window_for


def verify(exe, root):
    state = root / "新玩家"
    env = {k: v for k, v in os.environ.items() if not k.startswith(("OF_", "OFSF_"))}
    env["OF_LAUNCHER_UPDATE_FEED"] = str(root / "no-feed.json")
    startup = subprocess.STARTUPINFO()
    startup.dwFlags = subprocess.STARTF_USESHOWWINDOW
    startup.wShowWindow = 0
    def open_home():
        proc = subprocess.Popen([exe, "--state-dir", state], env=env, startupinfo=startup)
        home = wait(lambda: window_for(proc.pid, "开放空间 · OF Launcher"), "主窗口未打开")
        wait(lambda: user.IsWindowEnabled(user.GetDlgItem(home, 201)), "客户端发现未完成")
        user.PostMessageW(home, 0x111, 201, user.GetDlgItem(home, 201))
        return proc, home
    def shown(key):
        return user.GetWindowLongW(user.GetDlgItem(home, key), -16) & 0x10000000
    def action(key):
        user.PostMessageW(home, 0x111, key, user.GetDlgItem(home, key))
    def label(key):
        return text(user.GetDlgItem(home, key))
    proc, home = open_home()
    record = state / "local-server" / "rust-host.json"
    try:
        wait(lambda: label(1) == "启动本地服", "完整包未能自动发现服务端")
        assert not record.exists() and not user.GetDlgItem(home, 225)
        action(1)
        def ready():
            if shown(228) and label(1) == "加入本机服":
                return True
            bar = user.GetDlgItem(home, 226)
            if user.SendMessageW(bar, 0x411, 0, 0) == 2:  # PBM_GETSTATE == PBST_ERROR
                raise AssertionError(label(219))
            return False
        wait(ready, "首次开服未就绪", 150)
        assert shown(227) and label(227) == "更多操作"
        saved = json.loads(record.read_text(encoding="utf-8-sig"))
        assert saved["databaseMode"] == "private" and saved["port"] == 18443
        url = f"http://127.0.0.1:{saved['adminPort']}/admin/"
        with build_opener(ProxyHandler({})).open(url, timeout=4) as page:
            assert page.status == 200 and b"<html" in page.read().lower()
        user.PostMessageW(home, 0x10, 0, 0)
        assert proc.wait(timeout=10) == 0
        proc, home = open_home()
        wait(lambda: shown(228) and label(1) == "加入本机服", "重开启动器未识别原会话")
        action(218)
        wait(lambda: not shown(228) and label(1) == "启动本地服", "管理入口在停服后未收起", 45)
        assert not (state / "local-server" / "private-postgres" / "data" / "postmaster.pid").exists()
        assert (state / "local-server" / "private-postgres" / "data" / "PG_VERSION").exists()
    finally:
        if proc.poll() is None:
            user.PostMessageW(home, 0x10, 0, 0)
            proc.wait(timeout=150)
        if record.exists() and json.loads(record.read_text(encoding="utf-8-sig")).get("pid"):
            request = root / "stop.json"
            request.write_text(json.dumps({"kit": str(exe.parent / "host"), "world": str(record.parent),
                                           "action": "stop"}), encoding="utf-8")
            subprocess.run([exe, "--test-host", request, root / "stopped.json"], env=env, check=True, timeout=90)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("exe", type=Path)
    exe = parser.parse_args().exe.resolve()
    assert (exe.parent / "host" / "postgres" / "bin" / "pg_ctl.exe").is_file()
    # Windows initdb launches a restricted process. Use the normal player-folder
    # ACLs, including when Python is running under an elevated build account.
    parent = Path(tempfile.gettempdir()).resolve()
    tmp = parent / ("of-launcher-home-" + uuid.uuid4().hex)
    tmp.mkdir()
    try:
        verify(exe, tmp)
    finally:
        if tmp.resolve().parent == parent and not list(tmp.rglob("postmaster.pid")):
            shutil.rmtree(tmp)
    print("Portable home: first launch, local admin page, reconnect, shutdown and retained data OK")
