#!/usr/bin/env python3
import os

import aws_cdk as cdk
from cdk_nag import AwsSolutionsChecks

from config import SERVERS
from stacks.auth_stack import AuthStack
from stacks.gateway_stack import GatewayStack
from stacks.servers_stack import ServersStack
from stacks.shared_stack import SharedStack

DEFAULT_CALLBACKS = ["http://localhost:6274/oauth/callback"]  # MCP Inspector


def build_app(nag: bool = True, env: cdk.Environment | None = None) -> cdk.App:
    app = cdk.App()
    env = env or cdk.Environment(
        account=os.getenv("CDK_DEFAULT_ACCOUNT"), region=os.getenv("CDK_DEFAULT_REGION")
    )
    if not env.account:
        raise SystemExit(
            "No AWS account resolved. Configure AWS credentials or set "
            "CDK_DEFAULT_ACCOUNT and CDK_DEFAULT_REGION."
        )
    prefix = app.node.try_get_context("name_prefix") or "mcp"
    callbacks = app.node.try_get_context("callback_urls") or DEFAULT_CALLBACKS

    auth = AuthStack(
        app,
        f"{prefix}-auth",
        servers=SERVERS,
        callback_urls=callbacks,
        # Cognito domain prefixes are unique per region; the account id makes it so.
        domain_prefix=f"{prefix}-{env.account}",
        env=env,
    )
    gateway = GatewayStack(
        app,
        f"{prefix}-gateway",
        user_pool=auth.user_pool,
        client=auth.client,
        scopes=list(auth.scopes.values()),
        env=env,
    )
    shared = SharedStack(app, f"{prefix}-shared", env=env)
    ServersStack(
        app,
        f"{prefix}-servers",
        servers=SERVERS,
        api=gateway.api,
        authorizer=gateway.authorizer,
        layer=shared.layer,
        env=env,
    )

    if nag:
        cdk.Aspects.of(app).add(AwsSolutionsChecks(verbose=True))
    return app


if __name__ == "__main__":
    build_app().synth()
