"""``{prefix}-gateway``: REST API, custom domain, one Lambda per MCP server, WAF, alarms.

The API and its servers share one stack on purpose: splitting REST API
methods across stacks creates dependency cycles and stale deployments.
CloudFormation's 500-resource limit caps this at roughly 30 servers.
"""

from __future__ import annotations

import json
from pathlib import Path

from aws_cdk import Aws, CfnOutput, Duration, RemovalPolicy, Stack
from aws_cdk import aws_apigateway as apigw
from aws_cdk import aws_certificatemanager as acm
from aws_cdk import aws_cloudwatch as cloudwatch
from aws_cdk import aws_cloudwatch_actions as cw_actions
from aws_cdk import aws_cognito as cognito
from aws_cdk import aws_iam as iam
from aws_cdk import aws_kms as kms
from aws_cdk import aws_lambda as lambda_
from aws_cdk import aws_logs as logs
from aws_cdk import aws_route53 as route53
from aws_cdk import aws_route53_targets as targets
from aws_cdk import aws_sns as sns
from aws_cdk import aws_sns_subscriptions as subscriptions
from aws_cdk import aws_wafv2 as wafv2
from constructs import Construct

from mcp_gateway_cdk.config import GatewayConfig
from mcp_gateway_cdk.constants import ARCHITECTURE, INVOKE_SCOPE, RUNTIME
from mcp_gateway_cdk.mcp_function import McpServerFunction
from mcp_gateway_cdk.nag import suppress
from mcp_gateway_cdk.servers import ServerSpec
from mcp_gateway_cdk.waf import managed_rule, rate_rule, visibility

ACCESS_LOG_FORMAT = {
    "requestId": "$context.requestId",
    "extendedRequestId": "$context.extendedRequestId",
    "requestTime": "$context.requestTime",
    "ip": "$context.identity.sourceIp",
    "userAgent": "$context.identity.userAgent",
    "httpMethod": "$context.httpMethod",
    "resourcePath": "$context.resourcePath",
    "path": "$context.path",
    "protocol": "$context.protocol",
    "status": "$context.status",
    "responseLength": "$context.responseLength",
    "responseLatency": "$context.responseLatency",
    "integrationLatency": "$context.integrationLatency",
    "integrationStatus": "$context.integrationStatus",
    "errorMessage": "$context.error.message",
    "errorType": "$context.error.responseType",
    "authorizerError": "$context.authorizer.error",
    "sub": "$context.authorizer.claims.sub",
    "clientId": "$context.authorizer.claims.client_id",
    "wafStatus": "$context.waf.status",
    "xrayTraceId": "$context.xrayTraceId",
}

# Minimal JSON-RPC envelope check at the edge: a single JSON object. The SDK
# does the real validation; this keeps garbage and batches away from Lambda.
JSONRPC_MODEL_SCHEMA = apigw.JsonSchema(
    schema=apigw.JsonSchemaVersion.DRAFT4,
    title="JsonRpcMessage",
    type=apigw.JsonSchemaType.OBJECT,
    required=["jsonrpc"],
    properties={"jsonrpc": apigw.JsonSchema(type=apigw.JsonSchemaType.STRING, enum=["2.0"])},
)


class GatewayStack(Stack):
    def __init__(
        self,
        scope: Construct,
        construct_id: str,
        *,
        config: GatewayConfig,
        servers: list[ServerSpec],
        user_pool: cognito.IUserPool,
        login_url: str,
        asset_root: Path,
        **kwargs,
    ) -> None:
        super().__init__(scope, construct_id, **kwargs)
        self.config = config
        self.issuer = user_pool.user_pool_provider_url  # starts with https://
        retention = _retention(config.log_retention_days)

        domain = self._domain()
        self.api = self._rest_api(retention)
        self.api.add_domain_name(
            "CustomDomain",
            domain_name=config.domain_name,
            certificate=domain["certificate"],
            endpoint_type=apigw.EndpointType.REGIONAL,
            security_policy=apigw.SecurityPolicy[config.security_policy],
            endpoint_access_mode=apigw.EndpointAccessMode[config.endpoint_access_mode],
        )
        if domain["zone"] is not None:
            route53.ARecord(
                self,
                "AliasRecord",
                zone=domain["zone"],
                record_name=config.domain_name,
                target=route53.RecordTarget.from_alias(targets.ApiGateway(self.api)),
            )
        else:
            CfnOutput(
                self,
                "DnsTarget",
                description=f"Create a CNAME (or alias) from {config.domain_name} to this name",
                value=self.api.domain_name.domain_name_alias_domain_name,
            )

        self.authorizer = apigw.CognitoUserPoolsAuthorizer(
            self, "CognitoAuthorizer", cognito_user_pools=[user_pool], results_cache_ttl=Duration.minutes(5)
        )
        self.validator = self.api.add_request_validator(
            "McpRequestValidator", validate_request_body=True, validate_request_parameters=True
        )
        self.jsonrpc_model = self.api.add_model(
            "JsonRpcModel", content_type="application/json", schema=JSONRPC_MODEL_SCHEMA
        )
        self._gateway_responses()

        runtime_layer = lambda_.LayerVersion(
            self,
            "RuntimeLayer",
            code=lambda_.Code.from_asset(str(_require_dir(asset_root / "layer"))),
            compatible_runtimes=[RUNTIME],
            compatible_architectures=[ARCHITECTURE],
            description="mcp_gateway runtime + mcp SDK, PyJWT, Powertools (linux/aarch64, cp313)",
        )
        web_adapter = lambda_.LayerVersion.from_layer_version_arn(
            self,
            "WebAdapterLayer",
            config.web_adapter_layer_arn.format(partition=Aws.PARTITION, region=self.region),
        )

        self.functions: dict[str, McpServerFunction] = {}
        for spec in servers:
            fn = McpServerFunction(
                self,
                f"Server-{spec.name}",
                spec=spec,
                config=config,
                issuer=self.issuer,
                code_dir=_require_dir(asset_root / "functions" / spec.name),
                runtime_layer=runtime_layer,
                web_adapter_layer=web_adapter,
                log_retention=retention,
            )
            self.functions[spec.name] = fn
            self._server_route(spec, fn.function)
            self._metadata_route(spec)
        self._authorization_server_route(servers, login_url)

        if config.enable_waf:
            self._waf()
        else:
            suppress(
                self.api.deployment_stage,
                "AwsSolutions-APIG3",
                "WAF is disabled in gateway.toml (enable_waf = false) for this deployment.",
            )
        self._alarms()

        CfnOutput(self, "BaseUrl", value=config.base_url)
        for spec in servers:
            CfnOutput(self, f"ServerUrl{_logical(spec.name)}", value=config.resource_url(spec.name))

    # --- domain -----------------------------------------------------------

    def _domain(self) -> dict:
        cfg = self.config
        if cfg.certificate_arn:
            cert = acm.Certificate.from_certificate_arn(self, "Certificate", cfg.certificate_arn)
            return {"certificate": cert, "zone": None}
        # No lookups at synth: the zone is referenced by ID and name.
        zone = route53.PublicHostedZone.from_public_hosted_zone_attributes(
            self, "Zone", hosted_zone_id=cfg.hosted_zone_id, zone_name=cfg.hosted_zone_name
        )
        cert = acm.Certificate(
            self,
            "Certificate",
            domain_name=cfg.domain_name,
            validation=acm.CertificateValidation.from_dns(zone),
        )
        return {"certificate": cert, "zone": zone}

    # --- REST API ----------------------------------------------------------

    def _rest_api(self, retention: logs.RetentionDays) -> apigw.RestApi:
        cfg = self.config
        access_logs = logs.LogGroup(
            self, "AccessLogs", retention=retention, removal_policy=RemovalPolicy.DESTROY
        )
        api = apigw.RestApi(
            self,
            "Api",
            rest_api_name=f"{cfg.name_prefix}-gateway",
            description="Serverless MCP gateway",
            endpoint_types=[apigw.EndpointType.REGIONAL],
            disable_execute_api_endpoint=True,
            cloud_watch_role=cfg.manage_api_gateway_account_role,
            cloud_watch_role_removal_policy=RemovalPolicy.RETAIN,
            deploy_options=apigw.StageOptions(
                stage_name=cfg.stage_name,
                access_log_destination=apigw.LogGroupLogDestination(access_logs),
                access_log_format=apigw.AccessLogFormat.custom(json.dumps(ACCESS_LOG_FORMAT)),
                tracing_enabled=True,
                metrics_enabled=True,
                logging_level=apigw.MethodLoggingLevel.ERROR,
                data_trace_enabled=False,  # would log request bodies and tokens
                throttling_rate_limit=cfg.throttle_rate_limit,
                throttling_burst_limit=cfg.throttle_burst_limit,
            ),
        )
        if cfg.manage_api_gateway_account_role:
            role = api.node.try_find_child("CloudWatchRole")
            if role is not None:
                suppress(
                    role,
                    "AwsSolutions-IAM4",
                    "AmazonAPIGatewayPushToCloudWatchLogs is the AWS-documented policy for the "
                    "regional API Gateway logging role; access logging requires it.",
                    applies_to=[
                        "Policy::arn:<AWS::Partition>:iam::aws:policy/service-role/"
                        "AmazonAPIGatewayPushToCloudWatchLogs"
                    ],
                )
        return api

    def _server_route(self, spec: ServerSpec, function: lambda_.Function) -> None:
        resource = self.api.root.add_resource(spec.name).add_resource("mcp")
        integration = apigw.LambdaIntegration(
            function,
            proxy=True,
            allow_test_invoke=False,  # only the deployed stage may invoke it
            scope_permission_to_method=True,
        )
        resource.add_method(
            "POST",
            integration,
            authorizer=self.authorizer,
            authorization_type=apigw.AuthorizationType.COGNITO,
            authorization_scopes=[self.config.scope(spec.name, INVOKE_SCOPE)],
            request_validator=self.validator,
            request_parameters={"method.request.header.Authorization": True},
            request_models={"application/json": self.jsonrpc_model},
        )
        self._static_method(
            resource,
            "ANY",
            {"error": "method_not_allowed"},
            status="405",
            headers={"Allow": "POST"},
            reason="Every method except POST gets a static 405 from a MOCK integration. The stateless "
            "transport has no GET stream or DELETE session, so nothing here reaches a server.",
        )

    def _metadata_route(self, spec: ServerSpec) -> None:
        """RFC 9728 protected resource metadata, served as static JSON by a MOCK integration."""
        cfg = self.config
        document = {
            "resource": cfg.resource_url(spec.name),
            "authorization_servers": [cfg.base_url],
            "scopes_supported": [cfg.scope(spec.name, s) for s in (INVOKE_SCOPE, *spec.scopes)],
            "bearer_methods_supported": ["header"],
        }
        if spec.description:
            document["resource_name"] = spec.description
        well_known = self.api.root.get_resource(".well-known") or self.api.root.add_resource(".well-known")
        prm_root = well_known.get_resource("oauth-protected-resource") or well_known.add_resource(
            "oauth-protected-resource"
        )
        resource = prm_root.add_resource(spec.name).add_resource("mcp")
        self._static_method(
            resource,
            "GET",
            document,
            headers={"Cache-Control": "public, max-age=300"},
            reason="RFC 9728 protected resource metadata must be readable before a client has a token. "
            "Static JSON from a MOCK integration; no backend, no secrets.",
        )

    def _authorization_server_route(self, servers: list[ServerSpec], login_url: str) -> None:
        """RFC 8414 metadata for the user pool, served under the gateway's own URL.

        Cognito's discovery document does not list ``none`` as a token endpoint auth method, and
        Claude identifies itself with a client ID metadata document only when it finds both that
        and ``client_id_metadata_document_supported``. ``issuer`` has to be the URL this document is
        looked up under, or strict clients reject it. Tokens still carry Cognito's own issuer,
        and that is what both token checks verify.

        ``openid`` is left out of ``scopes_supported``: a client that asked for an ID token would
        find Cognito's issuer in it, not this one.
        """
        cfg = self.config
        document = {
            "issuer": cfg.base_url,
            "authorization_endpoint": f"{login_url}/oauth2/authorize",
            "token_endpoint": f"{login_url}/oauth2/token",
            "revocation_endpoint": f"{login_url}/oauth2/revoke",
            "jwks_uri": f"{self.issuer}/.well-known/jwks.json",
            "scopes_supported": [
                cfg.scope(spec.name, s) for spec in servers for s in (INVOKE_SCOPE, *spec.scopes)
            ],
            "response_types_supported": ["code"],
            "grant_types_supported": ["authorization_code", "refresh_token"],
            "code_challenge_methods_supported": ["S256"],
            "token_endpoint_auth_methods_supported": ["none"],
            "client_id_metadata_document_supported": bool(cfg.client_metadata_urls),
            # Only here because OpenID Connect discovery requires them.
            "subject_types_supported": ["public"],
            "id_token_signing_alg_values_supported": ["RS256"],
        }
        well_known = self.api.root.get_resource(".well-known")
        # Clients try one path or the other first; claude.ai starts with openid-configuration.
        for name in ("oauth-authorization-server", "openid-configuration"):
            self._static_method(
                well_known.add_resource(name),
                "GET",
                document,
                headers={"Cache-Control": "public, max-age=300"},
                reason="Authorization server metadata must be readable before a client has a token. "
                "Static JSON from a MOCK integration; no backend, no secrets.",
            )

    def _static_method(
        self,
        resource: apigw.IResource,
        http_method: str,
        body: dict,
        *,
        headers: dict[str, str],
        reason: str,
        status: str = "200",
    ) -> None:
        """A public method that API Gateway answers itself with fixed JSON."""
        method = resource.add_method(
            http_method,
            apigw.MockIntegration(
                request_templates={"application/json": json.dumps({"statusCode": int(status)})},
                passthrough_behavior=apigw.PassthroughBehavior.WHEN_NO_TEMPLATES,
                integration_responses=[
                    apigw.IntegrationResponse(
                        status_code=status,
                        response_templates={"application/json": json.dumps(body)},
                        response_parameters={
                            f"method.response.header.{name}": f"'{value}'" for name, value in headers.items()
                        },
                    )
                ],
            ),
            authorization_type=apigw.AuthorizationType.NONE,
            method_responses=[
                apigw.MethodResponse(
                    status_code=status,
                    response_parameters={f"method.response.header.{name}": True for name in headers},
                    response_models={"application/json": apigw.Model.EMPTY_MODEL},
                )
            ],
        )
        suppress(method, "AwsSolutions-APIG4", reason)
        suppress(method, "AwsSolutions-COG4", reason)

    def _gateway_responses(self) -> None:
        # Gateway responses are API-wide, so they cannot name a per-server
        # resource_metadata URL; clients fall back to the well-known path.
        self.api.add_gateway_response(
            "Unauthorized",
            type=apigw.ResponseType.UNAUTHORIZED,
            status_code="401",
            response_headers={
                "WWW-Authenticate": '\'Bearer error="invalid_token", '
                'error_description="A valid access token for this server is required"\'',
            },
            templates={"application/json": '{"error":"invalid_token"}'},
        )
        self.api.add_gateway_response(
            "AccessDenied",
            type=apigw.ResponseType.ACCESS_DENIED,
            status_code="403",
            response_headers={
                "WWW-Authenticate": "'Bearer error=\"insufficient_scope\"'",
            },
            templates={"application/json": '{"error":"insufficient_scope"}'},
        )

    # --- WAF -----------------------------------------------------------------

    def _waf(self) -> None:
        cfg = self.config
        body_limit = cfg.waf_max_body_kb * 1024
        rules = [
            rate_rule(0, cfg.waf_rate_limit_per_5_min),
            managed_rule(1, "AWSManagedRulesAmazonIpReputationList"),
            managed_rule(2, "AWSManagedRulesKnownBadInputsRuleSet"),
            wafv2.CfnWebACL.RuleProperty(
                name="BodySizeLimit",
                priority=3,
                action=wafv2.CfnWebACL.RuleActionProperty(block={}),
                statement=wafv2.CfnWebACL.StatementProperty(
                    size_constraint_statement=wafv2.CfnWebACL.SizeConstraintStatementProperty(
                        comparison_operator="GT",
                        size=body_limit,
                        field_to_match=wafv2.CfnWebACL.FieldToMatchProperty(
                            body=wafv2.CfnWebACL.BodyProperty(oversize_handling="MATCH")
                        ),
                        text_transformations=[
                            wafv2.CfnWebACL.TextTransformationProperty(priority=0, type="NONE")
                        ],
                    )
                ),
                visibility_config=visibility("BodySizeLimit"),
            ),
        ]
        association = None
        if cfg.waf_max_body_kb > 16:
            association = wafv2.CfnWebACL.AssociationConfigProperty(
                request_body={
                    "API_GATEWAY": wafv2.CfnWebACL.RequestBodyAssociatedResourceTypeConfigProperty(
                        default_size_inspection_limit=f"KB_{cfg.waf_max_body_kb}"
                    )
                }
            )
        acl = wafv2.CfnWebACL(
            self,
            "WebAcl",
            scope="REGIONAL",
            default_action=wafv2.CfnWebACL.DefaultActionProperty(allow={}),
            visibility_config=visibility(f"{cfg.name_prefix}-gateway"),
            rules=rules,
            association_config=association,
        )
        wafv2.CfnWebACLAssociation(
            self,
            "WebAclAssociation",
            resource_arn=self.api.deployment_stage.stage_arn,
            web_acl_arn=acl.attr_arn,
        )

    # --- alarms --------------------------------------------------------------

    def _alarms(self) -> None:
        cfg = self.config
        # CloudWatch cannot publish to a topic encrypted with the AWS managed
        # aws/sns key, so the topic gets a customer managed key (L1) whose
        # policy admits CloudWatch.
        key = kms.CfnKey(
            self,
            "AlarmTopicKey",
            description="Encrypts the MCP gateway alarm topic",
            enable_key_rotation=True,
            key_policy=iam.PolicyDocument(
                statements=[
                    iam.PolicyStatement(
                        sid="AccountAdministration",
                        principals=[iam.AccountRootPrincipal()],
                        actions=["kms:*"],
                        resources=["*"],
                    ),
                    iam.PolicyStatement(
                        sid="CloudWatchAlarms",
                        principals=[iam.ServicePrincipal("cloudwatch.amazonaws.com")],
                        actions=["kms:Decrypt", "kms:GenerateDataKey*"],
                        resources=["*"],
                        conditions={"StringEquals": {"aws:SourceAccount": self.account}},
                    ),
                ]
            ),
        )
        key.apply_removal_policy(RemovalPolicy.RETAIN)
        topic = sns.Topic(
            self,
            "AlarmTopic",
            display_name=f"{cfg.name_prefix} MCP gateway alarms",
            enforce_ssl=True,
            master_key=kms.Key.from_key_arn(self, "AlarmTopicKeyRef", key.attr_arn),
        )
        topic.add_to_resource_policy(
            iam.PolicyStatement(
                principals=[iam.ServicePrincipal("cloudwatch.amazonaws.com")],
                actions=["sns:Publish"],
                resources=[topic.topic_arn],
                conditions={"StringEquals": {"aws:SourceAccount": self.account}},
            )
        )
        if cfg.alarm_email:
            topic.add_subscription(subscriptions.EmailSubscription(cfg.alarm_email))
        action = cw_actions.SnsAction(topic)
        five_min = Duration.minutes(5)

        alarms = [
            self.api.metric_server_error(period=five_min, statistic="Sum").create_alarm(
                self,
                "Api5xxAlarm",
                threshold=cfg.alarm_5xx_per_5_min,
                evaluation_periods=1,
                comparison_operator=cloudwatch.ComparisonOperator.GREATER_THAN_OR_EQUAL_TO_THRESHOLD,
                treat_missing_data=cloudwatch.TreatMissingData.NOT_BREACHING,
                alarm_description="API Gateway 5XX responses",
            ),
            self.api.metric_latency(period=five_min, statistic="p90").create_alarm(
                self,
                "ApiLatencyP90Alarm",
                threshold=cfg.alarm_latency_p90_ms,
                evaluation_periods=3,
                treat_missing_data=cloudwatch.TreatMissingData.NOT_BREACHING,
                alarm_description="API Gateway p90 latency",
            ),
        ]
        for name, fn in self.functions.items():
            logical = _logical(name)
            alarms.append(
                fn.function.metric_errors(period=five_min, statistic="Sum").create_alarm(
                    self,
                    f"Errors{logical}",
                    threshold=1,
                    evaluation_periods=1,
                    treat_missing_data=cloudwatch.TreatMissingData.NOT_BREACHING,
                    alarm_description=f"{name}: Lambda errors",
                )
            )
            alarms.append(
                fn.function.metric_throttles(period=five_min, statistic="Sum").create_alarm(
                    self,
                    f"Throttles{logical}",
                    threshold=1,
                    evaluation_periods=1,
                    treat_missing_data=cloudwatch.TreatMissingData.NOT_BREACHING,
                    alarm_description=f"{name}: Lambda throttles",
                )
            )
        for alarm in alarms:
            alarm.add_alarm_action(action)
        self.alarm_topic = topic


def _logical(name: str) -> str:
    return "".join(part.capitalize() for part in name.split("-"))


def _require_dir(path: Path) -> Path:
    if not path.is_dir():
        raise FileNotFoundError(f"{path} does not exist; run `make build` first")
    return path


_RETENTION = {
    1: "ONE_DAY",
    3: "THREE_DAYS",
    5: "FIVE_DAYS",
    7: "ONE_WEEK",
    14: "TWO_WEEKS",
    30: "ONE_MONTH",
    60: "TWO_MONTHS",
    90: "THREE_MONTHS",
    120: "FOUR_MONTHS",
    150: "FIVE_MONTHS",
    180: "SIX_MONTHS",
    365: "ONE_YEAR",
    400: "THIRTEEN_MONTHS",
    545: "EIGHTEEN_MONTHS",
    731: "TWO_YEARS",
    1827: "FIVE_YEARS",
    3653: "TEN_YEARS",
}


def _retention(days: int) -> logs.RetentionDays:
    if days not in _RETENTION:
        raise ValueError(f"log_retention_days must be one of {sorted(_RETENTION)}")
    return logs.RetentionDays[_RETENTION[days]]
