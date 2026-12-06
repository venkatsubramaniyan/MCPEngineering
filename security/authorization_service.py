"""Role-based MCP tool permission lookup.

Permissions are loaded from config/role_permissions.json at
call time. Invalid configuration always fails closed by raising
an internal RuntimeError; unknown roles/tools are denied.
"""

import json
import inspect
import re
import time
from functools import wraps
from pathlib import Path
from typing import Callable, TypeVar, cast

from mcp.server.mcpserver.exceptions import ToolError

from security.auth_middleware import get_authenticated_identity
from utils.logging_config import (
    application_event,
    request_context,
    security_audit,
)

CONFIG_PATH = (
    Path(__file__).resolve().parent.parent
    / "config"
    / "role_permissions.json"
)

F = TypeVar("F", bound=Callable)
_DENIED_MESSAGE = "Permission denied"
_POLICY_ID = re.compile(r"^POL\d{4}$")
_CLAIM_ID = re.compile(r"^CLM\d{4}$")


def _load_permissions() -> dict[str, list[str]]:
    """Load and validate the role permission configuration."""
    if not CONFIG_PATH.is_file():
        raise RuntimeError("Missing role permission configuration")

    try:
        permissions = json.loads(
            CONFIG_PATH.read_text(encoding="utf-8-sig")
        )
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        raise RuntimeError(
            "Invalid role permission configuration"
        ) from None

    if not isinstance(permissions, dict):
        raise RuntimeError("Invalid role permission configuration")

    for role, tools in permissions.items():
        if (
            not isinstance(role, str)
            or not role.strip()
            or not isinstance(tools, list)
            or any(not isinstance(tool, str) or not tool.strip() for tool in tools)
            or len(tools) != len(set(tools))
        ):
            raise RuntimeError("Invalid role permission configuration")

    return permissions


def is_tool_allowed(role: str, tool_name: str) -> bool:
    """Return whether the role is explicitly allowed to use a tool.

    Invalid or unknown arguments are denied. Missing or malformed
    configuration raises a sanitized RuntimeError; access is never
    granted when configuration cannot be validated.
    """
    if (
        not isinstance(role, str)
        or not role.strip()
        or not isinstance(tool_name, str)
        or not tool_name.strip()
    ):
        return False

    permissions = _load_permissions()
    allowed_tools = permissions.get(role)

    if allowed_tools is None:
        return False

    return tool_name in allowed_tools


def is_data_allowed(
    user_id: str,
    role: str,
    owner_customer_id: str,
) -> bool:
    """Return whether an identity may access a customer-owned record.

    The caller supplies the record owner; this function does not
    load or inspect business datasets.
    """
    if (
        not isinstance(user_id, str)
        or not user_id.strip()
        or not isinstance(role, str)
        or not role.strip()
        or not isinstance(owner_customer_id, str)
        or not owner_customer_id.strip()
    ):
        return False

    if role == "customer":
        return user_id == owner_customer_id

    if role == "support_agent":
        return True

    return False


def require_tool_permission(tool_name: str) -> Callable[[F], F]:
    """Require the verified request identity to be allowed a tool.

    The authorization decision uses only the role in the
    request-scoped authenticated identity, never tool arguments.
    """
    if not isinstance(tool_name, str) or not tool_name.strip():
        raise ValueError("tool_name must be a non-empty string")

    def decorator(function: F) -> F:
        def request_details(args, kwargs) -> tuple[str | None, str | None]:
            try:
                bound = inspect.signature(function).bind_partial(
                    *args, **kwargs
                )
            except TypeError:
                return None, None
            policy_id = bound.arguments.get("policy_id")
            claim_id = bound.arguments.get("claim_id")
            return (
                policy_id if isinstance(policy_id, str)
                and _POLICY_ID.fullmatch(policy_id) else None,
                claim_id if isinstance(claim_id, str)
                and _CLAIM_ID.fullmatch(claim_id) else None,
            )

        def authorize(
            args, kwargs
        ) -> tuple[dict | None, bool, str | None, str | None]:
            identity = None
            try:
                identity = get_authenticated_identity()
            except Exception as exc:
                application_event(
                    "identity_context_failed",
                    component="authorization",
                    error_type=type(exc).__name__,
                )

            user_id = (
                identity.get("customer_id")
                if isinstance(identity, dict)
                else None
            )
            role = identity.get("role") if isinstance(identity, dict) else None
            policy_id, claim_id = request_details(args, kwargs)
            allowed = False
            if isinstance(identity, dict):
                try:
                    allowed = is_tool_allowed(role, tool_name)
                except RuntimeError as exc:
                    application_event(
                        "authorization_configuration_failed",
                        component="authorization",
                        error_type=type(exc).__name__,
                    )

            security_audit(
                "tool_authorization",
                user_id=user_id if isinstance(user_id, str) else None,
                role=role if isinstance(role, str) else None,
                tool_name=tool_name,
                policy_id=policy_id,
                claim_id=claim_id,
                tool_authorized=allowed,
                outcome="allowed" if allowed else "denied",
            )
            if not allowed:
                raise ToolError(_DENIED_MESSAGE)
            return identity, allowed, policy_id, claim_id

        def run_sync(*args, **kwargs):
            user_id = role = policy_id = claim_id = None
            tool_authorized = False
            started = time.perf_counter()
            with request_context():
                try:
                    identity, tool_authorized, policy_id, claim_id = (
                        authorize(args, kwargs)
                    )
                    user_id = identity.get("customer_id")
                    role = identity.get("role")
                    result = function(*args, **kwargs)
                    duration_ms = (time.perf_counter() - started) * 1000
                    security_audit(
                        "tool_execution",
                        user_id=user_id,
                        role=role,
                        tool_name=tool_name,
                        policy_id=policy_id,
                        claim_id=claim_id,
                        tool_authorized=True,
                        outcome="success",
                        duration_ms=duration_ms,
                    )
                    application_event(
                        "tool_execution_succeeded",
                        component="authorization",
                        tool_name=tool_name,
                        duration_ms=duration_ms,
                        outcome="success",
                    )
                    return result
                except ToolError:
                    duration_ms = (time.perf_counter() - started) * 1000
                    security_audit(
                        "tool_execution",
                        user_id=user_id if isinstance(user_id, str) else None,
                        role=role if isinstance(role, str) else None,
                        tool_name=tool_name,
                        policy_id=policy_id,
                        claim_id=claim_id,
                        tool_authorized=tool_authorized,
                        outcome="denied" if not tool_authorized else "failure",
                        duration_ms=duration_ms,
                    )
                    application_event(
                        "tool_execution_failed",
                        component="authorization",
                        tool_name=tool_name,
                        reason="mcp_tool_error",
                        duration_ms=duration_ms,
                    )
                    raise
                except Exception as exc:
                    duration_ms = (time.perf_counter() - started) * 1000
                    application_event(
                        "unexpected_tool_error",
                        component="authorization",
                        tool_name=tool_name,
                        error_type=type(exc).__name__,
                        duration_ms=duration_ms,
                    )
                    security_audit(
                        "tool_execution",
                        user_id=user_id if isinstance(user_id, str) else None,
                        role=role if isinstance(role, str) else None,
                        tool_name=tool_name,
                        policy_id=policy_id,
                        claim_id=claim_id,
                        tool_authorized=tool_authorized,
                        outcome="failure",
                        duration_ms=duration_ms,
                    )
                    raise ToolError(
                        "Request could not be completed"
                    ) from None

        if inspect.iscoroutinefunction(function):
            @wraps(function)
            async def async_wrapper(*args, **kwargs):
                user_id = role = policy_id = claim_id = None
                tool_authorized = False
                started = time.perf_counter()
                with request_context():
                    try:
                        identity, tool_authorized, policy_id, claim_id = (
                            authorize(args, kwargs)
                        )
                        user_id = identity.get("customer_id")
                        role = identity.get("role")
                        result = await function(*args, **kwargs)
                        duration_ms = (time.perf_counter() - started) * 1000
                        security_audit(
                            "tool_execution",
                            user_id=user_id,
                            role=role,
                            tool_name=tool_name,
                            policy_id=policy_id,
                            claim_id=claim_id,
                            tool_authorized=True,
                            outcome="success",
                            duration_ms=duration_ms,
                        )
                        application_event(
                            "tool_execution_succeeded",
                            component="authorization",
                            tool_name=tool_name,
                            duration_ms=duration_ms,
                            outcome="success",
                        )
                        return result
                    except ToolError:
                        duration_ms = (time.perf_counter() - started) * 1000
                        security_audit(
                            "tool_execution",
                            user_id=user_id if isinstance(user_id, str) else None,
                            role=role if isinstance(role, str) else None,
                            tool_name=tool_name,
                            policy_id=policy_id,
                            claim_id=claim_id,
                            tool_authorized=tool_authorized,
                            outcome="denied" if not tool_authorized else "failure",
                            duration_ms=duration_ms,
                        )
                        application_event(
                            "tool_execution_failed",
                            component="authorization",
                            tool_name=tool_name,
                            reason="mcp_tool_error",
                            duration_ms=duration_ms,
                        )
                        raise
                    except Exception as exc:
                        duration_ms = (time.perf_counter() - started) * 1000
                        application_event(
                            "unexpected_tool_error",
                            component="authorization",
                            tool_name=tool_name,
                            error_type=type(exc).__name__,
                            duration_ms=duration_ms,
                        )
                        security_audit(
                            "tool_execution",
                            user_id=user_id if isinstance(user_id, str) else None,
                            role=role if isinstance(role, str) else None,
                            tool_name=tool_name,
                            policy_id=policy_id,
                            claim_id=claim_id,
                            tool_authorized=tool_authorized,
                            outcome="failure",
                            duration_ms=duration_ms,
                        )
                        raise ToolError(
                            "Request could not be completed"
                        ) from None

            return cast(F, async_wrapper)

        @wraps(function)
        def sync_wrapper(*args, **kwargs):
            return run_sync(*args, **kwargs)

        return cast(F, sync_wrapper)

    return decorator
