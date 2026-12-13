"""Exercise the bundled Rust realm and private PostgreSQL through the launcher CLI."""
import argparse
import ctypes
import http.cookiejar
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import time
import uuid
import urllib.error
import urllib.request
from ctypes import wintypes


def local_password(protected_hex):
    class Blob(ctypes.Structure):
        _fields_ = [("size", wintypes.DWORD), ("address", ctypes.c_void_p)]

    crypt32, kernel32 = ctypes.windll.crypt32, ctypes.windll.kernel32
    raw = bytes.fromhex(protected_hex)
    storage = ctypes.create_string_buffer(raw)
    plain = Blob()
    encrypted = Blob(len(raw), ctypes.addressof(storage))
    ok = crypt32.CryptUnprotectData(ctypes.byref(encrypted), None, None, None, None, 1, ctypes.byref(plain))
    if not ok:
        raise ctypes.WinError()
    try:
        return ctypes.string_at(plain.address, plain.size).decode("utf-16-le")
    finally:
        ctypes.memset(plain.address, 0, plain.size)
        kernel32.LocalFree(ctypes.c_void_p(plain.address))


def check_panel(world, record):
    base = f"http://127.0.0.1:{record['adminPort']}/admin/"
    client = urllib.request.build_opener(urllib.request.ProxyHandler({}),
                                         urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
    with client.open(base, timeout=5) as page:
        assert page.status == 200 and b"<html" in page.read().lower()
    try:
        client.open(base + "v1/auth/session", timeout=5)
    except urllib.error.HTTPError as error:
        assert error.code == 401
    else:
        raise AssertionError("Admin session was accessible before login")
    profile = json.loads((world / "private-postgres/profile.json").read_text(encoding="utf8"))
    password = local_password(profile["rootPassword"])
    assert len(password) >= 32
    login = urllib.request.Request(base + "v1/auth/login", json.dumps(dict(username="root", password=password)).encode(),
                                   {"Content-Type": "application/json"})
    with client.open(login, timeout=5) as response:
        assert response.status == 200 and "HttpOnly" in response.headers["Set-Cookie"]
    with client.open(base + "v1/auth/session", timeout=5) as session:
        assert b'"root"' in session.read()


def game_account(record, operation):
    url = f"http://127.0.0.1:{record['dispatchPort']}/local/v1/accounts/{operation}"
    body = {"username": "launcher_private_fixture", "password": "synthetic test credential"}
    if operation == "register":
        body["nickname"] = "测试队长"
    request = urllib.request.Request(url, json.dumps(body).encode(), {"Content-Type": "application/json"})
    with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(request, timeout=5) as response:
        data = json.load(response)
        assert response.status in (200, 201) and (operation != "register" or data["created"])


def exercise(exe, kit, scratch, upgrade_kit=None):
    directory = Path(scratch)
    world, legacy = directory / "区服 test", directory / "legacy"
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(("OFSF_", "OF_", "PG"))}
    env.update(OF_ACCOUNT_REGISTRATION="open", OFSF_REQUIRE_ACCOUNT_CHALLENGE="0")
    config, receipt = directory / "request.json", directory / "result.json"
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]

    def call(action, folder=world):
        config.write_text(json.dumps(dict(action=action, world=str(folder), kit=str(kit),
                                          port=port, listen="127.0.0.1")), encoding="utf8")
        if receipt.exists():
            receipt.unlink()
        began = time.monotonic()
        proc = subprocess.run([exe, "--test-host", config, receipt], env=env, timeout=220)
        elapsed = time.monotonic() - began
        details = (f"{action} ({folder.name}), launcher exit {proc.returncode}, {elapsed:.2f}s, "
                   f"host lock present: {(folder / 'rust-host.lock').exists()}")
        assert receipt.is_file(), f"Missing result for {details}"
        assert not list(folder.glob("*.ps1")), f"Leaked temporary host script for {details}"
        data = json.loads(receipt.read_text(encoding="utf8"))
        assert proc.returncode == (0 if data["ok"] else 1), details
        if not data["ok"]:
            data["error"] = f"{details}: {data.get('error', 'unknown host error')}"
        return data

    legacy.mkdir()
    (legacy / "rust-host.json").write_text(json.dumps({"port": port, "listen": "127.0.0.1"}), encoding="utf8")
    stopped = call("stop", legacy)
    assert stopped["ok"], stopped.get("error")
    refused = call("start", legacy)
    assert not refused["ok"] and "外部数据库" in refused["error"] and "OFSF_DATABASE_URL" in refused["error"]
    assert not (legacy / "private-postgres").exists()
    try:
        started = call("start")
        assert started.get("running"), started
        record_file = world / "rust-host.json"
        record = json.loads(record_file.read_text(encoding="utf8"))
        assert record["privateDatabase"] and record["privateOperator"] and record["databaseMode"] == "private"
        live = call("status")
        assert live["active"] and live["running"] and live["invite"] == started["invite"]
        check_panel(world, record)
        game_account(record, "register")
        pid_file = world / "private-postgres/data/postmaster.pid"
        lines = pid_file.read_bytes().splitlines()
        assert lines[5].strip() == b"127.0.0.1", "Private database must only bind loopback"
        assert call("start")["invite"] == started["invite"]
        assert json.loads(record_file.read_text(encoding="utf8"))["pid"] == record["pid"]
        assert not call("stop")["active"]
        assert not pid_file.exists()
        assert not call("status")["active"]
        if upgrade_kit:
            kit = upgrade_kit
        with socket.socket() as blocker:
            blocker.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            blocker.bind(("127.0.0.1", port))
            blocker.listen()
            collision = call("start")
            assert not collision["ok"], collision
        assert not pid_file.exists(), "Failed Rust spawn left a private database running"
        assert call("start")["invite"] == started["invite"]
        record = json.loads(record_file.read_text(encoding="utf8"))
        if upgrade_kit:
            assert Path(record["binary"]).samefile(kit / "of-game-server.exe")
        game_account(record, "login")
        check_panel(world, record)
    finally:
        stopped = call("stop")
        assert stopped.get("ok") and not stopped.get("active"), stopped
    assert not pid_file.exists()
    print("Managed host passed: first start, loopback DB, admin cookie, idempotent start/stop, "
          "port conflict cleanup, account persistence, legacy external DB preservation.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", type=Path, required=True)
    parser.add_argument("--kit", type=Path, required=True)
    parser.add_argument("--upgrade-kit", type=Path, help="restart the same isolated world with a new host kit")
    options = parser.parse_args()
    artifacts = Path(__file__).resolve().parents[1] / "artifacts"
    artifacts.mkdir(exist_ok=True)
    scratch = artifacts / ("of-private-host-" + uuid.uuid4().hex)
    scratch.mkdir()
    try:
        upgrade = options.upgrade_kit.resolve(strict=True) if options.upgrade_kit else None
        exercise(options.exe.resolve(strict=True), options.kit.resolve(strict=True), scratch, upgrade)
    finally:
        if not (scratch / "区服 test/private-postgres/data/postmaster.pid").exists():
            shutil.rmtree(scratch)

