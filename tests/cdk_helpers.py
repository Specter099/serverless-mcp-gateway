"""Build the CDK app with placeholder assets so tests need neither `make build` nor Docker."""

from __future__ import annotations

from pathlib import Path

import aws_cdk as cdk

from app import build_app
from mcp_gateway_cdk.servers import discover

ENV = cdk.Environment(account="123456789012", region="us-east-1")


def fake_assets(root: Path, servers_dir: Path | None = None) -> Path:
    (root / "layer" / "python").mkdir(parents=True, exist_ok=True)
    (root / "layer" / "python" / "placeholder.txt").write_text("test")
    for spec in discover(servers_dir) if servers_dir else discover():
        fn = root / "functions" / spec.name
        fn.mkdir(parents=True, exist_ok=True)
        (fn / "run.sh").write_text("#!/bin/bash\n")
    return root


def stacks(tmp_path: Path, *, context: dict | None = None, servers_dir: Path | None = None) -> dict:
    kwargs = {"servers_dir": servers_dir} if servers_dir else {}
    app = build_app(
        env=ENV,
        context=context,
        asset_root=fake_assets(tmp_path / "assets", servers_dir),
        **kwargs,
    )
    return {s.node.id: s for s in app.node.children if isinstance(s, cdk.Stack)}
