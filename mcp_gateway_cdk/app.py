"""The CDK app: ``{prefix}-auth`` (Cognito) and ``{prefix}-gateway`` (API + servers).

Another repo that installs this package calls ``build_app`` with its own ``servers_dir`` and
``config``. See docs/using-as-a-package.md.
"""

from __future__ import annotations

import os
from pathlib import Path

import aws_cdk as cdk
from cdk_nag import AwsSolutionsChecks

from mcp_gateway_cdk.auth_stack import AuthStack
from mcp_gateway_cdk.config import ROOT, GatewayConfig, load_config
from mcp_gateway_cdk.gateway_stack import GatewayStack
from mcp_gateway_cdk.servers import SERVERS_DIR, discover

DEFAULT_ASSET_ROOT = ROOT / "build"


def build_app(
    *,
    env: cdk.Environment | None = None,
    context: dict | None = None,
    asset_root: Path | None = None,
    servers_dir: Path | None = None,
    config: GatewayConfig | None = None,
    nag: bool = True,
) -> cdk.App:
    """Without ``config``, settings come from ``gateway.toml`` with CDK context overrides."""
    app = cdk.App(context=context or {})
    env = env or cdk.Environment(
        account=os.getenv("CDK_DEFAULT_ACCOUNT"), region=os.getenv("CDK_DEFAULT_REGION")
    )
    if not env.account or not env.region:
        raise SystemExit(
            "No AWS account/region resolved. Configure AWS credentials, or for a credential-free "
            "synth set CDK_DEFAULT_ACCOUNT and CDK_DEFAULT_REGION (make synth does this)."
        )
    config = config or load_config(app)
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
