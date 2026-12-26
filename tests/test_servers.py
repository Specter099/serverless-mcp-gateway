"""Server discovery, manifest validation and `make new-server`."""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from aws_cdk.assertions import Template

from mcp_gateway_cdk.servers import discover, load_server, validate_name
from scripts.new_server import create
from tests.cdk_helpers import stacks

ROOT = Path(__file__).resolve().parent.parent


def test_example_is_discovered():
    specs = discover()
    assert "example" in [s.name for s in specs]
    example = next(s for s in specs if s.name == "example")
    assert example.memory_mb == 512 and example.timeout_seconds == 25


@pytest.mark.parametrize("name", ["a", "example", "my-server", "s3-tools", "x1"])
def test_valid_names(name):
    assert validate_name(name) == name


@pytest.mark.parametrize(
    "name", ["", "Example", "my_server", "-x", "x-", "a--b", "1abc", "a" * 33, "mcp", "a.b"]
)
def test_invalid_names(name):
    with pytest.raises(ValueError):
        validate_name(name)


def _write(folder: Path, manifest: str, server_py: bool = True) -> Path:
    folder.mkdir(parents=True)
    (folder / "server.toml").write_text(manifest)
    if server_py:
        (folder / "server.py").write_text("")
    return folder


def test_manifest_name_must_match_folder(tmp_path):
    folder = _write(tmp_path / "alpha", 'name = "beta"\n')
    with pytest.raises(ValueError, match="folder name"):
        load_server(folder)


def test_manifest_rejects_secret_looking_environment(tmp_path):
    folder = _write(tmp_path / "alpha", 'name = "alpha"\n[environment]\nAPI_KEY = "x"\n')
    with pytest.raises(ValueError, match="looks like a secret"):
        load_server(folder)


def test_manifest_rejects_reserved_environment(tmp_path):
    folder = _write(tmp_path / "alpha", 'name = "alpha"\n[environment]\nMCP_ISSUER = "x"\n')
    with pytest.raises(ValueError, match="reserved"):
        load_server(folder)


def test_manifest_rejects_unknown_keys_and_long_timeouts(tmp_path):
    with pytest.raises(ValueError, match="unknown keys"):
        load_server(_write(tmp_path / "a", 'name = "a"\nhandler = "x"\n'))
    with pytest.raises(ValueError, match="timeout_seconds"):
        load_server(_write(tmp_path / "b", 'name = "b"\ntimeout_seconds = 60\n'))


def test_allowed_groups_are_read_from_the_manifest(tmp_path):
    folder = _write(tmp_path / "alpha", 'name = "alpha"\nallowed_groups = ["admins", "on-call"]\n')
    assert load_server(folder).allowed_groups == ("admins", "on-call")


@pytest.mark.parametrize("value", ["[]", '"admins"', '["a,b"]', '["two words"]', '[""]'])
def test_manifest_rejects_unusable_allowed_groups(tmp_path, value):
    """An empty or misread list must fail the build, not quietly let everyone in."""
    folder = _write(tmp_path / "alpha", f'name = "alpha"\nallowed_groups = {value}\n')
    with pytest.raises(ValueError, match="allowed_groups|group name"):
        load_server(folder)


def test_allowed_groups_reach_cognito_and_the_function(tmp_path):
    servers = tmp_path / "servers"
    _write(servers / "alpha", 'name = "alpha"\nallowed_groups = ["admins", "on-call"]\n')
    _write(servers / "beta", 'name = "beta"\nallowed_groups = ["admins"]\n')
    _write(servers / "open", 'name = "open"\n')
    built = stacks(tmp_path / "cdk", servers_dir=servers)

    groups = Template.from_stack(built["mcp-auth"]).find_resources("AWS::Cognito::UserPoolGroup")
    assert sorted(g["Properties"]["GroupName"] for g in groups.values()) == ["admins", "on-call"]

    functions = Template.from_stack(built["mcp-gateway"]).find_resources("AWS::Lambda::Function")
    variables = [f["Properties"]["Environment"]["Variables"] for f in functions.values()]
    assert {v["MCP_SERVER_NAME"]: v["MCP_ALLOWED_GROUPS"] for v in variables} == {
        "alpha": "admins,on-call",
        "beta": "admins",
        "open": "",
    }


def test_manifest_requires_server_py(tmp_path):
    with pytest.raises(ValueError, match="server.py"):
        load_server(_write(tmp_path / "alpha", 'name = "alpha"\n', server_py=False))


def test_underscore_folders_are_ignored(tmp_path):
    servers = tmp_path / "servers"
    _write(servers / "alpha", 'name = "alpha"\n')
    _write(servers / "_draft", 'name = "_draft"\n')
    assert [s.name for s in discover(servers)] == ["alpha"]


def test_new_server_is_discovered_and_synthesizes(tmp_path):
    servers = tmp_path / "servers"
    shutil.copytree(ROOT / "servers", servers, ignore=shutil.ignore_patterns("__pycache__"))
    created = create("weather-tools", servers_dir=servers)
    assert (created / "server.py").read_text().count("weather-tools") >= 1
    assert "__NAME__" not in "".join(p.read_text() for p in created.iterdir() if p.is_file())
    assert [s.name for s in discover(servers)] == ["example", "weather-tools"]

    built = stacks(tmp_path / "cdk", servers_dir=servers)
    gateway = Template.from_stack(built["mcp-gateway"])
    auth = Template.from_stack(built["mcp-auth"])
    auth.has_resource_properties(
        "AWS::Cognito::UserPoolResourceServer", {"Identifier": "https://mcp.example.com/weather-tools/mcp"}
    )
    gateway.has_resource_properties(
        "AWS::ApiGateway::Method",
        {"HttpMethod": "POST", "AuthorizationScopes": ["https://mcp.example.com/weather-tools/mcp/invoke"]},
    )
    gateway.resource_count_is("AWS::Lambda::Function", 2)


def test_new_server_refuses_bad_or_existing_names(tmp_path):
    with pytest.raises(ValueError):
        create("Bad_Name", servers_dir=tmp_path)
    create("ok", servers_dir=tmp_path)
    with pytest.raises(FileExistsError):
        create("ok", servers_dir=tmp_path)


def test_new_server_cli_rejects_bad_name():
    result = subprocess.run(  # noqa: S603
        [sys.executable, str(ROOT / "scripts" / "new_server.py"), "Not_Valid"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode != 0
    assert "kebab-case" in result.stderr


def test_generated_server_runs(tmp_path, monkeypatch):
    """The template's server.py imports and answers tools/call with auth disabled."""
    from starlette.testclient import TestClient

    from mcp_gateway.loader import load_server as load_mcp
    from mcp_gateway.local import local_environment
    from tests.mcp_client import modern

    created = create("generated", servers_dir=tmp_path)
    for key, value in local_environment("generated", 8000).items():
        monkeypatch.setenv(key, value)
    server = load_mcp(created / "server.py", module_name="generated_under_test")
    with TestClient(server.asgi_app(), base_url="http://127.0.0.1:8000") as client:
        response = modern(
            client,
            "/generated/mcp",
            "tools/call",
            {"name": "ping", "arguments": {"message": "hi"}},
            name="ping",
        )
    assert response.json()["result"]["content"][0]["text"] == "generated: hi"
