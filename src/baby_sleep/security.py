"""Verifying Supabase Auth access tokens, and invite tokens.

The phone app signs people in with Supabase Auth and sends the Supabase access token
(a JWT) as ``Authorization: Bearer <token>``. We verify it ourselves:

* asymmetric keys (ES256/RS256, the default for new Supabase projects): checked against
  the project's public keys at ``<SUPABASE_URL>/auth/v1/.well-known/jwks.json``;
* legacy shared secret (HS256): only if ``SUPABASE_JWT_SECRET`` is configured.
"""

import hashlib
import secrets
import time
import uuid
from dataclasses import dataclass
from functools import lru_cache
from typing import Any

import jwt

from baby_sleep.config import Settings, get_settings

ASYMMETRIC_ALGS = ["ES256", "RS256", "EdDSA"]

# Clock leeway for "issued in the future" (#104). Our server's clock may run a little
# behind Supabase's, so a brand-new token's `iat`/`nbf` can look a few seconds ahead of
# us. 30 s covers normal clock drift on synced servers while still refusing a token
# minted minutes ahead. `exp` gets no leeway: an expired token is refused at once.
TOKEN_CLOCK_LEEWAY_SECONDS = 30


@dataclass(frozen=True)
class AuthClaims:
    auth_id: uuid.UUID
    email: str
    display_name: str | None
    account_type: str | None


@lru_cache
def _jwks_client(jwks_url: str) -> jwt.PyJWKClient:
    # Caches keys; refetches when it sees an unknown key id (handles key rotation).
    return jwt.PyJWKClient(jwks_url, cache_keys=True, lifespan=3600)


def _decode(token: str, s: Settings) -> dict[str, Any]:
    header = jwt.get_unverified_header(token)
    alg = header.get("alg")
    issuer = f"{s.supabase_url}/auth/v1" if s.supabase_url else None
    options: Any = {"require": ["exp", "sub"], "verify_iss": issuer is not None}

    if alg == "HS256":
        secret = s.supabase_jwt_secret.get_secret_value()
        if not secret:
            raise jwt.InvalidTokenError("HS256 token but SUPABASE_JWT_SECRET is not configured")
        key: Any = secret
        algs = ["HS256"]
    elif alg in ASYMMETRIC_ALGS:
        if not s.supabase_url:
            raise jwt.InvalidTokenError("SUPABASE_URL is not configured")
        key = _jwks_client(
            f"{s.supabase_url}/auth/v1/.well-known/jwks.json"
        ).get_signing_key_from_jwt(token)
        algs = ASYMMETRIC_ALGS
    else:
        raise jwt.InvalidTokenError(f"Unsupported token algorithm {alg!r}")

    claims: dict[str, Any] = jwt.decode(
        token,
        key,
        algorithms=algs,
        audience="authenticated",
        issuer=issuer,
        options=options,
        leeway=TOKEN_CLOCK_LEEWAY_SECONDS,
    )
    # PyJWT applies one leeway to iat, nbf and exp alike. We only want it for iat/nbf, so
    # check exp again strictly (same rule as PyJWT without leeway: refused once exp <= now).
    # int() can't fail here: exp is required, and PyJWT has already checked it's an integer.
    if int(claims["exp"]) <= time.time():
        raise jwt.ExpiredSignatureError("Signature has expired")
    return claims


def verify_access_token(token: str, settings: Settings | None = None) -> AuthClaims:
    """Return who the token belongs to, or raise ``jwt.InvalidTokenError``."""
    s = settings or get_settings()
    claims = _decode(token, s)
    if claims.get("role") != "authenticated":
        raise jwt.InvalidTokenError("Not a signed-in user token")
    try:
        auth_id = uuid.UUID(str(claims["sub"]))
    except ValueError as e:
        raise jwt.InvalidTokenError("Bad subject") from e
    email = str(claims.get("email") or "").strip().lower()
    if not email:
        raise jwt.InvalidTokenError("Token has no email")
    meta = claims.get("user_metadata") or {}
    return AuthClaims(
        auth_id=auth_id,
        email=email,
        display_name=(meta.get("display_name") or meta.get("full_name") or None),
        account_type=meta.get("account_type"),
    )


# ---------- invite tokens ----------


def new_invite_token() -> tuple[str, str]:
    """Return (raw token for the link, hash to store)."""
    raw = secrets.token_urlsafe(32)
    return raw, hash_invite_token(raw)


def hash_invite_token(raw: str) -> str:
    return hashlib.sha256(raw.encode()).hexdigest()
