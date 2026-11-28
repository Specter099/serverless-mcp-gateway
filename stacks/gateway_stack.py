"""Shared front door: HTTP API + JWT authorizer + OAuth discovery endpoint."""

import json

from aws_cdk import CfnOutput, Duration, RemovalPolicy, Stack
from aws_cdk import aws_apigatewayv2 as apigwv2
from aws_cdk import aws_cognito as cognito
from aws_cdk import aws_lambda as lambda_
from aws_cdk import aws_logs as logs
from aws_cdk.aws_apigatewayv2_authorizers import HttpJwtAuthorizer
from aws_cdk.aws_apigatewayv2_integrations import HttpLambdaIntegration
from constructs import Construct

from constructs_lib.common import (
    ARCHITECTURE,
    RUNTIME,
    suppress_lambda_defaults,
    suppress_public_route,
)


class GatewayStack(Stack):
    def __init__(
        self,
        scope: Construct,
        construct_id: str,
        *,
        user_pool: cognito.IUserPool,
        client: cognito.IUserPoolClient,
        scopes: list[str],
        throttle_rate: int = 50,
        throttle_burst: int = 100,
        **kwargs,
    ) -> None:
        super().__init__(scope, construct_id, **kwargs)

        issuer = f"https://{user_pool.user_pool_provider_url}"

        self.api = apigwv2.HttpApi(self, "Api", create_default_stage=True)

        # Cognito access tokens carry `client_id` rather than `aud`; the HTTP API
        # JWT authorizer accepts either when checking the audience.
        self.authorizer = HttpJwtAuthorizer(
            "JwtAuthorizer",
            issuer,
            jwt_audience=[client.user_pool_client_id],
        )

        # Access logs + throttling are not exposed by the L2 default stage.
        access_logs = logs.LogGroup(
            self,
            "AccessLogs",
            retention=logs.RetentionDays.ONE_MONTH,
            removal_policy=RemovalPolicy.DESTROY,
        )
        stage = self.api.default_stage.node.default_child  # CfnStage
        stage.access_log_settings = apigwv2.CfnStage.AccessLogSettingsProperty(
            destination_arn=access_logs.log_group_arn,
            format=json.dumps(
                {
                    "requestId": "$context.requestId",
                    "ip": "$context.identity.sourceIp",
                    "requestTime": "$context.requestTime",
                    "httpMethod": "$context.httpMethod",
                    "path": "$context.path",
                    "status": "$context.status",
                    "authorizerError": "$context.authorizer.error",
                    "integrationError": "$context.integrationErrorMessage",
                }
            ),
        )
        stage.default_route_settings = apigwv2.CfnStage.RouteSettingsProperty(
            throttling_rate_limit=throttle_rate,
            throttling_burst_limit=throttle_burst,
        )

        # Unauthenticated discovery document (RFC 9728 protected resource
        # metadata) so MCP clients can find the Cognito authorization server.
        discovery_logs = logs.LogGroup(
            self,
            "DiscoveryLogs",
            retention=logs.RetentionDays.ONE_MONTH,
            removal_policy=RemovalPolicy.DESTROY,
        )
        discovery = lambda_.Function(
            self,
            "DiscoveryFunction",
            runtime=RUNTIME,
            architecture=ARCHITECTURE,
            handler="handler.handler",
            code=lambda_.Code.from_asset("lambda/discovery"),
            timeout=Duration.seconds(5),
            memory_size=128,
            tracing=lambda_.Tracing.ACTIVE,
            log_group=discovery_logs,
            environment={"ISSUER": issuer, "SCOPES": ",".join(scopes)},
        )
        suppress_lambda_defaults(discovery)
        integration = HttpLambdaIntegration("DiscoveryIntegration", discovery)
        self.discovery_routes = [
            self.api.add_routes(
                path=path,
                methods=[apigwv2.HttpMethod.GET],
                integration=integration,
            )[0]
            for path in (
                "/.well-known/oauth-protected-resource",
                "/.well-known/oauth-protected-resource/{proxy+}",
            )
        ]

        for route in self.discovery_routes:
            suppress_public_route(
                route,
                "Discovery metadata (RFC 9728) must be readable before a client "
                "has a token; it contains no secrets.",
            )

        CfnOutput(self, "ApiEndpoint", value=self.api.api_endpoint)
        CfnOutput(self, "Issuer", value=issuer)
