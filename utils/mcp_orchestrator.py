"""Reusable MCP + OpenAI tool orchestration.

Transport-agnostic and domain-agnostic: callers supply the
model, prompts and allowlist. Tool failures are never sent back
to the LLM for a factual answer.
"""

import json

from utils.logging_config import application_event


class ToolExecutionFailure(Exception):
    """A classified, sanitized failure from a tool invocation."""

    def __init__(self, category: str):
        self.category = category
        super().__init__(category)


def _failure_category(error_text: str) -> str:
    lowered = error_text.casefold()
    if any(
        marker in lowered
        for marker in (
            "permission denied",
            "record not found or access denied",
            "unauthorized",
            "forbidden",
        )
    ):
        return "restricted"
    if any(
        marker in lowered
        for marker in (
            "invalid",
            "validation",
            "must match",
            "malformed",
        )
    ):
        return "invalid_input"
    return "temporary"


def _user_failure_message(category: str) -> str:
    if category == "restricted":
        return (
            "I can't provide that information because access is "
            "restricted or the record is unavailable."
        )
    if category == "invalid_input":
        return (
            "I couldn't process the request. Please check the "
            "supplied arguments and try again."
        )
    return (
        "I couldn't complete the request because of a temporary "
        "service issue. Please try again later."
    )


async def discover_mcp_tools(mcp_client):
    """Dynamically discover the tools exposed by the MCP server."""
    discovered = await mcp_client.list_tools()
    return discovered.tools


def convert_tools_to_openai(mcp_tools):
    """Convert MCP tool definitions to OpenAI function-calling schemas."""
    return [
        {
            "type": "function",
            "function": {
                "name": tool.name,
                "description": tool.description or "",
                "parameters": tool.input_schema,
            },
        }
        for tool in mcp_tools
    ]


async def select_tools(llm, model, messages, openai_tools):
    """Ask the LLM to select tools for the conversation so far."""
    response = await llm.chat.completions.create(
        model=model,
        messages=messages,
        tools=openai_tools,
        tool_choice="auto",
    )
    return response.choices[0].message


def extract_tool_arguments(tool_call):
    """Extract the JSON arguments of an LLM tool call."""
    return json.loads(tool_call.function.arguments)


async def execute_tool(mcp_client, tool_name, arguments, allowed_tools):
    """Execute an allowlisted MCP tool without retrying its outcome."""
    if tool_name not in allowed_tools:
        raise ToolExecutionFailure("invalid_input")
    if not isinstance(arguments, dict):
        raise ToolExecutionFailure("invalid_input")

    result = await mcp_client.call_tool(tool_name, arguments)
    if result.is_error:
        error_text = "\n".join(
            block.text
            for block in result.content
            if hasattr(block, "text")
        )
        raise ToolExecutionFailure(_failure_category(error_text))

    return "\n".join(
        block.text
        for block in result.content
        if hasattr(block, "text")
    )[:6000]


async def handle_tool_call(mcp_client, tool_call, allowed_tools):
    """Process a single tool call and return its message and outcome."""
    tool_name = tool_call.function.name
    try:
        arguments = extract_tool_arguments(tool_call)
        result_text = await execute_tool(
            mcp_client,
            tool_name,
            arguments,
            allowed_tools,
        )
    except ToolExecutionFailure as exc:
        application_event(
            "tool_execution_failed",
            component="mcp_orchestrator",
            tool_name=tool_name,
            reason=exc.category,
            outcome="failure",
        )
        return (
            {
                "role": "tool",
                "tool_call_id": tool_call.id,
                "content": "Tool execution failed.",
            },
            exc.category,
        )
    except Exception as exc:
        application_event(
            "tool_execution_failed",
            component="mcp_orchestrator",
            tool_name=tool_name,
            error_type=type(exc).__name__,
            reason="temporary_failure",
            outcome="failure",
        )
        return (
            {
                "role": "tool",
                "tool_call_id": tool_call.id,
                "content": "Tool execution failed.",
            },
            "temporary",
        )

    application_event(
        "tool_execution_succeeded",
        component="mcp_orchestrator",
        tool_name=tool_name,
        outcome="success",
    )
    return (
        {
            "role": "tool",
            "tool_call_id": tool_call.id,
            "content": result_text,
        },
        None,
    )


async def generate_final_response(llm, model, messages):
    """Generate the final natural-language answer from the LLM."""
    response = await llm.chat.completions.create(
        model=model,
        messages=messages,
    )
    return response.choices[0].message.content


async def run_tool_orchestration(
    mcp_client,
    llm,
    model,
    system_prompt,
    user_prompt,
    allowed_tools,
):
    """Run the full discover -> select -> execute -> answer flow."""
    try:
        mcp_tools = await discover_mcp_tools(mcp_client)
    except Exception as exc:
        application_event(
            "mcp_tool_discovery_failed",
            component="mcp_orchestrator",
            error_type=type(exc).__name__,
            reason="temporary_failure",
        )
        print(_user_failure_message("temporary"))
        return

    openai_tools = convert_tools_to_openai(mcp_tools)
    print(f"Total MCP tools discovered: {len(mcp_tools)}")
    print(f"Tools exposed to the model: {len(openai_tools)}")

    messages = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_prompt},
    ]

    try:
        assistant_message = await select_tools(
            llm,
            model,
            messages,
            openai_tools,
        )
    except Exception as exc:
        application_event(
            "llm_request_failed",
            component="mcp_orchestrator",
            error_type=type(exc).__name__,
            reason="sdk_retries_exhausted_or_permanent_failure",
        )
        print(_user_failure_message("temporary"))
        return

    messages.append(assistant_message)

    if not assistant_message.tool_calls:
        print(assistant_message.content or "")
        return

    for tool_call in assistant_message.tool_calls:
        tool_message, failure_category = await handle_tool_call(
            mcp_client,
            tool_call,
            allowed_tools,
        )
        if failure_category:
            print(_user_failure_message(failure_category))
            return
        messages.append(tool_message)

    try:
        final_answer = await generate_final_response(
            llm,
            model,
            messages,
        )
    except Exception as exc:
        application_event(
            "llm_request_failed",
            component="mcp_orchestrator",
            error_type=type(exc).__name__,
            reason="sdk_retries_exhausted_or_permanent_failure",
        )
        print(_user_failure_message("temporary"))
        return

    print(final_answer or "")
