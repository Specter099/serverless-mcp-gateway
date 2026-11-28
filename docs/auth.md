# Auth

## Model

- **One user pool** (`{prefix}-auth`) on the **Essentials** feature plan with managed login
  (`ManagedLoginVersion.NEWER_MANAGED_LOGIN`) on a Cognito prefix domain
  (`{prefix}-{account-id}.auth.{region}.amazoncognito.com` unless `cognito_domain_prefix` is set).
  Self sign-up is off. TOTP MFA is required. Passwords must be at least 14 characters with
  all four character classes. Recovery is by email only. Deletion protection is on, and the
  pool is retained if the stack is deleted.
- **One resource server per MCP server.** Its identifier is the server's canonical URL,
  `https://{domain}/{name}/mcp`, and its one built-in scope is `invoke`, so the full scope string
  is `https://{domain}/{name}/mcp/invoke`. Extra scopes from `server.toml` are added next to it.
- **One pre-registered public app client**: authorization code grant, no secret, scopes
  `openid` plus every server's scopes, callback URLs from `gateway.toml`. Access and ID tokens
  last 15 minutes and refresh tokens 30 days (configurable). Token revocation and
  `prevent_user_existence_errors` are on. Cognito does not force PKCE, but MCP clients
  are required to use it.

## Audience binding

A client should send `resource=https://{domain}/{name}/mcp` (RFC 8707) to `/oauth2/authorize`.
Per Cognito's documentation, managed login then sets the access token's `aud` to that URL,
and refreshes carry the `aud` over. Cognito accepts **one resource per authorization request**,
so a client that talks to two servers authorizes once per server. Without `resource`, a Cognito
access token has no `aud` at all.

The function refuses tokens without `aud` and tokens whose `aud` is not its own URL. A token
issued for one server therefore cannot be replayed against another, even if a client
over-asks for scopes.

## The two gates

| | Edge: API Gateway Cognito authorizer | Function: `CognitoTokenVerifier` + SDK |
| --- | --- | --- |
| Signature, issuer, expiry | yes | yes (PyJWT, RS256, JWKS cached per process for 1 h) |
| Scope `.../{name}/mcp/invoke` | yes (`authorization_scopes` on the method) | yes (`AuthSettings.required_scopes` → `403 insufficient_scope`) |
| `token_use == "access"` | n/a (scopes imply access token) | yes |
| Audience == this server's URL | no | yes (SDK `validate_token_resource=True`; missing `aud` refused by the verifier too) |
| Response on failure | static `401`/`403` gateway response | `401`/`403` with `WWW-Authenticate` and `resource_metadata` |

The function never skips its check on the grounds that the edge already ran: the edge
does not check audience, and the function should not trust whoever invokes it.
Verified in tests against `mcp` 2.3.0: with `validate_token_resource=True`, the SDK itself also
rejects a token whose reported resource is `None` (`tests/test_runtime.py`).

No JWT parsing or crypto is hand-written. PyJWT does decoding and verification, and
`jwt.PyJWKClient` fetches keys.

## Client registration

### v1: pre-registered client (built)

Give MCP clients the `ClientId` output of the auth stack. The default callback URLs are:

- `http://localhost:6274/oauth/callback`: MCP Inspector.
- `https://claude.ai/api/mcp/auth_callback`: taken from a public issue report. **Verify it
  against Anthropic's current connector documentation before relying on it.**

Add others in `gateway.toml` (`callback_urls`) and redeploy.

### Client ID metadata documents (CIMD): post-deploy, not built

Cognito supports CIMD on the Essentials and Plus plans, but `aws-cdk-lib` 2.278.0 has no
construct or CloudFormation property for it, so this repo cannot manage it. If you want it,
enable it after deploy in the Cognito console for the user pool. Treat it as drift outside
CloudFormation, and record what you changed.

### Dynamic client registration (DCR): post-deploy, off by default

Also no CloudFormation/CDK support in 2.278.0. Per Cognito's documentation (Oct 2026) and a
Nov 2026 write-up, DCR lives in the console under the user pool's **Applications → MCP
authentication** settings. The registration endpoint is `/oauth2/register` on the managed login
domain and is advertised as `registration_endpoint` in the OIDC discovery document. With open
registration off, registration needs an access token with the `aws.cognito/dcr/register` scope.

**Leave open registration off.** Anyone who can reach the domain could create clients, which
leads to client sprawl. If you enable it, rate-limit `/oauth2/register` with WAF, and never allow
`aws.cognito.signin.user.admin` or the client-credentials grant for anonymous registrants.

Open report, unconfirmed: Claude may fall back to DCR against Cognito even when CIMD is enabled
(`anthropics/claude-ai-mcp` issue 1372). If Claude fails to connect with DCR off, that is the
first thing to check. See [live-verification.md](live-verification.md).

## Users

The pool has no self sign-up. Create users as an administrator:

```bash
cd ~/serverless-mcp-gateway
aws cognito-idp admin-create-user --user-pool-id "$USER_POOL_ID" --username "user@example.org" --user-attributes Name=email,Value=user@example.org Name=email_verified,Value=true
```

On first sign-in through managed login, the user sets a password and enrols a TOTP device.

## Local development

`make run` sets `MCP_AUTH_DISABLED=1`, binds `127.0.0.1` and accepts only loopback `Host`/`Origin`.
The switch is ignored, with a warning, whenever `AWS_LAMBDA_FUNCTION_NAME` is set, and
`create_server` refuses to build an unauthenticated server inside Lambda.
