import aws_cdk as cdk
from aws_cdk.assertions import Annotations, Match, Template

from app import build_app
from config import SERVERS

ENV = cdk.Environment(account="123456789012", region="us-east-1")


def _stacks():
    app = build_app(nag=True, env=ENV)
    return {s.node.id: s for s in app.node.children if isinstance(s, cdk.Stack)}


def test_one_scope_per_server():
    template = Template.from_stack(_stacks()["mcp-auth"])
    template.has_resource_properties(
        "AWS::Cognito::UserPoolResourceServer",
        {
            "Identifier": "mcp",
            "Scopes": [
                {"ScopeName": s.scope_name, "ScopeDescription": Match.any_value()} for s in SERVERS
            ],
        },
    )


def test_user_pool_requires_mfa_and_blocks_self_signup():
    template = Template.from_stack(_stacks()["mcp-auth"])
    template.has_resource_properties(
        "AWS::Cognito::UserPool",
        {
            "MfaConfiguration": "ON",
            "AdminCreateUserConfig": {"AllowAdminCreateUserOnly": True},
        },
    )


def test_every_server_route_requires_jwt_and_its_scope():
    template = Template.from_stack(_stacks()["mcp-servers"])
    for spec in SERVERS:
        template.has_resource_properties(
            "AWS::ApiGatewayV2::Route",
            {
                "RouteKey": f"ANY /{spec.name}/mcp",
                "AuthorizationType": "JWT",
                "AuthorizationScopes": [spec.full_scope],
            },
        )


def test_gateway_has_logging_and_throttling():
    template = Template.from_stack(_stacks()["mcp-gateway"])
    template.has_resource_properties(
        "AWS::ApiGatewayV2::Stage",
        {
            "AccessLogSettings": Match.object_like({"DestinationArn": Match.any_value()}),
            "DefaultRouteSettings": Match.object_like({"ThrottlingRateLimit": 50}),
        },
    )


def test_cdk_nag_has_no_unsuppressed_errors():
    for stack in _stacks().values():
        errors = Annotations.from_stack(stack).find_error(
            "*", Match.string_like_regexp("AwsSolutions-.*")
        )
        assert errors == [], f"{stack.node.id}: {[e.entry.data for e in errors]}"
