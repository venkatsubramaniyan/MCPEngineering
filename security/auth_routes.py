"""HTTP authentication routes for the Insurance MCP server.

Registers POST /auth/login alongside the MCP endpoint. Reuses
the existing authentication and token generation services; no
password or JWT logic is duplicated here. Credentials, tokens
and secrets are never logged.
"""

import asyncio

from starlette.requests import Request
from starlette.responses import JSONResponse

from security.auth_service import authenticate
from security.token_service import generate_access_token
from utils.logging_config import (
    application_event,
    request_context,
    security_audit,
)


def register_auth_routes(mcp) -> None:
    """Register authentication routes on an MCPServer instance."""

    @mcp.custom_route("/auth/login", methods=["POST"])
    async def login(request: Request) -> JSONResponse:
        with request_context():
            return await _handle_login(request)

    async def _handle_login(request: Request) -> JSONResponse:
        identity = None
        try:
            body = await request.json()
        except Exception:
            security_audit(
                "authentication",
                outcome="denied",
            )
            return JSONResponse(
                {"error": "Invalid JSON request body"},
                status_code=400,
            )

        if not isinstance(body, dict):
            security_audit(
                "authentication",
                outcome="denied",
            )
            return JSONResponse(
                {"error": "Invalid JSON request body"},
                status_code=400,
            )

        email = body.get("email")
        password = body.get("password")

        if (
            not isinstance(email, str)
            or not email.strip()
            or not isinstance(password, str)
            or not password
        ):
            security_audit(
                "authentication",
                outcome="denied",
            )
            return JSONResponse(
                {
                    "error": (
                        "email and password are required "
                        "non-empty strings"
                    )
                },
                status_code=400,
            )

        try:
            # Password verification is CPU-intensive (PBKDF2);
            # run it off the event loop.
            identity = await asyncio.to_thread(
                authenticate, email, password
            )

            if identity is None:
                security_audit(
                    "authentication",
                    outcome="denied",
                )
                application_event(
                    "authentication_failed",
                    component="auth_route",
                    reason="invalid_credentials",
                    outcome="denied",
                )
                return JSONResponse(
                    {"error": "Invalid credentials"},
                    status_code=401,
                )

            access_token = generate_access_token(
                identity["customer_id"],
                identity["role"],
            )

        except Exception as exc:
            # Internal configuration errors must not leak
            # sensitive details to the client.
            application_event(
                "authentication_route_failed",
                component="auth_route",
                error_type=type(exc).__name__,
            )
            security_audit(
                "authentication",
                user_id=(
                    identity.get("customer_id")
                    if isinstance(identity, dict)
                    else None
                ),
                role=identity.get("role") if isinstance(identity, dict) else None,
                outcome="error",
            )
            return JSONResponse(
                {"error": "Internal server error"},
                status_code=500,
            )

        security_audit(
            "authentication",
            user_id=identity["customer_id"],
            role=identity["role"],
            outcome="success",
        )
        application_event(
            "authentication_succeeded",
            component="auth_route",
            outcome="success",
        )
        return JSONResponse(
            {
                "access_token": access_token,
                "token_type": "Bearer",
            },
            status_code=200,
            headers={"Cache-Control": "no-store"},
        )
