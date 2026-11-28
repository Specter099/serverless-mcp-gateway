"""Raw HTTP helpers for driving the real ASGI app in-process (no MCP client library)."""

from __future__ import annotations

from typing import Any

MODERN = "2026-07-28"
LEGACY = "2025-06-18"
META = {
    "io.modelcontextprotocol/protocolVersion": MODERN,
    "io.modelcontextprotocol/clientCapabilities": {},
    "io.modelcontextprotocol/clientInfo": {"name": "pytest", "version": "1.0"},
}
ACCEPT = "application/json, text/event-stream"


def modern(
    client,
    path: str,
    method: str,
    params: dict[str, Any] | None = None,
    *,
    token: str | None = None,
    name: str | None = None,
    request_id: int = 1,
    extra_headers: dict[str, str] | None = None,
):
    """POST one 2026-07-28 request: per-request ``_meta`` envelope plus Mcp-* routing headers."""
    body_params = dict(params or {})
    body_params["_meta"] = META
    headers = {
        "accept": ACCEPT,
        "content-type": "application/json",
        "mcp-protocol-version": MODERN,
        "mcp-method": method,
    }
    if name is not None:
        headers["mcp-name"] = name
    if token is not None:
        headers["authorization"] = f"Bearer {token}"
    headers.update(extra_headers or {})
    return client.post(
        path,
        json={"jsonrpc": "2.0", "id": request_id, "method": method, "params": body_params},
        headers=headers,
    )


def legacy(
    client,
    path: str,
    method: str,
    params: dict[str, Any] | None = None,
    *,
    token: str | None = None,
    request_id: int = 1,
    version_header: bool = True,
):
    """POST one handshake-era (2025-06-18) JSON-RPC message."""
    headers = {"accept": ACCEPT, "content-type": "application/json"}
    if version_header:
        headers["mcp-protocol-version"] = LEGACY
    if token is not None:
        headers["authorization"] = f"Bearer {token}"
    body: dict[str, Any] = {"jsonrpc": "2.0", "method": method, "params": params or {}}
    if request_id is not None:
        body["id"] = request_id
    return client.post(path, json=body, headers=headers)
