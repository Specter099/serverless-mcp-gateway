"""Central registry of MCP servers deployed behind the shared gateway.

To add a server: create a folder under ``servers/``, add a ``ServerSpec`` here,
and deploy. The auth stack gets a new Cognito scope and the servers stack gets
a new Lambda + route automatically. See docs/adding-a-server.md.
"""

from dataclasses import dataclass, field

# Cognito resource server identifier. Full scopes look like "mcp/<name>.invoke".
RESOURCE_SERVER_ID = "mcp"


@dataclass(frozen=True)
class ServerSpec:
    name: str  # URL path prefix (/<name>/mcp) and scope name; lowercase, kebab-case
    code_path: str  # directory containing the Lambda handler
    handler: str = "handler.handler"
    description: str = ""
    memory_mb: int = 256
    timeout_seconds: int = 30
    environment: dict = field(default_factory=dict, hash=False)

    @property
    def scope_name(self) -> str:
        return f"{self.name}.invoke"

    @property
    def full_scope(self) -> str:
        return f"{RESOURCE_SERVER_ID}/{self.scope_name}"


SERVERS = [
    ServerSpec(
        name="example",
        code_path="servers/example_server",
        description="Example MCP server exposing echo and add tools",
    ),
]
