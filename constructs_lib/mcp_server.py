"""Reusable construct: one MCP server = one Lambda + one authorized route."""

from aws_cdk import Duration, RemovalPolicy
from aws_cdk import aws_apigatewayv2 as apigwv2
from aws_cdk import aws_lambda as lambda_
from aws_cdk import aws_logs as logs
from aws_cdk.aws_apigatewayv2_integrations import HttpLambdaIntegration
from constructs import Construct

from config import ServerSpec
from constructs_lib.common import ARCHITECTURE, RUNTIME, suppress_lambda_defaults


class McpServer(Construct):
    """Deploys ``spec`` behind ``api`` at ``/<name>/mcp``.

    The route requires a valid JWT *and* the server's own Cognito scope, so a
    token minted for one server cannot call another.
    """

    def __init__(
        self,
        scope: Construct,
        construct_id: str,
        *,
        spec: ServerSpec,
        api: apigwv2.IHttpApi,
        authorizer: apigwv2.IHttpRouteAuthorizer,
        layer: lambda_.ILayerVersion,
    ) -> None:
        super().__init__(scope, construct_id)

        log_group = logs.LogGroup(
            self,
            "Logs",
            retention=logs.RetentionDays.ONE_MONTH,
            removal_policy=RemovalPolicy.DESTROY,
        )

        self.function = lambda_.Function(
            self,
            "Function",
            runtime=RUNTIME,
            architecture=ARCHITECTURE,
            handler=spec.handler,
            code=lambda_.Code.from_asset(spec.code_path, exclude=["tests", "__pycache__", "*.pyc"]),
            layers=[layer],
            memory_size=spec.memory_mb,
            timeout=Duration.seconds(spec.timeout_seconds),
            tracing=lambda_.Tracing.ACTIVE,
            log_group=log_group,
            environment=spec.environment,
        )

        suppress_lambda_defaults(self.function)

        # Routes are created in *this* scope (not under the API) so the Lambda
        # permission and the API live in different stacks without a cycle.
        self.route = apigwv2.HttpRoute(
            self,
            "Route",
            http_api=api,
            route_key=apigwv2.HttpRouteKey.with_(f"/{spec.name}/mcp", apigwv2.HttpMethod.ANY),
            integration=HttpLambdaIntegration(f"{spec.name}-integration", self.function),
            authorizer=authorizer,
            authorization_scopes=[spec.full_scope],
        )
