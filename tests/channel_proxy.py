"""Check the Bilibili winmm proxy is created, idempotent, and TapTap stays untouched."""

import argparse
import json
from pathlib import Path
import subprocess
import tempfile


def run(exe, client, channel, output):
    subprocess.run([exe, "--test-bilibili-proxy", str(client), channel, str(output)],
                   check=True, timeout=8)
    return json.loads(output.read_bytes())


def fixture(root, channel):
    client = root / channel
    client.mkdir()
    (client / "launcher.exe").write_bytes(b"fixture launcher")
    (client / "version.dll").write_bytes(b"melodloader proxy fixture")
    (client / "MelonLoader/net6").mkdir(parents=True)
    (client / "MelonLoader/net6/MelonLoader.dll").write_bytes(b"melodloader core fixture")
    return client


def verify(exe, root):
    output = root / "result.json"

    bili = fixture(root, "bilibili")
    result = run(exe, bili / "launcher.exe", "bilibili", output)
    assert result["ok"] and result["created"] and result["winmm"], result
    assert (bili / "winmm.dll").read_bytes() == (bili / "version.dll").read_bytes()

    again = run(exe, bili / "launcher.exe", "bilibili", output)
    assert again["ok"] and not again["created"] and again["winmm"], again

    proxy = bili / "winmm.dll"
    proxy.write_bytes(b"locally supplied proxy")
    existing = run(exe, bili / "launcher.exe", "bilibili", output)
    assert existing["ok"] and not existing["created"] and proxy.read_bytes() == b"locally supplied proxy", existing
    proxy.write_bytes(b"")
    repaired = run(exe, bili / "launcher.exe", "bilibili", output)
    assert repaired["ok"] and repaired["created"], repaired
    assert (bili / "winmm.dll").read_bytes() == (bili / "version.dll").read_bytes()

    taptap = fixture(root, "taptap")
    result = run(exe, taptap / "launcher.exe", "taptap", output)
    assert result["ok"] and not result["created"] and not result["winmm"], result
    assert not (taptap / "winmm.dll").exists()

    incomplete = fixture(root, "incomplete")
    (incomplete / "MelonLoader/net6/MelonLoader.dll").unlink()
    result = run(exe, incomplete / "launcher.exe", "bilibili", output)
    assert result["ok"] and not result["winmm"], result
    assert not (incomplete / "winmm.dll").exists()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("exe", type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="of-channel-proxy-") as scratch:
        verify(args.exe.resolve(), Path(scratch))
    print("Channel proxy: Bilibili winmm created idempotently; TapTap untouched; incomplete client skipped.")
