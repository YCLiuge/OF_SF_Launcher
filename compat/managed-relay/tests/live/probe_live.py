"""Explicit anonymous public smoke check, maximum two memory-only clips and 35 seconds."""
import argparse
from pathlib import Path
import re
import subprocess
import tempfile

from test_live import build_native, compile_adapter


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--room", required=True, help="Public numeric Bilibili live room ID")
    args = parser.parse_args()
    if not re.fullmatch(r"[1-9][0-9]{0,11}", args.room):
        parser.error("A numeric room ID is required.")
    with tempfile.TemporaryDirectory(prefix="live-probe-") as scratch:
        work = Path(scratch)
        build_native(work)
        try:
            compile_adapter(work, "LiveProbe", [args.room])
        except subprocess.CalledProcessError as error:
            raise SystemExit(error.returncode)
