"""Deployment configuration: ``gateway.toml`` with CDK context overrides."""

from __future__ import annotations

import dataclasses
import json
import re
import tomllib
from dataclasses import dataclass, field, fields
from pathlib import Path
from typing import Any

from aws_cdk import App

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CONFIG = ROOT / "gateway.toml"
# OAuth redirect URIs: MCP Inspector, and Claude when the client ID is entered by hand.
DEFAULT_CALLBACK_URLS = ("http://localhost:6274/oauth/callback", "https://claude.ai/api/mcp/auth_callback")
# Claude's metadata documents: claude.ai and the Claude apps, then Claude Code.
CLAUDE_METADATA_URLS = (
    "https://claude.ai/oauth/mcp-oauth-client-metadata",
    "https://claude.ai/oauth/claude-code-client-metadata",
)
_DOMAIN_RE = re.compile(r"^(?=.{1,253}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$")
_WAF_BODY_KB = (16, 32, 48, 64)


@dataclass(frozen=True)
class GatewayConfig:
    domain_name: str
    name_prefix: str = "mcp"
    hosted_zone_id: str = ""
    hosted_zone_name: str = ""
    certificate_arn: str = ""
    security_policy: str = "TLS13_1_2_PFS_PQ_2025_09"
    endpoint_access_mode: str = "STRICT"
    stage_name: str = "v1"
    throttle_rate_limit: int = 20
    throttle_burst_limit: int = 40
    log_retention_days: int = 30
    manage_api_gateway_account_role: bool = True
    cognito_domain_prefix: str = ""
    callback_urls: list[str] = field(default_factory=lambda: list(DEFAULT_CALLBACK_URLS))
    logout_urls: list[str] = field(default_factory=list)
    client_metadata_urls: list[str] = field(default_factory=lambda: list(CLAUDE_METADATA_URLS))
    enable_user_pool_waf: bool = True
    access_token_minutes: int = 15
    id_token_minutes: int = 15
    refresh_token_days: int = 30
    web_adapter_layer_arn: str = (
        "arn:{partition}:lambda:{region}:753240598075:layer:LambdaAdapterLayerArm64:30"
    )
    allowed_origins: list[str] = field(default_factory=list)
    enable_waf: bool = True
    waf_rate_limit_per_5_min: int = 600
    waf_max_body_kb: int = 16
    alarm_email: str = ""
    alarm_latency_p90_ms: int = 5000
    alarm_5xx_per_5_min: int = 5

    def __post_init__(self) -> None:
        if not _DOMAIN_RE.match(self.domain_name):
            raise ValueError(f"domain_name {self.domain_name!r} is not a valid lowercase DNS name")
        zone = bool(self.hosted_zone_id) and bool(self.hosted_zone_name)
        if zone == bool(self.certificate_arn):
            raise ValueError("set either hosted_zone_id + hosted_zone_name or certificate_arn (exactly one)")
        if zone and not (
            self.domain_name == self.hosted_zone_name
            or self.domain_name.endswith("." + self.hosted_zone_name)
        ):
            raise ValueError("domain_name must be inside hosted_zone_name")
        if not re.fullmatch(r"[a-z][a-z0-9-]{0,20}", self.name_prefix):
            raise ValueError("name_prefix must be lowercase kebab-case, at most 21 characters")
        if self.waf_max_body_kb not in _WAF_BODY_KB:
            raise ValueError(f"waf_max_body_kb must be one of {_WAF_BODY_KB}")
        if not self.callback_urls:
            raise ValueError("callback_urls must list at least one OAuth redirect URI")
        if len(self.client_metadata_urls) > 5:
            raise ValueError("client_metadata_urls: a Cognito CIMD policy takes at most 5 URLs")
        for url in self.client_metadata_urls:
            # Cognito also accepts wildcards. Anyone who can publish a page that matches one
            # could then present themselves as a client, so only exact URLs are allowed here.
            if not re.fullmatch(r"https://[a-z0-9.-]+/[^\s*?#]+", url):
                raise ValueError(f"client_metadata_urls: {url!r} must be an exact https URL with a path")
        for minutes in (self.access_token_minutes, self.id_token_minutes):
            if not 5 <= minutes <= 1440:
                raise ValueError("token lifetimes must be between 5 and 1440 minutes")

    @property
    def base_url(self) -> str:
        return f"https://{self.domain_name}"

    def resource_url(self, server: str) -> str:
        """Canonical MCP URL of a server: its resource identifier and token audience."""
        return f"{self.base_url}/{server}/mcp"

    def scope(self, server: str, scope: str = "invoke") -> str:
        return f"{self.resource_url(server)}/{scope}"


def _coerce(value: Any, target: Any) -> Any:
    """Context values arrive as strings from ``-c key=value``; coerce to the field type."""
    if not isinstance(value, str):
        return value
    if target is bool:
        if value.lower() not in {"true", "false"}:
            raise ValueError(f"expected true/false, got {value!r}")
        return value.lower() == "true"
    if target is int:
        return int(value)
    if target == list[str]:
        parsed = json.loads(value) if value.startswith("[") else [v for v in value.split(",") if v]
        return [str(v) for v in parsed]
    return value


def load_config(app: App | None = None, path: Path | None = None) -> GatewayConfig:
    """Read ``gateway.toml`` (or ``-c config=<file>``), then apply context overrides."""
    context = (lambda key: app.node.try_get_context(key)) if app is not None else (lambda key: None)
    config_path = Path(context("config") or path or DEFAULT_CONFIG)
    values: dict[str, Any] = tomllib.loads(config_path.read_text())
    known = {f.name: f for f in fields(GatewayConfig)}
    unknown = set(values) - set(known)
    if unknown:
        raise ValueError(f"unknown keys in {config_path.name}: {sorted(unknown)}")
    hints = {f.name: f.type for f in dataclasses.fields(GatewayConfig)}
    types = {"bool": bool, "int": int, "str": str, "list[str]": list[str]}
    for name in known:
        override = context(name)
        if override is not None:
            values[name] = _coerce(override, types.get(str(hints[name]), str))
    return GatewayConfig(**values)
