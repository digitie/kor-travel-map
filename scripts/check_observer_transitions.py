"""Verify the standalone Map freeze script against the pinned Common checkout."""

import sys
from pathlib import Path

START = b"# BEGIN common dagster_quiesce observer transitions"
END = b"# END common dagster_quiesce observer transitions"


def transitions(path: Path) -> bytes:
    body = path.read_bytes()
    if body.count(START) != 1 or body.count(END) != 1 or body.index(START) >= body.index(END):
        raise SystemExit(f"Missing or ambiguous observer transition block in {path.name}")
    return body[body.index(START) : body.index(END) + len(END)]


if __name__ == "__main__":
    common = Path(sys.argv[1]) / "tools" / "dagster_quiesce.py"
    local = Path(__file__).parent / "n150" / "dagster-freeze.py"
    if transitions(common) != transitions(local):
        raise SystemExit("Map observer transitions differ from the pinned Common source")
