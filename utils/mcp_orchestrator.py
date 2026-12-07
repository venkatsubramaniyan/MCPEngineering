"""MCP adapter for shared LLM selection and native MCP execution."""

from utils.logging_config import application_event
from utils.orchestration_core import (
    InvalidToolDefinitions as CoreInvalidToolDefinitions,
    InvalidToolSelection as CoreInvalidToolSelection,
    SelectedToolCall,
    ValidatedToolCandidates,
    build_selection_prompt,
    filter_tool_definitions,
    select_tools as select_tools_core,
    validate_tool_arguments,
    validate_tool_definitions,
)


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


async def select_tools(
    llm,
    model,
    messages,
    candidates: ValidatedToolCandidates,
):
    """Ask the shared selection core to select from validated MCP candidates."""
    return await select_tools_core(
        llm,
        model,
        messages,
        candidates,
    )


async def execute_tool(
    mcp_client,
    tool_name,
    arguments,
    allowed_tools,
    candidates: ValidatedToolCandidates,
):
    """Execute an allowlisted MCP tool without retrying its outcome."""
    if tool_name not in allowed_tools:
        raise ToolExecutionFailure("invalid_input")
    try:
        validate_tool_arguments(tool_name, arguments, candidates)
    except CoreInvalidToolSelection:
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


async def handle_tool_call(
    mcp_client,
    tool_call: SelectedToolCall,
    allowed_tools,
    candidates: ValidatedToolCandidates,
):
    """Process a single tool call and return its message and outcome."""
    tool_name = tool_call.tool_name
    try:
        if not isinstance(tool_call.call_id, str) or not tool_call.call_id:
            raise ToolExecutionFailure("invalid_input")
        result_text = await execute_tool(
            mcp_client,
            tool_name,
            tool_call.arguments,
            allowed_tools,
            candidates,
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
                "tool_call_id": tool_call.call_id,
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
                "tool_call_id": tool_call.call_id,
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
            "tool_call_id": tool_call.call_id,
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

    discovered_names = [tool.name for tool in mcp_tools]
    print(f"Total MCP tools discovered: {len(mcp_tools)}")
    print(
        "Discovered MCP tool names: "
        + (", ".join(discovered_names) if discovered_names else "none")
    )
    try:
        openai_tools = convert_tools_to_openai(mcp_tools)
        allowed_candidates = filter_tool_definitions(
            openai_tools,
            allowed_tools,
        )
        candidates = validate_tool_definitions(
            allowed_candidates,
            max_description_length=8192,
            max_schema_depth=32,
            max_schema_nodes=8192,
            strict_schema=False,
            require_description=False,
        )
    except CoreInvalidToolDefinitions as exc:
        application_event(
            "mcp_tool_definitions_invalid",
            component="mcp_orchestrator",
            error_type=type(exc).__name__,
            reason="invalid_discovered_tools",
            outcome="error",
        )
        print(_user_failure_message("temporary"))
        return

    messages = [
        {
            "role": "system",
            "content": build_selection_prompt(system_prompt),
        },
        {"role": "user", "content": user_prompt},
    ]

    try:
        selection = await select_tools(
            llm,
            model,
            messages,
            candidates,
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

    diagnostics = selection.diagnostics
    print(
        "LLM request made: "
        + ("yes" if diagnostics.request_made else "no")
    )
    print(f"Tools exposed to the model: {diagnostics.tool_count}")
    print(
        "Names exposed to the model: "
        + (", ".join(diagnostics.tool_names) if diagnostics.tool_names else "none")
    )

    assistant_message = selection.assistant_message
    if assistant_message is None:
        print("No permitted tools are available for this request.")
        return

    messages.append(assistant_message)

    if not selection.tool_calls:
        print(assistant_message.content or "")
        return

    for tool_call in selection.tool_calls:
        tool_message, failure_category = await handle_tool_call(
            mcp_client,
            tool_call,
            allowed_tools,
            candidates,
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
