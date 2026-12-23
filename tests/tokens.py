"""Test helpers: an RSA key pair, a fake JWKS source and a Cognito-shaped token minter."""

from __future__ import annotations

import json
import time
from typing import Any

import jwt
from cryptography.hazmat.primitives.asymmetric import rsa

ISSUER = "https://cognito-idp.us-east-1.amazonaws.com/us-east-1_TESTPOOL"
DOMAIN = "mcp.example.com"
RESOURCE = f"https://{DOMAIN}/example/mcp"
SCOPE = f"{RESOURCE}/invoke"
CLIENT_ID = "testclientid"
KID = "test-key-1"

_PRIVATE_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
_OTHER_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)


class StaticKeySource:
    """Stands in for ``jwt.PyJWKClient``: serves one public key by ``kid``."""

    def __init__(self) -> None:
        jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(_PRIVATE_KEY.public_key()))
        jwk.update({"kid": KID, "alg": "RS256", "use": "sig"})
        self._jwk = jwt.PyJWK(jwk)

    def get_signing_key_from_jwt(self, token: str) -> jwt.PyJWK:
        if jwt.get_unverified_header(token).get("kid") != KID:
            raise jwt.PyJWKClientError("unknown kid")
        return self._jwk


def mint(
    *,
    aud: Any = RESOURCE,
    scope: str | None = SCOPE,
    token_use: str = "access",
    iss: str = ISSUER,
    exp_offset: int = 900,
    signing_key: Any = None,
    groups: list[str] | None = None,
    omit: tuple[str, ...] = (),
) -> str:
    now = int(time.time())
    claims: dict[str, Any] = {
        "sub": "11111111-2222-3333-4444-555555555555",
        "iss": iss,
        "client_id": CLIENT_ID,
        "token_use": token_use,
        "auth_time": now,
        "iat": now,
        "exp": now + exp_offset,
        "jti": "jti-1",
        "username": "alice",
    }
    if aud is not None:
        claims["aud"] = aud
    if scope is not None:
        claims["scope"] = scope
    if groups is not None:
        claims["cognito:groups"] = groups
    for key in omit:
        claims.pop(key, None)
    key = signing_key or _PRIVATE_KEY
    return jwt.encode(claims, key, algorithm="RS256", headers={"kid": KID})


def other_key() -> Any:
    return _OTHER_KEY
