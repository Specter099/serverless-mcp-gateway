#!/usr/bin/env python3
"""CDK entry point for this repo's own ``servers/``. The app itself is ``mcp_gateway_cdk.app``."""

from mcp_gateway_cdk.app import build_app

if __name__ == "__main__":
    build_app().synth()
