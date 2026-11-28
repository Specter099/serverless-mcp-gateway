"""CDK assertions for the auth and gateway stacks, including cdk-nag."""

from __future__ import annotations

import json

import pytest
from aws_cdk.assertions import Annotations, Match, Template

from infra.servers import discover
from tests.cdk_helpers import stacks

DOMAIN = "mcp.example.com"
SERVERS = [s.name for s in discover()]


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    return stacks(tmp_path_factory.mktemp("default"))


@pytest.fixture(scope="module")
def auth(built):
    return Template.from_stack(built["mcp-auth"])


@pytest.fixture(scope="module")
def gateway(built):
    return Template.from_stack(built["mcp-gateway"])


def _resources(template: Template, type_: str) -> dict:
    return template.find_resources(type_)


# --- auth stack ----------------------------------------------------------------


def test_one_resource_server_per_server_with_url_identifier(auth):
    servers = _resources(auth, "AWS::Cognito::UserPoolResourceServer")
    identifiers = sorted(r["Properties"]["Identifier"] for r in servers.values())
    assert identifiers == sorted(f"https://{DOMAIN}/{name}/mcp" for name in SERVERS)
    for resource in servers.values():
        assert {"ScopeName": "invoke", "ScopeDescription": Match.any_value()}.keys() <= set(
            resource["Properties"]["Scopes"][0]
        )
        assert resource["Properties"]["Scopes"][0]["ScopeName"] == "invoke"


def test_user_pool_essentials_mfa_no_self_signup(auth):
    auth.has_resource_properties(
        "AWS::Cognito::UserPool",
        {
            "UserPoolTier": "ESSENTIALS",
            "MfaConfiguration": "ON",
            "EnabledMfas": ["SOFTWARE_TOKEN_MFA"],
            "AdminCreateUserConfig": {"AllowAdminCreateUserOnly": True},
            "DeletionProtection": "ACTIVE",
            "AccountRecoverySetting": {"RecoveryMechanisms": [{"Name": "verified_email", "Priority": 1}]},
        },
    )
    auth.has_resource("AWS::Cognito::UserPool", {"DeletionPolicy": "Retain", "UpdateReplacePolicy": "Retain"})


def test_managed_login(auth):
    auth.has_resource_properties("AWS::Cognito::UserPoolDomain", {"ManagedLoginVersion": 2})
    auth.has_resource_properties("AWS::Cognito::ManagedLoginBranding", {"UseCognitoProvidedValues": True})


def test_public_client_token_lifetimes_and_scopes(auth):
    auth.has_resource_properties(
        "AWS::Cognito::UserPoolClient",
        {
            "GenerateSecret": False,
            "AllowedOAuthFlows": ["code"],
            "AccessTokenValidity": 15,
            "IdTokenValidity": 15,
            "RefreshTokenValidity": 43200,
            "TokenValidityUnits": {"AccessToken": "minutes", "IdToken": "minutes", "RefreshToken": "minutes"},
            "EnableTokenRevocation": True,
            "PreventUserExistenceErrors": "ENABLED",
            "CallbackURLs": Match.array_with(["http://localhost:6274/oauth/callback"]),
        },
    )
    client = next(iter(_resources(auth, "AWS::Cognito::UserPoolClient").values()))
    scopes = client["Properties"]["AllowedOAuthScopes"]
    assert scopes[0] == "openid"
    assert len(scopes) == 1 + len(SERVERS)


def test_auth_outputs(auth):
    outputs = auth.to_json()["Outputs"]
    for key in ("UserPoolId", "ClientId", "Issuer", "AuthorizeEndpoint", "TokenEndpoint"):
        assert key in outputs


# --- gateway stack -------------------------------------------------------------


def test_default_endpoint_disabled_regional(gateway):
    gateway.has_resource_properties(
        "AWS::ApiGateway::RestApi",
        {"DisableExecuteApiEndpoint": True, "EndpointConfiguration": {"Types": ["REGIONAL"]}},
    )


def test_custom_domain_tls13_policy(gateway):
    gateway.has_resource_properties(
        "AWS::ApiGateway::DomainName",
        {
            "DomainName": DOMAIN,
            "SecurityPolicy": "SecurityPolicy_TLS13_1_2_PFS_PQ_2025_09",
            "EndpointAccessMode": "STRICT",
            "EndpointConfiguration": {"Types": ["REGIONAL"]},
        },
    )
    gateway.resource_count_is("AWS::CertificateManager::Certificate", 1)
    gateway.resource_count_is("AWS::Route53::RecordSet", 1)


def test_stage_logging_tracing_throttling(gateway):
    stage = next(iter(_resources(gateway, "AWS::ApiGateway::Stage").values()))["Properties"]
    assert stage["TracingEnabled"] is True
    assert json.loads(stage["AccessLogSetting"]["Format"])["requestId"] == "$context.requestId"
    settings = stage["MethodSettings"][0]
    assert settings["ThrottlingRateLimit"] == 20
    assert settings["ThrottlingBurstLimit"] == 40
    assert settings["DataTraceEnabled"] is False


def test_each_server_method_uses_cognito_authorizer_with_its_scope(gateway):
    methods = _resources(gateway, "AWS::ApiGateway::Method")
    server_methods = [m["Properties"] for m in methods.values() if m["Properties"]["HttpMethod"] == "ANY"]
    assert len(server_methods) == len(SERVERS)
    scopes = sorted(m["AuthorizationScopes"][0] for m in server_methods)
    assert scopes == sorted(f"https://{DOMAIN}/{name}/mcp/invoke" for name in SERVERS)
    authorizers = _resources(gateway, "AWS::ApiGateway::Authorizer")
    assert len(authorizers) == 1
    ((authorizer_id, authorizer),) = authorizers.items()
    assert authorizer["Properties"]["Type"] == "COGNITO_USER_POOLS"
    for method in server_methods:
        assert method["AuthorizationType"] == "COGNITO_USER_POOLS"
        assert method["AuthorizerId"] == {"Ref": authorizer_id}
        assert method["Integration"]["Type"] == "AWS_PROXY"
        assert method["RequestParameters"] == {"method.request.header.Authorization": True}


def test_metadata_route_is_public_mock_with_rfc9728_json(gateway):
    methods = _resources(gateway, "AWS::ApiGateway::Method")
    prm = [m["Properties"] for m in methods.values() if m["Properties"]["HttpMethod"] == "GET"]
    assert len(prm) == len(SERVERS)
    for method in prm:
        assert method["AuthorizationType"] == "NONE"
        assert method["Integration"]["Type"] == "MOCK"
        template = method["Integration"]["IntegrationResponses"][0]["ResponseTemplates"]["application/json"]
        # The template is a Fn::Join because the issuer embeds the user pool's provider URL.
        parts = template["Fn::Join"][1]
        rendered = "".join(
            p if isinstance(p, str) else "cognito-idp.us-east-1.amazonaws.com/POOL" for p in parts
        )
        document = json.loads(rendered)
        name = document["resource"].split("/")[3]
        assert document["resource"] == f"https://{DOMAIN}/{name}/mcp"
        assert document["authorization_servers"] == ["https://cognito-idp.us-east-1.amazonaws.com/POOL"]
        assert document["scopes_supported"][0] == f"https://{DOMAIN}/{name}/mcp/invoke"
        assert document["bearer_methods_supported"] == ["header"]
    paths = {r["Properties"]["PathPart"] for r in _resources(gateway, "AWS::ApiGateway::Resource").values()}
    assert {".well-known", "oauth-protected-resource", "mcp"} <= paths


def test_gateway_responses_carry_bearer_challenge(gateway):
    responses = {
        r["Properties"]["ResponseType"]: r["Properties"]
        for r in _resources(gateway, "AWS::ApiGateway::GatewayResponse").values()
    }
    assert responses["UNAUTHORIZED"]["StatusCode"] == "401"
    assert (
        "Bearer error="
        in responses["UNAUTHORIZED"]["ResponseParameters"]["gatewayresponse.header.WWW-Authenticate"]
    )
    assert responses["ACCESS_DENIED"]["StatusCode"] == "403"


def test_lambda_permission_is_path_scoped(gateway):
    permissions = _resources(gateway, "AWS::Lambda::Permission")
    assert len(permissions) == len(SERVERS)  # no test-invoke permission
    for permission in permissions.values():
        source = permission["Properties"]["SourceArn"]["Fn::Join"][1]
        assert source[-1] in {f"/*/{name}/mcp" for name in SERVERS}


def test_functions_use_web_adapter_and_pinned_runtime(gateway):
    gateway.has_resource_properties(
        "AWS::Lambda::Function",
        {
            "Runtime": "python3.13",
            "Architectures": ["arm64"],
            "Handler": "run.sh",
            "TracingConfig": {"Mode": "Active"},
            "Environment": {
                "Variables": Match.object_like(
                    {
                        "AWS_LAMBDA_EXEC_WRAPPER": "/opt/bootstrap",
                        "AWS_LWA_PORT": "8080",
                        "AWS_LWA_READINESS_CHECK_PATH": "/healthz",
                        "MCP_RESOURCE_URL": f"https://{DOMAIN}/example/mcp",
                        "MCP_REQUIRED_SCOPE": f"https://{DOMAIN}/example/mcp/invoke",
                        "MCP_ALLOWED_HOSTS": DOMAIN,
                    }
                )
            },
            "Layers": Match.array_with(
                [
                    {
                        "Fn::Join": [
                            "",
                            [
                                "arn:",
                                {"Ref": "AWS::Partition"},
                                ":lambda:us-east-1:753240598075:layer:LambdaAdapterLayerArm64:30",
                            ],
                        ]
                    }
                ]
            ),
        },
    )


def test_one_role_per_server(gateway):
    functions = _resources(gateway, "AWS::Lambda::Function")
    roles = {f["Properties"]["Role"]["Fn::GetAtt"][0] for f in functions.values()}
    assert len(roles) == len(functions) == len(SERVERS)


def test_waf_present_when_enabled(gateway):
    gateway.resource_count_is("AWS::WAFv2::WebACL", 1)
    gateway.resource_count_is("AWS::WAFv2::WebACLAssociation", 1)
    acl = next(iter(_resources(gateway, "AWS::WAFv2::WebACL").values()))["Properties"]
    names = [rule["Name"] for rule in acl["Rules"]]
    assert names == [
        "RateLimitPerIp",
        "AWSManagedRulesAmazonIpReputationList",
        "AWSManagedRulesKnownBadInputsRuleSet",
        "BodySizeLimit",
    ]
    assert "AWSManagedRulesCommonRuleSet" not in json.dumps(acl)


def test_waf_absent_when_disabled(tmp_path):
    built = stacks(tmp_path, context={"enable_waf": "false"})
    template = Template.from_stack(built["mcp-gateway"])
    template.resource_count_is("AWS::WAFv2::WebACL", 0)
    template.resource_count_is("AWS::WAFv2::WebACLAssociation", 0)
    _assert_no_nag_errors(built)


def test_alarm_topic_enforces_ssl_and_uses_cmk(gateway):
    gateway.has_resource_properties("AWS::SNS::Topic", {"KmsMasterKeyId": Match.any_value()})
    gateway.has_resource_properties("AWS::KMS::Key", {"EnableKeyRotation": True})
    policy = next(iter(_resources(gateway, "AWS::SNS::TopicPolicy").values()))
    statements = policy["Properties"]["PolicyDocument"]["Statement"]
    assert any(
        s["Effect"] == "Deny" and s.get("Condition", {}).get("Bool", {}).get("aws:SecureTransport") == "false"
        for s in statements
    )
    gateway.resource_count_is("AWS::CloudWatch::Alarm", 2 + 2 * len(SERVERS))


def test_certificate_arn_mode_outputs_dns_target(tmp_path):
    built = stacks(
        tmp_path,
        context={
            "hosted_zone_id": "",
            "hosted_zone_name": "",
            "certificate_arn": (
                "arn:aws:acm:us-east-1:123456789012:certificate/00000000-0000-0000-0000-000000000000"
            ),
        },
    )
    template = Template.from_stack(built["mcp-gateway"])
    template.resource_count_is("AWS::CertificateManager::Certificate", 0)
    template.resource_count_is("AWS::Route53::RecordSet", 0)
    assert "DnsTarget" in template.to_json()["Outputs"]


# --- cdk-nag -------------------------------------------------------------------


def _assert_no_nag_errors(built: dict) -> None:
    for stack in built.values():
        annotations = Annotations.from_stack(stack)
        for finder in (annotations.find_error, annotations.find_warning):
            findings = finder("*", Match.string_like_regexp("AwsSolutions-.*"))
            assert findings == [], f"{stack.node.id}: {[f.entry.data for f in findings]}"


def test_no_unsuppressed_cdk_nag_findings(built):
    _assert_no_nag_errors(built)


def test_every_suppression_has_a_specific_reason(built):
    for stack in built.values():
        template = Template.from_stack(stack).to_json()
        assert "cdk_nag" not in template.get("Metadata", {}), "no stack-level suppressions"
        for resource in template["Resources"].values():
            for rule in resource.get("Metadata", {}).get("cdk_nag", {}).get("rules_to_suppress", []):
                assert len(rule["reason"]) >= 40, rule
