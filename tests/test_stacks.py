"""CDK assertions for the auth and gateway stacks, including cdk-nag."""

from __future__ import annotations

import json

import pytest
from aws_cdk.assertions import Annotations, Match, Template
from mcp.client.auth.utils import should_use_client_metadata_url, validate_metadata_issuer
from mcp.shared.auth import OAuthMetadata, ProtectedResourceMetadata

from mcp_gateway_cdk.servers import discover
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


def test_a_passkey_can_replace_password_and_code(auth):
    (pool,) = _resources(auth, "AWS::Cognito::UserPool").values()
    properties = pool["Properties"]
    assert sorted(properties["Policies"]["SignInPolicy"]["AllowedFirstAuthFactors"]) == [
        "PASSWORD",
        "WEB_AUTHN",
    ]
    # MFA is required, so a passkey has to verify the person and count as both factors
    assert properties["WebAuthnUserVerification"] == "required"
    assert properties["WebAuthnFactorConfiguration"] == "MULTI_FACTOR_WITH_USER_VERIFICATION"
    # A passkey works only on this host. Changing it makes everyone register again.
    (domain,) = _resources(auth, "AWS::Cognito::UserPoolDomain").values()
    host = {"Fn::Join": ["", [domain["Properties"]["Domain"], ".auth.us-east-1.amazoncognito.com"]]}
    assert properties["WebAuthnRelyingPartyID"] == host
    auth.has_resource_properties(
        "AWS::Cognito::UserPoolClient", {"ExplicitAuthFlows": Match.array_with(["ALLOW_USER_AUTH"])}
    )
    assert "/passkeys/add?client_id=" in json.dumps(auth.find_outputs("AddPasskeyUrl"))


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


def test_only_claudes_exact_urls_may_be_client_ids(auth):
    ((client_id, _),) = _resources(auth, "AWS::Cognito::UserPoolClient").items()
    auth.has_resource_properties(
        "AWS::Cognito::CIMDPolicy",
        {
            "ClientId": {"Ref": client_id},
            "URLPatterns": [
                "https://claude.ai/oauth/mcp-oauth-client-metadata",
                "https://claude.ai/oauth/claude-code-client-metadata",
            ],
        },
    )


def test_client_metadata_documents_can_be_turned_off(tmp_path):
    built = stacks(tmp_path, context={"client_metadata_urls": "[]"})
    Template.from_stack(built["mcp-auth"]).resource_count_is("AWS::Cognito::CIMDPolicy", 0)
    document = _authorization_server(Template.from_stack(built["mcp-gateway"]))
    assert document["client_id_metadata_document_supported"] is False


@pytest.mark.parametrize(
    "url", ["http://claude.ai/x", "https://claude.ai/*", "https://*.example.com/x", "https://claude.ai/"]
)
def test_client_metadata_urls_must_be_exact(tmp_path, url):
    with pytest.raises(ValueError, match="exact https URL"):
        stacks(tmp_path, context={"client_metadata_urls": json.dumps([url])})


def test_user_pool_waf(auth, tmp_path):
    (acl,) = _resources(auth, "AWS::WAFv2::WebACL").values()
    assert [rule["Name"] for rule in acl["Properties"]["Rules"]] == [
        "RateLimitPerIp",
        "AWSManagedRulesAmazonIpReputationList",
        "AWSManagedRulesKnownBadInputsRuleSet",
    ]
    (association,) = _resources(auth, "AWS::WAFv2::WebACLAssociation").values()
    assert "UserPool" in association["Properties"]["ResourceArn"]["Fn::GetAtt"][0]

    without = stacks(tmp_path, context={"enable_user_pool_waf": "false"})
    Template.from_stack(without["mcp-auth"]).resource_count_is("AWS::WAFv2::WebACL", 0)
    _assert_no_nag_errors(without)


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
    server_methods = [m["Properties"] for m in methods.values() if m["Properties"]["HttpMethod"] == "POST"]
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


def _static_document(method: dict) -> dict:
    assert method["AuthorizationType"] == "NONE"
    assert method["Integration"]["Type"] == "MOCK"
    template = method["Integration"]["IntegrationResponses"][0]["ResponseTemplates"]["application/json"]
    if isinstance(template, dict):  # a Fn::Join when it embeds values from the auth stack
        template = "".join(p if isinstance(p, str) else "TOKEN" for p in template["Fn::Join"][1])
    return json.loads(template)


def test_only_post_reaches_a_function(gateway):
    methods = [m["Properties"] for m in _resources(gateway, "AWS::ApiGateway::Method").values()]
    assert {m["HttpMethod"] for m in methods if m["Integration"]["Type"] == "AWS_PROXY"} == {"POST"}
    others = [m for m in methods if m["HttpMethod"] == "ANY"]
    assert len(others) == len(SERVERS)
    for method in others:
        assert _static_document(method) == {"error": "method_not_allowed"}
        (response,) = method["Integration"]["IntegrationResponses"]
        assert response["StatusCode"] == "405"
        assert response["ResponseParameters"] == {"method.response.header.Allow": "'POST'"}


def _authorization_server(template: Template) -> dict:
    documents = [
        _static_document(m["Properties"])
        for logical_id, m in _resources(template, "AWS::ApiGateway::Method").items()
        if "oauthauthorizationserver" in logical_id or "openidconfiguration" in logical_id
    ]
    assert len(documents) == 2 and documents[0] == documents[1]
    return documents[0]


def test_authorization_server_metadata_lets_claude_identify_itself(gateway):
    document = _authorization_server(gateway)
    # RFC 8414: must equal the URL clients looked it up under, not Cognito's issuer.
    assert document["issuer"] == f"https://{DOMAIN}"
    # Claude needs both of these before it uses its metadata document.
    assert document["client_id_metadata_document_supported"] is True
    assert document["token_endpoint_auth_methods_supported"] == ["none"]
    assert document["code_challenge_methods_supported"] == ["S256"]
    assert document["authorization_endpoint"].endswith("/oauth2/authorize")
    assert document["token_endpoint"].endswith("/oauth2/token")
    assert document["jwks_uri"].endswith("/.well-known/jwks.json")
    assert document["scopes_supported"] == [f"https://{DOMAIN}/{name}/mcp/invoke" for name in SERVERS]
    assert "registration_endpoint" not in document  # open registration stays off


def test_the_mcp_client_accepts_our_metadata(gateway):
    """The SDK's own parsing and issuer check, as a client runs them during discovery."""
    (protected_resource,) = [
        ProtectedResourceMetadata.model_validate(_static_document(m["Properties"]))
        for logical_id, m in _resources(gateway, "AWS::ApiGateway::Method").items()
        if "protectedresourceexample" in logical_id
    ]
    document = _authorization_server(gateway)
    metadata = OAuthMetadata.model_validate(
        {k: v.replace("TOKEN", "x.example.com") if isinstance(v, str) else v for k, v in document.items()}
    )
    validate_metadata_issuer(metadata, str(protected_resource.authorization_servers[0]))
    assert should_use_client_metadata_url(metadata, "https://claude.ai/oauth/mcp-oauth-client-metadata")


def test_metadata_route_is_public_mock_with_rfc9728_json(gateway):
    methods = _resources(gateway, "AWS::ApiGateway::Method")
    prm = [
        m["Properties"]
        for logical_id, m in methods.items()
        if m["Properties"]["HttpMethod"] == "GET" and "protectedresource" in logical_id
    ]
    assert len(prm) == len(SERVERS)
    for method in prm:
        document = _static_document(method)
        name = document["resource"].split("/")[3]
        assert document["resource"] == f"https://{DOMAIN}/{name}/mcp"
        assert document["authorization_servers"] == [f"https://{DOMAIN}"]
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
        assert source[-1] in {f"/POST/{name}/mcp" for name in SERVERS}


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


def test_issuer_is_the_pools_provider_url_unchanged(tmp_path):
    """Cognito's ProviderURL already starts with https://; adding it again breaks every sign-in."""
    built = stacks(tmp_path)
    auth = Template.from_stack(built["mcp-auth"]).to_json()
    issuer = auth["Outputs"]["Issuer"]["Value"]
    assert issuer["Fn::GetAtt"][1] == "ProviderURL"

    functions = Template.from_stack(built["mcp-gateway"]).find_resources("AWS::Lambda::Function")
    issuers = [
        f["Properties"]["Environment"]["Variables"]["MCP_ISSUER"]
        for f in functions.values()
        if "MCP_ISSUER" in f["Properties"].get("Environment", {}).get("Variables", {})
    ]
    assert issuers and all("https://" not in json.dumps(i) for i in issuers)
