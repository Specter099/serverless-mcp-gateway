#!/bin/bash
# Lambda handler for every MCP server function (copied in by `make build`).
# /opt/bootstrap (Lambda Web Adapter) execs this script; it starts the app
# that the adapter forwards API Gateway requests to.
export PYTHONPATH="${LAMBDA_TASK_ROOT}:/opt/python:${LAMBDA_RUNTIME_DIR}${PYTHONPATH:+:${PYTHONPATH}}"
exec python -m mcp_gateway.serve
