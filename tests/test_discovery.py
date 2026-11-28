import importlib.util
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _load():
    spec = importlib.util.spec_from_file_location(
        "discovery_handler", ROOT / "lambda" / "discovery" / "handler.py"
    )
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_metadata_points_at_issuer(monkeypatch):
    monkeypatch.setenv("ISSUER", "https://cognito-idp.us-east-1.amazonaws.com/pool")
    monkeypatch.setenv("SCOPES", "mcp/example.invoke")
    event = {
        "requestContext": {"domainName": "abc.execute-api.us-east-1.amazonaws.com"},
        "rawPath": "/.well-known/oauth-protected-resource/example/mcp",
    }
    body = json.loads(_load().handler(event, None)["body"])
    assert body["resource"] == "https://abc.execute-api.us-east-1.amazonaws.com/example/mcp"
    assert body["authorization_servers"] == ["https://cognito-idp.us-east-1.amazonaws.com/pool"]
    assert body["scopes_supported"] == ["mcp/example.invoke"]
