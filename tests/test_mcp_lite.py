import json

from mcp_lite import PROTOCOL_VERSION, McpServer


def _event(body, method="POST"):
    return {
        "requestContext": {"http": {"method": method}},
        "body": body if isinstance(body, str) else json.dumps(body),
        "isBase64Encoded": False,
    }


def _server():
    s = McpServer("t", "1.0")

    @s.tool("echo", "Echo", {"type": "object", "properties": {}})
    def echo(args):
        return args["text"]

    @s.tool("boom", "Fails", {"type": "object", "properties": {}})
    def boom(args):
        raise ValueError("nope")

    return s


def _rpc(s, method, params=None, id_=1):
    msg = {"jsonrpc": "2.0", "id": id_, "method": method}
    if params is not None:
        msg["params"] = params
    resp = s.handler(_event(msg))
    return resp["statusCode"], json.loads(resp["body"]) if resp["body"] else None


def test_initialize():
    status, body = _rpc(_server(), "initialize", {})
    assert status == 200
    assert body["result"]["protocolVersion"] == PROTOCOL_VERSION
    assert body["result"]["serverInfo"]["name"] == "t"


def test_tools_list_and_call():
    s = _server()
    _, body = _rpc(s, "tools/list")
    assert [t["name"] for t in body["result"]["tools"]] == ["echo", "boom"]
    _, body = _rpc(s, "tools/call", {"name": "echo", "arguments": {"text": "hi"}})
    assert body["result"] == {
        "content": [{"type": "text", "text": "hi"}],
        "isError": False,
    }


def test_tool_exception_is_a_tool_error_not_a_protocol_error():
    _, body = _rpc(_server(), "tools/call", {"name": "boom"})
    assert body["result"]["isError"] is True


def test_unknown_tool_and_method():
    s = _server()
    _, body = _rpc(s, "tools/call", {"name": "nope"})
    assert body["error"]["code"] == -32602
    _, body = _rpc(s, "resources/list")
    assert body["error"]["code"] == -32601


def test_notification_returns_202():
    resp = _server().handler(_event({"jsonrpc": "2.0", "method": "notifications/initialized"}))
    assert resp["statusCode"] == 202


def test_bad_json_and_wrong_method():
    s = _server()
    assert s.handler(_event("{not json"))["statusCode"] == 400
    resp = s.handler(_event("", method="GET"))
    assert resp["statusCode"] == 405 and resp["headers"]["allow"] == "POST"
