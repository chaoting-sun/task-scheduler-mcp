"""Minimal MCP client to test the resources feature end-to-end.

This is what a *host* does under the hood: connect over stdio, then call
list_resources() / read_resource() directly — no LLM, no GUI involved.

Run from the scaffold/ dir with the venv active:
    python test_resources_client.py
"""

import asyncio
import sys

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from pydantic import AnyUrl


async def main() -> None:
    # Launch our own server as a subprocess and talk to it over stdio.
    params = StdioServerParameters(command=sys.executable, args=["-m", "app.mcp_server"])

    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()

            # Seed a job so there's something to expose (tool call = the action).
            await session.call_tool(
                "task.create",
                {"description": "Summarize tech news", "scheduled_at": "2025-01-01T00:00:00"},
            )

            # 1. Discover: what resources does the server advertise? (the "menu")
            print("=== list_resources ===")
            listing = await session.list_resources()
            for r in listing.resources:
                print(f"  {r.uri}  |  {r.name}")

            # 2. Read the collection (host injects this content into context).
            print("\n=== read task://jobs ===")
            board = await session.read_resource(AnyUrl("task://jobs"))
            print(board.contents[0].text)

            # 3. Read one job's detail by URI.
            print("\n=== read task://jobs/1 ===")
            detail = await session.read_resource(AnyUrl("task://jobs/1"))
            print(detail.contents[0].text)


if __name__ == "__main__":
    asyncio.run(main())
