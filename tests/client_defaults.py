"""Check which setup a freshly selected client requires, without launching a game."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile


def verify(exe, root):
    launcher = root / "便携启动器"
    launcher.mkdir()
    output = root / "selected.json"

    def select(path):
        subprocess.run([exe, "--test-client-defaults", path, launcher, output], check=True, timeout=8)
        return json.loads(output.read_text(encoding="utf-8"))

    def write(path, data=b""):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path

    def add_kit(home):
        kit = home / "OverField-Server"
        write(kit / "of.py")
        write(kit / "runtime-win64/python.exe")
        return kit

    generic = write(root / "自定义" / "launcher.exe")
    assert select(generic)["setup"] == "ready" and select(generic)["mode"] == "ofsf"
    stock = write(root / "TapTap" / "PC Games" / "176228" / "launcher.exe")
    write(stock.parent / "version", b"2026-10-21-14-05-50")
    data = select(stock)
    assert data["setup"] == "player" and data["channel"] == "taptap" and Path(data["entry"]) == stock
    manifest = write(stock.parent / "of-launch.json", json.dumps({
        "schemaVersion": 1, "entry": stock.name, "mode": "ofsf", "name": "native mod",
    }).encode())
    data = select(manifest)
    assert data["setup"] == "ready" and data["name"] == "native mod" and not data["channel"]

    home = root / "搬移后的玩家版"
    game = write(home / "Client" / "launcher.exe")
    write(game.parent / "version", b"\xef\xbb\xbf2026-10-21-14-06-13\r\n")
    legacy = write(home / "player-settings.json", json.dumps({"home": str(root / "old location")}).encode())
    write(home / "player-ports.json", b'{"http": 43319, "game": 43320}')
    assert select(game)["setup"] == "kit"
    portable_kit = add_kit(launcher)
    assert select(stock)["setup"] == "player"
    data = select(legacy)
    assert data["setup"] == "ready" and Path(data["entry"]) == game and data["channel"] == "bilibili"
    assert Path(data["kit"]) == portable_kit and (data["dispatchPort"], data["gamePort"]) == (43319, 43320)
    own_kit = add_kit(home)
    assert Path(select(game)["kit"]) == own_kit
    write(home / "player-ports.json", b'{"http": 43319, "game": 43319}')
    assert select(game)["setup"] == "ports"
    write(home / "player-ports.json", b'{"http": 43319, "game": 43320}')
    write(game.parent / "version", b"future build")
    assert select(game)["setup"] == "channel"

    # A launcher-local pointer is a hint. Only the package that names the
    # selected installation as its source may supply the executable and ports.
    (game.parent / "version").write_text("2026-10-21-14-05-50", encoding="utf-8")
    profile_pointer = launcher / "player-package.json"
    profile_pointer.write_text(json.dumps({"home": str(home)}), encoding="utf-8")
    for source in (None, str(root / "another installation")):
        legacy.write_text(json.dumps({"source": source} if source else {}), encoding="utf-8")
        unrelated = select(stock)
        assert unrelated["setup"] == "player" and Path(unrelated["entry"]) == stock
    legacy.write_text(json.dumps({"source": str(stock.parent), "publicTls": "https://previous.example:40000",
                                  "caFile": str(home / "previous.crt")}), encoding="utf-8")
    assert select(stock)["setup"] == "player"
    assert Path(select(legacy)["entry"]) == game

    write(launcher / "stock-client/loader/Mods/OFRetailRoute.dll")
    write(launcher / "stock-client/dotnet/dotnet.exe")
    for path in (stock, legacy, game):
        preferred = select(path)
        assert preferred["setup"] == "ready" and preferred["mode"] == "exe"
        assert preferred["channel"] == "taptap" and Path(preferred["entry"]) == stock
        assert Path(preferred["kit"]) == portable_kit
        assert (preferred["dispatchPort"], preferred["gamePort"]) == (18881, 11033)
    assert not select(stock)["realm"]

    adjacent = write(root / "launcher.exe")
    write(root / "GameAssembly.dll")
    (root / "launcher_Data").mkdir()
    write(root / "version", b"2026-10-21-14-05-50")
    subprocess.run([exe, "--test-discover-clients", launcher, root, "nearby", output], check=True, timeout=8)
    entries = json.loads(output.read_text(encoding="utf-8"))["clients"]
    assert [Path(client["entry"]) for client in entries] == [adjacent]

    for stamp, channel in ((b"2026-10-21-14-05-50", "taptap"), (b"2026-10-21-14-06-13", "bilibili")):
        base = write(root / channel / "launcher.exe")
        write(base.parent / "version", stamp)
        ready = select(base)
        assert ready["setup"] == "ready" and ready["mode"] == "exe"
        assert ready["channel"] == channel and Path(ready["entry"]) == base
        assert Path(ready["kit"]) == portable_kit

    # A partial extraction still has stock support and can report the missing component on launch.
    write(launcher / "stock-client/SOURCES.txt")
    (launcher / "stock-client/dotnet/dotnet.exe").unlink()
    assert select(base)["setup"] == "ready"


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="of-client-defaults-") as scratch:
        verify(Path(sys.argv[1]).resolve(strict=True), Path(scratch))
    print("Client selection: original-first discovery, legacy source migration, native mod and fallback passed.")
