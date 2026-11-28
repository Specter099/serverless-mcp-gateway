# serverless-mcp-gateway

A reusable AWS pattern for hosting many [MCP](https://modelcontextprotocol.io) servers behind **one** Cognito user pool and **one** API Gateway, using only serverless services. Written in AWS CDK (Python).

```
MCP client ──OAuth 2.1 (auth code + PKCE)──▶ Cognito user pool (one resource-server scope per MCP server)
    │
    └─ Bearer token ─▶ API Gateway HTTP API ── JWT authorizer (issuer + client + per-route scope)
                          ├─ /.well-known/oauth-protected-resource   (public discovery)
                          ├─ /example/mcp  ─▶ Lambda (example server)
                          └─ /<your-server>/mcp ─▶ Lambda (your server)
```

## Why this shape

- **Auth once.** Servers contain no auth code. API Gateway validates the JWT and the route's scope before your Lambda runs.
- **Least privilege per server.** Each server gets its own scope (`mcp/<name>.invoke`), so a token for one server can't call another.
- **Adding a server is one entry.** Add a `ServerSpec` to `config.py`; the scope, Lambda, and route are generated.
- **Pay per request.** No idle compute.

## Stacks

| Stack | Contents |
|---|---|
| `mcp-auth` | Cognito user pool (MFA required, no self-signup), resource server + scopes, hosted-UI domain, public PKCE client |
| `mcp-gateway` | HTTP API, JWT authorizer, access logs, throttling, OAuth discovery Lambda |
| `mcp-shared` | Lambda layer with `mcp_lite`, a small stateless MCP handler |
| `mcp-servers` | One `McpServer` construct per entry in `config.py` (Lambda + authorized route) |

## Quick start

Requires Python 3.13+, Node 22+, and AWS credentials. Everything runs in a `.venv`.

```bash
cd serverless-mcp-gateway
make setup          # creates .venv, installs deps
make test           # unit tests + CDK assertions + cdk-nag
npx --yes aws-cdk@2 bootstrap   # once per account/region
make deploy
```

Then create a user (self-signup is disabled):

```bash
aws cognito-idp admin-create-user --user-pool-id <UserPoolId output> --username you@example.com
```

Stack outputs give you the API endpoint, client ID, and the authorization/token endpoints.

## Adding an MCP server

See [docs/adding-a-server.md](docs/adding-a-server.md). In short: copy `servers/example_server`, add a `ServerSpec` to `config.py`, `make deploy`.

## Limits worth knowing

- **Stateless, JSON-response only.** `mcp_lite` supports `initialize`, `ping`, `tools/list`, `tools/call`. No SSE streaming, sessions, resources, or prompts. If a server needs those, bring your own handler or see [docs/long-running.md](docs/long-running.md).
- **No dynamic client registration.** Cognito doesn't support RFC 7591. Clients are pre-registered; see [docs/client-registration.md](docs/client-registration.md).
- **API Gateway's integration timeout is 30 seconds** for HTTP APIs.
- **401 responses** come from API Gateway and don't include a `resource_metadata` hint. Clients that rely on it must fall back to the well-known URL.

## Docs

- [Architecture and auth flow](docs/architecture.md)
- [Adding a server](docs/adding-a-server.md)
- [Client registration](docs/client-registration.md)
- [Long-running and streaming servers](docs/long-running.md)

## Security

`cdk-nag` (AwsSolutions pack) runs in the test suite; every suppression carries a reason. Cognito deletion protection is on and the pool is retained on stack deletion; remove both deliberately if you want a throwaway environment.

## License

MIT
