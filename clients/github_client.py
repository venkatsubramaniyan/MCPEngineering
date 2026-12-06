
import asyncio
import os
import sys
from pathlib import Path

from dotenv import load_dotenv
from mcp.types import TextContent

# Make the project root importable when this file is run as a
# script (e.g. `uv run python clients/github_client.py`).
sys.path.insert(
    0, str(Path(__file__).resolve().parent.parent)
)

from utils.mcp_connection import connect_mcp_server

load_dotenv()

REPO_OWNER = "microsoft"
REPO_NAME = "playwright"


async def main():
    url = os.environ["GITHUB_MCP_URL"]
    token = os.environ["GITHUB_TOKEN"]

    async with connect_mcp_server(
        url,
        headers={"Authorization": f"Bearer {token}"},
    ) as client:
        print("Connected to GitHub MCP Server")

        tools = await client.list_tools()
        print(f"Available tools: {len(tools.tools)}")

        test_cases = [
            ("get_me", {}),
            (
                "list_branches",
                {
                    "owner": REPO_OWNER,
                    "repo": REPO_NAME,
                    "perPage": 5,
                },
            ),
            (
                "get_file_contents",
                {
                    "owner": REPO_OWNER,
                    "repo": REPO_NAME,
                    "path": "README.md",
                },
            ),
        ]

        available = {tool.name for tool in tools.tools}

        for tool_name, arguments in test_cases:
            print(f"\n--- Executing: {tool_name} ---")

            if tool_name not in available:
                print("Tool not available")
                continue

            try:
                result = await client.call_tool(
                    tool_name, arguments
                )

                if result.is_error:
                    print("Tool returned an error")
                else:
                    print("Tool execution successful")

                for block in result.content:
                    if isinstance(block, TextContent):
                        print(block.text[:800])

            except Exception as exc:
                print(
                    f"Execution failed: "
                    f"{type(exc).__name__}"
                )


if __name__ == "__main__":
    asyncio.run(main())
