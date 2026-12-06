"""Safe application and security audit logging.

Logs are JSON lines in separate rotating files under the project
logs directory. Only explicitly selected, sanitized metadata is
recorded; callers must never pass credentials, prompts or records.
"""

import contextvars
import json
import logging
import re
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from logging.handlers import RotatingFileHandler
from pathlib import Path

LOG_DIR = Path(__file__).resolve().parent.parent / "logs"
APPLICATION_LOG = logging.getLogger("mcpengineering.application")
SECURITY_AUDIT_LOG = logging.getLogger("mcpengineering.security")
_REQUEST_ID = contextvars.ContextVar("mcp_request_id", default=None)
_ID_PATTERN = re.compile(r"^[A-Za-z0-9._:-]{1,128}$")
_SENSITIVE_PATTERNS = (
    re.compile(r"(?i)\bBearer\s+\S+"),
    re.compile(
        r"\b(?:gh[pousr]_[A-Za-z0-9_]{20,}|github_pat_[A-Za-z0-9_]{20,})\b"
    ),
    re.compile(r"\bsk-[A-Za-z0-9_-]{20,}\b"),
    re.compile(
        r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b"
    ),
)
_configured = False


class _SdkRetryHandler(logging.Handler):
    """Record only known-safe retry notifications from SDK loggers."""

    def emit(self, record: logging.LogRecord) -> None:
        message = record.getMessage()
        if record.name == "openai._base_client" and message.startswith(
            "Retrying request in "
        ):
            application_event(
                "retry",
                component="openai",
                reason="sdk_transient_retry",
            )
        elif record.name == "mcp.client.streamable_http" and (
            "reconnecting" in message.lower()
        ):
            application_event(
                "retry",
                component="mcp",
                reason="sdk_stream_reconnection",
            )


def _safe_text(value: str | None, limit: int = 128) -> str | None:
    if value is None:
        return None
    clean = "".join(
        character if character.isprintable() else " "
        for character in value
    )
    for pattern in _SENSITIVE_PATTERNS:
        clean = pattern.sub("[REDACTED]", clean)
    return clean[:limit]


def configure_logging() -> None:
    """Configure separate rotating application and audit logs once."""
    global _configured
    if _configured:
        return

    LOG_DIR.mkdir(parents=True, exist_ok=True)
    handlers = (
        (APPLICATION_LOG, "application.log"),
        (SECURITY_AUDIT_LOG, "security-audit.log"),
    )
    for logger, filename in handlers:
        logger.setLevel(logging.INFO)
        logger.propagate = False
        if not logger.handlers:
            handler = RotatingFileHandler(
                LOG_DIR / filename,
                maxBytes=1_000_000,
                backupCount=5,
                encoding="utf-8",
            )
            handler.setFormatter(logging.Formatter("%(message)s"))
            logger.addHandler(handler)

    retry_handler = _SdkRetryHandler()
    retry_handler.setLevel(logging.INFO)
    for logger_name in ("openai._base_client", "mcp.client.streamable_http"):
        sdk_logger = logging.getLogger(logger_name)
        if not any(
            isinstance(handler, _SdkRetryHandler)
            for handler in sdk_logger.handlers
        ):
            sdk_logger.addHandler(retry_handler)
        sdk_logger.setLevel(logging.INFO)
        sdk_logger.propagate = False
    _configured = True


@contextmanager
def request_context(request_id: str | None = None):
    """Set an isolated correlation ID for the current request/task."""
    candidate = request_id or uuid.uuid4().hex
    safe_id = candidate if _ID_PATTERN.fullmatch(candidate) else uuid.uuid4().hex
    token = _REQUEST_ID.set(safe_id)
    try:
        yield safe_id
    finally:
        _REQUEST_ID.reset(token)


def application_event(event: str, **details) -> None:
    """Write a sanitized application event with allowlisted fields."""
    configure_logging()
    allowed_fields = {
        "component",
        "error_type",
        "outcome",
        "reason",
        "status_code",
        "attempt",
        "max_attempts",
        "delay_seconds",
        "duration_ms",
        "timeout_seconds",
        "tool_name",
    }
    entry = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "event": _safe_text(event),
    }
    request_id = _REQUEST_ID.get()
    if request_id:
        entry["request_id"] = request_id
    for name in allowed_fields.intersection(details):
        value = details[name]
        if isinstance(value, str):
            entry[name] = _safe_text(value)
        elif isinstance(value, (int, float, bool)) or value is None:
            entry[name] = value
    APPLICATION_LOG.info(json.dumps(entry, separators=(",", ":")))


def security_audit(
    event: str,
    *,
    request_id: str | None = None,
    user_id: str | None = None,
    role: str | None = None,
    tool_name: str | None = None,
    policy_id: str | None = None,
    claim_id: str | None = None,
    tool_authorized: bool | None = None,
    data_authorized: bool | None = None,
    outcome: str | None = None,
    duration_ms: float | None = None,
) -> None:
    """Write a sanitized security event with only approved metadata."""
    configure_logging()
    entry = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "request_id": _safe_text(
            request_id or _REQUEST_ID.get() or uuid.uuid4().hex
        ),
        "event": _safe_text(event),
        "user_id": _safe_text(user_id),
        "role": _safe_text(role),
        "tool_name": _safe_text(tool_name),
        "policy_id": _safe_text(policy_id),
        "claim_id": _safe_text(claim_id),
        "tool_authorized": tool_authorized,
        "data_authorized": data_authorized,
        "outcome": _safe_text(outcome),
        "duration_ms": duration_ms,
    }
    SECURITY_AUDIT_LOG.info(json.dumps(entry, separators=(",", ":")))


configure_logging()
