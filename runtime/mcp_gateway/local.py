"""``make run SERVER=<name>``: serve one server on loopback with auth off.

Refuses to run inside Lambda. Binds 127.0.0.1 only and accepts only
loopback Host/Origin headers, so the unauthenticated server is not reachable
from the network.
"""

from __future__ import annotations

import argparse
import os
from pathlib import Path

import uvicorn

from mcp_gateway.loader import load_server
from mcp_gateway.settings import AUTH_DISABLED_ENV, LAMBDA_MARKER_ENV


def local_environment(name: str, port: int) -> dict[str, str]:
    return {
        "MCP_SERVER_NAME": name,
        "MCP_RESOURCE_URL": f"http://127.0.0.1:{port}/{name}/mcp",
        "MCP_ALLOWED_HOSTS": "127.0.0.1:*,localhost:*,[::1]:*",
        "MCP_ALLOWED_ORIGINS": "http://127.0.0.1:*,http://localhost:*,http://[::1]:*",
        AUTH_DISABLED_ENV: "1",
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("server_dir", type=Path)
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()
    if os.environ.get(LAMBDA_MARKER_ENV):
        raise SystemExit("mcp_gateway.local must not run inside Lambda")

    name = args.server_dir.resolve().name
    os.environ.update(local_environment(name, args.port))
    app = load_server(args.server_dir / "server.py").asgi_app()
    print(f"Serving {name} (auth disabled) at http://127.0.0.1:{args.port}/{name}/mcp")
    uvicorn.run(app, host="127.0.0.1", port=args.port, log_level="info")


if __name__ == "__main__":
    main()
