"""FastAPI application for the Insurance service."""

from contextlib import asynccontextmanager
from pathlib import Path
from time import perf_counter
from typing import Callable, Literal, TypeVar

import uvicorn
from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse, JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field, ValidationError as PydanticValidationError

from security.auth_service import authenticate
from security.token_service import generate_access_token
from security.token_validator import validate_access_token
from services.insurance_service import (
    InsuranceService,
    InsuranceServiceError,
    PermissionDenied,
    RecordUnavailable,
    ToolPermissionDenied,
    ValidationError,
)
from utils.logging_config import (
    application_event,
    configure_logging,
    request_context,
    security_audit,
)
from utils.webmcp_orchestrator import (
    FinalAnswerTimeout,
    FinalAnswerUnavailable,
    InvalidAnswerInput,
    InvalidToolDefinitions,
    ToolNotPermitted,
    ToolSelectionConfigurationError,
    ToolSelectionTimeout,
    ToolSelectionUnavailable,
    generate_final_answer,
    select_tool,
)

configure_logging()
bearer_scheme = HTTPBearer(auto_error=False)
_T = TypeVar("_T")
WEB_DIR = Path(__file__).resolve().parent.parent / "web"
MAX_AGENT_REQUEST_BYTES = 64 * 1024


class LoginRequest(BaseModel):
    """Credentials submitted to the login endpoint."""

    email: str
    password: str


class ToolSelectionRequest(BaseModel):
    """Bounded query and dynamically discovered OpenAI function definitions."""

    model_config = ConfigDict(extra="forbid")

    query: str = Field(min_length=1, max_length=4000)
    tools: list[dict[str, object]] = Field(max_length=8)


class FinalAnswerRequest(BaseModel):
    """Browser-reported tool execution data for final answer generation."""

    model_config = ConfigDict(extra="forbid")

    query: str = Field(min_length=1, max_length=4000)
    tool_name: str = Field(min_length=1, max_length=64)
    arguments: dict[str, object]
    execution_status: Literal["success", "failed", "denied"]
    execution_result: object | None = None


@asynccontextmanager
async def lifespan(_: FastAPI):
    application_event(
        "api_server_starting",
        component="insurance_api",
        outcome="starting",
    )
    yield
    application_event(
        "api_server_stopped",
        component="insurance_api",
        outcome="stopped",
    )


app = FastAPI(
    title="Insurance API",
    lifespan=lifespan,
)
app.state.insurance_service = InsuranceService()
app.mount("/assets", StaticFiles(directory=WEB_DIR), name="assets")


@app.middleware("http")
async def add_request_context(request: Request, call_next):
    with request_context():
        return await call_next(request)


@app.get("/health")
def health() -> dict[str, str]:
    """Report that the API process is responsive."""
    return {"status": "healthy"}


@app.get("/", include_in_schema=False)
def frontend() -> FileResponse:
    """Serve the same-origin Insurance frontend."""
    return FileResponse(WEB_DIR / "index.html")


@app.post("/auth/login")
def login(
    credentials: LoginRequest,
    response: Response,
) -> dict[str, str]:
    """Authenticate an identity and issue a bearer access token."""
    try:
        identity = authenticate(credentials.email, credentials.password)
    except Exception as exc:
        application_event(
            "authentication_route_failed",
            component="insurance_api",
            error_type=type(exc).__name__,
        )
        security_audit("authentication", outcome="error")
        raise HTTPException(
            status_code=500,
            detail="Authentication service unavailable",
        ) from None

    if identity is None:
        application_event(
            "authentication_failed",
            component="insurance_api",
            reason="invalid_credentials",
            outcome="denied",
        )
        security_audit("authentication", outcome="denied")
        raise HTTPException(
            status_code=401,
            detail="Invalid credentials",
        )

    try:
        access_token = generate_access_token(
            identity["customer_id"],
            identity["role"],
        )
    except Exception as exc:
        application_event(
            "authentication_route_failed",
            component="insurance_api",
            error_type=type(exc).__name__,
        )
        security_audit(
            "authentication",
            user_id=identity.get("customer_id"),
            role=identity.get("role"),
            outcome="error",
        )
        raise HTTPException(
            status_code=500,
            detail="Authentication service unavailable",
        ) from None

    security_audit(
        "authentication",
        user_id=identity["customer_id"],
        role=identity["role"],
        outcome="success",
    )
    application_event(
        "authentication_succeeded",
        component="insurance_api",
        outcome="success",
    )
    response.headers["Cache-Control"] = "no-store"
    return {
        "access_token": access_token,
        "token_type": "Bearer",
    }


def get_current_identity(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
) -> dict[str, str]:
    """Return the identity verified from the current bearer token."""
    if credentials is None or credentials.scheme.casefold() != "bearer":
        application_event(
            "token_validation_failed",
            component="insurance_api",
            reason="missing_bearer_token",
            outcome="denied",
        )
        security_audit("token_validation", outcome="rejected")
        raise HTTPException(
            status_code=401,
            detail="Invalid or missing bearer token",
            headers={"WWW-Authenticate": "Bearer"},
        )

    try:
        identity = validate_access_token(credentials.credentials)
    except RuntimeError as exc:
        application_event(
            "token_validation_failed",
            component="insurance_api",
            error_type=type(exc).__name__,
            reason="configuration_error",
            outcome="denied",
        )
        security_audit("token_validation", outcome="rejected")
        raise HTTPException(
            status_code=500,
            detail="Authentication service unavailable",
        ) from None

    if identity is None:
        application_event(
            "token_validation_failed",
            component="insurance_api",
            reason="invalid_token",
            outcome="denied",
        )
        security_audit("token_validation", outcome="rejected")
        raise HTTPException(
            status_code=401,
            detail="Invalid or missing bearer token",
            headers={"WWW-Authenticate": "Bearer"},
        )

    security_audit(
        "token_validation",
        user_id=identity["customer_id"],
        role=identity["role"],
        outcome="accepted",
    )
    return identity


def _call_insurance_service(
    operation: Callable[..., _T],
    identity: dict[str, str],
    record_id: str,
    tool_name: str,
) -> _T:
    """Invoke an authorized service operation and map its safe errors."""
    started = perf_counter()
    try:
        result = operation(identity, record_id)
    except ValidationError:
        application_event(
            "api_operation_failed",
            component="insurance_api",
            tool_name=tool_name,
            reason="invalid_input",
        )
        security_audit(
            "api_execution",
            user_id=identity.get("customer_id"),
            role=identity.get("role"),
            tool_name=tool_name,
            tool_authorized=True,
            outcome="invalid",
            duration_ms=(perf_counter() - started) * 1000,
        )
        raise HTTPException(
            status_code=400,
            detail="Invalid record identifier",
        ) from None
    except ToolPermissionDenied:
        application_event(
            "api_operation_denied",
            component="insurance_api",
            tool_name=tool_name,
            reason="tool_permission_denied",
            outcome="denied",
        )
        security_audit(
            "api_execution",
            user_id=identity.get("customer_id"),
            role=identity.get("role"),
            tool_name=tool_name,
            tool_authorized=False,
            outcome="denied",
            duration_ms=(perf_counter() - started) * 1000,
        )
        raise HTTPException(
            status_code=403,
            detail="Permission denied",
        ) from None
    except PermissionDenied:
        application_event(
            "api_operation_denied",
            component="insurance_api",
            tool_name=tool_name,
            reason="record_not_found_or_access_denied",
            outcome="denied",
        )
        security_audit(
            "api_execution",
            user_id=identity.get("customer_id"),
            role=identity.get("role"),
            tool_name=tool_name,
            tool_authorized=True,
            data_authorized=False,
            outcome="denied",
            duration_ms=(perf_counter() - started) * 1000,
        )
        raise HTTPException(
            status_code=404,
            detail="Record not found or access denied",
        ) from None
    except RecordUnavailable:
        application_event(
            "api_operation_denied",
            component="insurance_api",
            tool_name=tool_name,
            reason="record_not_found_or_access_denied",
            outcome="denied",
        )
        security_audit(
            "api_execution",
            user_id=identity.get("customer_id"),
            role=identity.get("role"),
            tool_name=tool_name,
            tool_authorized=True,
            outcome="denied",
            duration_ms=(perf_counter() - started) * 1000,
        )
        raise HTTPException(
            status_code=404,
            detail="Record not found or access denied",
        ) from None
    except InsuranceServiceError as exc:
        application_event(
            "api_operation_failed",
            component="insurance_api",
            tool_name=tool_name,
            error_type=type(exc).__name__,
            reason="service_failure",
            outcome="error",
        )
        security_audit(
            "api_execution",
            user_id=identity.get("customer_id"),
            role=identity.get("role"),
            tool_name=tool_name,
            tool_authorized=True,
            outcome="error",
            duration_ms=(perf_counter() - started) * 1000,
        )
        raise HTTPException(
            status_code=500,
            detail="Request could not be completed",
        ) from None
    except Exception as exc:
        application_event(
            "api_operation_failed",
            component="insurance_api",
            tool_name=tool_name,
            error_type=type(exc).__name__,
            reason="unexpected_failure",
            outcome="error",
        )
        security_audit(
            "api_execution",
            user_id=identity.get("customer_id"),
            role=identity.get("role"),
            tool_name=tool_name,
            tool_authorized=True,
            outcome="error",
            duration_ms=(perf_counter() - started) * 1000,
        )
        raise HTTPException(
            status_code=500,
            detail="Request could not be completed",
        ) from None

    duration_ms = (perf_counter() - started) * 1000
    application_event(
        "api_operation_succeeded",
        component="insurance_api",
        tool_name=tool_name,
        duration_ms=duration_ms,
        outcome="success",
    )
    security_audit(
        "api_execution",
        user_id=identity.get("customer_id"),
        role=identity.get("role"),
        tool_name=tool_name,
        tool_authorized=True,
        data_authorized=True,
        outcome="success",
        duration_ms=duration_ms,
    )
    return result


@app.get("/policies/{policy_id}/status")
def get_policy_status(
    policy_id: str,
    identity: dict[str, str] = Depends(get_current_identity),
) -> str:
    return _call_insurance_service(
        app.state.insurance_service.get_policy_status,
        identity,
        policy_id,
        "get_policy_status",
    )


@app.get("/policies/{policy_id}")
def get_policy_details(
    policy_id: str,
    identity: dict[str, str] = Depends(get_current_identity),
) -> dict:
    return _call_insurance_service(
        app.state.insurance_service.get_policy_details,
        identity,
        policy_id,
        "get_policy_details",
    )


@app.get("/claims/{claim_id}/status")
def get_claim_status(
    claim_id: str,
    identity: dict[str, str] = Depends(get_current_identity),
) -> str:
    return _call_insurance_service(
        app.state.insurance_service.get_claim_status,
        identity,
        claim_id,
        "get_claim_status",
    )


@app.get("/policies/{policy_id}/premium")
def get_premium_details(
    policy_id: str,
    identity: dict[str, str] = Depends(get_current_identity),
) -> dict:
    return _call_insurance_service(
        app.state.insurance_service.get_premium_details,
        identity,
        policy_id,
        "get_premium_details",
    )


async def _read_bounded_json_body(request: Request) -> bytearray:
    content_type = request.headers.get("content-type", "").split(";", 1)[0].strip()
    if content_type.casefold() != "application/json":
        raise HTTPException(
            status_code=415,
            detail="Expected a JSON request body",
        )

    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > MAX_AGENT_REQUEST_BYTES:
            raise HTTPException(
                status_code=413,
                detail="Request body is too large",
            )
        body.extend(chunk)
    return body


async def _read_tool_selection_request(request: Request) -> ToolSelectionRequest:
    body = await _read_bounded_json_body(request)

    try:
        payload = ToolSelectionRequest.model_validate_json(body)
    except PydanticValidationError:
        raise HTTPException(
            status_code=400,
            detail="Invalid tool selection request",
        ) from None

    if not payload.query.strip():
        raise HTTPException(
            status_code=400,
            detail="Invalid tool selection request",
        )
    return payload


async def _read_final_answer_request(request: Request) -> FinalAnswerRequest:
    body = await _read_bounded_json_body(request)

    try:
        payload = FinalAnswerRequest.model_validate_json(body)
    except PydanticValidationError:
        raise HTTPException(
            status_code=400,
            detail="Invalid final answer request",
        ) from None

    if (
        not payload.query.strip()
        or (
            payload.execution_status == "success"
            and payload.execution_result is None
        )
        or (
            payload.execution_status != "success"
            and payload.execution_result is not None
        )
    ):
        raise HTTPException(
            status_code=400,
            detail="Invalid final answer request",
        )
    return payload


@app.post(
    "/agent/select-tool",
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {
                "application/json": {
                    "schema": ToolSelectionRequest.model_json_schema(),
                }
            },
        }
    },
)
async def agent_select_tool(
    request: Request,
    identity: dict[str, str] = Depends(get_current_identity),
) -> dict:
    try:
        payload = await _read_tool_selection_request(request)
    except HTTPException as exc:
        application_event(
            "llm_tool_selection_rejected",
            component="insurance_api",
            reason="invalid_request",
            status_code=exc.status_code,
            outcome="denied",
        )
        security_audit(
            "llm_tool_selection",
            user_id=identity.get("customer_id"),
            role=identity.get("role"),
            outcome="invalid",
        )
        raise

    started = perf_counter()
    try:
        result = await select_tool(
            payload.query,
            payload.tools,
            identity["role"],
            user_id=identity["customer_id"],
        )
    except InvalidToolDefinitions:
        application_event(
            "llm_tool_selection_rejected",
            component="insurance_api",
            reason="invalid_tool_definitions",
            status_code=400,
            outcome="denied",
        )
        security_audit(
            "llm_tool_selection",
            user_id=identity.get("customer_id"),
            role=identity.get("role"),
            outcome="invalid",
            duration_ms=(perf_counter() - started) * 1000,
        )
        raise HTTPException(
            status_code=400,
            detail="Invalid tool definitions",
        ) from None
    except ToolNotPermitted as exc:
        application_event(
            "llm_tool_selection_rejected",
            component="insurance_api",
            reason="tool_not_permitted",
            status_code=403,
            outcome="denied",
        )
        security_audit(
            "llm_tool_selection",
            user_id=identity.get("customer_id"),
            role=identity.get("role"),
            tool_name=exc.tool_name,
            tool_authorized=False,
            outcome="denied",
            duration_ms=(perf_counter() - started) * 1000,
        )
        raise HTTPException(
            status_code=403,
            detail="Tool is not permitted",
        ) from None
    except ToolSelectionConfigurationError:
        application_event(
            "llm_tool_selection_failed",
            component="insurance_api",
            reason="permission_configuration_unavailable",
            status_code=500,
            outcome="error",
        )
        security_audit(
            "llm_tool_selection",
            user_id=identity.get("customer_id"),
            role=identity.get("role"),
            outcome="error",
            duration_ms=(perf_counter() - started) * 1000,
        )
        raise HTTPException(
            status_code=500,
            detail="Tool selection is unavailable",
        ) from None
    except ToolSelectionTimeout:
        application_event(
            "llm_tool_selection_failed",
            component="insurance_api",
            reason="timeout",
            status_code=504,
            outcome="error",
        )
        security_audit(
            "llm_tool_selection",
            user_id=identity.get("customer_id"),
            role=identity.get("role"),
            outcome="error",
            duration_ms=(perf_counter() - started) * 1000,
        )
        raise HTTPException(
            status_code=504,
            detail="Tool selection timed out",
        ) from None
    except ToolSelectionUnavailable:
        application_event(
            "llm_tool_selection_failed",
            component="insurance_api",
            reason="model_selection_unavailable",
            status_code=502,
            outcome="error",
        )
        security_audit(
            "llm_tool_selection",
            user_id=identity.get("customer_id"),
            role=identity.get("role"),
            outcome="error",
            duration_ms=(perf_counter() - started) * 1000,
        )
        raise HTTPException(
            status_code=502,
            detail="Tool selection could not be completed",
        ) from None
    except Exception as exc:
        application_event(
            "llm_tool_selection_failed",
            component="insurance_api",
            error_type=type(exc).__name__,
            reason="unexpected_failure",
            outcome="error",
        )
        security_audit(
            "llm_tool_selection",
            user_id=identity.get("customer_id"),
            role=identity.get("role"),
            outcome="error",
            duration_ms=(perf_counter() - started) * 1000,
        )
        raise HTTPException(
            status_code=500,
            detail="Tool selection could not be completed",
        ) from None

    selected_tool = result.get("tool_name")
    duration_ms = (perf_counter() - started) * 1000
    security_audit(
        "llm_tool_selection",
        user_id=identity.get("customer_id"),
        role=identity.get("role"),
        tool_name=selected_tool if isinstance(selected_tool, str) else None,
        tool_authorized=True if selected_tool else None,
        outcome="selected" if selected_tool else "no_tool_required",
        duration_ms=duration_ms,
    )
    application_event(
        "llm_tool_selection_succeeded",
        component="insurance_api",
        tool_name=selected_tool if isinstance(selected_tool, str) else None,
        duration_ms=duration_ms,
        outcome="selected" if selected_tool else "no_tool_required",
    )
    return result


@app.post(
    "/agent/generate-answer",
    response_model=None,
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {
                "application/json": {
                    "schema": FinalAnswerRequest.model_json_schema(),
                }
            },
        }
    },
)
async def agent_generate_answer(
    request: Request,
    identity: dict[str, str] = Depends(get_current_identity),
) -> dict[str, str] | JSONResponse:
    try:
        payload = await _read_final_answer_request(request)
    except HTTPException as exc:
        application_event(
            "llm_final_answer_rejected",
            component="insurance_api",
            reason="invalid_request",
            status_code=exc.status_code,
            outcome="denied",
        )
        security_audit(
            "llm_final_answer",
            user_id=identity.get("customer_id"),
            role=identity.get("role"),
            outcome="invalid",
        )
        raise

    started = perf_counter()
    try:
        result = await generate_final_answer(
            query=payload.query,
            tool_name=payload.tool_name,
            arguments=payload.arguments,
            execution_result=payload.execution_result,
            role=identity["role"],
            execution_status=payload.execution_status,
        )
    except InvalidAnswerInput:
        application_event(
            "llm_final_answer_rejected",
            component="insurance_api",
            tool_name=payload.tool_name,
            reason="invalid_answer_input",
            status_code=400,
            outcome="denied",
        )
        security_audit(
            "llm_final_answer",
            user_id=identity.get("customer_id"),
            role=identity.get("role"),
            tool_name=payload.tool_name,
            outcome="invalid",
            duration_ms=(perf_counter() - started) * 1000,
        )
        raise HTTPException(
            status_code=400,
            detail="Invalid final answer request",
        ) from None
    except ToolNotPermitted as exc:
        application_event(
            "llm_final_answer_denied",
            component="insurance_api",
            tool_name=exc.tool_name,
            reason="tool_not_permitted",
            outcome="denied",
        )
        security_audit(
            "llm_final_answer",
            user_id=identity.get("customer_id"),
            role=identity.get("role"),
            tool_name=exc.tool_name,
            tool_authorized=False,
            outcome="denied",
            duration_ms=(perf_counter() - started) * 1000,
        )
        return JSONResponse(
            status_code=403,
            content={"answer": "The selected tool is not permitted."},
        )
    except ToolSelectionConfigurationError:
        application_event(
            "llm_final_answer_failed",
            component="insurance_api",
            tool_name=payload.tool_name,
            reason="permission_configuration_unavailable",
            outcome="error",
        )
        security_audit(
            "llm_final_answer",
            user_id=identity.get("customer_id"),
            role=identity.get("role"),
            tool_name=payload.tool_name,
            outcome="error",
            duration_ms=(perf_counter() - started) * 1000,
        )
        raise HTTPException(
            status_code=500,
            detail="Final answer generation is unavailable",
        ) from None
    except FinalAnswerTimeout:
        application_event(
            "llm_final_answer_failed",
            component="insurance_api",
            tool_name=payload.tool_name,
            reason="timeout",
            outcome="error",
        )
        security_audit(
            "llm_final_answer",
            user_id=identity.get("customer_id"),
            role=identity.get("role"),
            tool_name=payload.tool_name,
            tool_authorized=True,
            outcome="error",
            duration_ms=(perf_counter() - started) * 1000,
        )
        raise HTTPException(
            status_code=504,
            detail="Final answer generation timed out",
        ) from None
    except FinalAnswerUnavailable:
        application_event(
            "llm_final_answer_failed",
            component="insurance_api",
            tool_name=payload.tool_name,
            reason="model_answer_unavailable",
            outcome="error",
        )
        security_audit(
            "llm_final_answer",
            user_id=identity.get("customer_id"),
            role=identity.get("role"),
            tool_name=payload.tool_name,
            tool_authorized=True,
            outcome="error",
            duration_ms=(perf_counter() - started) * 1000,
        )
        raise HTTPException(
            status_code=502,
            detail="Final answer could not be generated",
        ) from None
    except Exception as exc:
        application_event(
            "llm_final_answer_failed",
            component="insurance_api",
            tool_name=payload.tool_name,
            error_type=type(exc).__name__,
            reason="unexpected_failure",
            outcome="error",
        )
        security_audit(
            "llm_final_answer",
            user_id=identity.get("customer_id"),
            role=identity.get("role"),
            tool_name=payload.tool_name,
            outcome="error",
            duration_ms=(perf_counter() - started) * 1000,
        )
        raise HTTPException(
            status_code=500,
            detail="Final answer could not be generated",
        ) from None

    success = payload.execution_status == "success"
    duration_ms = (perf_counter() - started) * 1000
    application_event(
        "llm_final_answer_succeeded" if success else "llm_final_answer_skipped",
        component="insurance_api",
        tool_name=payload.tool_name,
        reason=None if success else f"tool_execution_{payload.execution_status}",
        outcome="success" if success else payload.execution_status,
        duration_ms=duration_ms,
    )
    security_audit(
        "llm_final_answer",
        user_id=identity.get("customer_id"),
        role=identity.get("role"),
        tool_name=payload.tool_name,
        tool_authorized=True,
        outcome="success" if success else payload.execution_status,
        duration_ms=duration_ms,
    )
    return result


if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=8000)
