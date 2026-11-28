"""Example MCP server: two small, typed tools."""

from typing import Annotated

from pydantic import Field

from mcp_gateway import create_server

mcp = create_server(
    "example",
    description="Example MCP server with echo and add tools.",
    instructions="Use echo to test connectivity and add to sum two integers.",
)


@mcp.tool()
def echo(text: Annotated[str, Field(description="Text to return unchanged", max_length=4096)]) -> str:
    """Return the input text unchanged."""
    return text


@mcp.tool()
def add(
    a: Annotated[int, Field(description="First addend")],
    b: Annotated[int, Field(description="Second addend")],
) -> int:
    """Add two integers."""
    return a + b
