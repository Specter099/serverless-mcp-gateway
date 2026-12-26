"""Create ``servers/<name>/`` from ``templates/server``: ``make new-server NAME=<name>``."""

from __future__ import annotations

import argparse
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from mcp_gateway_cdk.servers import validate_name  # noqa: E402

TEMPLATE = ROOT / "templates" / "server"
PLACEHOLDER = "__NAME__"


def create(name: str, servers_dir: Path = ROOT / "servers") -> Path:
    validate_name(name)
    dest = servers_dir / name
    if dest.exists():
        raise FileExistsError(f"{dest} already exists")
    shutil.copytree(TEMPLATE, dest, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    for file in dest.rglob("*"):
        if file.is_file():
            file.write_text(file.read_text().replace(PLACEHOLDER, name))
    return dest


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("name")
    args = parser.parse_args()
    try:
        dest = create(args.name)
    except (ValueError, FileExistsError) as exc:
        raise SystemExit(f"error: {exc}") from exc
    print(f"created {dest.relative_to(ROOT)}; edit server.py, then `make test` and `make synth`")


if __name__ == "__main__":
    main()
