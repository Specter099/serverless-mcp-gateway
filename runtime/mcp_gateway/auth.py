"""Function-level token gate: verify Cognito access tokens with PyJWT.

API Gateway's Cognito authorizer already checked the token at the edge. This
second check exists so a function never trusts its caller: it verifies the
signature (RS256, keys from the pool's JWKS), issuer, expiry and
``token_use``, then reports the token's audience as ``AccessToken.resource``.
The SDK (``AuthSettings(validate_token_resource=True)``) compares that
resource with this server's URL and enforces the required scope, so it emits
the protocol's ``401``/``403`` responses with ``WWW-Authenticate``.

No JWT crypto is written here; PyJWT does all of it.
"""

from __future__ import annotations

import logging
from collections.abc import Iterable
from typing import Any, Protocol

import anyio.to_thread
import jwt
from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.auth.provider import AccessToken
from mcp.server.mcpserver.exceptions import ToolError

logger = logging.getLogger(__name__)

ALGORITHMS = ["RS256"]
LEEWAY_SECONDS = 10
JWKS_CACHE_SECONDS = 3600


class SigningKeySource(Protocol):
    """What the verifier needs from a JWKS client (``jwt.PyJWKClient`` satisfies it)."""

    def get_signing_key_from_jwt(self, token: str) -> jwt.PyJWK: ...


# One JWKS client per issuer per process, so warm invocations reuse fetched keys.
_JWKS_CLIENTS: dict[str, SigningKeySource] = {}


def jwks_client_for(issuer: str) -> SigningKeySource:
    client = _JWKS_CLIENTS.get(issuer)
    if client is None:
        client = jwt.PyJWKClient(
            f"{issuer}/.well-known/jwks.json",
            cache_jwk_set=True,
            lifespan=JWKS_CACHE_SECONDS,
            cache_keys=True,
            timeout=5,
        )
        _JWKS_CLIENTS[issuer] = client
    return client


class CognitoTokenVerifier:
    """``mcp.server.auth.provider.TokenVerifier`` for Cognito user pool access tokens."""

    def __init__(
        self,
        *,
        issuer: str,
        resource_url: str,
        allowed_groups: Iterable[str] = (),
        key_source: SigningKeySource | None = None,
        leeway: int = LEEWAY_SECONDS,
    ) -> None:
        self.issuer = issuer
        self.resource_url = resource_url
        self.allowed_groups = frozenset(allowed_groups)
        self.key_source = key_source or jwks_client_for(issuer)
        self.leeway = leeway

    async def verify_token(self, token: str) -> AccessToken | None:
        try:
            # The JWKS fetch is blocking network I/O on a cache miss.
            signing_key = await anyio.to_thread.run_sync(self.key_source.get_signing_key_from_jwt, token)
            claims: dict[str, Any] = jwt.decode(
                token,
                signing_key.key,
                algorithms=ALGORITHMS,
                issuer=self.issuer,
                leeway=self.leeway,
                options={
                    "require": ["exp", "iat", "iss", "sub", "token_use", "client_id"],
                    # Audience is compared by the SDK against resource_server_url
                    # (validate_token_resource=True); a missing one is refused below.
                    "verify_aud": False,
                },
            )
        except (jwt.PyJWTError, ValueError) as exc:
            logger.info("rejected bearer token: %s", type(exc).__name__)
            return None

        if claims.get("token_use") != "access":
            logger.info("rejected bearer token: token_use=%r", claims.get("token_use"))
            return None

        resource = self._resource_from_aud(claims.get("aud"))
        if resource is None:
            # Without a `resource` parameter Cognito issues access tokens with no
            # `aud`. Such a token is not bound to any server, so it is refused here
            # as well as by the SDK's resource check.
            logger.info("rejected bearer token: no audience")
            return None

        scope_claim = claims.get("scope", "")
        scopes = scope_claim.split() if isinstance(scope_claim, str) else []
        if self.allowed_groups and self.allowed_groups.isdisjoint(_groups(claims)):
            # The token is genuine but this person may not use this server. Without scopes the
            # SDK answers 403; refusing the token instead (401) would make clients sign in again.
            logger.warning("refused sub=%s: not in a group this server allows", claims["sub"])
            scopes = []
        return AccessToken(
            token=token,
            client_id=str(claims["client_id"]),
            scopes=scopes,
            expires_at=int(claims["exp"]),
            resource=resource,
            subject=str(claims["sub"]),
            claims={"iss": claims["iss"], "username": claims.get("username")},
        )

    def _resource_from_aud(self, aud: Any) -> str | None:
        """Map ``aud`` to ``AccessToken.resource``: a string as-is; for a list, this server's entry."""
        if isinstance(aud, str) and aud:
            return aud
        if isinstance(aud, list) and aud:
            wanted = self.resource_url.rstrip("/")
            for entry in aud:
                if isinstance(entry, str) and entry.rstrip("/") == wanted:
                    return entry
            first = aud[0]
            return first if isinstance(first, str) else None
        return None


def _groups(claims: dict[str, Any]) -> list[str]:
    groups = claims.get("cognito:groups")
    return [g for g in groups if isinstance(g, str)] if isinstance(groups, list) else []


def require_scope(name: str) -> None:
    """Raise a ``ToolError`` unless the caller's token carries ``{resource}/{name}``.

    For optional per-tool scopes declared in ``server.toml`` (``scopes = [...]``).
    A no-op when auth is disabled for local development (there is no token).
    """
    token = get_access_token()
    if token is None:
        return
    wanted = f"{(token.resource or '').rstrip('/')}/{name}"
    if wanted not in token.scopes:
        raise ToolError(f"This tool requires the scope {wanted}")
