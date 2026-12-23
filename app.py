#!/usr/bin/env python3
"""CDK entry point: ``{prefix}-auth`` (Cognito) and ``{prefix}-gateway`` (API + servers)."""

from __future__ import annotations

import os
from pathlib import Path

import aws_cdk as cdk
from cdk_nag import AwsSolutionsChecks

from infra.auth_stack import AuthStack
from infra.config import ROOT, load_config
from infra.gateway_stack import GatewayStack
from infra.servers import SERVERS_DIR, discover

DEFAULT_ASSET_ROOT = ROOT / "build"


def build_app(
    *,
    env: cdk.Environment | None = None,
    context: dict | None = None,
    asset_root: Path | None = None,
    servers_dir: Path | None = None,
    nag: bool = True,
) -> cdk.App:
    app = cdk.App(context=context or {})
    env = env or cdk.Environment(
        account=os.getenv("CDK_DEFAULT_ACCOUNT"), region=os.getenv("CDK_DEFAULT_REGION")
    )
    if not env.account or not env.region:
        raise SystemExit(
            "No AWS account/region resolved. Configure AWS credentials, or for a credential-free "
            "synth set CDK_DEFAULT_ACCOUNT and CDK_DEFAULT_REGION (make synth does this)."
        )
    config = load_config(app)
    servers = discover(servers_dir or SERVERS_DIR)
    assets = Path(app.node.try_get_context("asset_root") or asset_root or DEFAULT_ASSET_ROOT)

    auth = AuthStack(app, f"{config.name_prefix}-auth", config=config, servers=servers, env=env)
    GatewayStack(
        app,
        f"{config.name_prefix}-gateway",
        config=config,
        servers=servers,
        user_pool=auth.user_pool,
        login_url=auth.login_url,
        asset_root=assets,
        env=env,
    )
    if nag:
        cdk.Aspects.of(app).add(AwsSolutionsChecks(verbose=True))
    return app


if __name__ == "__main__":
    build_app().synth()
