# Live verification

Everything here was **not** provable in the build sandbox: there were no AWS credentials,
no Docker, no deploy. Each item needs a real deployment. Items marked *(config)* are
values taken from current documentation and pinned, but not exercised.

## Auth

- [ ] **`resource` yields the expected `aud`.** Authorize through managed login with
      `resource=https://{domain}/{name}/mcp` and decode the access token: `aud` must equal that
      URL exactly (no trailing slash, same case). Also check that a refresh keeps `aud`.
- [ ] **Without `resource`, the access token has no `aud`**, and the function returns `401`.
- [ ] **The Cognito authorizer accepts those tokens and the URL-style scopes.** A token with
      `https://{domain}/{name}/mcp/invoke` reaches the function. A token with only another
      server's scope gets an edge `401`/`403`, and the function is not invoked (no log line).
- [ ] **Scope validation with a resource-bound token.** Cognito requires custom scopes to belong
      to the resource server whose identifier equals `resource`. Confirm that requesting
      `openid` plus the matching `invoke` scope succeeds, and see what happens when a client
      requests scopes for several servers at once.
- [ ] **The CIMD policy deploys.** cdk-lib's bundled validator does not know
      `AWS::Cognito::CIMDPolicy` yet; that one finding is acknowledged in `auth_stack.py`.
- [ ] **Claude connects without a client ID**, on claude.ai and in Claude Code. In the access log,
      `clientId` should be the metadata document's URL. Check whether Claude sends `resource`.
- [ ] **Claude connects with the client ID entered by hand**, using
      `https://claude.ai/api/mcp/auth_callback`.
- [ ] **`cognito:groups` is present in a token requested with `resource`**, and survives a refresh.
      Cognito's documentation shows both claims in one sample token. Without it, `allowed_groups`
      refuses everyone, which is the safe way to fail.
- [ ] **The user pool web ACL does not block sign-in**, including a native client with a
      `http://localhost` redirect URI.
- [ ] **MCP Inspector connects** with `http://localhost:6274/oauth/callback`.
- [ ] **The gateway's authorization server metadata matches Cognito.** Compare
      `https://{domain}/.well-known/oauth-authorization-server` with
      `{issuer}/.well-known/openid-configuration`: the endpoints must be the same.
- [ ] **Managed login branding** (`CfnManagedLoginBranding`, `use_cognito_provided_values`)
      deploys and the sign-in page renders, with TOTP enrolment on first sign-in.
- [ ] Edge `401` gateway response carries the static `WWW-Authenticate` header, and clients
      still find the metadata through the well-known fallback.

- [ ] **Passkeys.** `AddPasskeyUrl` registers one after a password sign-in, the next sign-in offers it, and
      it is not followed by a TOTP prompt. Also check the sign-in Claude opens, which uses the CIMD client ID.

## Gateway and runtime

- [ ] **`GET` and `DELETE` on `/{name}/mcp` return `405` with `Allow: POST`**, and no function runs.
- [ ] **Both protocol eras work through API Gateway and the Web Adapter:** a 2026-07-28
      `server/discover`, `tools/list` and `tools/call`, and a 2025-06-18 `initialize` followed by
      `tools/call`, all against `https://{domain}/{name}/mcp`.
- [ ] **REST proxy paths reach the app as `/{name}/mcp`.** Read from the adapter source
      (it forwards the event's `path` field, which excludes the stage). Confirm that no stage
      prefix appears with the `(none)` base path mapping on the custom domain.
- [ ] **Host validation works behind the custom domain.** The app allows only
      `Host: {domain_name}`. Confirm API Gateway passes the custom domain as `Host` in proxy
      events and that the adapter forwards it unchanged. If not, you will see `421`.
- [ ] `Origin` handling for any browser-based client you intend to support.
- [ ] **Request validator.** Body validation with the JSON-RPC model accepts
      `Content-Type: application/json` with parameters (for example `; charset=utf-8`),
      and the required `Authorization` header check does not interfere with the authorizer.
- [ ] **Metadata route.** `GET /.well-known/oauth-protected-resource/{name}/mcp` without a
      `Content-Type` or `Accept` header returns `200` with `application/json` and the
      expected document.
- [ ] **WAF does not block code in tool arguments.** Call a tool with arguments containing
      SQL, shell, `<script>` and path-like strings. Check WAF sampled requests for the
      known-bad-inputs group. Confirm the body size rule blocks above `waf_max_body_kb` only.
- [ ] **Cold start time.** Measure init duration (adapter + uvicorn + SDK import) at 512 MB.
      Adjust `memory_mb` if it is high.
- [ ] *(config)* **Web Adapter layer**
      `arn:aws:lambda:{region}:753240598075:layer:LambdaAdapterLayerArm64:30`. The version is
      from the adapter's README on `main` (2026-11-25); the `v1.1.0` tag's README still says 28.
      Confirm with `aws lambda get-layer-version-by-arn`, and that `AWS_LAMBDA_EXEC_WRAPPER=/opt/bootstrap`,
      `AWS_LWA_PORT=8080`, `AWS_LWA_READINESS_CHECK_PATH=/healthz` behave as documented.
- [ ] *(config)* **Layer imports on Lambda arm64.** The layer was cross-installed as aarch64
      wheels (`.so` files are `aarch64-linux-gnu`) but never imported on arm64.
      `pydantic_core`, `cryptography`, `cffi` and `rpds` are the native ones.
- [ ] *(config)* `run.sh` keeps its executable bit in the CDK asset zip, and its `PYTHONPATH`
      (`$LAMBDA_TASK_ROOT:/opt/python:$LAMBDA_RUNTIME_DIR`) lets the Powertools parameters
      utility find the runtime's `boto3`.
- [ ] Audit lines appear once per tool call with `request_id` and `trace_id` populated (taken
      from the adapter's `x-amzn-lambda-context` header).
- [ ] `get_parameter` reads a `SecureString` encrypted with `aws/ssm` using only
      `ssm:GetParameter` on that ARN.

## Platform

- [ ] TLS policy `SecurityPolicy_TLS13_1_2_PFS_PQ_2025_09` with `STRICT` is accepted for a Regional
      custom domain in your Region. TLS 1.3 and TLS 1.2 handshakes succeed; TLS 1.1 fails.
- [ ] `execute-api` URL returns `403` (disabled endpoint).
- [ ] Alarm notifications reach the SNS topic, which proves the CMK policy admits CloudWatch.
- [ ] The `AWS::ApiGateway::Account` resource does not clobber an existing account-level logging
      role you rely on (or set `manage_api_gateway_account_role = false`).
- [ ] Cognito quotas for resource servers and scopes fit your planned number of servers.
