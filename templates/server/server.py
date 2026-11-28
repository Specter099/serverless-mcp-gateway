"""__NAME__ MCP server."""

from typing import Annotated

from pydantic import Field

from mcp_gateway import create_server

mcp = create_server("__NAME__", description="__NAME__ MCP server.")


@mcp.tool()
def ping(message: Annotated[str, Field(description="Message to echo back", max_length=1024)]) -> str:
    """Reply with the message. Replace this with real tools."""
    return f"__NAME__: {message}"
