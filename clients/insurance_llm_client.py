
import asyncio
import getpass
import os
import sys
from pathlib import Path

from dotenv import load_dotenv

# Make the project root importable when this file is run as a
# script (e.g. `uv run python clients/insurance_llm_client.py`).
sys.path.insert(
    0, str(Path(__file__).resolve().parent.parent)
)

from utils.auth_client import login
from utils.llm_client import get_openai_client
from utils.mcp_connection import connect_mcp_server
from utils.mcp_orchestrator import run_tool_orchestration

load_dotenv()

MODEL = "gpt-4o"

SYSTEM_PROMPT = (
    "You are an insurance assistant. "
    "Select the appropriate tool based on the user's request. "
    "Retrieve policy status, policy details, claim status "
    "and premium details using the available tools. "
    "Do not invent insurance information. "
    "If a required policy ID or claim ID is missing, "
    "ask the user to provide it. "
    "If a record is not found, communicate that clearly."
)

ALLOWED_TOOLS = {
    "get_policy_status",
    "get_policy_details",
    "get_claim_status",
    "get_premium_details",
}


async def main():
    auth_url = os.environ["INSURANCE_AUTH_URL"]
    mcp_url = os.environ["INSURANCE_MCP_URL"]

    email = input("Email: ").strip()
    password = getpass.getpass("Password: ")

    try:
        access_token = await login(auth_url, email, password)
    except (ValueError, RuntimeError) as exc:
        print(f"Login failed: {exc}")
        return

    print("Login successful")

    user_prompt = input(
        "Enter your insurance query: "
    ).strip()

    if not user_prompt:
        print("Query cannot be empty.")
        return

    llm = get_openai_client()

    async with connect_mcp_server(
        mcp_url,
        headers={"Authorization": f"Bearer {access_token}"},
    ) as mcp_client:
        print("Connected to Insurance MCP Server")

        await run_tool_orchestration(
            mcp_client=mcp_client,
            llm=llm,
            model=MODEL,
            system_prompt=SYSTEM_PROMPT,
            user_prompt=user_prompt,
            allowed_tools=ALLOWED_TOOLS,
        )


if __name__ == "__main__":
    asyncio.run(main())
