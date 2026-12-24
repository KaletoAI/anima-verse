#!/usr/bin/env python3
"""Create a variant: a second world that follows the build export of a base world.

Usage: ./.venv/bin/python scripts/create_variant.py --base <dir> --target <dir> --name <text> [--port 8001] [--instance <dir>]

  --base    storage folder of the base; it needs a build export (Game-Admin -> Setup -> Build export). Its server may run: only the export is read.
  --target  storage folder of the new world, missing or empty. Both paths are absolute.
  --name    what Game-Admin calls the variant.
  --port    of its server, for the printed commands. Nothing is started, and the copy of the instance folder is left to you.
  --instance  the instance folder of this installation, which the printed commands copy. Without it: INSTANCE_DIR, else instance/ of the program.

Exit code: 0 done, 1 failed, 2 refused. Nothing is left behind by 1 and 2. How it works: app/core/variant_create.py.
"""
import argparse
import os
import signal
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def main() -> int:
    parser = argparse.ArgumentParser(description="Create a variant from the build export of a base world.")
    for name, text in (("base", "storage folder of the base"), ("target", "storage folder of the new world"), ("name", "name of the variant")):
        parser.add_argument(f"--{name}", required=True, help=text)
    parser.add_argument("--port", type=int, default=8001, help="port of its server (default: 8001)")
    parser.add_argument("--instance", type=Path, help="instance folder the printed commands copy (default: INSTANCE_DIR, else instance/ of the program)")
    args = parser.parse_args()
    if args.instance:
        os.environ["INSTANCE_DIR"] = str(args.instance.resolve())
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(1))       # so that what is half done is removed
    from app.core.build_names import Refusal
    from app.core.variant_create import create
    try:
        made = create(args.base, args.target, args.name, args.port)
    except Refusal as e:
        print(f"Refused: {e}", file=sys.stderr)
        return 2
    except Exception as e:  # noqa: BLE001 — the exit code says it, the text says what
        print(f"Failed: {type(e).__name__}: {e}", file=sys.stderr)
        return 1
    print(f"Created {made['path']}: {made['files']} files, {made['bytes'] / 1e6:.1f} MB, {made['seconds']} s\n\nTo start it:\n")
    print("\n".join(f"  {command}" for command in made["commands"]))
    print("\nNotes:\n" + "\n".join(f"  - {note}" for note in made["notes"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
