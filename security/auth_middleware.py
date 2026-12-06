"""Authentication enforcement for the Insurance MCP server.

Bridges the MCP SDK's native bearer authentication to the
existing JWT token validator. The SDK wraps the /mcp endpoint
with RequireAuthMiddleware (HTTP 401 + WWW-Authenticate) and
propagates the verified identity through a per-request
contextvar, so identity is isolated between concurrent
requests and never stored in shared mutable globals.
Tokens and secrets are never logged.
"""

from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.auth.provider import AccessToken

from security.token_validator import validate_access_token
from utils.logging_config import application_event, security_audit


class JWTTokenVerifier:
    """SDK TokenVerifier backed by the existing JWT validator."""

    async def verify_token(self, token: str) -> AccessToken | None:
        """Verify a bearer token; return access info or None.

        Fails closed: validation failures and internal
        configuration errors both result in rejection.
        """
        try:
            identity = validate_access_token(token)
        except RuntimeError as exc:
            # Configuration failure: reject rather than allow.
            application_event(
                "token_validation_failed",
                component="auth_middleware",
                error_type=type(exc).__name__,
                reason="configuration_error",
            )
            security_audit(
                "token_validation",
                outcome="rejected",
            )
            return None

        if identity is None:
            application_event(
                "token_validation_failed",
                component="auth_middleware",
                reason="invalid_token",
                outcome="denied",
            )
            security_audit(
                "token_validation",
                outcome="rejected",
            )
            return None

        security_audit(
            "token_validation",
            user_id=identity["customer_id"],
            role=identity["role"],
            outcome="accepted",
        )
        return AccessToken(
            token=token,
            client_id=identity["customer_id"],
            scopes=[],
            subject=identity["customer_id"],
            claims={"role": identity["role"]},
        )


def get_authenticated_identity() -> dict | None:
    """Return the verified identity for the current request.

    Reads the request-scoped auth contextvar set by the SDK's
    AuthContextMiddleware. Returns {"customer_id", "role"} or
    None when no authenticated identity is present. Downstream
    code must use this instead of trusting tool arguments.
    """
    access_token = get_access_token()

    if access_token is None:
        return None

    claims = access_token.claims or {}

    return {
        "customer_id": access_token.subject,
        "role": claims.get("role"),
    }
