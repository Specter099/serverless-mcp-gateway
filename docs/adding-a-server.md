# Adding a server

A server is a folder under `servers/`. The CDK app finds every `servers/*/server.toml` on its
own; there is no registry to edit. Folders whose names start with `_` or `.` are skipped.

## 1. Scaffold

```bash
cd ~/serverless-mcp-gateway
make new-server NAME=weather-tools
```

Names must be lowercase kebab-case, start with a letter, and be at most 32 characters. The name
becomes the URL path (`/weather-tools/mcp`), the Cognito resource server and the scope.

## 2. Write tools in `server.py`

```python
from typing import Annotated

from pydantic import Field

from mcp_gateway import create_server

mcp = create_server("weather-tools", description="Forecasts by city.")


@mcp.tool()
def forecast(city: Annotated[str, Field(description="City name", max_length=100)], days: int = 3) -> str:
    """Return a short forecast."""
    ...
```

The contract: `server.py` defines a module-level `mcp = create_server("<name>", ...)` and registers
tools with the SDK's `@mcp.tool()`. Type hints become the JSON input schema, and the SDK rejects
arguments that do not match it before your function runs. `create_server` fixes the transport
(stateless, JSON responses), auth, audit middleware, Host/Origin validation, cache hints and a
name-sorted tool list. You cannot override those through it.

## 3. Describe it in `server.toml`

```toml
name = "weather-tools"             # must equal the folder name
description = "Forecasts by city"  # also used as resource_name in the metadata document
memory_mb = 512                    # 128-10240
timeout_seconds = 25               # 1-29 (API Gateway's integration timeout is 29 s)
reserved_concurrency = 5           # optional
scopes = ["read", "write"]         # optional extra scopes (see below)
allowed_groups = ["admins"]        # optional: only these Cognito groups may use the server
parameters = ["/mcp/weather-tools/api-key"]  # SSM parameters this server may read

[environment]                      # optional, non-secret only
UNITS = "metric"
```

Discovery rejects unknown keys. It also rejects environment keys that start with `MCP_`, `AWS_`,
`LAMBDA_`, `POWERTOOLS_` or `_`, and keys that look like secrets (`*TOKEN*`, `*SECRET*`,
`*PASSWORD*`, `*API_KEY*` and similar).

Without `allowed_groups`, every user in the pool can use the server. Set it for anything that returns
credentials or private data. [auth.md](auth.md#who-may-use-which-server) shows how to add people.

## 4. Secrets

Put secrets in SSM Parameter Store as `SecureString`. List them under `parameters`, then read them
at runtime:

```python
from mcp_gateway import get_parameter

api_key = get_parameter("/mcp/weather-tools/api-key")  # decrypted, cached 5 minutes
```

The role may read only the listed names (`ssm:GetParameter` on exactly those ARNs), and
`get_parameter` refuses any name not in the list. If a parameter uses a customer managed KMS key,
grant `kms:Decrypt` on that key in `infra.py`.

## 5. Optional: `infra.py`

```python
def configure(function, stack):
    # Runs inside the gateway stack after the function is created.
    my_table.grant_read_data(function)
```

Use it for IAM grants and extra resources. Any new S3 bucket must be named
`{purpose}-{account-id}-{region}-an`.

## 6. Optional: `requirements.txt`

Packages listed here are installed into the function's own asset with the same cross-platform,
binary-only options as the layer, and with `--no-deps`. Pin every package, transitive
dependencies included, ideally with hashes (`pip-compile --generate-hashes`). Packages already
in the layer (`mcp`, `pydantic`, `starlette`, `PyJWT`, `cryptography`, Powertools) do not need
listing.

## 7. Optional per-tool scopes

`scopes = ["write"]` creates `https://{domain}/{name}/mcp/write` on the server's resource server
and allows the app client to request it. To enforce it in a tool:

```python
from mcp_gateway import require_scope


@mcp.tool()
def delete_report(report_id: str) -> str:
    require_scope("write")  # returns a tool error unless the token carries .../write
    ...
```

The edge authorizer checks only `invoke`. Per-tool scopes are checked in the function.

## 8. Test, run, deploy

```bash
cd ~/serverless-mcp-gateway
make test
```

```bash
cd ~/serverless-mcp-gateway
make run SERVER=weather-tools
```

```bash
cd ~/serverless-mcp-gateway
make deploy
```

`make run` serves `http://127.0.0.1:8000/weather-tools/mcp` with auth disabled. The switch
(`MCP_AUTH_DISABLED`) is ignored whenever `AWS_LAMBDA_FUNCTION_NAME` is set, so it cannot
take effect in Lambda. A deployed function with no issuer then fails at startup instead
of serving unauthenticated traffic.

Writing tests for your server: `tests/test_protocol.py` shows how to drive the real ASGI app
in process with signed test tokens.
