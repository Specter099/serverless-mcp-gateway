"""One reusable construct instance per MCP server."""

from aws_cdk import Stack
from aws_cdk import aws_apigatewayv2 as apigwv2
from aws_cdk import aws_lambda as lambda_
from constructs import Construct

from config import ServerSpec
from constructs_lib.mcp_server import McpServer


class ServersStack(Stack):
    def __init__(
        self,
        scope: Construct,
        construct_id: str,
        *,
        servers: list[ServerSpec],
        api: apigwv2.IHttpApi,
        authorizer: apigwv2.IHttpRouteAuthorizer,
        layer: lambda_.ILayerVersion,
        **kwargs,
    ) -> None:
        super().__init__(scope, construct_id, **kwargs)

        self.servers = {
            spec.name: McpServer(
                self,
                spec.name,
                spec=spec,
                api=api,
                authorizer=authorizer,
                layer=layer,
            )
            for spec in servers
        }
