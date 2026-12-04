"""End-to-end verification for GitHub auto-update, one-click local OF_SF server, and upgraded Mod tools."""
import argparse
import hashlib
import http.server
import io
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.request
import zipfile
from unittest.mock import patch

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "client_tools"))

import channel_login
import player_mod
import player_update


def _free_port():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class AutoUpdateTests(unittest.TestCase):
    def test_version_parsing(self):
        self.assertEqual(player_update.parse_version("v1.1.12-r18"), (1, 1, 12, 18))
        self.assertEqual(player_update.parse_version("1.1.12.17"), (1, 1, 12, 17))
        self.assertTrue(player_update.is_newer("v1.1.12-r19", "1.1.12-r18"))
        self.assertFalse(player_update.is_newer("v1.1.12-r18", "1.1.12-r18"))
        self.assertFalse(player_update.is_newer("v1.1.12-r17", "1.1.12-r18"))
        self.assertFalse(player_update.is_newer("draft-tag", "1.1.12-r18"))

    @staticmethod
    def package(exe_data):
        files = {player_update.EXE_NAME: exe_data, "client_tools/test-version.txt": b"new"}
        index = {name: hashlib.sha256(data).hexdigest() for name, data in files.items()}
        output = io.BytesIO()
        with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as bundle:
            bundle.writestr(player_update.STAMP, json.dumps({"product": player_update.PRODUCT}))
            bundle.writestr(player_update.INDEX, json.dumps({"version": 1, "files": index}))
            for name, data in files.items():
                bundle.writestr(name, data)
        return output.getvalue()

    def test_identifies_the_portable_entry(self):
        with tempfile.TemporaryDirectory() as td:
            parent = Path(td).resolve()
            root = parent / Path(player_update.EXE_NAME).stem
            root.mkdir()
            actual = parent / "重命名后的启动入口.exe"
            actual.write_bytes(b"MZ" + self.package(b"old"))
            unrelated = parent / player_update.EXE_NAME
            unrelated.write_bytes(b"MZ" + b"unrelated")
            with patch.dict(os.environ, {player_update.PORTABLE_ENTRY: ""}):
                self.assertEqual(player_update._wrapper_exe(root), actual)
                unrelated.write_bytes(b"MZ" + self.package(b"backup"))
                self.assertIsNone(player_update._wrapper_exe(root))
            with patch.dict(os.environ, {player_update.PORTABLE_ENTRY: str(actual)}):
                self.assertEqual(player_update._wrapper_exe(root), actual)

    @unittest.skipUnless(os.name == "nt", "Windows update worker")
    def test_applies_update_after_launcher_exit(self):
        with tempfile.TemporaryDirectory() as td:
            parent = Path(td).resolve()
            compiler = Path(os.environ["SystemRoot"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
            test_source = parent / "probe.cs"
            test_source.write_text(
                'using System; using System.IO; class Probe { static void Main() { '
                'File.WriteAllText(Path.Combine(AppDomain.CurrentDomain.BaseDirectory, "restart.txt"), '
                'Environment.GetEnvironmentVariable("OF_SF_PORTABLE_EXE")); } }', encoding="utf-8"
            )
            probe = parent / "probe.exe"
            subprocess.run([str(compiler), "/nologo", "/target:winexe", "/out:" + str(probe), str(test_source)], check=True)
            for case in ("normal", "broken-exe", "tampered-stage"):
                with self.subTest(case=case), tempfile.TemporaryDirectory(prefix="ofsf-update-") as scratch:
                    home = parent / case
                    root = home / Path(player_update.EXE_NAME).stem
                    root.mkdir(parents=True)
                    (root / player_update.STAMP).write_text(json.dumps({"product": player_update.PRODUCT}), encoding="utf-8")
                    current = root / player_update.EXE_NAME
                    current.write_bytes(b"old-inner")
                    prefs = root / "player-settings.json"
                    prefs.write_bytes(b"{}")
                    entry = home / "原来的启动入口.exe"
                    old_entry = b"MZ" + self.package(b"old-inner")
                    entry.write_bytes(old_entry)
                    newer = b"MZ" + self.package(b"broken-executable" if case == "broken-exe" else probe.read_bytes())
                    staged = Path(scratch) / player_update.EXE_ASSET
                    staged.write_bytes(newer)
                    package = staged.parent / "package"
                    package.mkdir()
                    player_update._verify_zip_manifest(newer, package)
                    with subprocess.Popen([sys.executable, "-c", "import time; time.sleep(24)"], creationflags=subprocess.CREATE_NO_WINDOW) as launcher:
                        try:
                            worker = player_update._spawn_updater_ps(root, launcher.pid, staged, entry, check_ui=True)
                            self.assertEqual(entry.read_bytes(), old_entry)
                            self.assertEqual(current.read_bytes(), b"old-inner")
                            if case == "tampered-stage":
                                (package / "client_tools/test-version.txt").write_bytes(b"bad")
                        finally:
                            launcher.terminate()
                            launcher.wait(timeout=10)
                        result = worker.wait(timeout=45)
                    log = staged.parent.resolve().with_suffix(".log")
                    self.addCleanup(log.unlink, missing_ok=True)
                    self.assertEqual(prefs.read_bytes(), b"{}")
                    if case != "normal":
                        self.assertNotEqual(result, 0)
                        self.assertEqual(entry.read_bytes(), old_entry)
                        self.assertEqual(current.read_bytes(), b"old-inner")
                        self.assertFalse((root / "client_tools/test-version.txt").exists())
                    else:
                        self.assertEqual(result, 0, log.read_bytes().decode("mbcs", "replace"))
                        self.assertEqual(entry.read_bytes(), newer)
                        self.assertEqual(current.read_bytes(), probe.read_bytes())
                        self.assertEqual((root / "restart.txt").read_text(encoding="utf-8"), str(entry))

    def test_check_and_verified_stage(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            # Create a minimal valid launcher update ZIP
            exe_data = b"MZ-FAKE-LAUNCHER-R19"
            exe_sha = hashlib.sha256(exe_data).hexdigest()
            stamp = b'{"product":"OF_SF-Player-1.1.12"}\n'
            index = json.dumps({"version": 1, "files": {player_update.EXE_NAME: exe_sha}}).encode()
            zpath = root / "update.zip"
            with zipfile.ZipFile(zpath, "w") as zf:
                zf.writestr(player_update.EXE_NAME, exe_data)
                zf.writestr(player_update.STAMP, stamp)
                zf.writestr(player_update.INDEX, index)
            zbytes = zpath.read_bytes()
            zsha = hashlib.sha256(zbytes).hexdigest()
            good_sums = f"{zsha}  {player_update.ZIP_ASSET}\n".encode()
            bad_sums = f"{'0'*64}  {player_update.ZIP_ASSET}\n".encode()

            state = {"sums": good_sums}

            class Handler(http.server.BaseHTTPRequestHandler):
                def log_message(self, *args):
                    pass

                def do_GET(self):
                    base = f"http://127.0.0.1:{self.server.server_port}"
                    if self.path == "/latest":
                        body = json.dumps({
                            "tag_name": "v1.1.12-r19",
                            "html_url": "https://github.com/YCLiuge/OF_SF_Launcher/releases/tag/v1.1.12-r19",
                            "published_at": "2026-12-03T12:00:00Z",
                            "body": "Test release notes",
                            "draft": False,
                            "prerelease": False,
                            "assets": [
                                {"name": player_update.ZIP_ASSET, "size": len(zbytes), "browser_download_url": base + "/zip"},
                                {"name": player_update.SUMS_ASSET, "size": len(state["sums"]), "browser_download_url": base + "/sums"},
                            ],
                        }).encode()
                        self.send_response(200)
                        self.send_header("Content-Type", "application/json")
                        self.send_header("Content-Length", str(len(body)))
                        self.end_headers()
                        self.wfile.write(body)
                    elif self.path == "/zip":
                        self.send_response(200)
                        self.send_header("Content-Length", str(len(zbytes)))
                        self.end_headers()
                        self.wfile.write(zbytes)
                    elif self.path == "/sums":
                        data = state["sums"]
                        self.send_response(200)
                        self.send_header("Content-Length", str(len(data)))
                        self.end_headers()
                        self.wfile.write(data)
                    else:
                        self.send_response(404)
                        self.end_headers()

            srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
            t = threading.Thread(target=srv.serve_forever, daemon=True)
            t.start()
            try:
                api = f"http://127.0.0.1:{srv.server_port}/latest"
                info = player_update.check_update("1.1.12-r18", {"apiUrl": api})
                self.assertTrue(info["ok"] and info["updateAvailable"])
                self.assertEqual(info["latestVersion"], "v1.1.12-r19")

                same = player_update.check_update("1.1.12-r19", {"apiUrl": api})
                self.assertTrue(same["ok"] and not same["updateAvailable"])

                # Bad checksum must be rejected
                state["sums"] = bad_sums
                with self.assertRaisesRegex(ValueError, "SHA-256"):
                    player_update.apply_update(root / "install", "1.1.12-r18", os.getpid(), {"apiUrl": api}, spawn=False)

                # Valid checksum stages cleanly
                state["sums"] = good_sums
                (root / "install").mkdir()
                with patch.object(player_update.tempfile, "tempdir", root):
                    with patch.object(player_update, "MAX_DOWNLOAD_BYTES", len(zbytes) - 1):
                        with self.assertRaisesRegex(ValueError, "允许大小"):
                            player_update.apply_update(root / "install", "1.1.12-r18", os.getpid(), {"apiUrl": api}, spawn=False)
                        self.assertEqual(list(root.glob("ofsf-update-*")), [])
                    res = player_update.apply_update(root / "install", "1.1.12-r18", os.getpid(), {"apiUrl": api}, spawn=False)
                self.assertTrue(res["ok"] and res["updated"])
                self.assertEqual(res["sha256"], zsha)
                self.assertTrue(Path(res["stagedFile"]).is_file())
            finally:
                srv.shutdown()
                srv.server_close()


class UpgradedModTests(unittest.TestCase):
    def test_import_extra_and_uninstall(self):
        with tempfile.TemporaryDirectory() as td:
            client = Path(td) / "Client"
            (client / "Mods").mkdir(parents=True)
            (client / "UserLibs").mkdir(parents=True)
            (client / "MelonLoader/net6").mkdir(parents=True)
            (client / "version.dll").write_bytes(b"v")
            (client / "MelonLoader/net6/MelonLoader.dll").write_bytes(b"m")
            (client / "Mods/mod.dll").write_bytes(b"host")
            (client / "UserLibs/Chat.Client.dll").write_bytes(b"chat")
            (client / "Mods/cache").mkdir(parents=True)
            (client / "Mods/cache/ofsf_catalog.dll").write_bytes(b"cat")
            (client / "Mods/cache/manifest.json").write_text(
                json.dumps({"modules": [{"id": "ofsf_catalog", "enabled": True}, {"id": "custom", "enabled": True}]}),
                encoding="utf-8",
            )

            dll_src = Path(td) / "LocalHomeModule.dll"
            dll_src.write_bytes(b"fake-dll")
            added = player_mod.import_extra(client, dll_src)
            self.assertEqual(added, ["Mods/LocalHomeModule.dll"])

            # Reject overriding OFChannelLogin.dll
            bad_src = Path(td) / "OFChannelLogin.dll"
            bad_src.write_bytes(b"bad")
            with self.assertRaisesRegex(ValueError, "OFChannelLogin"):
                player_mod.import_extra(client, bad_src)

            # Import zip with UserLibs + Mods + UserData
            zsrc = Path(td) / "bundle.zip"
            with zipfile.ZipFile(zsrc, "w") as zf:
                zf.writestr("UserLibs/HelperLib.dll", b"lib")
                zf.writestr("Mods/DrawGuessModule.dll", b"dg")
                zf.writestr("UserData/GameOptimizer.json", b'{"Enabled":true}')
            added_zip = player_mod.import_extra(client, zsrc)
            self.assertIn("UserLibs/HelperLib.dll", added_zip)
            self.assertIn("Mods/DrawGuessModule.dll", added_zip)
            self.assertIn("UserData/GameOptimizer.json", added_zip)

            st = player_mod.inspect_client_mods(client)
            self.assertTrue(st["installed"])
            self.assertIn("LocalHomeModule.dll", st["extraMods"])
            self.assertIn("DrawGuessModule.dll", st["extraMods"])

            # Uninstall preserves loader when keep_loader=True (or extra DLLs exist)
            removed = player_mod.uninstall_mods(client, keep_loader=True)
            self.assertIn("Mods/mod.dll", removed)
            self.assertTrue((client / "version.dll").is_file())
            manifest = json.loads((client / "Mods/cache/manifest.json").read_text(encoding="utf-8"))
            self.assertEqual([m["id"] for m in manifest["modules"]], ["custom"])


class DotnetAutoProvisionTests(unittest.TestCase):
    def test_net6_strict_detection_and_portable_install(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            header = b"MZ" + bytes(58) + (64).to_bytes(4, "little") + b"PE\0\0"
            x64 = header + (0x8664).to_bytes(2, "little")
            x86 = header + (0x014C).to_bytes(2, "little")
            net9_only = root / "net9"
            (net9_only / "host/fxr/9.0.0").mkdir(parents=True)
            (net9_only / "host/fxr/9.0.0/hostfxr.dll").write_bytes(x64)
            (net9_only / "shared/Microsoft.NETCore.App/9.0.0").mkdir(parents=True)
            self.assertTrue(channel_login._has_supported_fxr(net9_only))
            self.assertFalse(channel_login._has_net6_shared_runtime(net9_only))
            shared = net9_only / "shared/Microsoft.NETCore.App/6.0.36"
            shared.mkdir()
            (shared / "coreclr.dll").write_bytes(x86)
            (shared / "hostpolicy.dll").write_bytes(x64)
            (shared / "System.Private.CoreLib.dll").touch()
            (shared / "Microsoft.NETCore.App.deps.json").write_text("{}")
            if os.name == "nt":
                self.assertFalse(channel_login._has_net6_shared_runtime(net9_only))
            (shared / "coreclr.dll").write_bytes(x64)
            (shared / "hostpolicy.dll").unlink()
            self.assertFalse(channel_login._has_net6_shared_runtime(net9_only))

            zip_path = root / "dotnet-runtime-6.0.36-win-x64.zip"
            with zipfile.ZipFile(zip_path, "w") as zf:
                zf.writestr("dotnet.exe" if os.name == "nt" else "dotnet", x64)
                zf.writestr("host/fxr/6.0.36/hostfxr.dll", x64)
                for name in ("coreclr.dll", "hostpolicy.dll", "System.Private.CoreLib.dll", "Microsoft.NETCore.App.deps.json"):
                    zf.writestr("shared/Microsoft.NETCore.App/6.0.36/" + name, x64)
            good_sha512 = hashlib.sha512(zip_path.read_bytes()).hexdigest()

            client = root / "LauncherHome/Client"
            client.mkdir(parents=True)
            cache = client.parent / "dotnet"
            cache.mkdir()
            existing = cache / "existing-runtime.txt"
            existing.write_text("keep")

            with patch.dict(os.environ, {"OF_DOTNET6_SHA512": good_sha512}):
                with self.assertRaisesRegex(ValueError, "SHA-512"):
                    channel_login._download_dotnet6_zip(local_zip=zip_path)
            with patch.object(channel_login, "DOTNET6_SHA512", good_sha512), \
                 patch.object(channel_login, "find_dotnet_root", return_value=(None, None)):
                exe, installed_root, downloaded = channel_login.ensure_dotnet_runtime(client, local_zip=zip_path)
            self.assertTrue(downloaded)
            self.assertEqual(installed_root, (cache / "6.0.36").resolve())
            self.assertTrue(exe and exe.is_file())
            self.assertEqual(existing.read_text(), "keep")
            self.assertEqual(channel_login.ensure_dotnet_runtime(client, allow_download=False), (exe, installed_root, False))
            self.assertTrue(channel_login.dotnet_environment({"client": str(client)})["portable"])


def run_local_server_e2e(unpacked_root):
    """Run real local OF_SF server start -> TLS probe (CA + fingerprint) -> Admin Web -> backup -> stop."""
    py = unpacked_root / "OverField-Server/runtime-win64/python.exe"
    script = unpacked_root / "client_tools/player_local_server.py"
    assert py.is_file() and script.is_file(), f"Missing runtime or script under {unpacked_root}"
    import subprocess

    def call(payload):
        res = subprocess.run(
            [str(py), "-B", str(script)],
            input=json.dumps(payload).encode("utf-8"),
            cwd=str(unpacked_root),
            capture_output=True,
            check=True,
        )
        out = json.loads(res.stdout.decode("utf-8"))
        assert out.get("ok") is True, f"Action {payload.get('action')} failed: {out}"
        return out

    with tempfile.TemporaryDirectory(prefix="ofsf-local-srv-test-") as td:
        port = _free_port()
        try:
            started = call({"action": "start", "port": port, "stateDir": td, "registration": "open"})
            assert started["running"] is True
            assert len(started["certFingerprint"]) == 64
            assert Path(started["caPath"]).is_file()
            assert started["managerAvailable"] is True

            # 1. Verify player_connection.probe with generated ca.pem over real TLS!
            probe_script = unpacked_root / "client_tools/player_connection.py"
            pr = subprocess.run(
                [str(py), "-B", str(probe_script)],
                input=json.dumps({"address": started["localUrl"], "caFile": started["caPath"], "probe": True}).encode(),
                cwd=str(unpacked_root),
                capture_output=True,
                check=True,
            )
            probe_doc = json.loads(pr.stdout.decode("utf-8"))
            assert probe_doc.get("ok") is True and probe_doc.get("nicknameCheck") is True, f"Probe failed: {probe_doc}"

            # 2. Verify fingerprint-based connect flow (without ca.pem) returns matching SHA-256!
            fp_req = subprocess.run(
                [str(py), "-B", str(probe_script)],
                input=json.dumps({"address": started["localUrl"]}).encode(),
                cwd=str(unpacked_root),
                capture_output=True,
                check=True,
            )
            fp_doc = json.loads(fp_req.stdout.decode("utf-8"))
            assert fp_doc.get("code") == "fingerprint_required" and fp_doc.get("fingerprint") == started["certFingerprint"], f"Fingerprint mismatch: {fp_doc}"

            # 3. Verify bundled OF_SF_Manager Web UI responds HTTP 200 on loopback admin port!
            with urllib.request.urlopen(started["adminUrl"], timeout=5) as resp:
                html = resp.read().decode("utf-8", errors="replace")
                assert resp.status == 200 and "<html" in html.lower(), "Admin UI not served"

            # 4. Verify backup stops -> archives -> restarts cleanly!
            bak = call({"action": "backup", "stateDir": td})
            assert Path(bak["backupPath"]).is_file() and bak["restarted"] is True
            assert call({"action": "status", "stateDir": td})["running"] is True
            print("PASS one-click local OF_SF server: TLS CA + fingerprint, probe, OF_SF_Manager Web UI, backup & restart")
        finally:
            call({"action": "stop", "stateDir": td})
        stopped = call({"action": "status", "stateDir": td})
        assert stopped["running"] is False, f"Server still running: {stopped}"
        print("PASS one-click local OF_SF server clean stop")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--unpacked-root", type=Path, help="Optional unpacked launcher root to run live local server E2E")
    args, remaining = parser.parse_known_args()
    suite = unittest.defaultTestLoader.loadTestsFromModule(sys.modules[__name__])
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    if not result.wasSuccessful():
        raise SystemExit(1)
    if args.unpacked_root:
        run_local_server_e2e(args.unpacked_root.resolve())
