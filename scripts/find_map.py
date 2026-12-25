"""Look for the exact replay chart in local map directories (.osu, .osz or lazer files)."""

import argparse
import os
import re
import zipfile
from pathlib import Path

from analyze import MB, map_bytes, replay


def charts(roots):
    for d in roots:
        if d.is_file():
            yield d
        elif d.is_dir():
            for root, _, names in os.walk(d, followlinks=False):
                for name in names:
                    if name.lower().endswith((".osu", ".osz")) or re.fullmatch(
                        "[0-9a-fA-F]{64}", name
                    ):
                        yield Path(root) / name


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("input", type=Path)
    ap.add_argument(
        "roots", type=Path, nargs="+", help="Only search specified beatmap files and/or directories"
    )
    ap.add_argument("--save", type=Path, help="Write a new .osu containing the matched bytes")
    args = ap.parse_args()
    digest = replay(args.input, True, [])[0]
    skipped = 0
    for f in charts(args.roots):
        if f.is_symlink() or not f.is_file():
            continue
        try:
            if f.suffix.lower() != ".osz":
                if f.stat().st_size > 12 * MB:
                    continue
                with f.open("rb") as handle:
                    if b"osu file format" not in handle.read(256):
                        continue
            b = map_bytes(f, digest)
        except (ValueError, OSError, zipfile.BadZipFile, RuntimeError, EOFError):
            skipped += 1
            continue
        if args.save:
            with args.save.open("xb") as g:
                g.write(b)
        print(digest, f)
        return
    raise SystemExit(
        f"No verified local match for {digest}. Skipped {skipped} unreadable or nonmatching candidates."
    )


if __name__ == "__main__":
    main()
