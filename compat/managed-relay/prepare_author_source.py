"""Extract only reviewed source files from the author's fixed GitHub archive."""
import argparse
from hashlib import sha1, sha256
import json
from pathlib import Path
import re
import zipfile

REVISION = "60484ca3c1ec18965872f148e1cd2942112c7640"
DEFAULT = Path(__file__).resolve().parents[2] / "artifacts/managed-inputs/author-60484ca"
MODULES = ("ArcadeModule", "BilibiliScreenModule", "ChatGuardModule", "ChineseChessModule",
           "DrawGuessModule", "EmojiModule", "GameOptimizerModule", "HomeEditorModule",
           "LocalHomeModule", "MapHotUpdateModule", "MemorialPlacementModule", "OfContractsModule")
ROOTS = (*MODULES, "Logic", "mod", "服务器", "tools")


def selected(entries):
    result = {}
    for entry in entries:
        path = entry["path"]
        if entry["type"] != "blob" or not path.endswith((".cs", ".csproj", ".md")):
            continue
        parts = path.split("/")
        if len(parts) > 1 and parts[0] not in ROOTS:
            continue
        if any(not re.fullmatch(r"[\w .()\-]+", name) or name in (".", "..") for name in parts):
            raise ValueError("Unsupported source path: " + path)
        result[path] = entry["sha"]
    return result


def prepare(archive, tree, output):
    data = json.loads(tree.read_bytes())
    if data["sha"] != REVISION or data["truncated"]:
        raise ValueError("Expected the complete author's tree for " + REVISION)
    entries = selected(data["tree"])
    fingerprint = sha256(json.dumps(entries, sort_keys=True).encode()).hexdigest()
    if fingerprint != "18cd3291b5b9a28f9a5c968ac4e10c358a92178450584a9f6d7d2050a35fd751":
        raise ValueError("Unknown source set: " + fingerprint)
    with zipfile.ZipFile(archive) as package:
        content = {}
        for path, digest in entries.items():
            item = package.getinfo("OverField-Mod-" + REVISION + "/" + path)
            if item.file_size > 2 * 1024 * 1024:
                raise ValueError("Oversized source: " + path)
            blob = package.read(item)
            if sha1(f"blob {len(blob)}\0".encode() + blob).hexdigest() != digest:
                raise ValueError("Author source mismatch: " + path)
            content[path] = blob
        output.mkdir(exist_ok=False, parents=True)
        for path, blob in content.items():
            target = output / path
            target.parent.mkdir(exist_ok=True, parents=True)
            with target.open("xb") as stream:
                stream.write(blob)
    print("Verified", len(entries), "source files", REVISION, output)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--archive", type=Path, required=True)
    cli.add_argument("--tree", type=Path, required=True)
    cli.add_argument("--output", type=Path, default=DEFAULT)
    prepare(**vars(cli.parse_args()))
