"""Framework runtime for MCP servers hosted behind the serverless MCP gateway."""

from mcp_gateway.auth import CognitoTokenVerifier, require_scope
from mcp_gateway.params import get_parameter
from mcp_gateway.server import GatewayServer, create_server
from mcp_gateway.settings import GatewaySettings

__all__ = [
    "CognitoTokenVerifier",
    "GatewayServer",
    "GatewaySettings",
    "create_server",
    "get_parameter",
    "require_scope",
]
