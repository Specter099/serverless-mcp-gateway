"""Read secrets from SSM Parameter Store at runtime, with caching.

A server may only read the parameter names declared in its ``server.toml``
(``parameters = [...]``). The stack grants IAM access to exactly those names
and passes the same list to the function, so a typo fails loudly here instead
of as an opaque ``AccessDenied``.
"""

from __future__ import annotations

import os

DEFAULT_MAX_AGE_SECONDS = 300


def allowed_parameters() -> list[str]:
    return [p.strip() for p in os.environ.get("MCP_ALLOWED_PARAMETERS", "").split(",") if p.strip()]


def get_parameter(name: str, *, max_age: int = DEFAULT_MAX_AGE_SECONDS) -> str:
    """Return a decrypted SecureString (or String) parameter, cached for ``max_age`` seconds."""
    if name not in allowed_parameters():
        raise PermissionError(f"parameter {name!r} is not declared in this server's server.toml")
    # Imported lazily: Powertools parameters needs boto3, which the Lambda
    # Python runtime provides and local tests do not need.
    from aws_lambda_powertools.utilities import parameters

    value = parameters.get_parameter(name, decrypt=True, max_age=max_age)
    return str(value)
