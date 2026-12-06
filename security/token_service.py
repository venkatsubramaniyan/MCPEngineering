"""JWT access token generation.

Internal backend service: callers pass an already authenticated
identity. Configuration comes from environment variables; the
secret key and generated tokens are never logged or exposed.
"""

import os
from datetime import datetime, timedelta, timezone

import jwt
from dotenv import load_dotenv

load_dotenv()

ALGORITHM = "HS256"
MIN_SECRET_BYTES = 32


def _load_config() -> dict:
    """Read and validate JWT configuration from the environment."""
    secret = os.environ.get("JWT_SECRET_KEY")
    issuer = os.environ.get("JWT_ISSUER")
    audience = os.environ.get("JWT_AUDIENCE")
    expiry = os.environ.get("JWT_EXPIRY_MINUTES")

    missing = [
        name
        for name, value in [
            ("JWT_SECRET_KEY", secret),
            ("JWT_ISSUER", issuer),
            ("JWT_AUDIENCE", audience),
            ("JWT_EXPIRY_MINUTES", expiry),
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
            "JWT_SECRET_KEY must be at least "
            f"{MIN_SECRET_BYTES} bytes"
        )

    try:
        expiry_minutes = int(expiry)
    except ValueError:
        raise RuntimeError(
            "JWT_EXPIRY_MINUTES must be an integer"
        ) from None

    if expiry_minutes <= 0:
        raise RuntimeError(
            "JWT_EXPIRY_MINUTES must be a positive integer"
        )

    return {
        "secret": secret,
        "issuer": issuer,
        "audience": audience,
        "expiry_minutes": expiry_minutes,
    }


def generate_access_token(customer_id: str, role: str) -> str:
    """Generate a signed HS256 JWT for an authenticated identity.

    Args:
        customer_id: The authenticated customer ID.
        role: The authenticated customer role.

    Returns:
        The encoded JWT string.
    """
    if not isinstance(customer_id, str) or not customer_id.strip():
        raise ValueError("customer_id must be a non-empty string")

    if not isinstance(role, str) or not role.strip():
        raise ValueError("role must be a non-empty string")

    config = _load_config()

    issued_at = datetime.now(timezone.utc)
    expires_at = issued_at + timedelta(
        minutes=config["expiry_minutes"]
    )

    payload = {
        "sub": customer_id,
        "role": role,
        "iss": config["issuer"],
        "aud": config["audience"],
        "iat": issued_at,
        "exp": expires_at,
    }

    return jwt.encode(
        payload,
        config["secret"],
        algorithm=ALGORITHM,
    )
