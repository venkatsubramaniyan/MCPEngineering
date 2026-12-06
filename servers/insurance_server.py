
import json
import re
import sys
from pathlib import Path

from mcp.server import MCPServer
from mcp.server.auth.settings import AuthSettings
from mcp.server.mcpserver.exceptions import ToolError

# Make the project root importable when this file is run as a
# script (e.g. `uv run python servers/insurance_server.py`).
sys.path.insert(
    0, str(Path(__file__).resolve().parent.parent)
)

from security.auth_middleware import JWTTokenVerifier
from security.auth_middleware import get_authenticated_identity
from security.authorization_service import (
    is_data_allowed,
    require_tool_permission,
)
from security.auth_routes import register_auth_routes
from utils.logging_config import application_event, security_audit

# Business data lives in JSON files under the project data
# directory, resolved relative to this file rather than the
# current working directory.
DATA_DIR = Path(__file__).resolve().parent.parent / "data"

# Base URL of this server, used for OAuth resource metadata in
# the SDK's bearer auth wiring. JWT issuer/audience validation
# itself happens in security/token_validator.py.
SERVER_URL = "http://127.0.0.1:8080"

mcp = MCPServer(
    "InsuranceMCPServer",
    token_verifier=JWTTokenVerifier(),
    auth=AuthSettings(
        issuer_url=SERVER_URL,
        resource_server_url=SERVER_URL,
        # Audience validation happens inside the JWT token
        # validator, not via RFC 8707 resource matching.
        validate_token_resource=False,
    ),
)

register_auth_routes(mcp)


def _load_records(filename: str) -> list:
    """Load a JSON array of records from the data directory."""
    path = DATA_DIR / filename

    if not path.is_file():
        raise RuntimeError("Missing server data file")

    try:
        records = json.loads(
            path.read_text(encoding="utf-8")
        )
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        raise RuntimeError("Invalid server data file") from None

    if not isinstance(records, list):
        raise RuntimeError("Invalid server data structure")

    return records


def _index_by(records: list, key: str) -> dict:
    """Index records by a unique key, rejecting duplicates."""
    indexed = {}

    for record in records:
        if not isinstance(record, dict):
            raise RuntimeError("Invalid server record")
        value = record.get(key)

        if value is None:
            raise RuntimeError("Invalid server record identity")

        if value in indexed:
            raise RuntimeError("Duplicate server record identity")

        indexed[value] = record

    return indexed


try:
    # Loaded once at startup; tools only read these indexes.
    CUSTOMERS = _index_by(
        _load_records("customers.json"),
        "customer_id",
    )
    POLICIES = _index_by(
        _load_records("policies.json"),
        "policy_id",
    )
    CLAIMS = _index_by(
        _load_records("claims.json"),
        "claim_id",
    )
    # One premium record per policy (one-to-one).
    PREMIUMS = _index_by(
        _load_records("premiums.json"),
        "policy_id",
    )
except Exception as exc:
    application_event(
        "server_configuration_failed",
        component="insurance_server",
        error_type=type(exc).__name__,
    )
    raise SystemExit("Insurance MCP server configuration is invalid") from None

_RECORD_ACCESS_DENIED = "Record not found or access denied"
_POLICY_ID_FORMAT = re.compile(r"^POL\d{4}$")
_CLAIM_ID_FORMAT = re.compile(r"^CLM\d{4}$")


def _validate_record_id(value: str, pattern: re.Pattern) -> str:
    """Validate an opaque policy or claim identifier."""
    if not isinstance(value, str) or not pattern.fullmatch(value):
        raise ToolError(_RECORD_ACCESS_DENIED)
    return value


def _require_record_owner(
    owner_customer_id: str,
    *,
    tool_name: str,
    policy_id: str | None = None,
    claim_id: str | None = None,
) -> None:
    """Authorize access to a record using the verified request identity."""
    identity = None
    try:
        identity = get_authenticated_identity()
    except Exception as exc:
        application_event(
            "identity_context_failed",
            component="insurance_server",
            error_type=type(exc).__name__,
        )

    user_id = identity.get("customer_id") if isinstance(identity, dict) else None
    role = identity.get("role") if isinstance(identity, dict) else None

    allowed = is_data_allowed(user_id, role, owner_customer_id)
    security_audit(
        "data_authorization",
        user_id=user_id if isinstance(user_id, str) else None,
        role=role if isinstance(role, str) else None,
        tool_name=tool_name,
        policy_id=policy_id,
        claim_id=claim_id,
        tool_authorized=True,
        data_authorized=allowed,
        outcome="allowed" if allowed else "denied",
    )
    if not allowed:
        application_event(
            "data_authorization_denied",
            component="insurance_server",
            tool_name=tool_name,
            reason="ownership_check_failed",
        )
        raise ToolError(_RECORD_ACCESS_DENIED)


@mcp.tool()
@require_tool_permission("get_policy_status")
def get_policy_status(policy_id: str) -> str:
    """Retrieve the status of an insurance policy."""

    policy_id = _validate_record_id(policy_id, _POLICY_ID_FORMAT)
    policy = POLICIES.get(policy_id)

    if not isinstance(policy, dict):
        raise ToolError(_RECORD_ACCESS_DENIED)

    _require_record_owner(
        policy.get("customer_id"),
        tool_name="get_policy_status",
        policy_id=policy_id,
    )

    return policy["policy_status"]


@mcp.tool()
@require_tool_permission("get_policy_details")
def get_policy_details(policy_id: str) -> dict:
    """Retrieve the full record of an insurance policy,
    including its type, status, coverage amount, currency,
    owning customer and start/expiry dates."""

    policy_id = _validate_record_id(policy_id, _POLICY_ID_FORMAT)
    policy = POLICIES.get(policy_id)

    if not isinstance(policy, dict):
        raise ToolError(_RECORD_ACCESS_DENIED)

    _require_record_owner(
        policy.get("customer_id"),
        tool_name="get_policy_details",
        policy_id=policy_id,
    )

    return policy


@mcp.tool()
@require_tool_permission("get_claim_status")
def get_claim_status(claim_id: str) -> str:
    """Retrieve the processing status of an insurance claim
    by its claim ID."""

    claim_id = _validate_record_id(claim_id, _CLAIM_ID_FORMAT)
    claim = CLAIMS.get(claim_id)

    if not isinstance(claim, dict):
        raise ToolError(_RECORD_ACCESS_DENIED)

    policy_id = claim.get("policy_id")
    if not isinstance(policy_id, str) or not _POLICY_ID_FORMAT.fullmatch(
        policy_id
    ):
        raise ToolError(_RECORD_ACCESS_DENIED)

    policy = POLICIES.get(policy_id)
    if not isinstance(policy, dict):
        raise ToolError(_RECORD_ACCESS_DENIED)

    _require_record_owner(
        policy.get("customer_id"),
        tool_name="get_claim_status",
        policy_id=policy_id,
        claim_id=claim_id,
    )

    return claim["claim_status"]


@mcp.tool()
@require_tool_permission("get_premium_details")
def get_premium_details(policy_id: str) -> dict:
    """Retrieve the current premium arrangement for an
    insurance policy, including premium amount, currency,
    payment frequency, last payment date, next due date and
    payment status."""

    policy_id = _validate_record_id(policy_id, _POLICY_ID_FORMAT)
    premium = PREMIUMS.get(policy_id)

    if not isinstance(premium, dict):
        raise ToolError(_RECORD_ACCESS_DENIED)

    associated_policy_id = premium.get("policy_id")
    if (
        not isinstance(associated_policy_id, str)
        or associated_policy_id != policy_id
    ):
        raise ToolError(_RECORD_ACCESS_DENIED)

    policy = POLICIES.get(associated_policy_id)
    if not isinstance(policy, dict):
        raise ToolError(_RECORD_ACCESS_DENIED)

    _require_record_owner(
        policy.get("customer_id"),
        tool_name="get_premium_details",
        policy_id=policy_id,
    )

    return premium


if __name__ == "__main__":
    application_event(
        "server_starting",
        component="insurance_server",
        outcome="starting",
    )
    try:
        mcp.run(
            transport="streamable-http",
            host="127.0.0.1",
            port=8080,
            streamable_http_path="/mcp",
        )
    except Exception as exc:
        application_event(
            "server_start_failed",
            component="insurance_server",
            error_type=type(exc).__name__,
        )
        raise SystemExit("Insurance MCP server failed") from None
    except SystemExit:
        application_event(
            "server_start_failed",
            component="insurance_server",
            error_type="SystemExit",
        )
        raise SystemExit("Insurance MCP server failed") from None
    finally:
        application_event(
            "server_stopped",
            component="insurance_server",
            outcome="stopped",
        )
