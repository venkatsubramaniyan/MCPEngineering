"""Reusable asynchronous OpenAI client initialization."""

import os

import httpx2
from openai import AsyncOpenAI

from utils.logging_config import application_event, configure_logging
from utils.runtime_config import bounded_float, bounded_int


def get_openai_client() -> AsyncOpenAI:
    """Return an AsyncOpenAI client with bounded configured retries."""
    configure_logging()
    api_key = os.environ.get("OPENAI_API_KEY")
    if not api_key or not api_key.strip():
        application_event(
            "llm_client_configuration_failed",
            component="llm_client",
            reason="missing_api_key",
        )
        raise RuntimeError("OPENAI_API_KEY must be configured")

    try:
        timeout_seconds = bounded_float(
            "OPENAI_TIMEOUT_SECONDS", 600.0, 0.1, 3600.0
        )
        connect_timeout_seconds = bounded_float(
            "OPENAI_CONNECT_TIMEOUT_SECONDS", 5.0, 0.1, 300.0
        )
        max_retries = bounded_int("OPENAI_MAX_RETRIES", 2, 0, 5)
    except RuntimeError as exc:
        application_event(
            "llm_client_configuration_failed",
            component="llm_client",
            error_type=type(exc).__name__,
            reason="invalid_runtime_configuration",
        )
        raise

    return AsyncOpenAI(
        api_key=api_key,
        timeout=httpx2.Timeout(
            timeout_seconds,
            connect=connect_timeout_seconds,
        ),
        max_retries=max_retries,
    )
