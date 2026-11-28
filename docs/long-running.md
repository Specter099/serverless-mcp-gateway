# Long-running and streaming servers

The default pattern is stateless request/response over Lambda, capped by API Gateway's 30-second integration timeout. If a server needs more, pick one of these. The auth layer (Cognito + JWT) is the same in each case.

| Need | Option |
|---|---|
| Streaming responses / long tool calls | Lambda response streaming behind a Function URL (IAM or a Lambda-side JWT check), or ECS Fargate behind an ALB/API Gateway VPC link |
| Per-session isolation or state kept in memory for hours | [Lambda MicroVMs](https://aws.amazon.com/lambda/) (announced June 2026: Firecracker VMs, state preserved up to 8 hours). Aimed at running untrusted or AI-generated code; reported to cost considerably more than Fargate at idle, so verify pricing for your usage before adopting. |
| Always-on, high-throughput server | ECS Fargate |

Treat MicroVMs as an optional variant of `McpServer`, not the default: most MCP tool servers are short, stateless calls where plain Lambda is cheaper and simpler.
