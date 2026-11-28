"""OAuth 2.0 Protected Resource Metadata (RFC 9728) for the gateway."""

import json
import os

PREFIX = "/.well-known/oauth-protected-resource"


def handler(event, context):
    host = event["requestContext"]["domainName"]
    path = event.get("rawPath", PREFIX)
    suffix = path[len(PREFIX) :] if path.startswith(PREFIX) else ""
    metadata = {
        "resource": f"https://{host}{suffix}",
        "authorization_servers": [os.environ["ISSUER"]],
        "scopes_supported": [s for s in os.environ["SCOPES"].split(",") if s],
        "bearer_methods_supported": ["header"],
    }
    return {
        "statusCode": 200,
        "headers": {"content-type": "application/json", "cache-control": "max-age=300"},
        "body": json.dumps(metadata),
    }
