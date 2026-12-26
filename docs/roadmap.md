# Roadmap

Out of scope for v1, roughly in priority order.

- **Response streaming** (`AWS_LWA_INVOKE_MODE=response_stream` with REST response streaming)
  for long-running tools and progress notifications.
- **Long-running tools**: a handles table and the MCP Tasks extension.
- **Shared `requestState` sealing** (KMS-backed `RequestStateSecurity` codec) so input-required
  flows work across Lambda instances.
- **Machine clients** (client-credentials grant, `GetClientToken`). Note that Cognito cannot
  resource-bind M2M tokens, so these would need another audience strategy.
- **WAF logging** to CloudWatch Logs or Firehose.
- **cdk-nag 3.** It drops `NagSuppressions`, so `mcp_gateway_cdk/nag.py` and `mcp_gateway_cdk/auth_stack.py` need new code.
  Dependabot skips it until then.
- **Per-tool authorization** beyond scopes (Verified Permissions). Per-server groups are built.
- **Identity federation** (SAML/OIDC IdPs into the pool).
- **Dashboards** for per-server latency, errors and audit volume.
- **Deploy pipeline** (CDK Pipelines or GitHub OIDC) with a manual approval.
- **TypeScript servers** alongside Python.
- **AgentCore Gateway** as an alternative front door.
- **Lambda Web Functions** (announced Oct 2026) as a possible replacement for the Web Adapter.
- **Multi-Region** deployment.
- **Lambda MicroVMs.**
