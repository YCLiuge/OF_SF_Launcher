"""Stage the reviewed server.zip JPEGs alongside the ten unchanged 4c assemblies.

No extraction, code loading, installation, publication, signing or image re-encoding.
Requires Pillow and the repository's existing publisher validation dependencies.
"""
import argparse
import hashlib
import importlib.util
import io
import json
from pathlib import Path
import sys
import zipfile

from PIL import Image

sys.dont_write_bytecode = True
LAUNCHER = Path(__file__).resolve().parents[2]
ARTIFACTS = LAUNCHER / "artifacts"
PUBLISHER = LAUNCHER.parent / "OF_SF_Rebuild/tools/publish_mod_content.py"
module = importlib.util.spec_from_file_location("publisher_validation", PUBLISHER)
publisher = importlib.util.module_from_spec(module)
module.loader.exec_module(publisher)
require = publisher.require

BASE_SPEC = "8f9e7698747fe1df079ca00d54652fa822f9b2221193717df4b2d0f0b7fa5f84"
ARCHIVE = "476a16ca2556162f07ccc6258f70f3614f438dd97abb933f5d634c177438ba7c"
DIRECTORY = "server/hotserver/GameMods/Mods/Resources/emoji/"
# Android shows at most five characters in each tile. Keep the source names in
# the separate review report, never in the ASCII-only managed object paths.
LABELS = {
    "似了喵": "Miao", "哥哥好弱": "Weak", "啃布丁": "Pud", "啥啊这是": "What",
    "喝水水": "Drink", "困": "Nap", "嫌弃": "Eww", "我瞪似你": "Glare",
    "扎口扎口": "Nom", "无语": "Sigh", "来感觉了": "Aha", "欸嘿": "Ehe",
    "气鼓鼓": "Pout", "牙巴库乃": "Yaba", "理财大师": "Cash",
}


def digest(data):
    return hashlib.sha256(data).hexdigest()


def validate(spec):
    publisher.metadata(spec, publisher.SPEC_KEYS, "generation")
    publisher.records(spec["files"], {"source", "path", "type", "sha256"}, publisher.MANAGED_ABI)


def reviewed_images(path):
    raw = publisher.read_small(path, 2_787_229)
    require(digest(raw) == ARCHIVE, "Unreviewed server.zip. Refusing to inspect its contents.")
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        members = [item for item in archive.infolist() if item.filename.startswith(DIRECTORY) and not item.is_dir()]
        files = {item.filename: item for item in members}
        expected = {DIRECTORY + name + ".jpg" for name in LABELS}
        manifest = DIRECTORY + "manifest.json"
        require(len(files) == len(members) and set(files) == expected | {manifest}, "Unexpected emoji members")
        require(files[manifest].file_size < 16384, "Oversized resource list")
        catalog = json.loads(archive.read(files[manifest]))
        items = catalog["items"]
        require(catalog["version"] == 1 and len(items) == len(LABELS)
                and {entry["name"] for entry in items} == LABELS.keys(), "Wrong image list")
        for entry in items:
            name = entry["name"]
            require(entry["file"] == name + ".jpg", "Resource name mismatch")
            member = files[DIRECTORY + name + ".jpg"]
            require(0 < member.file_size == entry["size"] <= 128 * 1024, "Invalid image size")
            data = archive.read(member)
            require(len(data) == member.file_size and digest(data) == entry["hash"], "Image hash mismatch")
            require(data.startswith(b"\xff\xd8") and data.endswith(b"\xff\xd9"), "Invalid JPEG markers")
            with Image.open(io.BytesIO(data), formats=("JPEG",)) as picture:
                width, height = picture.size
                require(picture.mode == "RGB" and 0 < width <= 512 and 0 < height <= 512, "Invalid JPEG dimensions")
                picture.load()
            yield name, width, height, data


def prepare(base, archive, output, sequence=None, generation=None):
    base, archive, output = (publisher.absolute(path) for path in (base, archive, output))
    require(not output.is_relative_to(base) and not output.exists(), "Use a new output directory outside 4c")
    publisher.stat_regular_path(output.parent)
    raw = publisher.read_small(base / "spec.json", 256 * 1024)
    require(digest(raw) == BASE_SPEC, "Expected the reviewed 4c base specification")
    spec = json.loads(raw)
    validate(spec)
    require((sequence is None) == (generation is None), "Set both sequence and generation or neither")
    if sequence is not None:
        require(sequence > spec["sequence"] and generation != spec["generation"], "A later release requires a new ID")
        spec.update(sequence=sequence, generation=generation)
    content = {}
    for row in spec["files"]:
        path = row["path"]
        require(row["source"] == path, "Unexpected base source")
        if path in {"Resources/emoji/test_angry.png", "Resources/emoji/test_smile.png"}:
            continue
        require(path.endswith(".dll") and row["type"] in {"host", "module", "data"}, "Unexpected 4c object")
        data = publisher.read_small(base / "source" / path, 2 * 1024 * 1024)
        require(digest(data) == row["sha256"], "Changed 4c file: " + path)
        content[path] = data
    require(len(content) == 10, "Expected all ten managed assemblies")
    spec["files"] = [row for row in spec["files"] if row["path"] in content]
    report = []
    hashes = {row["sha256"] for row in spec["files"]}
    for original, width, height, data in reviewed_images(archive):
        label = LABELS[original]
        path = f"Resources/emoji/{label}.jpg"
        sha = digest(data)
        require(sha not in hashes and path not in content and len(label) <= 5, "Duplicate image or invalid label")
        hashes.add(sha)
        content[path] = data
        report.append(dict(original=original + ".jpg", path=path, width=width, height=height, size=len(data), sha256=sha))
        spec["files"].append(dict(source=path, path=path, type="media", sha256=sha))
    validate(spec)
    require(len(content) == 25 and len(report) == 15, "Unexpected candidate object count")
    # Every target is a fixed, verified base path or an ASCII name from LABELS.
    # No ZIP member name is used as a local destination.
    output.mkdir(exist_ok=False)
    sums = []
    for path, data in content.items():
        target = output / "source" / path
        publisher.directory(target.parent)
        publisher.write_exclusive(target, data)
        require(publisher.digest_file(target) == (digest(data), len(data)), "Staged object mismatch")
        sums.append(digest(data) + "  source/" + path)
    publisher.write_exclusive(output / "SHA256SUMS.txt", ("\n".join(sums) + "\n").encode("ascii"))
    review = dict(base_spec_sha256=BASE_SPEC, archive_sha256=ARCHIVE, images=report)
    publisher.write_exclusive(output / "emoji-map.json", (json.dumps(review, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))
    publisher.write_exclusive(output / "spec.json", (json.dumps(spec, indent=2) + "\n").encode("ascii"))
    print("Verified 10 unchanged 4c assemblies and 15 byte-identical JPEGs, total bytes", sum(map(len, content.values())))
    print("Unsigned input", output)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path, required=True)
    parser.add_argument("--base", type=Path, default=ARTIFACTS / "managed-relay-20261213-4c")
    parser.add_argument("--output", type=Path, default=ARTIFACTS / "managed-relay-20261213-4e")
    parser.add_argument("--sequence", type=int, help="Only for a distinct later release")
    parser.add_argument("--generation", help="New ID paired with --sequence")
    prepare(**vars(parser.parse_args()))
