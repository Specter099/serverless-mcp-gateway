"""Server discovery: every ``servers/<name>/server.toml`` is one MCP server."""

from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from mcp_gateway_cdk.config import ROOT

SERVERS_DIR = ROOT / "servers"
NAME_RE = re.compile(r"^[a-z][a-z0-9]*(-[a-z0-9]+)*$")
MAX_NAME_LENGTH = 32
SCOPE_RE = re.compile(r"^[a-z][a-z0-9_.-]{0,63}$")
PARAM_RE = re.compile(r"^/[A-Za-z0-9_.\-/]{1,1010}$")
# Also keeps commas out: the names travel in one comma-separated variable.
GROUP_RE = re.compile(r"^[A-Za-z0-9_.-]{1,128}$")
RESERVED_NAMES = {"well-known", "healthz", "mcp"}
# Environment keys the framework sets; a server may not override them.
RESERVED_ENV_PREFIXES = ("MCP_", "AWS_", "LAMBDA_", "POWERTOOLS_", "_")
# Values that look like secrets must come from SSM parameters instead.
SECRET_ENV_RE = re.compile(r"(SECRET|PASSWORD|PASSWD|TOKEN|PRIVATE|CREDENTIAL|API_?KEY)", re.I)
ALLOWED_KEYS = {
    "name",
    "description",
    "memory_mb",
    "timeout_seconds",
    "reserved_concurrency",
    "scopes",
    "allowed_groups",
    "parameters",
    "environment",
}


def validate_name(name: str) -> str:
    if not NAME_RE.match(name) or len(name) > MAX_NAME_LENGTH:
        raise ValueError(
            f"server name {name!r} must be lowercase kebab-case (a-z, 0-9, single hyphens), "
            f"start with a letter, and be at most {MAX_NAME_LENGTH} characters"
        )
    if name in RESERVED_NAMES:
        raise ValueError(f"server name {name!r} is reserved")
    return name


@dataclass(frozen=True)
class ServerSpec:
    name: str
    path: Path
    description: str = ""
    memory_mb: int = 512
    timeout_seconds: int = 25
    reserved_concurrency: int | None = None
    scopes: tuple[str, ...] = ()
    allowed_groups: tuple[str, ...] = ()
    parameters: tuple[str, ...] = ()
    environment: dict[str, str] = field(default_factory=dict, hash=False)

    @property
    def infra_hook(self) -> Path | None:
        hook = self.path / "infra.py"
        return hook if hook.is_file() else None


def load_server(folder: Path) -> ServerSpec:
    manifest = folder / "server.toml"
    data = tomllib.loads(manifest.read_text())
    where = f"servers/{folder.name}/server.toml"
    unknown = set(data) - ALLOWED_KEYS
    if unknown:
        raise ValueError(f"{where}: unknown keys {sorted(unknown)}")
    name = validate_name(str(data.get("name", "")))
    if name != folder.name:
        raise ValueError(f"{where}: name {name!r} must equal the folder name {folder.name!r}")
    if not (folder / "server.py").is_file():
        raise ValueError(f"{where}: missing server.py")

    memory = int(data.get("memory_mb", 512))
    timeout = int(data.get("timeout_seconds", 25))
    if not 128 <= memory <= 10240:
        raise ValueError(f"{where}: memory_mb must be 128-10240")
    if not 1 <= timeout <= 29:
        # API Gateway REST integrations time out at 29 s by default.
        raise ValueError(f"{where}: timeout_seconds must be 1-29 (API Gateway integration limit)")
    reserved = data.get("reserved_concurrency")
    if reserved is not None and int(reserved) < 1:
        raise ValueError(f"{where}: reserved_concurrency must be >= 1")

    scopes = tuple(str(s) for s in data.get("scopes", []))
    for scope in scopes:
        if not SCOPE_RE.match(scope) or scope == "invoke":
            raise ValueError(f"{where}: invalid or reserved scope {scope!r}")
    allowed_groups = data.get("allowed_groups")
    if allowed_groups is not None and (not isinstance(allowed_groups, list) or not allowed_groups):
        raise ValueError(f"{where}: allowed_groups must list at least one group; omit it to allow every user")
    allowed_groups = tuple(str(g) for g in allowed_groups or ())
    for group in allowed_groups:
        if not GROUP_RE.match(group):
            raise ValueError(f"{where}: invalid group name {group!r}")
    parameters = tuple(str(p) for p in data.get("parameters", []))
    for param in parameters:
        if not PARAM_RE.match(param):
            raise ValueError(f"{where}: parameter {param!r} must be a full name starting with '/'")

    environment = {str(k): str(v) for k, v in dict(data.get("environment", {})).items()}
    for key in environment:
        if key.upper().startswith(RESERVED_ENV_PREFIXES):
            raise ValueError(f"{where}: environment key {key!r} is reserved")
        if SECRET_ENV_RE.search(key):
            raise ValueError(
                f"{where}: environment key {key!r} looks like a secret; "
                "store it in SSM Parameter Store and list it under `parameters`"
            )

    return ServerSpec(
        name=name,
        path=folder,
        description=str(data.get("description", "")),
        memory_mb=memory,
        timeout_seconds=timeout,
        reserved_concurrency=int(reserved) if reserved is not None else None,
        scopes=scopes,
        allowed_groups=allowed_groups,
        parameters=parameters,
        environment=environment,
    )


def discover(servers_dir: Path = SERVERS_DIR) -> list[ServerSpec]:
    """All servers, sorted by name. Folders starting with ``_`` or ``.`` are ignored."""
    specs = [
        load_server(manifest.parent)
        for manifest in sorted(servers_dir.glob("*/server.toml"))
        if not manifest.parent.name.startswith(("_", "."))
    ]
    if not specs:
        raise ValueError(f"no servers found under {servers_dir}")
    return specs
