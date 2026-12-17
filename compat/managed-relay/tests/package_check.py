"""Validate local package composition and conflict handling without signing or installing."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import build_relay as relay


def verify(root):
    publisher = relay.load_publisher()
    package = publisher.read_json(publisher.read_small(root / "spec.json", 1024 * 1024))
    publisher.metadata(package, publisher.SPEC_KEYS, "generation")
    publisher.records(package["files"], {"source", "path", "type", "sha256"}, publisher.MANAGED_ABI)
    sums = []
    for row in package["files"]:
        path = row["source"]
        assert path == row["path"]
        digest, size = publisher.digest_file(root / "source" / path)
        assert digest == row["sha256"] and size
        sums.append(digest + "  source/" + path)
    assert (root / "SHA256SUMS.txt").read_text().splitlines() == sums
    assert sum(row["type"] == "media" for row in package["files"]) >= 15
    assert all(any(row.get("module_id") == key for row in package["files"])
               for key in ["logic_main", *[row[1] for row in relay.authors.MODULES]])
    print("PASS reviewed candidate", len(sums), "objects, all hashes and records")

    def write_spec(doc):
        (temp / "spec.json").write_text(json.dumps(doc), encoding="utf-8")

    def rejected(call):
        try:
            call()
        except ValueError:
            return
        raise AssertionError("unexpected acceptance")

    with tempfile.TemporaryDirectory(prefix="relay-package-", dir=relay.LAUNCHER / "Temporary") as work:
        temp = Path(work)
        images = relay.reviewed_emoji(relay.EMOJI, temp, publisher)
        assert len(images) == 15 and all(any(row["path"] == name and row["sha256"] == digest
                                          for row in package["files"]) for name, (_, digest) in images.items())
        managed = temp / "source/ManagedModules"
        managed.mkdir(parents=True)
        (temp / "ManagedModules").mkdir()
        data = b"MZ-test-only"
        (temp / "source" / relay.SDK_PATH).write_bytes(data)
        sdk = dict(source=relay.SDK_PATH, path=relay.SDK_PATH, module_id=relay.SDK_ID, priority=210, type="module",
                   sha256=sha256(data).hexdigest(), size=len(data))
        for change in ({"priority": 209}, {"path": "../wrong.dll"}, {"module_id": "logic_main"}, {"size": len(data) + 1},
                       {"sha256": "0" * 64}, {"extra": "unknown"}):
            write_spec({"schema": 1, "files": [sdk | change]})
            rejected(lambda: relay.sdk_input(temp, temp, publisher))
        write_spec({"schema": 1, "files": [sdk]})
        clean = relay.sdk_input(temp, temp, publisher)
        assert (temp / relay.SDK_PATH).read_bytes() == data and "size" not in clean
        rejected(lambda: relay.sdk_input(temp, temp, publisher))
        for key in ("", "a", "0ab", "aB", "a-b", "a/b", "a" * 17):
            rejected(lambda: relay.sdk_path("ofsdk_" + key))
        named = []
        for key in ("probe_a1", "probe_b2"):
            path = "ManagedModules/OfSdk_" + key + ".dll"
            (temp / "source" / path).write_bytes(data)
            pack = dict(sdk, module_id="ofsdk_" + key, source=path, path=path)
            for change in ({"module_id": "ofsdk_other"}, {"sha256": "0" * 64}):
                write_spec({"schema": 1, "files": [pack | change]})
                rejected(lambda: relay.sdk_input(temp, temp, publisher))
            write_spec({"schema": 1, "files": [pack]})
            named.append(relay.sdk_input(temp, temp, publisher))
            rejected(lambda: relay.sdk_input(temp, temp, publisher))
            assert (temp / path).read_bytes() == data
        old = dict(package)
        fixtures = {row["module_id"] for row in [clean, *named]}
        old["files"] = [row for row in package["files"] if row.get("module_id") not in fixtures]
        selected = list(old["files"])
        args = SimpleNamespace(realm=old["realm"], channel=old["channel"], sequence=old["sequence"] + 1,
                               generation=old["generation"] + "-next")
        name = "ManagedModules/MyPack.dll"
        (temp / "source" / name).write_bytes(data)
        old["files"] += [clean, *named, dict(clean, module_id="my_pack", source=name, path=name)]
        write_spec(old)
        for pack in [clean, *named]:
            rejected(lambda: relay.carry_extensions(temp, temp, args, publisher,
                                                    [*selected, dict(pack, sha256="0" * 64)]))
            selected.append(pack)
        relay.carry_extensions(temp, temp, args, publisher, selected)
        assert selected[-1]["module_id"] == "my_pack" and (temp / name).read_bytes() == data
        print("PASS author images, three SDK packs, duplicate and conflict refusal, custom module carry-forward")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    verify(parser.parse_args().root.absolute())
