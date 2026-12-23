"""Runtime settings for one MCP server function, read from the environment.

The CDK stack sets every ``MCP_*`` variable below on each function. Local
runs (``make run``) build settings with ``GatewaySettings.local``.
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass, field
from urllib.parse import urlparse

logger = logging.getLogger(__name__)

AUTH_DISABLED_ENV = "MCP_AUTH_DISABLED"
LAMBDA_MARKER_ENV = "AWS_LAMBDA_FUNCTION_NAME"
DEFAULT_MAX_BODY_BYTES = 1024 * 1024


def _csv(value: str | None) -> list[str]:
    return [item.strip() for item in (value or "").split(",") if item.strip()]


def auth_disabled_requested(environ: dict[str, str] | os._Environ[str] | None = None) -> bool:
    """Whether the local-development switch to turn auth off should be honored.

    The switch is refused whenever the process runs inside Lambda
    (``AWS_LAMBDA_FUNCTION_NAME`` is set), so a stray environment variable can
    never open a deployed server.
    """
    env = os.environ if environ is None else environ
    requested = env.get(AUTH_DISABLED_ENV, "").strip().lower() in {"1", "true", "yes"}
    if requested and env.get(LAMBDA_MARKER_ENV):
        logger.warning("%s is set inside Lambda; ignoring it and keeping auth on", AUTH_DISABLED_ENV)
        return False
    return requested


@dataclass(frozen=True)
class GatewaySettings:
    """Everything the runtime needs to serve one MCP server."""

    server_name: str
    resource_url: str
    """Canonical server URL, ``https://{domain}/{name}/mcp``; also the token audience."""
    issuer: str | None
    """Cognito issuer, ``https://cognito-idp.{region}.amazonaws.com/{pool-id}``."""
    required_scope: str | None = None
    allowed_groups: list[str] = field(default_factory=list)
    """Cognito groups that may use this server. Empty means every user in the pool."""
    allowed_hosts: list[str] = field(default_factory=list)
    allowed_origins: list[str] = field(default_factory=list)
    allowed_parameters: list[str] = field(default_factory=list)
    auth_disabled: bool = False
    max_body_bytes: int = DEFAULT_MAX_BODY_BYTES
    tools_list_ttl_ms: int = 0

    def __post_init__(self) -> None:
        if not self.auth_disabled and not self.issuer:
            raise ValueError("MCP_ISSUER is required unless auth is disabled for local development")

    @property
    def scope(self) -> str:
        return self.required_scope or f"{self.resource_url}/invoke"

    @property
    def http_path(self) -> str:
        """Path the app serves MCP on. API Gateway forwards ``/{name}/mcp`` unchanged."""
        return urlparse(self.resource_url).path or "/mcp"

    @classmethod
    def from_env(cls, environ: dict[str, str] | None = None) -> GatewaySettings:
        env = dict(os.environ if environ is None else environ)
        resource_url = env["MCP_RESOURCE_URL"]
        hosts = _csv(env.get("MCP_ALLOWED_HOSTS")) or [urlparse(resource_url).netloc]
        return cls(
            server_name=env["MCP_SERVER_NAME"],
            resource_url=resource_url,
            issuer=env.get("MCP_ISSUER") or None,
            required_scope=env.get("MCP_REQUIRED_SCOPE") or None,
            allowed_groups=_csv(env.get("MCP_ALLOWED_GROUPS")),
            allowed_hosts=hosts,
            allowed_origins=_csv(env.get("MCP_ALLOWED_ORIGINS")),
            allowed_parameters=_csv(env.get("MCP_ALLOWED_PARAMETERS")),
            auth_disabled=auth_disabled_requested(env),
            max_body_bytes=int(env.get("MCP_MAX_BODY_BYTES") or DEFAULT_MAX_BODY_BYTES),
            tools_list_ttl_ms=int(env.get("MCP_TOOLS_LIST_TTL_MS") or 0),
        )
