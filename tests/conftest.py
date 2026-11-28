import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
for p in (
    ROOT,
    ROOT / "lambda" / "shared" / "python",
    ROOT / "servers" / "example_server",
):
    sys.path.insert(0, str(p))
