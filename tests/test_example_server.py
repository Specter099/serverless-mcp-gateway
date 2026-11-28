import json

import handler  # servers/example_server/handler.py (path set in conftest)


def _call(name, arguments):
    event = {
        "requestContext": {"http": {"method": "POST"}},
        "body": json.dumps(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {"name": name, "arguments": arguments},
            }
        ),
    }
    return json.loads(handler.handler(event)["body"])["result"]


def test_echo():
    assert _call("echo", {"text": "hello"})["content"][0]["text"] == "hello"


def test_add():
    assert _call("add", {"a": 2, "b": 3})["content"][0]["text"] == "5"
