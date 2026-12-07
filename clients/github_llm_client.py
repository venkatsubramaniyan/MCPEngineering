
import asyncio
import os
import sys
from pathlib import Path

from dotenv import load_dotenv

# Make the project root importable when this file is run as a
# script (e.g. `uv run python clients/github_llm_client.py`).
sys.path.insert(
    0, str(Path(__file__).resolve().parent.parent)
)

from utils.llm_client import get_openai_client
from utils.mcp_connection import connect_mcp_server
from utils.mcp_orchestrator import run_tool_orchestration

load_dotenv()

MODEL = "gpt-4o"

SYSTEM_PROMPT = (
    "You are a GitHub assistant. "
    "Select appropriate tools based on "
    "the user's request. "
    "Do not request repository modifications."
)

USER_PROMPT = (
    "Show me five branches from Microsoft's "
    "Playwright GitHub repository."
)

# Only these read-only operations are exposed to the LLM and permitted
# to execute. The GitHub MCP server remains responsible for authorization.
READ_ONLY_TOOLS = {
    "get_me",
    "get_commit",
    "get_file_contents",
    "get_label",
    "get_latest_release",
    "get_release_by_tag",
    "get_tag",
    "get_team_members",
    "get_teams",
    "issue_read",
    "list_branches",
    "list_commits",
    "list_issue_fields",
    "list_issue_types",
    "list_issues",
    "list_pull_requests",
    "list_releases",
    "list_repository_collaborators",
    "list_tags",
    "pull_request_read",
    "search_code",
    "search_commits",
    "search_issues",
    "search_pull_requests",
    "search_repositories",
    "search_users",
}


async def main():
    github_url = os.environ["GITHUB_MCP_URL"]
    github_token = os.environ["GITHUB_TOKEN"]

    llm = get_openai_client()

    async with connect_mcp_server(
        github_url,
        headers={
            "Authorization": f"Bearer {github_token}"
        },
    ) as mcp_client:
        print("Connected to GitHub MCP Server")

        await run_tool_orchestration(
            mcp_client=mcp_client,
            llm=llm,
            model=MODEL,
            system_prompt=SYSTEM_PROMPT,
            user_prompt=USER_PROMPT,
            allowed_tools=READ_ONLY_TOOLS,
        )


if __name__ == "__main__":
    asyncio.run(main())
