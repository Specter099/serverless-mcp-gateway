"""One MCP server: its own role, log group and Lambda function (Web Adapter + runtime layer)."""

from __future__ import annotations

import importlib.util
from pathlib import Path

from aws_cdk import Duration, RemovalPolicy, Stack
from aws_cdk import aws_iam as iam
from aws_cdk import aws_lambda as lambda_
from aws_cdk import aws_logs as logs
from constructs import Construct

from mcp_gateway_cdk.config import GatewayConfig
from mcp_gateway_cdk.constants import APP_PORT, ARCHITECTURE, HEALTH_PATH, RUNTIME
from mcp_gateway_cdk.nag import suppress
from mcp_gateway_cdk.servers import ServerSpec


class McpServerFunction(Construct):
    def __init__(
        self,
        scope: Construct,
        construct_id: str,
        *,
        spec: ServerSpec,
        config: GatewayConfig,
        issuer: str,
        code_dir: Path,
        runtime_layer: lambda_.ILayerVersion,
        web_adapter_layer: lambda_.ILayerVersion,
        log_retention: logs.RetentionDays,
    ) -> None:
        super().__init__(scope, construct_id)
        stack = Stack.of(self)

        self.log_group = logs.LogGroup(
            self, "Logs", retention=log_retention, removal_policy=RemovalPolicy.DESTROY
        )

        # One role per server, with only what that server needs.
        self.role = iam.Role(
            self,
            "Role",
            assumed_by=iam.ServicePrincipal("lambda.amazonaws.com"),
            description=f"MCP server {spec.name}",
        )
        self.role.add_to_policy(
            iam.PolicyStatement(
                actions=["logs:CreateLogStream", "logs:PutLogEvents"],
                resources=[self.log_group.log_group_arn],
            )
        )
        if spec.parameters:
            self.role.add_to_policy(
                iam.PolicyStatement(
                    actions=["ssm:GetParameter"],
                    resources=[
                        stack.format_arn(service="ssm", resource="parameter", resource_name=p.lstrip("/"))
                        for p in spec.parameters
                    ],
                )
            )

        environment = {
            **spec.environment,
            # Lambda Web Adapter (zip mode): /opt/bootstrap execs run.sh, waits for
            # the readiness check, then forwards each event to 127.0.0.1:APP_PORT.
            "AWS_LAMBDA_EXEC_WRAPPER": "/opt/bootstrap",
            "AWS_LWA_PORT": str(APP_PORT),
            "AWS_LWA_READINESS_CHECK_PATH": HEALTH_PATH,
            "AWS_LWA_READINESS_CHECK_PROTOCOL": "http",
            "AWS_LWA_INVOKE_MODE": "buffered",
            "MCP_SERVER_NAME": spec.name,
            "MCP_RESOURCE_URL": config.resource_url(spec.name),
            "MCP_REQUIRED_SCOPE": config.scope(spec.name),
            "MCP_ISSUER": issuer,
            "MCP_ALLOWED_GROUPS": ",".join(spec.allowed_groups),
            "MCP_ALLOWED_HOSTS": config.domain_name,
            "MCP_ALLOWED_ORIGINS": ",".join(config.allowed_origins),
            "MCP_ALLOWED_PARAMETERS": ",".join(spec.parameters),
            "POWERTOOLS_SERVICE_NAME": spec.name,
            "POWERTOOLS_LOG_LEVEL": "INFO",
        }

        self.function = lambda_.Function(
            self,
            "Function",
            description=spec.description or f"MCP server {spec.name}",
            runtime=RUNTIME,
            architecture=ARCHITECTURE,
            handler="run.sh",
            code=lambda_.Code.from_asset(str(code_dir)),
            layers=[runtime_layer, web_adapter_layer],
            memory_size=spec.memory_mb,
            timeout=Duration.seconds(spec.timeout_seconds),
            reserved_concurrent_executions=spec.reserved_concurrency,
            tracing=lambda_.Tracing.ACTIVE,
            role=self.role,
            log_group=self.log_group,
            environment=environment,
        )

        suppress(
            self.function,
            "AwsSolutions-L1",
            "The runtime is pinned in mcp_gateway_cdk/constants.py (RUNTIME) to the Python version the "
            "layer is built and tested for; cdk-nag flags anything older than the newest enum.",
        )
        suppress(
            self.role,
            "AwsSolutions-IAM5",
            "X-Ray PutTraceSegments/PutTelemetryRecords (added by tracing=ACTIVE) do not support "
            "resource-level permissions.",
            applies_to=["Resource::*"],
            children=True,
        )

        if spec.infra_hook is not None:
            _run_infra_hook(spec.infra_hook, spec.name, self.function, stack)


def _run_infra_hook(hook: Path, name: str, function: lambda_.Function, stack: Stack) -> None:
    module_name = f"mcp_server_infra_{name.replace('-', '_')}"
    module_spec = importlib.util.spec_from_file_location(module_name, hook)
    if module_spec is None or module_spec.loader is None:
        raise ImportError(f"cannot import {hook}")
    module = importlib.util.module_from_spec(module_spec)
    module_spec.loader.exec_module(module)
    configure = getattr(module, "configure", None)
    if not callable(configure):
        raise TypeError(f"{hook} must define configure(function, stack)")
    configure(function, stack)
