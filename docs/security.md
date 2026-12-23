# Security

## What the framework covers

| Area | Control |
| --- | --- |
| Transport | Custom domain only (`execute-api` disabled). TLS 1.3 with TLS 1.2 minimum (`SecurityPolicy_TLS13_1_2_PFS_PQ_2025_09`), endpoint access mode `STRICT`. |
| Edge auth | Cognito authorizer on every server method, requiring that server's `invoke` scope. Requests that fail never reach Lambda. |
| Function auth | PyJWT verification of signature, issuer, expiry and `token_use`. The SDK enforces audience (the server's URL) and scope, and returns `401`/`403` with `WWW-Authenticate`. Tokens without `aud` are refused. |
| Cross-server isolation | Per-server scope at the edge, per-server audience in the function, one IAM role per function, and a Lambda permission scoped to `/{stage}/POST/{name}/mcp`. |
| Who may use a server | Every user in the pool, unless `allowed_groups` in `server.toml` limits it to Cognito groups. |
| Client registration | Claude by the exact URL of its metadata document; others by a client ID you give them. Open registration is off. |
| DNS rebinding | The SDK's Host/Origin validation. Only the custom domain is an allowed `Host`, and browser `Origin`s are refused unless listed in `allowed_origins`. |
| Input | Arguments are validated against the tool's schema by the SDK before your code runs. API Gateway requires an `Authorization` header and a single JSON-RPC object. The SDK caps bodies at 1 MiB, and WAF blocks bodies over `waf_max_body_kb`. |
| Abuse | Stage throttling (20 rps steady, 40 burst by default). WAF: per-IP rate limit, Amazon IP reputation list, known-bad-inputs rule group. A second web ACL on the user pool slows password guessing. Optional `reserved_concurrency` per server. |
| Audit | One JSON event per tool call: timestamp, Lambda and API request IDs, trace ID, `sub`, `client_id`, server, tool, SHA-256 of the canonical arguments, outcome, duration, protocol version. Never raw arguments, tokens or secrets. |
| Secrets | SSM Parameter Store `SecureString`, read at runtime through Powertools with a 5-minute cache. IAM is limited to the names in `server.toml`. Secret-looking environment keys are rejected at synth. |
| Logging | API access logs in JSON. Execution logging at `ERROR` only; data tracing (full request/response logging) is off so tokens and arguments are not logged. |
| Retention | The user pool and alarm KMS key are retained on stack deletion. Log groups keep 30 days by default. |
| Supply chain | Hash-pinned lockfiles for the layer and the toolchain, binary-only wheels for the layer, `pip-audit`, `bandit`, Dependabot (pip, GitHub Actions), and Actions pinned to commit SHAs. |
| IaC checks | cdk-nag `AwsSolutions` on both stacks. A test fails on any unsuppressed finding. Each suppression is per resource and carries its reason. |

### Why the WAF common rule set is off

`AWSManagedRulesCommonRuleSet` (and the SQL injection set) match patterns such as script tags,
SQL keywords and path traversal in bodies. MCP tool arguments legitimately carry code, SQL and
file paths, so these rules would block normal calls. The tool's schema and your own code are
the right place to validate arguments. Enable those rule groups yourself if your servers never
take such input.

### cdk-nag suppressions

| Rule | Resource | Why |
| --- | --- | --- |
| COG8 | User pool | Plus plan (threat protection) is a paid upgrade; Essentials is deliberate, MFA is required. |
| APIG4, COG4 | Metadata `GET` methods | RFC 9728 and RFC 8414 metadata must be public; static MOCK JSON. |
| APIG4, COG4 | `ANY` on each server path | A static `405`; nothing behind it. |
| IAM4 | API Gateway CloudWatch role | AWS-managed `AmazonAPIGatewayPushToCloudWatchLogs`, required for access logs. |
| IAM5 | Each server role (`Resource::*` only) | X-Ray write actions have no resource-level permissions. |
| L1 | Each function | Runtime pinned to Python 3.13 on purpose (layer built and tested for it). |
| APIG3 | Stage, only when `enable_waf = false` | WAF deliberately disabled for that deployment. |

## What a server author must do

- Validate meaning, not just types. The schema checks shape; your tool decides what is allowed
  for this caller. Constrain strings (`max_length`, patterns, enums) in type hints.
- Treat tool arguments as untrusted input, including anything the model was told by
  another tool or document (prompt injection). Do not run code, SQL or shell built from
  arguments without a strict allow-list.
- Use `get_parameter` for secrets. Never put them in `server.toml`, environment variables,
  tool results or log lines.
- Do not log arguments or results that may hold user data. The audit event already records
  the call.
- Do not forward the caller's bearer token to downstream services. Use the function's own
  IAM role or a secret from Parameter Store. The framework never forwards it.
- Keep `infra.py` grants as narrow as the code needs, and name any S3 bucket
  `{purpose}-{account-id}-{region}-an`.
- Set `allowed_groups` on any server that returns credentials, secrets or other people's data.
- Use `require_scope(...)` for tools that need more than `invoke`.
- Tool error messages go back to the client and appear at `INFO` in the function log
  (the SDK logs `ToolError` text). Keep them free of secrets.

## What is not covered

- **Authorization inside a server.** Everyone who may use a server can call all of its tools, except
  those you guard with `require_scope`. Finer rules are yours to add.
- **Cognito threat protection** (Plus plan), compromised-credential checks and adaptive auth.
- **WAF logging.**
- **Tool result filtering**, data-loss prevention, and output size limits beyond API Gateway's
  own (10 MB payload, 29 s integration timeout).
- **Sealed `requestState` across instances.** The SDK's default `RequestStateSecurity` key is
  per process. v1 servers do not use input-required flows; a shared KMS-backed codec is on the
  roadmap.
- **Account-level controls**: CloudTrail, GuardDuty, Security Hub, budget alarms.
- **Live behaviour.** Everything in [live-verification.md](live-verification.md) is unproven until
  a real deployment.
