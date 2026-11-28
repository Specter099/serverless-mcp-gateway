# Architecture and auth flow

## Request flow

```mermaid
sequenceDiagram
    participant C as MCP client
    participant G as API Gateway (HTTP API)
    participant D as Discovery Lambda
    participant U as Cognito
    participant S as MCP server Lambda
    C->>G: GET /.well-known/oauth-protected-resource/example/mcp
    G->>D: invoke (no auth)
    D-->>C: authorization_servers = Cognito issuer, scopes_supported
    C->>U: authorization code + PKCE (scope mcp/example.invoke)
    U-->>C: access token
    C->>G: POST /example/mcp  (Authorization: Bearer ...)
    G->>G: validate issuer, client_id, expiry, scope
    G->>S: invoke
    S-->>C: JSON-RPC response
```

## Design decisions

- **JWT authorizer, not a Lambda authorizer.** Validation is done by API Gateway itself: no code to run or cache, no added latency or cost per request.
- **Scope per server.** Cognito resource server `mcp` defines `<name>.invoke` for each server; the route's `authorization_scopes` enforces it.
- **Routes live in the servers stack.** `McpServer` creates its `HttpRoute` in its own scope rather than via `api.add_routes`, which would place the route (and a Lambda permission referencing the API) in the gateway stack and create a cross-stack cycle.
- **Shared layer.** Protocol handling lives once in `lambda/shared/python/mcp_lite`, so server code is only tool definitions.
- **Single Cognito app client.** All servers share one public PKCE client. Split into per-server clients if you need different callback URLs or token lifetimes.
