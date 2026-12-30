# Auth

## Model

- **One user pool** (`{prefix}-auth`) on the **Essentials** feature plan with managed login
  (`ManagedLoginVersion.NEWER_MANAGED_LOGIN`) on a Cognito prefix domain
  (`{prefix}-{account-id}.auth.{region}.amazoncognito.com` unless `cognito_domain_prefix` is set).
  Self sign-up is off. MFA is required: a password plus a TOTP code, or
  a passkey. Passwords must be at least 14 characters with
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
- **A web ACL on the pool** (`enable_user_pool_waf`): 300 requests per address per 5 minutes, which
  slows password and code guessing, plus the Amazon IP reputation and known-bad-inputs rules.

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
| `allowed_groups`, if the server sets it | no | yes (`403 insufficient_scope`) |
| Response on failure | static `401`/`403` gateway response | `401`/`403` with `WWW-Authenticate` and `resource_metadata` |

The function never skips its check on the grounds that the edge already ran: the edge
does not check audience or groups, and the function should not trust whoever invokes it.
Verified in tests against `mcp` 2.4.1: with `validate_token_resource=True`, the SDK itself also
rejects a token whose reported resource is `None` (`tests/test_runtime.py`).

No JWT parsing or crypto is hand-written. PyJWT does decoding and verification, and
`jwt.PyJWKClient` fetches keys.

## Client registration

### Claude: client ID metadata documents (built)

Claude publishes a metadata document and uses its URL as the client ID, so nobody has to copy
one. `client_metadata_urls` in `gateway.toml` lists the two documents this repo accepts, one for
claude.ai and its apps and one for Claude Code. The auth stack turns the list into a Cognito CIMD policy
(`AWS::Cognito::CIMDPolicy`) that ties those URLs to the app client above. Lifetimes and scopes come
from that client. Redirect URIs come from the document.

Cognito also accepts wildcard patterns, but this repo refuses them: anyone who can publish a
page that matches one could present themselves as a client. An empty list turns the feature off.

Claude uses its document only if the authorization server metadata lists both
`client_id_metadata_document_supported` and the `none` token endpoint auth method. Users report
that Cognito's own document lacks the second (`anthropics/claude-ai-mcp` issue 1372), so the
gateway serves its own, described next.

### Authorization server metadata (built)

`GET /.well-known/oauth-authorization-server` and `GET /.well-known/openid-configuration` return the
same static metadata from MOCK integrations, because clients differ in which they try first, and every server's protected resource metadata names the gateway as the
authorization server. The endpoints in it are Cognito's.

`issuer` in that document is `https://{domain}`, because RFC 8414 requires it to match the URL the
document was looked up under, and the MCP SDK's client checks that. Tokens still carry
Cognito's issuer in `iss`, which is what the edge authorizer and the function verify. MCP
clients treat access tokens as opaque, so they do not compare the two.

### Other clients: the pre-registered client (built)

Give them the `ClientId` output of the auth stack. The default callback URLs are
`http://localhost:6274/oauth/callback` (MCP Inspector) and
`https://claude.ai/api/mcp/auth_callback` (Claude, if you enter the client ID by hand). Add others in
`gateway.toml` (`callback_urls`) and redeploy.

### Dynamic client registration (DCR): off

`aws-cdk-lib` 2.279.0 can configure it (`CfnUserPool.dcr_configuration`), and this repo leaves it
off. With open registration, anyone who can reach the domain can create clients, and those
count toward the pool's client quota. If you enable it, rate-limit `/oauth2/register` with WAF,
and never allow `aws.cognito.signin.user.admin` or the client-credentials grant for anonymous
registrants.

## Who may use which server

By default every user in the pool can use every server. To restrict one, list Cognito groups in its
`server.toml`:

```toml
allowed_groups = ["admins"]
```

The auth stack creates the groups, and you add people to them:

```bash
aws cognito-idp admin-add-user-to-group --user-pool-id "$USER_POOL_ID" --username "user@example.org" --group-name admins
```

The function checks the token's `cognito:groups` claim. Anyone else gets `403 insufficient_scope`,
and the log says why. A change of membership takes effect when the person's token is next
refreshed, so within `access_token_minutes`. To cut someone off sooner, remove them and also
sign them out with `admin-user-global-sign-out`.

Set this for any server that hands out credentials or secrets.

## Users

The pool has no self sign-up. Create users as an administrator:

```bash
cd ~/serverless-mcp-gateway
aws cognito-idp admin-create-user --user-pool-id "$USER_POOL_ID" --username "user@example.org" --user-attributes Name=email,Value=user@example.org Name=email_verified,Value=true
```

On first sign-in through managed login, the user sets a password and enrols a TOTP device.

### Passkeys

A passkey (Face ID, Touch ID, a security key) then replaces both. It has to verify the person, so it
counts as MFA. Cognito does not let anyone start with one, and does not offer one to users an
administrator created, so add it by hand:

1. Sign in once with the password and code, for example by connecting Claude.
2. In the same browser, open the `AddPasskeyUrl` output of the auth stack and follow the prompts. The page
   it returns to afterwards belongs to a client that did not ask for it, so an error there is expected.

The password and code stay as the way back in: Cognito requires another factor next to passkeys.
Passkeys are bound to the managed login host name. Changing `name_prefix` or `cognito_domain_prefix` after
people have registered makes them register again.

## Local development

`make run` sets `MCP_AUTH_DISABLED=1`, binds `127.0.0.1` and accepts only loopback `Host`/`Origin`.
The switch is ignored, with a warning, whenever `AWS_LAMBDA_FUNCTION_NAME` is set, and
`create_server` refuses to build an unauthenticated server inside Lambda.
