"""Shared Lambda layer with the minimal MCP protocol handling (mcp_lite)."""

from aws_cdk import Stack
from aws_cdk import aws_lambda as lambda_
from constructs import Construct

from constructs_lib.common import ARCHITECTURE, RUNTIME


class SharedStack(Stack):
    def __init__(self, scope: Construct, construct_id: str, **kwargs) -> None:
        super().__init__(scope, construct_id, **kwargs)

        self.layer = lambda_.LayerVersion(
            self,
            "McpLiteLayer",
            code=lambda_.Code.from_asset("lambda/shared"),
            compatible_runtimes=[RUNTIME],
            compatible_architectures=[ARCHITECTURE],
            description="mcp_lite: stateless MCP streamable-HTTP handler for Lambda",
        )
