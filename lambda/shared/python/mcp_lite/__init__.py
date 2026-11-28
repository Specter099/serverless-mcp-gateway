"""mcp_lite: a tiny, stateless MCP server for AWS Lambda (HTTP API payload v2).

Implements the subset of the MCP streamable-HTTP transport that works without
server-side sessions: ``initialize``, ``ping``, ``tools/list`` and
``tools/call`` over plain JSON responses. No SSE streams, no resumability.
Authentication is handled by API Gateway before this code runs.

Usage::

    server = McpServer("my-server", "1.0.0")

    @server.tool("echo", "Echo text back", {"type": "object",
                  "properties": {"text": {"type": "string"}}, "required": ["text"]})
    def echo(arguments):
        return arguments["text"]

    handler = server.handler
"""

import base64
import json
from collections.abc import Callable
from typing import Any

PROTOCOL_VERSION = "2025-06-18"

_PARSE_ERROR = -32700
_INVALID_REQUEST = -32600
_METHOD_NOT_FOUND = -32601
_INVALID_PARAMS = -32602


def _response(status: int, body: Any = None, headers: dict | None = None) -> dict:
    out_headers = {"content-type": "application/json"}
    out_headers.update(headers or {})
    return {
        "statusCode": status,
        "headers": out_headers,
        "body": "" if body is None else json.dumps(body),
    }


def _error(request_id: Any, code: int, message: str) -> dict:
    return {
        "jsonrpc": "2.0",
        "id": request_id,
        "error": {"code": code, "message": message},
    }


class McpServer:
    def __init__(self, name: str, version: str = "0.1.0") -> None:
        self.name = name
        self.version = version
        self._tools: dict[str, tuple[dict, Callable[[dict], Any]]] = {}

    def tool(
        self, name: str, description: str, input_schema: dict
    ) -> Callable[[Callable[[dict], Any]], Callable[[dict], Any]]:
        def register(fn: Callable[[dict], Any]) -> Callable[[dict], Any]:
            self._tools[name] = (
                {"name": name, "description": description, "inputSchema": input_schema},
                fn,
            )
            return fn

        return register

    # -- Lambda entry point -------------------------------------------------
    def handler(self, event: dict, context: Any = None) -> dict:
        method = event.get("requestContext", {}).get("http", {}).get("method", "POST")
        if method != "POST":
            # Stateless server: no SSE stream (GET) and no sessions (DELETE).
            return _response(405, headers={"allow": "POST"})

        raw = event.get("body") or ""
        if event.get("isBase64Encoded"):
            raw = base64.b64decode(raw).decode("utf-8")
        try:
            message = json.loads(raw)
        except json.JSONDecodeError:
            return _response(400, _error(None, _PARSE_ERROR, "Parse error"))
        if not isinstance(message, dict) or message.get("jsonrpc") != "2.0":
            return _response(400, _error(None, _INVALID_REQUEST, "Invalid request"))

        request_id = message.get("id")
        if "method" not in message:
            return _response(202)  # a client response; nothing to do
        if "id" not in message:
            return _response(202)  # notification (e.g. notifications/initialized)

        result = self._dispatch(message["method"], message.get("params") or {})
        if isinstance(result, tuple):  # (code, message) error
            return _response(200, _error(request_id, *result))
        return _response(200, {"jsonrpc": "2.0", "id": request_id, "result": result})

    # -- Method dispatch ----------------------------------------------------
    def _dispatch(self, method: str, params: dict) -> Any:
        if method == "initialize":
            return {
                "protocolVersion": PROTOCOL_VERSION,
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": self.name, "version": self.version},
            }
        if method == "ping":
            return {}
        if method == "tools/list":
            return {"tools": [spec for spec, _ in self._tools.values()]}
        if method == "tools/call":
            name = params.get("name")
            if name not in self._tools:
                return (_INVALID_PARAMS, f"Unknown tool: {name}")
            _, fn = self._tools[name]
            try:
                output = fn(params.get("arguments") or {})
            except Exception as exc:  # tool failures are results, not protocol errors
                return {
                    "content": [{"type": "text", "text": f"Tool error: {exc}"}],
                    "isError": True,
                }
            text = output if isinstance(output, str) else json.dumps(output)
            return {"content": [{"type": "text", "text": text}], "isError": False}
        return (_METHOD_NOT_FOUND, f"Method not found: {method}")
