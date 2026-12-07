"""Canonical descriptions shared by Insurance MCP and WebMCP."""

import json
from pathlib import Path

_DESCRIPTION_PATH = (
    Path(__file__).resolve().parent.parent
    / "web"
    / "insurance-tool-descriptions.json"
)
_EXPECTED_TOOL_NAMES = {
    "get_policy_status",
    "get_policy_details",
    "get_claim_status",
    "get_premium_details",
}


def _load_descriptions() -> dict[str, str]:
    try:
        descriptions = json.loads(
            _DESCRIPTION_PATH.read_text(encoding="utf-8")
        )
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        raise RuntimeError(
            "Insurance tool descriptions are unavailable"
        ) from None

    if (
        not isinstance(descriptions, dict)
        or set(descriptions) != _EXPECTED_TOOL_NAMES
        or any(
            not isinstance(description, str) or not description.strip()
            for description in descriptions.values()
        )
    ):
        raise RuntimeError("Insurance tool descriptions are invalid")
    return descriptions


INSURANCE_TOOL_DESCRIPTIONS = _load_descriptions()
