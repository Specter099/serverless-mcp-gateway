# Using it as a package

A repo can hold its own MCP servers and install this one for the rest: the stacks, the asset build
and the runtime. The package is not on PyPI; install it from Git.

```text
serverless-mcp-gateway[runtime] @ git+https://github.com/Specter099/serverless-mcp-gateway@main
```

`@main` takes every merge here at the next install. Use `@<commit>` to move by hand instead. Leave out
`[runtime]` if you never import `server.py` outside Lambda. Python 3.12 or later; the functions run on 3.13.

| Import | For |
| --- | --- |
| `mcp_gateway_cdk.app.build_app(servers_dir=, config=, asset_root=, env=, context=)` | the CDK app with both stacks |
| `mcp_gateway_cdk.config.GatewayConfig` | the settings of `gateway.toml`, with the same defaults |
| `mcp_gateway_cdk.build.build(servers_dir, out)` | the layer and function assets |
| `mcp_gateway_cdk.nag.suppress` | cdk-nag suppressions in an `infra.py` hook |
| `mcp_gateway.create_server` | in `server.py`, as in [adding-a-server.md](adding-a-server.md) |

The smallest app:

```python
from pathlib import Path

from mcp_gateway_cdk.app import build_app
from mcp_gateway_cdk.build import build
from mcp_gateway_cdk.config import GatewayConfig

servers = Path("mcp/servers")
out = Path("build/mcp")
build(servers, out)
config = GatewayConfig(
    domain_name="tools.example.com",
    hosted_zone_id="Z...",
    hosted_zone_name="example.com",
    name_prefix="tools",
)
build_app(servers_dir=servers, config=config, asset_root=out).synth()
```

- This deploys a gateway of its own: its own user pool, domain and API. Give each one its own
  `name_prefix` and `domain_name`. Two apps with the same prefix in one account and Region would
  overwrite each other's stacks.
- Only one gateway per account and Region needs `manage_api_gateway_account_role`.
- To add shared code to a function, copy it into `out/functions/<name>/` after `build`. That folder is
  on the function's import path.
