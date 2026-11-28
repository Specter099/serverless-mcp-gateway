"""Minimal example MCP server. Copy this folder to start a new server."""

from mcp_lite import McpServer

server = McpServer("example", "0.1.0")


@server.tool(
    "echo",
    "Echo the provided text back unchanged.",
    {
        "type": "object",
        "properties": {"text": {"type": "string", "description": "Text to echo"}},
        "required": ["text"],
    },
)
def echo(arguments: dict) -> str:
    return arguments["text"]


@server.tool(
    "add",
    "Add two numbers.",
    {
        "type": "object",
        "properties": {"a": {"type": "number"}, "b": {"type": "number"}},
        "required": ["a", "b"],
    },
)
def add(arguments: dict) -> str:
    return str(arguments["a"] + arguments["b"])


handler = server.handler
