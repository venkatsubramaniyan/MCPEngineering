"""Reusable Streamable HTTP connectivity for MCP clients.

Transport-specific but domain-independent: callers supply the
endpoint URL, optional authentication headers and timeout
settings. No server URLs, tokens or business logic live here.
"""

from contextlib import asynccontextmanager

import httpx2
from mcp import Client
from mcp.client.streamable_http import streamable_http_client

from utils.logging_config import application_event
from utils.runtime_config import bounded_float


@asynccontextmanager
async def connect_mcp_server(
    url: str,
    headers: dict | None = None,
    timeout: float | None = None,
    read_timeout: float | None = None,
):
    """Yield an MCP client connected over Streamable HTTP.

    Manages the underlying httpx2.AsyncClient and the MCP
    client session, releasing both on completion or failure.
    Connection errors propagate to the caller unchanged.

    Args:
        url: The MCP endpoint URL.
        headers: Optional HTTP headers (e.g. authentication).
        timeout: Optional timeout in seconds for HTTP operations.
        read_timeout: Read timeout in seconds for streaming
            responses. If omitted, values come from bounded
            environment settings.
    """
    try:
        connect_timeout = (
            timeout
            if timeout is not None
            else bounded_float(
                "MCP_CONNECT_TIMEOUT_SECONDS",
                30.0,
                0.1,
                3600.0,
            )
        )
        streaming_timeout = (
            read_timeout
            if read_timeout is not None
            else bounded_float(
                "MCP_READ_TIMEOUT_SECONDS",
                300.0,
                0.1,
                3600.0,
            )
        )
    except RuntimeError as exc:
        application_event(
            "mcp_connection_failed",
            component="mcp_connection",
            error_type=type(exc).__name__,
            reason="invalid_timeout_configuration",
        )
        raise
    connected = False

    try:
        async with httpx2.AsyncClient(
            headers=headers,
            timeout=httpx2.Timeout(
                connect_timeout,
                read=streaming_timeout,
            ),
        ) as http_client:
            transport = streamable_http_client(
                url,
                http_client=http_client,
            )

            async with Client(transport) as mcp_client:
                connected = True
                application_event(
                    "mcp_connection_succeeded",
                    component="mcp_connection",
                    outcome="success",
                )
                yield mcp_client
    except Exception as exc:
        if not connected:
            application_event(
                "mcp_connection_failed",
                component="mcp_connection",
                error_type=type(exc).__name__,
                reason="connection_failed",
            )
        raise
