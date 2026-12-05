"""Check isolated optional module installation, retry and preservation of installed modules."""
from contextlib import nullcontext
import io
import json
import tempfile
from threading import Barrier
from types import SimpleNamespace
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
import sys
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "client_tools"))
import player_mod


def fixture(folder, name, contents):
    package = folder / name
    with zipfile.ZipFile(package, "w") as source:
        for key, value in contents.items():
            source.writestr(key, value)
    return package


class ModInstall(unittest.TestCase):
    def test_install_and_preserve(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            client = root / "Client"
            catalog = fixture(root, "catalog.zip", {"PrivateBuild/OfContractsModule.dll": b"local-catalog"})
            host = fixture(root, "host.zip", {"Custom/Chat.Client.dll": b"local-chat", "Custom/mod.dll": b"local-host"})
            manifest = client / "Mods/cache/manifest.json"
            manifest.parent.mkdir(parents=True)
            prior = {"modules": [{"id": "another", "enabled": True, "hash": "other-plugin-checksum"}], "channel": "stable"}
            manifest.write_text(json.dumps(prior), encoding="utf-8")
            with (
                patch("urllib.request.urlopen", side_effect=AssertionError("offline install contacted network")),
                patch.object(player_mod, "digest", side_effect=AssertionError("offline install hashed a Mod package")),
            ):
                original_manifest = manifest.read_bytes()
                with self.assertRaisesRegex(ValueError, "OfContractsModule.dll"):
                    player_mod.install(client, host, host)
                self.assertFalse((client / "Mods/mod.dll").exists())
                self.assertEqual(manifest.read_bytes(), original_manifest)

                publish = player_mod.atomic_write

                def interrupted(path, data):
                    if path == manifest:
                        raise OSError("interrupted")
                    publish(path, data)

                with patch.object(player_mod, "atomic_write", interrupted), self.assertRaisesRegex(OSError, "interrupted"):
                    player_mod.install(client, catalog, host)
                self.assertFalse((client / "Mods/mod.dll").exists())
                self.assertEqual(manifest.read_bytes(), original_manifest)

                player_mod.install(client, catalog, host)
                files = {"Mods/mod.dll": b"local-host", "UserLibs/Chat.Client.dll": b"local-chat",
                         "Mods/cache/ofsf_catalog.dll": b"local-catalog"}
                self.assertEqual({name: (client / name).read_bytes() for name in files}, files)
                with patch.object(player_mod, "atomic_write", side_effect=AssertionError("reinstall rewrote existing files")):
                    player_mod.install(client)
                result = json.loads(manifest.read_bytes())
                self.assertEqual(result["channel"], "stable")
                self.assertEqual(result["modules"][0], prior["modules"][0])
                registered = result["modules"][1]
                self.assertEqual(registered["id"], "ofsf_catalog")
                self.assertNotIn("hash", registered)

                updated = {name: b"locally-rebuilt-" + contents for name, contents in files.items()}
                for name, contents in updated.items():
                    (client / name).write_bytes(contents)
                registered.update(version="0.9.7", enabled=False, priority=77, hash="old-catalog-checksum")
                manifest.write_text(json.dumps(result), encoding="utf-8")
                with (
                    patch.object(player_mod, "archive", side_effect=AssertionError("reinstall opened a Mod installation package")),
                    patch.object(player_mod.hashlib, "file_digest", side_effect=AssertionError("reinstall hashed an installed Mod")),
                ):
                    player_mod.install(client)
                self.assertEqual({name: (client / name).read_bytes() for name in updated}, updated)
                registered.pop("hash")
                self.assertEqual(json.loads(manifest.read_bytes()), result)

    def test_online_downloads_overlap_and_failed_verification_preserves_client(self):
        class Response(io.BytesIO):
            def geturl(self):
                return "https://fixture.invalid/"

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            client = root / "Client"
            host = fixture(root, "host.zip", {"桂/Chat.Client.dll": b"chat", "桂/mod.dll": b"host"}).read_bytes()
            catalog = fixture(root, "catalog.zip", {"OfContractsModule.dll": b"catalog"}).read_bytes()
            anchors = dict(HOST_HASH=player_mod.digest(host), PACKAGE_HASH=player_mod.digest(catalog))
            gate = Barrier(2, timeout=5)

            def urlopen(request, *, timeout):
                gate.wait()
                return Response(host if request.full_url == player_mod.HOST_URL else catalog)

            with patch.multiple(player_mod, **anchors), patch("urllib.request.urlopen", side_effect=urlopen) as fetch:
                with patch.object(player_mod, "PACKAGE_HASH", "0" * 64), self.assertRaisesRegex(ValueError, "SHA-256"):
                    player_mod.install(client)
                self.assertFalse(client.exists())
                player_mod.install(client)
                self.assertEqual(fetch.call_count, 4)
            self.assertEqual((client / "Mods/mod.dll").read_bytes(), b"host")
            self.assertEqual((client / "Mods/cache/ofsf_catalog.dll").read_bytes(), b"catalog")

    def test_streamed_local_mod_import_preserves_layout(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            client = root / "Client"
            files = {"layout/UserLibs/Interop.dll": b"lib", "contents/My.dll": b"mod",
                     "layout/UserData/folder/settings.json": b"{}", "OFChannelLogin.dll": b"skip"}
            bundle = fixture(root, "extra.zip", files)
            self.assertEqual(player_mod.import_extra(client, bundle),
                             ["UserLibs/Interop.dll", "Mods/My.dll", "UserData/folder/settings.json"])
            self.assertEqual((client / "UserData/folder/settings.json").read_bytes(), b"{}")
            single = root / "Direct.dll"
            single.write_bytes(b"new")
            self.assertEqual(player_mod.import_extra(client, single), ["Mods/Direct.dll"])
            self.assertEqual((client / "Mods/Direct.dll").read_bytes(), b"new")

    def test_only_one_preparation_and_one_runtime_lookup_for_settings(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            client = root / "Client"
            source = root / "Original"
            bundled = root / "loader.zip"
            bundled.touch()
            state = {"source": str(source), "base": "", "home": str(root)}
            shell = SimpleNamespace(ROOT=root, PREFS="settings.json", read=lambda *args: state,
                                    choose_home=lambda *args: root, installed_source=Mock(return_value=source),
                                    stage=Mock(), own_work=Mock(), endpoints=lambda home: {"http": 18881})
            prepare = Mock()
            loader = SimpleNamespace(BUNDLED=bundled, ensure_loader_only=Mock(),
                                     _is_real_il2cpp_client=lambda client: True,
                                     ensure_dotnet_runtime=Mock(), find_dotnet_x64=Mock(return_value=(None, True)),
                                     dotnet_environment=Mock(return_value={"ok": True, "dotnetReady": True}))
            modules = {"player_patch": shell, "prepare_client": SimpleNamespace(prepare_installed=prepare),
                       "native_launch": SimpleNamespace(changing=lambda home: nullcontext(), is_running=lambda home: False),
                       "channel_login": loader}
            progress = Mock()
            with patch.dict(sys.modules, modules), patch.object(player_mod, "install") as publish:
                status = player_mod.apply({"action": "status", "source": str(source), "includeEnvironment": True})
                self.assertTrue(status["dotnetEnvironment"]["dotnetReady"] and status["dotnetReady"])
                loader.dotnet_environment.assert_called_once_with({"client": str(client)})
                loader.find_dotnet_x64.assert_not_called()
                shell.installed_source.assert_not_called()

                result = player_mod.apply({"source": str(source)}, progress=progress)
                self.assertTrue(result["ok"])
                shell.installed_source.assert_called_once_with(str(source))
                prepare.assert_called_once()
                loader.ensure_loader_only.assert_called_once_with(client, progress=progress)
                loader.ensure_dotnet_runtime.assert_not_called()
                publish.assert_called_once_with(client, None, None)


if __name__ == "__main__":
    unittest.main()
