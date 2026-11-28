"""One structured audit event per tool call, emitted from SDK middleware.

The event identifies who called what and how it ended. It carries a SHA-256
digest of the canonicalized arguments, never the arguments themselves, and
never the bearer token.
"""

from __future__ import annotations

import hashlib
import json
import time
from collections.abc import Callable, Mapping
from typing import Any

from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.auth.middleware.bearer_auth import AuthenticatedUser

AuditSink = Callable[[dict[str, Any]], None]


def canonical_digest(arguments: Any) -> str:
    """SHA-256 over canonical JSON (sorted keys, no whitespace, UTF-8)."""
    canonical = json.dumps(
        arguments if arguments is not None else {},
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        default=str,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _json_header(headers: Mapping[str, str], name: str) -> dict[str, Any]:
    raw = headers.get(name)
    if not raw:
        return {}
    try:
        value = json.loads(raw)
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


def _identity(request: Any) -> tuple[str | None, str | None]:
    user = getattr(request, "scope", {}).get("user") if request is not None else None
    token = user.access_token if isinstance(user, AuthenticatedUser) else get_access_token()
    if token is None:
        return None, None
    return token.subject, token.client_id


def _result_is_error(result: Any) -> bool:
    if isinstance(result, Mapping):
        return bool(result.get("isError"))
    return bool(getattr(result, "is_error", False))


def powertools_sink(service: str) -> AuditSink:
    """Default sink: one JSON line through the Powertools logger."""
    from aws_lambda_powertools import Logger

    audit_logger = Logger(service=service)

    def emit(event: dict[str, Any]) -> None:
        audit_logger.info("tool_call", audit=event)

    return emit


class AuditMiddleware:
    """``ServerMiddleware``: wraps every inbound message, records ``tools/call`` only."""

    def __init__(self, server_name: str, sink: AuditSink | None = None) -> None:
        self.server_name = server_name
        self._sink = sink

    @property
    def sink(self) -> AuditSink:
        if self._sink is None:
            self._sink = powertools_sink(self.server_name)
        return self._sink

    async def __call__(self, ctx: Any, call_next: Callable[[Any], Any]) -> Any:
        if ctx.method != "tools/call" or ctx.request_id is None:
            return await call_next(ctx)

        params = ctx.params or {}
        request = ctx.request
        headers: Mapping[str, str] = getattr(request, "headers", None) or {}
        lambda_ctx = _json_header(headers, "x-amzn-lambda-context")
        api_ctx = _json_header(headers, "x-amzn-request-context")
        subject, client_id = _identity(request)

        started = time.perf_counter()
        outcome = "error"
        try:
            result = await call_next(ctx)
            outcome = "tool_error" if _result_is_error(result) else "success"
            return result
        except BaseException:
            outcome = "error"
            raise
        finally:
            self.sink(
                {
                    "event": "mcp.tool_call",
                    "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                    "request_id": lambda_ctx.get("request_id"),
                    "api_request_id": api_ctx.get("requestId"),
                    "jsonrpc_id": ctx.request_id,
                    "trace_id": lambda_ctx.get("xray_trace_id") or headers.get("x-amzn-trace-id"),
                    "sub": subject,
                    "client_id": client_id,
                    "server": self.server_name,
                    "tool": params.get("name") if isinstance(params, Mapping) else None,
                    "arguments_sha256": canonical_digest(
                        params.get("arguments") if isinstance(params, Mapping) else None
                    ),
                    "outcome": outcome,
                    "duration_ms": round((time.perf_counter() - started) * 1000, 3),
                    "protocol_version": ctx.protocol_version,
                }
            )
