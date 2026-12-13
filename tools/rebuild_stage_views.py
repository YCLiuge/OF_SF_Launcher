"""Rebuild the PC resource directory for an unpacked kit, leaving the source intact."""
from argparse import ArgumentParser
import hashlib
import json
from pathlib import Path

if __package__:
    from .package_portable import resource_views
else:
    from package_portable import resource_views


def rebuild(portable, sources, output):
    portable = portable.resolve(strict=True)
    output = output.resolve()
    if output.exists() or output.is_relative_to(portable):
        raise ValueError("Choose a new destination outside the original portable kit")
    root = "stock-client/resources/"
    old = json.loads((portable / root / "index.json").read_bytes())
    scene = (portable / "OverField-Server/resources/data/Scene.json").read_bytes()
    payload = resource_views(sources, scene)
    current = json.loads(payload[root + "index.json"])
    # Every prior overlay must be reproducible byte-for-byte. Extra editions
    # are allowed only with a real paired source manifest and recipe.
    for view in old["views"]:
        match = next((v for v in current["views"] if v["version"] == view["version"]), None)
        if not match or any(match[k] != view[k] for k in view if k != "stage_sha256"):
            raise ValueError(f"Missing or inconsistent original view {view['version']}")
        for name in view["files"]:
            key = root + view["version"] + "/" + name
            if payload[key] != (portable / key).read_bytes():
                raise ValueError(f"Original resource differs: {name}")
    for name, data in payload.items():
        path = output / name.removeprefix(root)
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("xb") as stream:
            stream.write(data)
    print("index SHA256", hashlib.sha256(payload[root + "index.json"]).hexdigest())
    for view in current["views"]:
        print(view["build"], view["patch"], view["version"], view["stage_sha256"])


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--portable", type=Path, required=True)
    parser.add_argument("--view", type=Path, nargs=2, action="append", required=True,
                        metavar=("RECIPE_INDEX", "ORIGINAL_MANIFEST"))
    parser.add_argument("--output", type=Path, required=True, help="New stock-client/resources directory")
    args = parser.parse_args()
    rebuild(args.portable, args.view, args.output)
