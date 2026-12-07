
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
    require_tool_permission,
)
from security.auth_routes import register_auth_routes
from security.permission_service import is_tool_allowed
from services.insurance_service import (
    InsuranceService,
    InsuranceServiceError,
    PermissionDenied,
    RecordUnavailable,
    ServiceUnavailable,
    ValidationError,
)
from utils.logging_config import application_event
from utils.insurance_tool_descriptions import INSURANCE_TOOL_DESCRIPTIONS

# Base URL of this server, used for OAuth resource metadata in
# the SDK's bearer auth wiring. JWT issuer/audience validation
# itself happens in security/token_validator.py.
SERVER_URL = "http://127.0.0.1:8080"


class InsuranceMCPServer(MCPServer):
    """Expose only the tools allowed by the verified request role."""

    async def list_tools(self):
        tools = await super().list_tools()
        identity = _get_request_identity()
        role = identity.get("role") if isinstance(identity, dict) else None
        if not isinstance(role, str) or not role.strip():
            return []

        try:
            return [
                tool
                for tool in tools
                if is_tool_allowed(role, tool.name)
            ]
        except RuntimeError as exc:
            application_event(
                "authorization_configuration_failed",
                component="insurance_server",
                error_type=type(exc).__name__,
                outcome="error",
            )
            raise


mcp = InsuranceMCPServer(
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

try:
    insurance_service = InsuranceService()
except InsuranceServiceError as exc:
    application_event(
        "server_configuration_failed",
        component="insurance_server",
        error_type=type(exc).__name__,
    )
    raise SystemExit("Insurance MCP server configuration is invalid") from None


def _get_request_identity() -> dict | None:
    try:
        identity = get_authenticated_identity()
    except Exception as exc:
        application_event(
            "identity_context_failed",
            component="insurance_server",
            error_type=type(exc).__name__,
        )
        return None
    return identity if isinstance(identity, dict) else None


def _call_service(operation, *args):
    try:
        return operation(*args)
    except (PermissionDenied, RecordUnavailable, ValidationError):
        raise ToolError("Record not found or access denied") from None
    except ServiceUnavailable:
        raise ToolError("Request could not be completed") from None
    except InsuranceServiceError:
        raise ToolError("Request could not be completed") from None


@mcp.tool(description=INSURANCE_TOOL_DESCRIPTIONS["get_policy_status"])
@require_tool_permission("get_policy_status")
def get_policy_status(policy_id: str) -> str:
    return _call_service(
        insurance_service.get_policy_status,
        _get_request_identity(),
        policy_id,
    )


@mcp.tool(description=INSURANCE_TOOL_DESCRIPTIONS["get_policy_details"])
@require_tool_permission("get_policy_details")
def get_policy_details(policy_id: str) -> dict:
    return _call_service(
        insurance_service.get_policy_details,
        _get_request_identity(),
        policy_id,
    )


@mcp.tool(description=INSURANCE_TOOL_DESCRIPTIONS["get_claim_status"])
@require_tool_permission("get_claim_status")
def get_claim_status(claim_id: str) -> str:
    return _call_service(
        insurance_service.get_claim_status,
        _get_request_identity(),
        claim_id,
    )


@mcp.tool(description=INSURANCE_TOOL_DESCRIPTIONS["get_premium_details"])
@require_tool_permission("get_premium_details")
def get_premium_details(policy_id: str) -> dict:
    return _call_service(
        insurance_service.get_premium_details,
        _get_request_identity(),
        policy_id,
    )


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
