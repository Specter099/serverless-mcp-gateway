# Decisions

Short records of the v1 design choices (D1–D10 of the v1 scope) and of the calls made while
building it.

## D1. Official MCP SDK on Lambda through the Lambda Web Adapter

The repo contains no protocol code. `mcp` 2.4.1's `MCPServer.streamable_http_app(stateless_http=True,
json_response=True)` serves the 2026-07-28 stateless protocol (per-request `_meta` envelope,
`Mcp-Method`/`Mcp-Name` headers, `server/discover`, `resultType`) and the older handshake
protocol from one endpoint. In-process tests confirm both. The adapter runs the unmodified
ASGI app under uvicorn. Python 3.13 on arm64. The runtime is one constant in
`mcp_gateway_cdk/constants.py`.

*Build-time findings:* `FastMCP` is now `mcp.server.mcpserver.MCPServer`. With
`validate_token_resource=True`, the SDK's bearer backend refuses a token whose resource is
`None`. In stateless mode the legacy `initialize` answers without a session ID, and later
requests work without one. Middleware sees `tools/call` with raw `ctx.params` in both eras,
and the authenticated user is on `ctx.request.scope["user"]`.

## D2. REST API, Regional, custom domain only

REST rather than HTTP API, because WAF attaches only to REST APIs and response streaming
(planned) is REST-only. `disable_execute_api_endpoint=True`. TLS policy
`SecurityPolicy_TLS13_1_2_PFS_PQ_2025_09` was chosen as the newest TLS 1.3-capable Regional
policy in `aws-cdk-lib` 2.278.0 (when it was chosen) that keeps TLS 1.2 as the minimum. Enhanced policies require
an endpoint access mode, and `STRICT` was chosen.

## D3. Two token gates

Edge: Cognito authorizer with the server's scope. Function: `CognitoTokenVerifier` (PyJWT,
cached `PyJWKClient`) plus SDK audience and scope enforcement. Neither trusts the other.

## D4. One resource server per server, URL identifiers

Identifier `https://{domain}/{name}/mcp`, scope `invoke`. Derived from config so the auth stack
is independent of the gateway stack. Custom domain required.

## D5. One public client, shared through a CIMD policy; DCR off

`aws-cdk-lib` 2.279.0 added `CfnCIMDPolicy`, so Claude's metadata documents are allowed by exact URL and
map to the one client. Other clients use its ID directly. DCR stays off: it lets strangers
create clients.

## D6. Cognito Essentials with managed login

Essentials is the minimum plan for the MCP-related features. MFA is required (TOTP, or a passkey
that verifies the person),
there is no self sign-up, and the pool is retained.

## D7. Static metadata from MOCK integrations

There is no discovery Lambda. That includes the authorization server metadata: the gateway serves
its own copy, because Cognito's does not tell clients that public clients are accepted. Gateway responses are API-wide, so edge `401`s cannot name
per-server metadata, and clients use the well-known fallback.

## D8. Servers are folders

Auto-discovered from `servers/*/server.toml`. `create_server()` applies the fixed choices.
`make new-server` scaffolds one, and `make run` runs one locally.

## D9. Two stacks; Docker-free layer

The API and the servers share a stack to avoid REST API cross-stack cycles. The layer is
built with pip's cross-platform options from a hash-pinned lock.

## D10. Guardrails

Audit middleware, SSM parameters, per-server roles, WAF (common rule set off), alarms,
cdk-nag, and a pinned supply chain.

## D11. Only POST reaches a server

Every other method gets a static `405`. The transport is stateless, so there is no GET stream to
open. `mcp` 2.3.0 opened one anyway and held it until the function timed out; 2.4.1 answers `405`
itself, and the edge now does so without starting a function.

## D12. Groups are checked in the function

API Gateway's Cognito authorizer cannot check group membership. The function drops the scopes of a
caller outside `allowed_groups`, so the SDK answers `403`. A `401` would make clients sign in
again for nothing.

## D13. Installable as a package

A server that belongs to another repo (the pipeline console, for example) lives there and imports
this one, so its code is not copied here and the framework is not copied there. `build_app` and `build` take
the other repo's `servers_dir`; settings are a `GatewayConfig` object.

## D14. Passkeys next to password and TOTP

`WebAuthnFactorConfiguration` is `MULTI_FACTOR_WITH_USER_VERIFICATION`, so MFA stays required and a passkey
satisfies it alone. Client certificates (mTLS) were considered: Claude's hosted apps do not list them as a
supported sign-in, and API Gateway applies them to the whole domain.

## Calls made during the build

- **Lockfiles are `requirements/*.txt`** (pip-compile output with hashes, from `*.in`) rather
  than `*.lock`, so Dependabot's pip-compile support recognises them.
- **`timeout_seconds` is capped at 29** and defaults to 25, because the REST API integration
  timeout is 29 s by default. A longer Lambda timeout would be dead time.
- **API Gateway account logging role is managed by default** (`manage_api_gateway_account_role`).
  API Gateway documents that CloudWatch logging (access logs included) needs the Region-wide
  CloudWatch Logs role ARN in the account settings. The role is retained on delete, and
  managing it can be turned off.
- **Execution logging at `ERROR`, data trace off.** This satisfies cdk-nag APIG6 without
  logging bodies or tokens.
- **Alarm topic uses a customer managed key (`CfnKey`).** CloudWatch alarms cannot publish to a
  topic encrypted with the AWS managed `aws/sns` key, because its key policy does not admit
  service principals.
- **Server roles are hand-built.** Each gets an inline policy for its own log group, plus X-Ray.
  This avoids the `AWSLambdaBasicExecutionRole` managed policy, so IAM4 is fixed rather than
  suppressed.
- **Request validation:** `Authorization` header required, plus a minimal JSON-RPC envelope
  model. This satisfies APIG2 meaningfully without duplicating SDK validation.
- **The verifier refuses tokens without `aud` itself**, in addition to the SDK's resource check
  (which also refuses them, as verified). That is defence in depth at no cost.
- **Environment keys that look like secrets are rejected at synth**, which turns the "no secrets in
  environment variables" rule into a check.
- **`require_scope()` for per-tool scopes** was small enough to build, so it is built rather than
  left on the roadmap.
- **Tool list is name-sorted** and `tools/list`/`server/discover` carry a `private` cache hint with
  TTL 0 by default, so clients should not share or reuse listings across users.
- **The only AWS account ID in the repo** is `753240598075`, the public publisher account of the
  Lambda Web Adapter layer. `123456789012` appears only as the documented dummy account
  for credential-free synth and in tests.
