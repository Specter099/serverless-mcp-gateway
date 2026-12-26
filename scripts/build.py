"""Build this repo's Lambda assets into ``build/``. The work is in ``mcp_gateway_cdk.build``."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from mcp_gateway_cdk.build import main  # noqa: E402

if __name__ == "__main__":
    main()
