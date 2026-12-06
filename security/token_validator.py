"""JWT access token validation.

Validates tokens issued by the token service. Signature and
expiration verification are always enforced; only HS256 is
accepted. Tokens and signing secrets are never logged.
"""

import os

import jwt
from dotenv import load_dotenv

from security.token_service import MIN_SECRET_BYTES

load_dotenv()

ALLOWED_ALGORITHMS = ["HS256"]

REQUIRED_CLAIMS = ["sub", "role", "iss", "aud", "iat", "exp"]


def _load_config() -> dict:
    """Read and validate JWT validation configuration."""
    secret = os.environ.get("JWT_SECRET_KEY")
    issuer = os.environ.get("JWT_ISSUER")
    audience = os.environ.get("JWT_AUDIENCE")

    missing = [
        name
        for name, value in [
            ("JWT_SECRET_KEY", secret),
            ("JWT_ISSUER", issuer),
            ("JWT_AUDIENCE", audience),
        ]
        if value is None or not value.strip()
    ]

    if missing:
        raise RuntimeError(
            "Missing JWT configuration: "
            + ", ".join(missing)
        )

    if len(secret.encode("utf-8")) < MIN_SECRET_BYTES:
        raise RuntimeError(
            "JWT_SECRET_KEY does not meet the minimum length requirement"
        )

    return {
        "secret": secret,
        "issuer": issuer,
        "audience": audience,
    }


def validate_access_token(token: str) -> dict | None:
    """Validate a JWT access token.

    Returns {"customer_id": ..., "role": ...} for a valid
    token, or None for any invalid, expired, tampered or
    malformed token without exposing sensitive details.
    """
    if not isinstance(token, str) or not token.strip():
        return None

    config = _load_config()

    try:
        payload = jwt.decode(
            token,
            config["secret"],
            algorithms=ALLOWED_ALGORITHMS,
            issuer=config["issuer"],
            audience=config["audience"],
            options={
                "require": REQUIRED_CLAIMS,
                "verify_signature": True,
                "verify_exp": True,
                "verify_iat": True,
                "verify_iss": True,
                "verify_aud": True,
            },
        )
    except jwt.InvalidTokenError:
        return None

    sub = payload.get("sub")
    role = payload.get("role")

    if not isinstance(sub, str) or not sub.strip():
        return None

    if not isinstance(role, str) or not role.strip():
        return None

    return {
        "customer_id": sub,
        "role": role,
    }
