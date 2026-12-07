import contextlib
import io
import json
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import clients.insurance_llm_client as insurance_llm_client
import servers.insurance_api as insurance_api
import servers.insurance_server as insurance_server
import utils.mcp_orchestrator as mcp_orchestrator
import utils.webmcp_orchestrator as webmcp_orchestrator
from services.insurance_service import (
    InsuranceService,
    PermissionDenied,
    ToolPermissionDenied,
)
from utils.insurance_tool_descriptions import INSURANCE_TOOL_DESCRIPTIONS
from utils.orchestration_core import TOOL_SELECTION_INSTRUCTIONS


def _insurance_definitions():
    definitions = []
    for name, argument_name in (
        ("get_policy_status", "policy_id"),
        ("get_policy_details", "policy_id"),
        ("get_claim_status", "claim_id"),
        ("get_premium_details", "policy_id"),
    ):
        definitions.append(
            {
                "type": "function",
                "function": {
                    "name": name,
                    "description": f"Description for {name}",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            argument_name: {"type": "string"}
                        },
                        "required": [argument_name],
                        "additionalProperties": False,
                    },
                },
            }
        )
    return definitions


def _model_response(tool_name=None, arguments=None, *, calls=None):
    if calls is None:
        calls = None
        if tool_name:
            calls = [
                SimpleNamespace(
                    id="call-1",
                    function=SimpleNamespace(
                        name=tool_name,
                        arguments=json.dumps(arguments or {}),
                    ),
                )
            ]
    return SimpleNamespace(
        choices=[
            SimpleNamespace(
                message=SimpleNamespace(
                    tool_calls=calls,
                    content=None,
                )
            )
        ]
    )


class _ClientContext:
    def __init__(self, client):
        self.client = client

    async def __aenter__(self):
        return self.client

    async def __aexit__(self, *args):
        return False


def _fake_client(response):
    create = AsyncMock(return_value=response)
    client = SimpleNamespace(
        chat=SimpleNamespace(
            completions=SimpleNamespace(create=create)
        )
    )
    return client, create


class WebMCPAdapterTests(unittest.IsolatedAsyncioTestCase):
    async def _select(self, role, response):
        client, create = _fake_client(response)
        with (
            patch.object(
                webmcp_orchestrator,
                "get_openai_client",
                return_value=_ClientContext(client),
            ),
            patch.object(webmcp_orchestrator, "application_event"),
            patch.object(webmcp_orchestrator, "security_audit"),
        ):
            result = await webmcp_orchestrator.select_tool(
                "Check an insurance record",
                _insurance_definitions(),
                role,
                user_id="test-user",
            )
        return result, create

    async def test_customer_and_support_tools_are_filtered_before_selection(self):
        customer_result, customer_create = await self._select(
            "customer",
            _model_response("get_policy_status", {"policy_id": "POL1001"}),
        )
        customer_tools = customer_create.await_args.kwargs["tools"]
        self.assertEqual(len(customer_tools), 4)
        self.assertIn(
            TOOL_SELECTION_INSTRUCTIONS,
            customer_create.await_args.kwargs["messages"][0]["content"],
        )
        self.assertEqual(customer_result["llm_tool_count"], 4)
        self.assertEqual(
            customer_result["llm_tool_names"],
            [tool["function"]["name"] for tool in customer_tools],
        )

        support_result, support_create = await self._select(
            "support_agent",
            _model_response(),
        )
        support_tools = support_create.await_args.kwargs["tools"]
        self.assertEqual(len(support_tools), 3)
        self.assertEqual(support_result["llm_tool_count"], 3)
        self.assertEqual(
            support_result["llm_tool_names"],
            [tool["function"]["name"] for tool in support_tools],
        )
        self.assertNotIn(
            "get_premium_details",
            support_result["llm_tool_names"],
        )

    async def test_select_tool_endpoint_returns_core_diagnostics(self):
        definitions = _insurance_definitions()
        payload = insurance_api.ToolSelectionRequest(
            query="Unrelated question",
            tools=definitions,
        )
        client, _ = _fake_client(_model_response())
        with (
            patch.object(
                insurance_api,
                "_read_tool_selection_request",
                new=AsyncMock(return_value=payload),
            ),
            patch.object(insurance_api, "application_event"),
            patch.object(insurance_api, "security_audit"),
            patch.object(webmcp_orchestrator, "application_event"),
            patch.object(webmcp_orchestrator, "security_audit"),
            patch.object(
                webmcp_orchestrator,
                "get_openai_client",
                return_value=_ClientContext(client),
            ),
        ):
            result = await insurance_api.agent_select_tool(
                request=object(),
                identity={
                    "customer_id": "test-customer",
                    "role": "customer",
                },
            )

        self.assertFalse(result["tool_required"])
        self.assertTrue(result["llm_request_made"])
        self.assertEqual(result["llm_tool_count"], 4)
        self.assertEqual(
            result["llm_tool_names"],
            [
                "get_policy_status",
                "get_policy_details",
                "get_claim_status",
                "get_premium_details",
            ],
        )

    async def test_restricted_model_selection_is_denied_without_fallback(self):
        result_response = _model_response(
            "get_premium_details",
            {"policy_id": "POL1001"},
        )
        client, create = _fake_client(result_response)
        with (
            patch.object(
                webmcp_orchestrator,
                "get_openai_client",
                return_value=_ClientContext(client),
            ),
            patch.object(webmcp_orchestrator, "application_event"),
            patch.object(webmcp_orchestrator, "security_audit"),
        ):
            with self.assertRaises(webmcp_orchestrator.ToolNotPermitted):
                await webmcp_orchestrator.select_tool(
                    "Get premium details",
                    _insurance_definitions(),
                    "support_agent",
                    user_id="test-agent",
                )
        self.assertEqual(len(create.await_args_list), 1)
        self.assertNotIn(
            "get_premium_details",
            [
                tool["function"]["name"]
                for tool in create.await_args.kwargs["tools"]
            ],
        )

    async def test_invalid_schema_is_rejected_before_llm_call(self):
        definitions = _insurance_definitions()
        definitions[0]["function"]["parameters"] = {"type": "invalid"}
        with (
            patch.object(
                webmcp_orchestrator,
                "get_openai_client",
            ) as get_client,
            patch.object(webmcp_orchestrator, "application_event"),
            patch.object(webmcp_orchestrator, "security_audit"),
        ):
            with self.assertRaises(webmcp_orchestrator.InvalidToolDefinitions):
                await webmcp_orchestrator.select_tool(
                    "Check policy",
                    definitions,
                    "customer",
                    user_id="test-user",
                )
        get_client.assert_not_called()

    async def test_empty_candidate_set_reports_no_llm_request(self):
        with patch.object(
            webmcp_orchestrator,
            "get_openai_client",
        ) as get_client:
            result = await webmcp_orchestrator.select_tool(
                "Check an insurance record",
                [],
                "customer",
                user_id="test-user",
            )

        self.assertEqual(
            result,
            {
                "tool_required": False,
                "llm_request_made": False,
                "llm_tool_count": 0,
                "llm_tool_names": [],
            },
        )
        get_client.assert_not_called()


class MCPAdapterTests(unittest.IsolatedAsyncioTestCase):
    async def test_insurance_mcp_discovery_uses_verified_role(self):
        with patch.object(
            insurance_server,
            "_get_request_identity",
            return_value={"customer_id": "customer-1", "role": "customer"},
        ):
            customer_result = await insurance_server.mcp._handle_list_tools(
                None,
                None,
            )
            customer_tools = customer_result.tools
        self.assertEqual(len(customer_tools), 4)
        self.assertEqual(
            {
                tool.name: tool.description
                for tool in customer_tools
            },
            INSURANCE_TOOL_DESCRIPTIONS,
        )

        with patch.object(
            insurance_server,
            "_get_request_identity",
            return_value={"customer_id": "agent-1", "role": "support_agent"},
        ):
            support_result = await insurance_server.mcp._handle_list_tools(
                None,
                None,
            )
            support_tools = support_result.tools
        self.assertEqual(len(support_tools), 3)
        self.assertEqual(
            {
                tool.name: tool.description
                for tool in support_tools
            },
            {
                name: description
                for name, description in INSURANCE_TOOL_DESCRIPTIONS.items()
                if name != "get_premium_details"
            },
        )
        self.assertNotIn(
            "get_premium_details",
            {tool.name for tool in support_tools},
        )

        with patch.object(
            insurance_server,
            "_get_request_identity",
            return_value=None,
        ):
            no_identity = await insurance_server.mcp._handle_list_tools(
                None,
                None,
            )
            self.assertEqual(no_identity.tools, [])

    async def test_github_allowlist_filters_before_llm_and_keeps_multi_call(self):
        mcp_tools = [
            SimpleNamespace(
                name=name,
                description=f"Description for {name}",
                input_schema={
                    "type": "object",
                    "properties": {"item": {"type": "string"}},
                    "required": ["item"],
                    "additionalProperties": False,
                },
            )
            for name in ("read_branch", "read_commit", "write_file")
        ]
        tool_calls = [
            SimpleNamespace(
                id="call-1",
                function=SimpleNamespace(
                    name="read_branch",
                    arguments='{"item":"main"}',
                ),
            ),
            SimpleNamespace(
                id="call-2",
                function=SimpleNamespace(
                    name="read_commit",
                    arguments='{"item":"abc123"}',
                ),
            ),
        ]
        selection_response = _model_response(calls=tool_calls)
        answer_response = SimpleNamespace(
            choices=[
                SimpleNamespace(
                    message=SimpleNamespace(
                        tool_calls=None,
                        content="Done",
                    )
                )
            ]
        )
        create = AsyncMock(
            side_effect=[selection_response, answer_response]
        )
        llm = SimpleNamespace(
            chat=SimpleNamespace(
                completions=SimpleNamespace(create=create)
            )
        )

        class FakeMCPClient:
            def __init__(self):
                self.calls = []

            async def list_tools(self):
                return SimpleNamespace(tools=mcp_tools)

            async def call_tool(self, name, arguments):
                self.calls.append((name, arguments))
                return SimpleNamespace(
                    is_error=False,
                    content=[SimpleNamespace(text=f"result:{name}")],
                )

        mcp_client = FakeMCPClient()
        output = io.StringIO()
        with (
            patch.object(mcp_orchestrator, "application_event"),
            contextlib.redirect_stdout(output),
        ):
            await mcp_orchestrator.run_tool_orchestration(
                mcp_client=mcp_client,
                llm=llm,
                model="gpt-test",
                system_prompt="Use read-only tools.",
                user_prompt="Read a branch and commit.",
                allowed_tools={"read_branch", "read_commit"},
            )

        exposed = create.await_args_list[0].kwargs["tools"]
        system_prompt = create.await_args_list[0].kwargs["messages"][0][
            "content"
        ]
        self.assertIn(TOOL_SELECTION_INSTRUCTIONS, system_prompt)
        exposed_names = [
            tool["function"]["name"] for tool in exposed
        ]
        self.assertEqual(exposed_names, ["read_branch", "read_commit"])
        self.assertNotIn("write_file", exposed_names)
        self.assertEqual(
            [name for name, _ in mcp_client.calls],
            ["read_branch", "read_commit"],
        )
        self.assertNotIn(
            "parallel_tool_calls",
            create.await_args_list[0].kwargs,
        )
        self.assertIn("Total MCP tools discovered: 3", output.getvalue())
        self.assertIn("Tools exposed to the model: 2", output.getvalue())
        self.assertIn(
            "Names exposed to the model: read_branch, read_commit",
            output.getvalue(),
        )

    async def test_insurance_prompt_and_support_selection_prevent_substitution(self):
        support_tools = [
            SimpleNamespace(
                name=name,
                description=INSURANCE_TOOL_DESCRIPTIONS[name],
                input_schema={
                    "type": "object",
                    "properties": {
                        "claim_id" if name == "get_claim_status" else "policy_id":
                            {"type": "string"}
                    },
                    "required": [
                        "claim_id" if name == "get_claim_status" else "policy_id"
                    ],
                    "additionalProperties": False,
                },
            )
            for name in (
                "get_policy_status",
                "get_policy_details",
                "get_claim_status",
            )
        ]
        client_response = _model_response()
        client, create = _fake_client(client_response)

        class FakeMCPClient:
            async def list_tools(self):
                return SimpleNamespace(tools=support_tools)

            async def call_tool(self, _name, _arguments):
                raise AssertionError(
                    f"Unexpected tool execution: {_name} {_arguments!r}"
                )

        self.assertNotIn(
            "Retrieve policy status, policy details, claim status "
            "and premium details using the available tools.",
            insurance_llm_client.SYSTEM_PROMPT,
        )
        output = io.StringIO()
        with (
            patch.object(mcp_orchestrator, "application_event"),
            contextlib.redirect_stdout(output),
        ):
            await mcp_orchestrator.run_tool_orchestration(
                mcp_client=FakeMCPClient(),
                llm=client,
                model="gpt-test",
                system_prompt=insurance_llm_client.SYSTEM_PROMPT,
                user_prompt="Get premium details for POL1001.",
                allowed_tools=set(INSURANCE_TOOL_DESCRIPTIONS),
            )

        sent_tools = create.await_args.kwargs["tools"]
        self.assertEqual(len(sent_tools), 3)
        self.assertNotIn(
            "get_premium_details",
            [tool["function"]["name"] for tool in sent_tools],
        )
        prompt = create.await_args.kwargs["messages"][0]["content"]
        self.assertIn(TOOL_SELECTION_INSTRUCTIONS, prompt)
        self.assertIn(
            "get_policy_details",
            [tool["function"]["name"] for tool in sent_tools],
        )
        self.assertIn("LLM request made: yes", output.getvalue())


class InsuranceAuthorizationTests(unittest.TestCase):
    def test_service_still_enforces_ownership_and_tool_rbac(self):
        service = InsuranceService()
        policy = next(iter(service._policies.values()))
        policy_id = policy["policy_id"]
        owner_id = policy["customer_id"]

        with (
            patch("services.insurance_service.security_audit"),
            patch("services.insurance_service.application_event"),
        ):
            self.assertIsInstance(
                service.get_policy_status(
                    {"customer_id": owner_id, "role": "customer"},
                    policy_id,
                ),
                str,
            )
            with self.assertRaises(PermissionDenied):
                service.get_policy_details(
                    {"customer_id": "not-the-owner", "role": "customer"},
                    policy_id,
                )

            with self.assertRaises(ToolPermissionDenied):
                service.get_premium_details(
                    {"customer_id": "agent-1", "role": "support_agent"},
                    policy_id,
                )


if __name__ == "__main__":
    unittest.main()
