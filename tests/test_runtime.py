"""Audit events, the auth-disable switch, SDK audience behaviour, parameters, local run."""

from __future__ import annotations

import json

import pytest
from mcp.server.auth.provider import AccessToken
from mcp.server.auth.settings import AuthSettings
from mcp.server.mcpserver import MCPServer
from starlette.testclient import TestClient

from mcp_gateway import GatewaySettings, create_server, get_parameter, require_scope
from mcp_gateway.audit import AuditMiddleware, canonical_digest, powertools_sink
from mcp_gateway.local import local_environment
from mcp_gateway.settings import auth_disabled_requested
from tests.mcp_client import modern
from tests.tokens import DOMAIN, ISSUER, RESOURCE, SCOPE, StaticKeySource, mint

SECRET_ARG = "do-not-log-this-value-8c1f"


def _settings(**overrides) -> GatewaySettings:
    values = dict(server_name="audited", resource_url=RESOURCE, issuer=ISSUER, allowed_hosts=[DOMAIN])
    values.update(overrides)
    return GatewaySettings(**values)


def _audited_server(sink):
    srv = create_server("audited", settings=_settings(), key_source=StaticKeySource(), audit_sink=sink)

    @srv.tool()
    def store(secret: str, count: int) -> str:
        return "ok"

    @srv.tool()
    def boom() -> str:
        raise RuntimeError("kaboom")

    return srv


# --- audit -----------------------------------------------------------------


def test_audit_event_has_digest_and_identity_but_no_arguments_or_token():
    events: list[dict] = []
    srv = _audited_server(events.append)
    token = mint()
    arguments = {"secret": SECRET_ARG, "count": 3}
    with TestClient(srv.asgi_app(), base_url=f"https://{DOMAIN}") as c:
        response = modern(
            c,
            "/example/mcp",
            "tools/call",
            {"name": "store", "arguments": arguments},
            token=token,
            name="store",
            extra_headers={
                "x-amzn-lambda-context": json.dumps(
                    {"request_id": "lambda-req-1", "xray_trace_id": "Root=1-abc"}
                )
            },
        )
    assert response.status_code == 200, response.text

    assert len(events) == 1
    event = events[0]
    assert event["arguments_sha256"] == canonical_digest(arguments)
    assert event["sub"] == "11111111-2222-3333-4444-555555555555"
    assert event["client_id"] == "testclientid"
    assert event["server"] == "audited"
    assert event["tool"] == "store"
    assert event["outcome"] == "success"
    assert event["request_id"] == "lambda-req-1"
    assert event["trace_id"] == "Root=1-abc"
    assert event["protocol_version"] == "2026-07-28"
    assert event["duration_ms"] >= 0
    serialized = json.dumps(event)
    assert SECRET_ARG not in serialized
    assert token not in serialized


def test_audit_records_unexpected_failure_as_tool_error():
    events: list[dict] = []
    srv = _audited_server(events.append)
    with TestClient(srv.asgi_app(), base_url=f"https://{DOMAIN}") as c:
        modern(c, "/example/mcp", "tools/call", {"name": "boom", "arguments": {}}, token=mint(), name="boom")
    assert events[-1]["outcome"] == "tool_error"


def test_audit_ignores_non_tool_calls():
    events: list[dict] = []
    srv = _audited_server(events.append)
    with TestClient(srv.asgi_app(), base_url=f"https://{DOMAIN}") as c:
        modern(c, "/example/mcp", "tools/list", token=mint())
    assert events == []


def test_digest_is_canonical():
    assert canonical_digest({"b": 1, "a": "é"}) == canonical_digest({"a": "é", "b": 1})
    assert canonical_digest(None) == canonical_digest({})


def test_powertools_sink_writes_json_without_raw_arguments(capsys):
    event = {"event": "mcp.tool_call", "arguments_sha256": canonical_digest({"x": SECRET_ARG})}
    powertools_sink("audit-test")(event)
    line = capsys.readouterr().out.strip().splitlines()[-1]
    record = json.loads(line)
    assert record["message"] == "tool_call"
    assert record["audit"]["arguments_sha256"] == event["arguments_sha256"]
    assert record["service"] == "audit-test"
    assert SECRET_ARG not in line


def test_audit_middleware_reraises_and_records_error():
    import anyio

    events: list[dict] = []
    middleware = AuditMiddleware("s", sink=events.append)

    class Ctx:
        method = "tools/call"
        request_id = 7
        params = {"name": "t", "arguments": {"k": "v"}}
        request = None
        protocol_version = "2026-07-28"

    async def failing(_ctx):
        raise ValueError("bad")

    with pytest.raises(ValueError):
        anyio.run(middleware, Ctx(), failing)
    assert events[0]["outcome"] == "error"
    assert events[0]["sub"] is None


# --- auth-disable switch -----------------------------------------------------


def test_auth_disable_switch_honored_locally():
    assert auth_disabled_requested({"MCP_AUTH_DISABLED": "1"}) is True


def test_auth_disable_switch_ignored_in_lambda():
    env = {"MCP_AUTH_DISABLED": "1", "AWS_LAMBDA_FUNCTION_NAME": "mcp-example"}
    assert auth_disabled_requested(env) is False


def test_from_env_in_lambda_keeps_auth_on():
    env = {
        "MCP_AUTH_DISABLED": "true",
        "AWS_LAMBDA_FUNCTION_NAME": "mcp-example",
        "MCP_SERVER_NAME": "example",
        "MCP_RESOURCE_URL": RESOURCE,
        "MCP_ISSUER": ISSUER,
    }
    settings = GatewaySettings.from_env(env)
    assert settings.auth_disabled is False
    assert settings.scope == SCOPE
    assert settings.allowed_hosts == [DOMAIN]
    assert settings.http_path == "/example/mcp"


def test_from_env_in_lambda_without_issuer_fails_closed():
    env = {
        "MCP_AUTH_DISABLED": "1",
        "AWS_LAMBDA_FUNCTION_NAME": "mcp-example",
        "MCP_SERVER_NAME": "example",
        "MCP_RESOURCE_URL": RESOURCE,
    }
    with pytest.raises(ValueError, match="MCP_ISSUER"):
        GatewaySettings.from_env(env)


def test_create_server_refuses_disabled_auth_inside_lambda(monkeypatch):
    monkeypatch.setenv("AWS_LAMBDA_FUNCTION_NAME", "mcp-example")
    settings = _settings(auth_disabled=True, issuer=None)
    with pytest.raises(RuntimeError):
        create_server("audited", settings=settings)


def test_local_mode_serves_without_token():
    settings = GatewaySettings.from_env(local_environment("local", 8000))
    assert settings.auth_disabled is True
    srv = create_server("local", settings=settings)

    @srv.tool()
    def hello() -> str:
        return "hi"

    with TestClient(srv.asgi_app(), base_url="http://127.0.0.1:8000") as c:
        response = modern(c, "/local/mcp", "tools/call", {"name": "hello", "arguments": {}}, name="hello")
    assert response.json()["result"]["content"][0]["text"] == "hi"


def test_create_server_rejects_owned_kwargs():
    with pytest.raises(TypeError):
        create_server("audited", settings=_settings(), middleware=[])


# --- what the SDK itself does with a missing audience ------------------------


class _NoAudienceVerifier:
    async def verify_token(self, token: str) -> AccessToken | None:
        return AccessToken(token=token, client_id="c", scopes=[SCOPE], resource=None)


def test_sdk_resource_validation_rejects_missing_audience():
    """Verified against mcp 2.3.0: validate_token_resource=True refuses resource=None.

    The framework's verifier refuses such tokens too; this test pins the SDK
    behaviour so an SDK upgrade that changes it is noticed.
    """
    srv = MCPServer(
        "plain",
        token_verifier=_NoAudienceVerifier(),
        auth=AuthSettings(
            issuer_url=ISSUER,
            resource_server_url=RESOURCE,
            required_scopes=[SCOPE],
            validate_token_resource=True,
        ),
    )
    app = srv.streamable_http_app(
        streamable_http_path="/example/mcp", json_response=True, stateless_http=True, host=DOMAIN
    )
    with TestClient(app, base_url=f"https://{DOMAIN}") as c:
        response = modern(c, "/example/mcp", "tools/list", token="anything")
    assert response.status_code == 401


# --- per-tool scopes ----------------------------------------------------------


def test_require_scope():
    srv = create_server("audited", settings=_settings(), key_source=StaticKeySource())

    @srv.tool()
    def write() -> str:
        require_scope("write")
        return "written"

    with TestClient(srv.asgi_app(), base_url=f"https://{DOMAIN}") as c:
        denied = modern(
            c, "/example/mcp", "tools/call", {"name": "write", "arguments": {}}, token=mint(), name="write"
        ).json()["result"]
        allowed = modern(
            c,
            "/example/mcp",
            "tools/call",
            {"name": "write", "arguments": {}},
            token=mint(scope=f"{SCOPE} {RESOURCE}/write"),
            name="write",
        ).json()["result"]
    assert denied["isError"] is True and "requires the scope" in denied["content"][0]["text"]
    assert allowed["content"][0]["text"] == "written"


# --- parameters ----------------------------------------------------------------


def test_get_parameter_refuses_undeclared_names(monkeypatch):
    monkeypatch.setenv("MCP_ALLOWED_PARAMETERS", "/mcp/example/api-key")
    with pytest.raises(PermissionError):
        get_parameter("/mcp/other/api-key")


def test_get_parameter_uses_powertools_with_decryption(monkeypatch):
    from aws_lambda_powertools.utilities import parameters

    calls = []
    monkeypatch.setenv("MCP_ALLOWED_PARAMETERS", "/mcp/example/api-key")
    monkeypatch.setattr(parameters, "get_parameter", lambda name, **kw: calls.append((name, kw)) or "s3cr3t")
    assert get_parameter("/mcp/example/api-key") == "s3cr3t"
    assert calls == [("/mcp/example/api-key", {"decrypt": True, "max_age": 300})]
