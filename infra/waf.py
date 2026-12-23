"""AWS WAF: rule helpers shared by both web ACLs, and the user pool's web ACL."""

from __future__ import annotations

from aws_cdk import Stack
from aws_cdk import aws_cognito as cognito
from aws_cdk import aws_wafv2 as wafv2

# Requests per client IP per 5 minutes to the sign-in pages and token endpoint.
# A sign-in with TOTP is about 10. Clients such as claude.ai share egress IPs, but
# they only reach this pool to exchange or refresh a token.
USER_POOL_RATE_LIMIT = 300


def visibility(name: str) -> wafv2.CfnWebACL.VisibilityConfigProperty:
    return wafv2.CfnWebACL.VisibilityConfigProperty(
        cloud_watch_metrics_enabled=True, metric_name=name, sampled_requests_enabled=True
    )


def managed_rule(priority: int, name: str) -> wafv2.CfnWebACL.RuleProperty:
    return wafv2.CfnWebACL.RuleProperty(
        name=name,
        priority=priority,
        override_action=wafv2.CfnWebACL.OverrideActionProperty(none={}),
        statement=wafv2.CfnWebACL.StatementProperty(
            managed_rule_group_statement=wafv2.CfnWebACL.ManagedRuleGroupStatementProperty(
                vendor_name="AWS", name=name
            )
        ),
        visibility_config=visibility(name),
    )


def rate_rule(priority: int, limit: int) -> wafv2.CfnWebACL.RuleProperty:
    return wafv2.CfnWebACL.RuleProperty(
        name="RateLimitPerIp",
        priority=priority,
        action=wafv2.CfnWebACL.RuleActionProperty(block={}),
        statement=wafv2.CfnWebACL.StatementProperty(
            rate_based_statement=wafv2.CfnWebACL.RateBasedStatementProperty(
                aggregate_key_type="IP", limit=limit
            )
        ),
        visibility_config=visibility("RateLimitPerIp"),
    )


def add_user_pool_waf(stack: Stack, user_pool: cognito.UserPool) -> None:
    """Slow password and TOTP guessing, and drop known-bad sources, before Cognito sees them.

    The common rule set is left out: it matches loopback URLs, and native clients send
    ``redirect_uri=http://localhost:...`` in the authorize query string. So is the anonymous
    IP list: it blocks cloud hosting ranges, where hosted MCP clients run.
    """
    acl = wafv2.CfnWebACL(
        stack,
        "UserPoolWebAcl",
        scope="REGIONAL",
        default_action=wafv2.CfnWebACL.DefaultActionProperty(allow={}),
        visibility_config=visibility(f"{stack.stack_name}-user-pool"),
        rules=[
            rate_rule(0, USER_POOL_RATE_LIMIT),
            managed_rule(1, "AWSManagedRulesAmazonIpReputationList"),
            managed_rule(2, "AWSManagedRulesKnownBadInputsRuleSet"),
        ],
    )
    wafv2.CfnWebACLAssociation(
        stack,
        "UserPoolWebAclAssociation",
        resource_arn=user_pool.user_pool_arn,
        web_acl_arn=acl.attr_arn,
    )
