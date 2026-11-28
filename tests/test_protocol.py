"""The example server's real ASGI app, both protocol eras, both auth outcomes."""

from __future__ import annotations

from pathlib import Path

import pytest
from starlette.testclient import TestClient

from mcp_gateway import auth as auth_module
from mcp_gateway.loader import load_server
from tests.mcp_client import LEGACY, MODERN, legacy, modern
from tests.tokens import DOMAIN, ISSUER, RESOURCE, StaticKeySource, mint

ROOT = Path(__file__).resolve().parent.parent
PATH = "/example/mcp"


@pytest.fixture
def audit_events():
    return []


@pytest.fixture
def server(monkeypatch, audit_events):
    for key, value in {
        "MCP_SERVER_NAME": "example",
        "MCP_RESOURCE_URL": RESOURCE,
        "MCP_ISSUER": ISSUER,
        "MCP_ALLOWED_HOSTS": DOMAIN,
    }.items():
        monkeypatch.setenv(key, value)
    monkeypatch.delenv("MCP_AUTH_DISABLED", raising=False)
    monkeypatch.setitem(auth_module._JWKS_CLIENTS, ISSUER, StaticKeySource())
    srv = load_server(ROOT / "servers" / "example" / "server.py", module_name="example_under_test")
    srv.middleware[-1]._sink = audit_events.append  # AuditMiddleware is the last one
    return srv


@pytest.fixture
def client(server):
    with TestClient(server.asgi_app(), base_url=f"https://{DOMAIN}") as c:
        yield c


def result(response):
    assert response.status_code == 200, response.text
    body = response.json()
    assert "error" not in body, body
    return body["result"]


# --- 2026-07-28 (stateless era) -------------------------------------------


def test_modern_tools_list(client):
    res = result(modern(client, PATH, "tools/list", token=mint()))
    assert [t["name"] for t in res["tools"]] == ["add", "echo"]  # sorted, deterministic
    assert res["resultType"] == "complete"
    assert res["cacheScope"] == "private"
    add = next(t for t in res["tools"] if t["name"] == "add")
    assert add["inputSchema"]["properties"]["a"]["type"] == "integer"


def test_modern_tools_call(client, audit_events):
    res = result(
        modern(
            client,
            PATH,
            "tools/call",
            {"name": "add", "arguments": {"a": 2, "b": 3}},
            token=mint(),
            name="add",
        )
    )
    assert res["isError"] is False
    assert res["structuredContent"] == {"result": 5}
    assert res["resultType"] == "complete"
    assert len(audit_events) == 1 and audit_events[0]["protocol_version"] == MODERN


def test_modern_server_discover(client):
    res = result(modern(client, PATH, "server/discover", token=mint()))
    assert MODERN in res["supportedVersions"]
    assert "tools" in res["capabilities"]
    assert res["_meta"]["io.modelcontextprotocol/serverInfo"]["name"] == "example"


def test_modern_response_has_no_session(client):
    response = modern(client, PATH, "tools/list", token=mint())
    assert "mcp-session-id" not in response.headers


def test_modern_header_mismatch_rejected(client):
    response = modern(
        client, PATH, "tools/call", {"name": "add", "arguments": {"a": 1, "b": 1}}, token=mint(), name="echo"
    )
    assert response.status_code == 400
    assert "mcp-name" in response.json()["error"]["message"].lower()


def test_modern_missing_envelope_rejected(client):
    response = client.post(
        PATH,
        json={"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}},
        headers={
            "accept": "application/json",
            "content-type": "application/json",
            "mcp-protocol-version": MODERN,
            "mcp-method": "tools/list",
            "authorization": f"Bearer {mint()}",
        },
    )
    assert response.status_code == 400
    assert "_meta" in response.json()["error"]["message"]


# --- 2025-06-18 (handshake era) on the same endpoint -----------------------


def test_legacy_initialize_then_tools_call(client, audit_events):
    token = mint()
    init = legacy(
        client,
        PATH,
        "initialize",
        {
            "protocolVersion": LEGACY,
            "capabilities": {},
            "clientInfo": {"name": "pytest", "version": "1"},
        },
        token=token,
        version_header=False,
    )
    init_result = result(init)
    assert init_result["protocolVersion"] == LEGACY
    assert init_result["serverInfo"]["name"] == "example"
    assert "mcp-session-id" not in init.headers  # stateless: no session to carry

    assert legacy(client, PATH, "notifications/initialized", token=token, request_id=None).status_code == 202

    res = result(
        legacy(
            client,
            PATH,
            "tools/call",
            {"name": "echo", "arguments": {"text": "hi"}},
            token=token,
            request_id=2,
        )
    )
    assert res["content"][0]["text"] == "hi"
    assert audit_events[-1]["protocol_version"] == LEGACY


# --- tool argument validation ----------------------------------------------


def test_invalid_arguments_rejected_by_schema(client, audit_events):
    res = result(
        modern(
            client,
            PATH,
            "tools/call",
            {"name": "add", "arguments": {"a": "two", "b": 3}},
            token=mint(),
            name="add",
        )
    )
    assert res["isError"] is True
    assert "structuredContent" not in res
    assert audit_events[-1]["outcome"] == "tool_error"


def test_missing_argument_rejected(client):
    res = result(
        modern(client, PATH, "tools/call", {"name": "add", "arguments": {"a": 1}}, token=mint(), name="add")
    )
    assert res["isError"] is True


# --- auth at the function -----------------------------------------------------


def _assert_bearer_challenge(response, status: int, error: str):
    assert response.status_code == status, response.text
    challenge = response.headers["www-authenticate"]
    assert challenge.startswith("Bearer ")
    assert f'error="{error}"' in challenge
    assert (
        f'resource_metadata="https://{DOMAIN}/.well-known/oauth-protected-resource/example/mcp"' in challenge
    )


def test_no_token_401_with_www_authenticate(client):
    _assert_bearer_challenge(modern(client, PATH, "tools/list"), 401, "invalid_token")


def test_wrong_audience_rejected(client):
    token = mint(aud="https://mcp.example.com/other/mcp")
    _assert_bearer_challenge(modern(client, PATH, "tools/list", token=token), 401, "invalid_token")


def test_missing_audience_rejected(client):
    _assert_bearer_challenge(modern(client, PATH, "tools/list", token=mint(aud=None)), 401, "invalid_token")


def test_id_token_rejected(client):
    token = mint(token_use="id", aud="testclientid")
    _assert_bearer_challenge(modern(client, PATH, "tools/list", token=token), 401, "invalid_token")


def test_missing_scope_403(client):
    token = mint(scope="openid")
    _assert_bearer_challenge(modern(client, PATH, "tools/list", token=token), 403, "insufficient_scope")


def test_other_servers_scope_403(client):
    token = mint(scope="https://mcp.example.com/other/mcp/invoke")
    _assert_bearer_challenge(modern(client, PATH, "tools/list", token=token), 403, "insufficient_scope")


def test_legacy_without_token_401(client):
    response = legacy(client, PATH, "tools/list")
    assert response.status_code == 401


# --- transport security --------------------------------------------------------


def test_wrong_host_rejected(server):
    with TestClient(server.asgi_app(), base_url="https://attacker.example") as c:
        response = modern(c, PATH, "tools/list", token=mint())
    assert response.status_code == 421


def test_foreign_origin_rejected(client):
    response = modern(
        client, PATH, "tools/list", token=mint(), extra_headers={"origin": "https://evil.example"}
    )
    assert response.status_code == 403


def test_health_route_is_open(client):
    assert client.get("/healthz").json() == {"status": "ok"}


def test_oversized_body_rejected(client):
    big = {"name": "echo", "arguments": {"text": "x" * (1024 * 1024 + 10)}}
    response = modern(client, PATH, "tools/call", big, token=mint(), name="echo")
    assert response.status_code == 413
