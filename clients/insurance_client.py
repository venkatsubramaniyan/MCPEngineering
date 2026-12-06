
import asyncio
import getpass
import os
import sys
from pathlib import Path

from dotenv import load_dotenv

# Make the project root importable when this file is run as a
# script (e.g. `uv run python clients/insurance_client.py`).
sys.path.insert(
    0, str(Path(__file__).resolve().parent.parent)
)

from utils.auth_client import login
from utils.mcp_connection import connect_mcp_server

load_dotenv()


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

    async with connect_mcp_server(
        mcp_url,
        headers={"Authorization": f"Bearer {access_token}"},
    ) as client:
        print("MCP client connected successfully")

        # Discover tools exposed by our server
        tools = await client.list_tools()

        print(f"Tools discovered: {len(tools.tools)}")

        for tool in tools.tools:
            print(f"Tool: {tool.name}")

        # Execute our insurance tool
        result = await client.call_tool(
            "get_policy_status",
            {"policy_id": "POL1001"},
        )

        print(f"Tool execution result: {result.content}")


if __name__ == "__main__":
    asyncio.run(main())
