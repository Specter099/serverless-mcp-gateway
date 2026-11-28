"""Lambda entrypoint: ``run.sh`` execs ``python -m mcp_gateway.serve``.

The Lambda Web Adapter (``AWS_LAMBDA_EXEC_WRAPPER=/opt/bootstrap``) starts
this process, waits for ``GET /healthz`` on ``AWS_LWA_PORT`` and then
forwards each API Gateway event to it as an HTTP request.
"""

from __future__ import annotations

import os
from pathlib import Path

import uvicorn

from mcp_gateway.loader import load_server


def main() -> None:
    root = Path(os.environ.get("LAMBDA_TASK_ROOT", "."))
    app = load_server(root / "server.py").asgi_app()
    uvicorn.run(
        app,
        host="127.0.0.1",
        port=int(os.environ.get("AWS_LWA_PORT", "8080")),
        access_log=False,
        log_level="warning",
        lifespan="on",
    )


if __name__ == "__main__":
    main()
