import json
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock

from utils.orchestration_core import (
    InvalidToolDefinitions,
    InvalidToolSelection,
    filter_tool_candidates,
    select_tools,
    validate_tool_arguments,
    validate_tool_definitions,
)


def _definition(name: str, argument_name: str) -> dict:
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": f"Read {name}",
            "parameters": {
                "type": "object",
                "properties": {argument_name: {"type": "string"}},
                "required": [argument_name],
                "additionalProperties": False,
            },
        },
    }


def _response(tool_calls=None):
    return SimpleNamespace(
        choices=[
            SimpleNamespace(
                message=SimpleNamespace(tool_calls=tool_calls)
            )
        ]
    )


def _llm(response):
    create = AsyncMock(return_value=response)
    client = SimpleNamespace(
        chat=SimpleNamespace(
            completions=SimpleNamespace(create=create)
        )
    )
    return client, create


class OrchestrationCoreTests(unittest.IsolatedAsyncioTestCase):
    def test_candidate_filter_and_argument_validation(self):
        candidates = validate_tool_definitions(
            [_definition("read_policy", "policy_id"),
             _definition("read_secret", "secret_id")],
            strict_schema=True,
        )

        filtered = filter_tool_candidates(candidates, {"read_policy"})
        self.assertEqual(filtered.names, ("read_policy",))
        self.assertEqual(
            validate_tool_arguments(
                "read_policy",
                {"policy_id": "POL1001"},
                filtered,
            ),
            {"policy_id": "POL1001"},
        )
        with self.assertRaises(InvalidToolSelection):
            validate_tool_arguments(
                "read_policy",
                {"policy_id": "POL1001", "extra": "value"},
                filtered,
            )

    def test_strict_schema_validation_rejects_unknown_keywords(self):
        definition = _definition("read_policy", "policy_id")
        definition["function"]["parameters"]["unexpected"] = True
        with self.assertRaises(InvalidToolDefinitions):
            validate_tool_definitions([definition], strict_schema=True)

    async def test_selection_diagnostics_match_the_actual_request(self):
        candidates = validate_tool_definitions(
            [_definition("read_policy", "policy_id")],
            strict_schema=True,
        )
        response = _response(
            [
                SimpleNamespace(
                    id="call-1",
                    function=SimpleNamespace(
                        name="read_policy",
                        arguments=json.dumps({"policy_id": "POL1001"}),
                    ),
                )
            ]
        )
        client, create = _llm(response)

        result = await select_tools(
            client,
            "gpt-test",
            [{"role": "user", "content": "Read policy"}],
            candidates,
            parallel_tool_calls=False,
        )

        sent_tools = create.await_args.kwargs["tools"]
        self.assertEqual(
            result.diagnostics.as_dict(),
            {
                "llm_request_made": True,
                "llm_tool_count": len(sent_tools),
                "llm_tool_names": [
                    tool["function"]["name"] for tool in sent_tools
                ],
            },
        )
        self.assertEqual(result.diagnostics.tool_names, ("read_policy",))
        self.assertEqual(create.await_args.kwargs["tool_choice"], "auto")
        self.assertFalse(create.await_args.kwargs["parallel_tool_calls"])
        self.assertEqual(result.tool_calls[0].call_id, "call-1")

    async def test_no_tool_response_keeps_exposure_diagnostics(self):
        candidates = validate_tool_definitions(
            [_definition("read_policy", "policy_id")],
            strict_schema=True,
        )
        client, create = _llm(_response())

        result = await select_tools(
            client,
            "gpt-test",
            [{"role": "user", "content": "Unrelated question"}],
            candidates,
        )

        self.assertEqual(result.tool_calls, ())
        self.assertTrue(result.diagnostics.request_made)
        self.assertEqual(result.diagnostics.tool_count, 1)
        create.assert_awaited_once()

    async def test_empty_candidates_report_no_request_without_client(self):
        candidates = validate_tool_definitions([])

        result = await select_tools(
            None,
            "gpt-test",
            [{"role": "user", "content": "Anything"}],
            candidates,
        )

        self.assertIsNone(result.assistant_message)
        self.assertFalse(result.diagnostics.request_made)
        self.assertEqual(result.diagnostics.tool_count, 0)
        self.assertEqual(result.diagnostics.tool_names, ())

    async def test_multiple_tool_calls_remain_available_to_mcp_adapter(self):
        candidates = validate_tool_definitions(
            [
                _definition("read_policy", "policy_id"),
                _definition("read_claim", "claim_id"),
            ],
            strict_schema=False,
        )
        response = _response(
            [
                SimpleNamespace(
                    id="call-1",
                    function=SimpleNamespace(
                        name="read_policy",
                        arguments='{"policy_id":"POL1001"}',
                    ),
                ),
                SimpleNamespace(
                    id="call-2",
                    function=SimpleNamespace(
                        name="read_claim",
                        arguments='{"claim_id":"CLM1001"}',
                    ),
                ),
            ]
        )
        client, _ = _llm(response)

        result = await select_tools(
            client,
            "gpt-test",
            [{"role": "user", "content": "Read records"}],
            candidates,
        )

        self.assertEqual(
            [call.tool_name for call in result.tool_calls],
            ["read_policy", "read_claim"],
        )
        for call in result.tool_calls:
            validate_tool_arguments(
                call.tool_name,
                call.arguments,
                candidates,
            )


if __name__ == "__main__":
    unittest.main()
