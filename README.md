# serverless-mcp-gateway

Host any number of [MCP](https://modelcontextprotocol.io) servers on AWS Lambda behind
**one Cognito user pool** and **one API Gateway REST API**. Adding a server means adding
a folder.

```
client ──TLS 1.3──▶ API Gateway (Regional, custom domain, WAF)
                     ├─ GET /.well-known/oauth-protected-resource/{name}/mcp   static JSON (MOCK)
                     ├─ GET /.well-known/oauth-authorization-server            static JSON (MOCK),
                     │      also at /.well-known/openid-configuration
                     └─ POST /{name}/mcp   Cognito authorizer, scope https://{domain}/{name}/mcp/invoke
                          ▼
                     Lambda (Python 3.13, arm64) per server
                       Lambda Web Adapter ─▶ uvicorn ─▶ official MCP SDK (mcp v2, stateless)
                                                       second token check incl. audience
```

- Servers use the official MCP Python SDK (`mcp` 2.4.1). The framework adds no protocol code.
  One endpoint serves both the stateless 2026-07-28 protocol and the older handshake protocol.
- Two token checks: the API Gateway Cognito authorizer checks the server's scope at the edge,
  and the function verifies the token again (signature, issuer, expiry, `token_use`, audience,
  scope).
- Claude connects without a client ID. A server can be limited to Cognito groups with one line in
  its `server.toml`.
- Each server gets its own Lambda function, IAM role, log group and Cognito resource server.
  The resource server identifier is the server's URL, which is also the token audience.
- Each tool call produces one audit event, holding an argument digest and never the arguments.

## Quick start

Commands assume the clone lives at `~/serverless-mcp-gateway`. You need Python 3.13 and
Node.js 22 (for the CDK CLI). Docker and AWS credentials are not needed until deploy.

1. Install the hash-pinned toolchain into `.venv`.

   ```bash
   cd ~/serverless-mcp-gateway
   make setup
   ```

2. Run the tests, lint and a credential-free synth.

   ```bash
   cd ~/serverless-mcp-gateway
   make lint test synth
   ```

3. Try the example server locally (auth off, loopback only).

   ```bash
   cd ~/serverless-mcp-gateway
   make run SERVER=example
   ```

4. Set your domain in `gateway.toml` (`domain_name`, and `hosted_zone_id`/`hosted_zone_name`
   or `certificate_arn`), then deploy. Bootstrap CDK once per account/Region first.

   ```bash
   cd ~/serverless-mcp-gateway
   make bootstrap
   make deploy
   ```

5. Create a user and connect a client: see [docs/auth.md](docs/auth.md) and
   [docs/operations.md](docs/operations.md).

## Add a server

```bash
cd ~/serverless-mcp-gateway
make new-server NAME=my-tools
```

Then edit `servers/my-tools/server.py`. See [docs/adding-a-server.md](docs/adding-a-server.md).

## Use it from another repo

Another repo can keep its MCP server next to the code it belongs to and install this repo as a
package for everything else. See [docs/using-as-a-package.md](docs/using-as-a-package.md).

## Layout

| Path | What it is |
| --- | --- |
| `app.py`, `mcp_gateway_cdk/` | CDK app: config loading, server discovery, asset build, auth and gateway stacks |
| `runtime/mcp_gateway/` | Runtime library in the Lambda layer: `create_server`, token verifier, audit, parameters |
| `servers/<name>/` | One MCP server each (`server.py`, `server.toml`, optional `infra.py`, `requirements.txt`) |
| `templates/server/` | What `make new-server` copies |
| `scripts/` | `build.py` (runs `mcp_gateway_cdk/build.py`, no Docker), `new_server.py` |
| `requirements/` | `*.in` inputs and hash-pinned `*.txt` lockfiles |
| `gateway.toml` | Deployment config (placeholders) |
| `tests/` | Runtime, protocol, CDK assertion and cdk-nag tests |

## Make targets

`setup`, `lock`, `build`, `lint`, `audit`, `test`, `synth`, `diff`, `deploy`, `destroy`,
`run SERVER=`, `new-server NAME=`, `clean`. Run `make help` for one-line descriptions.

## Docs

- [Architecture](docs/architecture.md)
- [Adding a server](docs/adding-a-server.md)
- [Using it as a package](docs/using-as-a-package.md)
- [Auth](docs/auth.md): Cognito, scopes, audience, client registration (CIMD and DCR)
- [Security](docs/security.md): what the framework covers, what you must do, what is not covered
- [Operations](docs/operations.md): deploy, users, logs, alarms, limits
- [Live verification](docs/live-verification.md): what only a real deployment can prove
- [Decisions](docs/decisions.md) and [Roadmap](docs/roadmap.md)

## Status

v1. Tested in process and synthesized, but **not yet deployed**: everything in
[docs/live-verification.md](docs/live-verification.md) is still open.

MIT licensed.
