"""``create_server``: the one way servers in this repo build their MCP app.

It applies the framework's fixed choices so individual servers cannot drift:
stateless HTTP with JSON responses, the Cognito token verifier with audience
and scope enforcement, audit middleware, Host/Origin validation, cache hints
and a deterministic (name-sorted) tool listing.
"""

from __future__ import annotations

import os
from typing import Any

from mcp.server.auth.settings import AuthSettings
from mcp.server.caching import CacheHint
from mcp.server.mcpserver import MCPServer
from mcp.server.transport_security import TransportSecuritySettings
from mcp_types import Tool as MCPTool
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse

from mcp_gateway.audit import AuditMiddleware, AuditSink
from mcp_gateway.auth import CognitoTokenVerifier, SigningKeySource
from mcp_gateway.settings import LAMBDA_MARKER_ENV, GatewaySettings

HEALTH_PATH = "/healthz"
"""Lambda Web Adapter readiness check path. API Gateway never routes here."""


class GatewayServer(MCPServer):
    """``MCPServer`` plus the settings it was built with and a deterministic tool list."""

    gateway_settings: GatewaySettings

    async def list_tools(self) -> list[MCPTool]:
        return sorted(await super().list_tools(), key=lambda tool: tool.name)

    def asgi_app(self) -> Starlette:
        """The Starlette app the Lambda Web Adapter (or ``make run``) serves."""
        settings = self.gateway_settings
        return self.streamable_http_app(
            streamable_http_path=settings.http_path,
            json_response=True,
            stateless_http=True,
            max_request_body_size=settings.max_body_bytes,
            transport_security=TransportSecuritySettings(
                enable_dns_rebinding_protection=True,
                allowed_hosts=list(settings.allowed_hosts),
                allowed_origins=list(settings.allowed_origins),
            ),
        )


def create_server(
    name: str,
    *,
    description: str | None = None,
    instructions: str | None = None,
    version: str = "",
    settings: GatewaySettings | None = None,
    key_source: SigningKeySource | None = None,
    audit_sink: AuditSink | None = None,
    **mcp_kwargs: Any,
) -> GatewayServer:
    """Build a ``GatewayServer`` named ``name``.

    ``settings`` defaults to ``GatewaySettings.from_env()``; ``key_source`` and
    ``audit_sink`` exist for tests. Extra keyword arguments go to ``MCPServer``
    (for example ``lifespan``), except the ones this function owns.
    """
    owned = {"auth", "token_verifier", "auth_server_provider", "middleware", "cache_hints"}
    if clash := owned & mcp_kwargs.keys():
        raise TypeError(f"create_server manages {sorted(clash)}; do not pass them")

    settings = settings or GatewaySettings.from_env()
    if settings.server_name != name:
        raise ValueError(f"server name {name!r} does not match MCP_SERVER_NAME {settings.server_name!r}")
    if settings.auth_disabled and os.environ.get(LAMBDA_MARKER_ENV):
        raise RuntimeError("refusing to start without auth inside Lambda")

    auth_kwargs: dict[str, Any] = {}
    if not settings.auth_disabled:
        if not settings.issuer:  # also enforced by GatewaySettings
            raise ValueError("an issuer is required when auth is enabled")
        auth_kwargs = {
            "token_verifier": CognitoTokenVerifier(
                issuer=settings.issuer,
                resource_url=settings.resource_url,
                allowed_groups=settings.allowed_groups,
                key_source=key_source,
            ),
            "auth": AuthSettings(
                issuer_url=settings.issuer,
                resource_server_url=settings.resource_url,
                required_scopes=[settings.scope],
                validate_token_resource=True,
            ),
        }

    hint = CacheHint(ttl_ms=settings.tools_list_ttl_ms, scope="private")
    server = GatewayServer(
        name,
        description=description,
        instructions=instructions,
        version=version,
        middleware=[AuditMiddleware(name, sink=audit_sink)],
        cache_hints={"tools/list": hint, "server/discover": hint},
        **auth_kwargs,
        **mcp_kwargs,
    )
    server.gateway_settings = settings

    @server.custom_route(HEALTH_PATH, methods=["GET"], include_in_schema=False)
    async def _health(_: Request) -> JSONResponse:
        return JSONResponse({"status": "ok"})

    return server
