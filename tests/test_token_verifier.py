"""CognitoTokenVerifier: signature, issuer, expiry, token_use and audience handling."""

import anyio
import pytest

from mcp_gateway.auth import CognitoTokenVerifier
from tests.tokens import CLIENT_ID, ISSUER, RESOURCE, SCOPE, StaticKeySource, mint, other_key


@pytest.fixture
def verifier() -> CognitoTokenVerifier:
    return CognitoTokenVerifier(issuer=ISSUER, resource_url=RESOURCE, key_source=StaticKeySource())


def verify(verifier: CognitoTokenVerifier, token: str):
    return anyio.run(verifier.verify_token, token)


def test_valid_access_token(verifier):
    info = verify(verifier, mint())
    assert info is not None
    assert info.client_id == CLIENT_ID
    assert info.subject == "11111111-2222-3333-4444-555555555555"
    assert info.scopes == [SCOPE]
    assert info.resource == RESOURCE
    assert info.claims["iss"] == ISSUER


def test_expired_token_rejected(verifier):
    assert verify(verifier, mint(exp_offset=-120)) is None


def test_wrong_issuer_rejected(verifier):
    assert verify(verifier, mint(iss="https://cognito-idp.us-east-1.amazonaws.com/us-east-1_OTHER")) is None


def test_bad_signature_rejected(verifier):
    assert verify(verifier, mint(signing_key=other_key())) is None


def test_garbage_rejected(verifier):
    assert verify(verifier, "not-a-jwt") is None


def test_id_token_rejected(verifier):
    # Cognito ID tokens carry aud=<client id> and token_use=id.
    assert verify(verifier, mint(token_use="id", aud=CLIENT_ID)) is None


def test_missing_audience_rejected(verifier):
    # Cognito omits `aud` from access tokens when the client sent no `resource`.
    assert verify(verifier, mint(aud=None)) is None


def test_wrong_audience_reported_for_sdk_to_reject(verifier):
    # The verifier reports the audience; the SDK compares it to resource_server_url
    # (see test_protocol.py::test_wrong_audience_rejected for the end-to-end 401).
    info = verify(verifier, mint(aud="https://mcp.example.com/other/mcp"))
    assert info is not None and info.resource == "https://mcp.example.com/other/mcp"


def test_audience_list_picks_this_server(verifier):
    info = verify(verifier, mint(aud=["https://mcp.example.com/other/mcp", RESOURCE]))
    assert info is not None and info.resource == RESOURCE


def test_missing_scope_yields_no_scopes(verifier):
    # Scope enforcement (403) is the SDK's job; see test_protocol.py.
    info = verify(verifier, mint(scope=None))
    assert info is not None and info.scopes == []


@pytest.mark.parametrize("claim", ["client_id", "token_use", "sub", "exp"])
def test_required_claims(verifier, claim):
    assert verify(verifier, mint(omit=(claim,))) is None
