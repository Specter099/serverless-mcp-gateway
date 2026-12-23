# Architecture

## Stacks

| Stack | Contents |
| --- | --- |
| `{prefix}-auth` | Cognito user pool (Essentials plan, managed login on a Cognito prefix domain), one resource server per MCP server, one public app client, the CIMD policy for Claude, groups from `allowed_groups`, managed login branding, WAF web ACL |
| `{prefix}-gateway` | Regional REST API on the custom domain, ACM certificate and Route 53 alias (or an existing certificate), Cognito authorizer, per-server routes, metadata routes (protected resource and authorization server), request validator, gateway responses, the runtime layer, one Lambda + role + log group per server, WAF web ACL, alarm topic and alarms |

The auth stack does not depend on the gateway stack. Resource server identifiers are computed
from `gateway.toml` (`https://{domain_name}/{name}/mcp`), so the gateway's URL is known before
the gateway exists. The gateway stack imports the user pool (ARN and provider URL) and its login domain.

The REST API and the server functions share one stack on purpose. Spreading REST API methods
across stacks causes dependency cycles and deployments that do not pick up new methods.
The cost is CloudFormation's 500-resource limit per stack. The gateway stack has 29 shared
resources, and each server adds 14 more (function, role, policy, log group, four API
resources, three methods, permission, two alarms). Measured at synth: 43 resources with one
server, 71 with three. That puts the ceiling near 33 servers. Plan for about 30 to leave room
for resources added by `infra.py` hooks.

## Request path

1. The client calls `https://{domain}/{name}/mcp` over TLS 1.3 (TLS 1.2 minimum,
   `SecurityPolicy_TLS13_1_2_PFS_PQ_2025_09`, endpoint access mode `STRICT`). The
   `execute-api` endpoint is disabled, so the custom domain is the only way in.
2. WAF (optional, on by default) applies a per-IP rate limit, the Amazon IP reputation list,
   the known-bad-inputs rule group and a body size limit.
3. The request validator requires an `Authorization` header and, for JSON bodies, a single
   JSON object with `"jsonrpc": "2.0"`.
4. The Cognito authorizer validates the token and requires the scope
   `https://{domain}/{name}/mcp/invoke`. Only `POST` gets this far; API Gateway answers every other
   method with a static `405`. A token for another server, an ID token or no token
   stops here with a `401` or `403`, and the function is never invoked.
5. The Lambda proxy integration invokes that server's function. Its resource policy allows only
   `.../{stage}/POST/{name}/mcp`.
6. Inside the function, the [Lambda Web Adapter](https://github.com/awslabs/aws-lambda-web-adapter)
   (layer, `AWS_LAMBDA_EXEC_WRAPPER=/opt/bootstrap`) has started `run.sh`, which runs uvicorn on
   `127.0.0.1:8080`. The adapter waits for `GET /healthz`, then turns each API Gateway event into
   an HTTP request to the app. REST proxy events carry the request path (`/{name}/mcp`)
   without the stage name.
7. The app is the SDK's streamable-HTTP Starlette app (`stateless_http=True`,
   `json_response=True`). Before any MCP handling it:
   - validates `Host` (the custom domain only) and `Origin` (none, or one listed in `allowed_origins`),
   - verifies the bearer token again (see [auth.md](auth.md)); the SDK answers `401`/`403` with
     `WWW-Authenticate: Bearer ... resource_metadata="https://{domain}/.well-known/oauth-protected-resource/{name}/mcp"`.
8. The SDK routes by protocol era. A request whose `MCP-Protocol-Version` header names
   2026-07-28 is handled as one self-contained exchange (the `_meta` envelope and the
   `Mcp-Method`/`Mcp-Name` headers are checked). Older clients send `initialize` and then
   requests, and the stateless legacy path answers without issuing a session ID.
9. The audit middleware wraps each `tools/call`. The tool runs, and the JSON response goes back
   through the adapter and API Gateway.

## Discovery

`GET /.well-known/oauth-protected-resource/{name}/mcp` returns RFC 9728 metadata from an
API Gateway MOCK integration. No Lambda is involved.

```json
{
  "resource": "https://mcp.example.com/example/mcp",
  "authorization_servers": ["https://mcp.example.com"],
  "scopes_supported": ["https://mcp.example.com/example/mcp/invoke"],
  "bearer_methods_supported": ["header"],
  "resource_name": "Example MCP server with echo and add tools"
}
```

Clients then read `GET /.well-known/oauth-authorization-server` or
`GET /.well-known/openid-configuration`, the same static JSON from MOCK integrations. It points at Cognito's endpoints. [auth.md](auth.md#authorization-server-metadata-built)
explains why the gateway does not send clients to Cognito's own document.

Edge `401`s come from API Gateway gateway responses, and those are API-wide, so they cannot name a
per-server `resource_metadata` URL. They carry a static `WWW-Authenticate: Bearer error="invalid_token"`.
MCP clients then fall back to the well-known URL derived from the server URL, which the
MCP authorization spec requires them to support. `401`s from the function do carry
`resource_metadata`.

## Runtime layer and packaging

`make build` produces:

- `build/layer/python/`: the `mcp_gateway` package plus the dependencies pinned with hashes in
  `requirements/runtime.txt` (`mcp`, `PyJWT[crypto]`, `aws-lambda-powertools` and their
  dependencies). Installed with `pip install --platform manylinux2014_aarch64 --platform
  manylinux_2_28_aarch64 --platform manylinux_2_34_aarch64 --implementation cp
  --python-version 3.13 --only-binary=:all: --no-deps`. Only prebuilt wheels are used, so no
  Docker or cross-compiler is needed. About 36 MB unzipped.
- `build/functions/<name>/`: the server's files (minus `infra.py`), `run.sh`, and the
  packages from its optional `requirements.txt`, installed the same way.

`boto3` is not packaged; the Lambda Python runtime provides it.

## Configuration

`gateway.toml` holds every deployment setting, each commented. Any key can be overridden
with CDK context (`-c key=value`; lists as JSON or comma-separated), and `-c config=other.toml`
switches files. Synthesis performs no lookups: the hosted zone is referenced by ID and name.
