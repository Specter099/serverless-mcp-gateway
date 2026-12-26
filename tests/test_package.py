"""What another repo relies on when it installs this one as a package."""

from __future__ import annotations

import tomllib
from pathlib import Path

import pytest
from aws_cdk.assertions import Template

from mcp_gateway_cdk import build
from mcp_gateway_cdk.app import build_app
from mcp_gateway_cdk.config import GatewayConfig, load_config
from tests.cdk_helpers import ENV, fake_assets

ROOT = Path(__file__).resolve().parent.parent
PYPROJECT = tomllib.loads((ROOT / "pyproject.toml").read_text())


@pytest.fixture
def servers_dir(tmp_path):
    folder = tmp_path / "servers" / "alpha"
    folder.mkdir(parents=True)
    (folder / "server.toml").write_text('name = "alpha"\n')
    (folder / "server.py").write_text("")
    return folder.parent


def test_a_config_object_replaces_gateway_toml(tmp_path, servers_dir):
    config = GatewayConfig(
        domain_name="tools.example.org",
        hosted_zone_id="Z1",
        hosted_zone_name="example.org",
        name_prefix="tools",
    )
    app = build_app(
        env=ENV,
        servers_dir=servers_dir,
        config=config,
        asset_root=fake_assets(tmp_path / "assets", servers_dir),
    )
    template = Template.from_stack(app.node.find_child("tools-auth"))
    template.has_resource_properties(
        "AWS::Cognito::UserPoolResourceServer", {"Identifier": "https://tools.example.org/alpha/mcp"}
    )


def test_the_code_defaults_match_gateway_toml():
    """An importing repo gets the defaults in code; this repo's deploy gets gateway.toml."""
    site = {"domain_name": "mcp.example.com", "hosted_zone_id": "Z0000000000000EXAMPLE"}
    assert load_config() == GatewayConfig(**site, hosted_zone_name="example.com")


def test_build_functions_takes_another_repos_servers(tmp_path, servers_dir):
    assert build.build_functions(tmp_path / "out", servers_dir) == ["alpha"]
    assert (tmp_path / "out" / "functions" / "alpha" / "run.sh").stat().st_mode & 0o111


def test_the_files_the_build_needs_are_packaged():
    included = PYPROJECT["tool"]["hatch"]["build"]["targets"]["wheel"]["force-include"]
    assert included == {
        "requirements/runtime.txt": "mcp_gateway_cdk/runtime.txt",
        "runtime/run.sh": "mcp_gateway_cdk/run.sh",
    }
    assert all((ROOT / source).is_file() for source in included)
    assert build.RUNTIME_LOCK.is_file() and build.RUN_SH.is_file() and build.RUNTIME_PACKAGE.is_dir()


def test_the_runtime_extra_matches_the_layer():
    lines = (ROOT / "requirements" / "runtime.in").read_text().splitlines()
    wanted = [line for line in lines if line and not line.startswith("#")]
    assert PYPROJECT["project"]["optional-dependencies"]["runtime"] == wanted


def test_it_synthesizes_where_validation_warnings_are_errors(tmp_path, servers_dir):
    """Repos that import this may set the strict switch; the stacks must still pass."""
    app = build_app(
        env=ENV,
        context={"@aws-cdk/core:validateAgainstDefaultRules": True},
        servers_dir=servers_dir,
        asset_root=fake_assets(tmp_path / "assets", servers_dir),
    )
    assert len(app.synth().stacks) == 2
