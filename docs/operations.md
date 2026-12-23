# Operations

Commands assume the clone is at `~/serverless-mcp-gateway`, and AWS credentials for the target
account and Region are in the environment.

## First deploy

1. Edit `gateway.toml`: `domain_name`, and either `hosted_zone_id` + `hosted_zone_name`
   (the stack creates a DNS-validated certificate and the alias record) or `certificate_arn`
   (an existing ACM certificate in the same Region; you create the DNS record from the
   `DnsTarget` output). Review `callback_urls` and `alarm_email`.

2. Bootstrap CDK once per account and Region.

   ```bash
   cd ~/serverless-mcp-gateway
   make bootstrap
   ```

3. Deploy. `make deploy` rebuilds the layer and function assets first.

   ```bash
   cd ~/serverless-mcp-gateway
   make deploy
   ```

   Certificate validation can hold the gateway stack for several minutes. A new
   `STRICT` endpoint access mode takes about 15 minutes to be enforced.

4. Create a user (see [auth.md](auth.md#users)) and connect a client to
   `https://{domain}/{name}/mcp`. Claude needs no client ID. Give other clients the `ClientId` output.

5. Work through [live-verification.md](live-verification.md).

If the account already has an API Gateway CloudWatch Logs role, set
`manage_api_gateway_account_role = false` so this stack does not take over the
Region-wide `AWS::ApiGateway::Account` setting.

## Day 2

| Task | How |
| --- | --- |
| Add or change a server | Edit `servers/`, then `make deploy`. Auth stack changes (new resource server, client scopes) deploy first automatically. |
| Remove a server | Delete its folder and deploy. Its resource server, scope, route and function are removed. |
| Update dependencies | `make lock`, then `make audit test synth`, then deploy. Dependabot opens PRs against `requirements/*.in` and `*.txt` and against Actions SHAs. |
| Update the Web Adapter | Change the layer version in `web_adapter_layer_arn`, deploy, and re-check readiness and both protocol eras. |
| Preview a change | `make diff` |
| Tear down | `make destroy`. The user pool (deletion protection) and the alarm KMS key are retained. Remove them by hand if you really mean it. |

## Logs and audit

- Function logs: `/aws/lambda/...` log group per server (30 days). Audit events are JSON lines
  with `"message": "tool_call"` and an `audit` object:

  ```bash
  cd ~/serverless-mcp-gateway
  aws logs filter-log-events --log-group-name "$FUNCTION_LOG_GROUP" --filter-pattern '{ $.message = "tool_call" }'
  ```

- API access logs: the stage's access log group, one JSON line per request with `status`,
  `authorizerError`, `integrationLatency`, `sub`, `clientId` and `wafStatus`.
- Traces: X-Ray on the stage and every function.

## Alarms

All alarms go to one SNS topic (KMS-encrypted with a customer managed key that CloudWatch may
use, TLS required). Set `alarm_email` to subscribe an address; confirm the subscription email.

| Alarm | Fires when |
| --- | --- |
| `Api5xxAlarm` | ≥ `alarm_5xx_per_5_min` 5XX responses in 5 minutes |
| `ApiLatencyP90Alarm` | p90 latency > `alarm_latency_p90_ms` for 3 periods of 5 minutes |
| `Errors<Server>` | any Lambda error in 5 minutes |
| `Throttles<Server>` | any Lambda throttle in 5 minutes |

There is no dashboard in v1.

## Limits worth knowing

- API Gateway REST integration timeout: 29 s by default, which is why `timeout_seconds` is capped at 29.
- API Gateway payload: 10 MB. The SDK refuses bodies over 1 MiB, and WAF over `waf_max_body_kb`
  (16 KB by default; 32, 48 or 64 also raise WAF's inspection limit).
- CloudFormation: 500 resources per stack, about 33 servers (see [architecture.md](architecture.md)).
- Cognito resource servers per pool and custom scopes per resource server have service quotas.
  Check them before going past a few dozen servers.
- One `resource` per authorization request (Cognito), so clients authorize per server.

## Troubleshooting

| Symptom | Likely cause |
| --- | --- |
| `401` from the edge, function never invoked | Token missing, expired, an ID token, or lacking `.../{name}/mcp/invoke`. Check `authorizerError` in access logs. |
| `401` from the function (`WWW-Authenticate` has `resource_metadata`) | Token has no `aud` (client did not send `resource`) or `aud` is another server. |
| `403 insufficient_scope` from the function | Token lacks the scope, or the user is not in the server's `allowed_groups`. The function log says `not in a group this server allows` for the second. |
| `405` with `Allow: POST` | Normal for `GET` and `DELETE`: the server has no stream to open and no session to end. |
| Claude asks for a client ID, or registration fails | Claude found no usable metadata document support. Check `https://{domain}/.well-known/oauth-authorization-server` and `client_metadata_urls`. |
| `421 Invalid Host header` | The `Host` reaching the app is not `domain_name`. See live verification. |
| `403 Invalid Origin header` | A browser client's `Origin` is not in `allowed_origins`. |
| `400` with `HEADER_MISMATCH` | 2026-07-28 client sent `Mcp-Method`/`Mcp-Name` that disagree with the body. |
| Function times out at start | Web Adapter readiness check: `/healthz` on port 8080 never answered. Check the function log for import errors. |
