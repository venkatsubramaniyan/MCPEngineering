"""Transport-independent role and record permission checks."""

import json
from pathlib import Path

CONFIG_PATH = (
    Path(__file__).resolve().parent.parent
    / "config"
    / "role_permissions.json"
)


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
    """Return whether a role is explicitly allowed to use a tool."""
    if (
        not isinstance(role, str)
        or not role.strip()
        or not isinstance(tool_name, str)
        or not tool_name.strip()
    ):
        return False

    permissions = _load_permissions()
    allowed_tools = permissions.get(role)
    return allowed_tools is not None and tool_name in allowed_tools


def is_tool_known(tool_name: str) -> bool:
    """Return whether any configured role has the named tool."""
    if not isinstance(tool_name, str) or not tool_name.strip():
        return False

    permissions = _load_permissions()
    return any(tool_name in tools for tools in permissions.values())


def is_data_allowed(
    user_id: str,
    role: str,
    owner_customer_id: str,
) -> bool:
    """Return whether an identity may access a customer-owned record."""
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
