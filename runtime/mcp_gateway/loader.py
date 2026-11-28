"""Load a server's ``server.py`` by path and return its ``GatewayServer``."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

from mcp_gateway.server import GatewayServer


def load_server(server_py: Path, module_name: str = "mcp_server_module") -> GatewayServer:
    """Import ``server_py`` and return its ``mcp`` attribute (the server contract)."""
    spec = importlib.util.spec_from_file_location(module_name, server_py)
    if spec is None or spec.loader is None:
        raise ImportError(f"cannot import {server_py}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    spec.loader.exec_module(module)
    server = getattr(module, "mcp", None)
    if not isinstance(server, GatewayServer):
        raise TypeError(f"{server_py} must define `mcp = create_server(...)`")
    return server
