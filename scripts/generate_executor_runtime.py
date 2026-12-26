"""Package local transport helpers so a standalone executor can dispatch and reply."""

import argparse
from pathlib import Path

SKILLS = Path(__file__).resolve().parents[1] / "skills"
SOURCE = SKILLS / "agent-messaging/scripts"
OUTPUT = SKILLS / "agent-executors/scripts"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    # A Stop hook uses skills_dir/scripts for the return trip, including Codex.
    files = {p.name: p for p in SOURCE.glob("*.mjs")}
    if not {"send-pane.mjs", "steer-codex.mjs", "pane-registry.mjs", "send-wezterm.mjs"} <= files.keys():
        parser.error("missing messaging transports")
    stale = {p.name for p in OUTPUT.glob("*.mjs")} - files.keys() - {"spawn-executor.mjs"}
    if stale:
        parser.error(f"unexpected executor modules: {sorted(stale)}")
    for name, src in sorted(files.items()):
        dest = OUTPUT / name
        if dest.is_symlink() or src.is_symlink():
            parser.error(f"expected a regular module: {name}")
        data = src.read_bytes()
        if dest.is_file() and dest.read_bytes() == data:
            continue
        if args.check:
            parser.error(f"{name} differs. Run python scripts/generate_executor_runtime.py")
        dest.write_bytes(data)


if __name__ == "__main__":
    main()
