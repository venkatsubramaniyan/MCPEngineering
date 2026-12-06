"""Shared client-side authentication utility.

Independent of the LLM and MCP orchestration layers. Passwords,
access tokens and response bodies are never logged or included
in error messages.
"""

import asyncio

import httpx2

from utils.logging_config import application_event
from utils.runtime_config import bounded_float, bounded_int


_RETRYABLE_EXCEPTIONS = (
    httpx2.TimeoutException,
    httpx2.ConnectError,
    httpx2.RemoteProtocolError,
)


async def login(auth_url: str, email: str, password: str) -> str:
    """Authenticate against the login endpoint; return the JWT.

    Args:
        auth_url: The authentication endpoint URL.
        email: The customer email.
        password: The customer password.

    Returns:
        The access token string from a successful response.

    Raises:
        ValueError: If any argument is empty or invalid.
        RuntimeError: On authentication failure, invalid
            responses, connection failures or timeouts, with
            sanitized error messages.
    """
    if not isinstance(auth_url, str) or not auth_url.strip():
        raise ValueError("auth_url must be a non-empty string")

    if not isinstance(email, str) or not email.strip():
        raise ValueError("email must be a non-empty string")

    if not isinstance(password, str) or not password:
        raise ValueError("password must be a non-empty string")

    try:
        timeout_seconds = bounded_float(
            "AUTH_HTTP_TIMEOUT_SECONDS", 15.0, 0.1, 300.0
        )
        max_retries = bounded_int("AUTH_HTTP_RETRIES", 2, 0, 5)
        retry_base = bounded_float(
            "AUTH_RETRY_BASE_DELAY_SECONDS", 0.25, 0.05, 5.0
        )
    except RuntimeError as exc:
        application_event(
            "authentication_client_configuration_failed",
            component="auth_client",
            error_type=type(exc).__name__,
            reason="invalid_runtime_configuration",
        )
        raise

    async with httpx2.AsyncClient(
        timeout=httpx2.Timeout(timeout_seconds)
    ) as http_client:
        response = None
        for attempt in range(max_retries + 1):
            try:
                response = await http_client.post(
                    auth_url,
                    json={"email": email, "password": password},
                )
            except _RETRYABLE_EXCEPTIONS as exc:
                if attempt >= max_retries:
                    application_event(
                        "authentication_request_failed",
                        component="auth_client",
                        error_type=type(exc).__name__,
                        reason="transient_failure",
                    )
                    raise RuntimeError(
                        "Authentication service is temporarily unavailable"
                    ) from None
                delay = min(retry_base * (2**attempt), 30.0)
                application_event(
                    "retry",
                    component="auth_client",
                    error_type=type(exc).__name__,
                    attempt=attempt + 1,
                    max_attempts=max_retries + 1,
                    delay_seconds=delay,
                    reason="transient_failure",
                )
                await asyncio.sleep(delay)
                continue
            except httpx2.HTTPError as exc:
                application_event(
                    "authentication_request_failed",
                    component="auth_client",
                    error_type=type(exc).__name__,
                    reason="transport_failure",
                )
                raise RuntimeError(
                    "Could not reach the authentication service"
                ) from None

            if response.status_code in {408, 429, 500, 502, 503, 504}:
                if attempt < max_retries:
                    delay = min(retry_base * (2**attempt), 30.0)
                    application_event(
                        "retry",
                        component="auth_client",
                        attempt=attempt + 1,
                        max_attempts=max_retries + 1,
                        delay_seconds=delay,
                        status_code=response.status_code,
                        reason="transient_http_status",
                    )
                    await asyncio.sleep(delay)
                    continue
                application_event(
                    "authentication_request_failed",
                    component="auth_client",
                    status_code=response.status_code,
                    reason="transient_http_status",
                )
                raise RuntimeError(
                    "Authentication service is temporarily unavailable"
                )
            break

    if response is None:
        raise RuntimeError("Authentication service is unavailable")

    if response.status_code == 401:
        application_event(
            "authentication_failed",
            component="auth_client",
            status_code=401,
            reason="invalid_credentials",
        )
        raise RuntimeError("Authentication failed: invalid credentials")

    if response.status_code != 200:
        application_event(
            "authentication_request_failed",
            component="auth_client",
            status_code=response.status_code,
            reason="unexpected_http_status",
        )
        raise RuntimeError(
            f"Authentication failed with HTTP {response.status_code}"
        )

    try:
        body = response.json()
    except ValueError:
        application_event(
            "authentication_request_failed",
            component="auth_client",
            reason="invalid_json_response",
        )
        raise RuntimeError(
            "Authentication response was not valid JSON"
        ) from None

    if not isinstance(body, dict):
        application_event(
            "authentication_request_failed",
            component="auth_client",
            reason="invalid_response",
        )
        raise RuntimeError(
            "Authentication response had an unexpected format"
        )

    access_token = body.get("access_token")
    token_type = body.get("token_type")

    if token_type != "Bearer":
        application_event(
            "authentication_request_failed",
            component="auth_client",
            reason="invalid_token_type",
        )
        raise RuntimeError(
            "Authentication response did not provide a "
            "Bearer token"
        )

    if not isinstance(access_token, str) or not access_token.strip():
        application_event(
            "authentication_request_failed",
            component="auth_client",
            reason="invalid_access_token",
        )
        raise RuntimeError(
            "Authentication response did not contain a "
            "valid access token"
        )

    application_event(
        "authentication_succeeded",
        component="auth_client",
        outcome="success",
    )
    return access_token
