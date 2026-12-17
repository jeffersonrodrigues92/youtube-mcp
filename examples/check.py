"""Check one read through a local MCP subprocess. Run from the repository root."""

import argparse
import asyncio
import os
import sys
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


async def check(target: str) -> None:
    mode = "owner" if target == "owner" else "public"
    env = {"YT_STATE": os.getenv("YT_STATE", ".state")}
    tool, arguments = "quota", {}
    if target != "offline":
        name = "YT_ACCESS_TOKEN_FILE" if mode == "owner" else "YT_API_KEY_FILE"
        path = os.getenv(name)
        if not path or not Path(path).is_file():
            raise SystemExit(f"Set {name} to a readable credential file.")
        env[name] = path
        if mode == "owner":
            channel = os.getenv("YT_CHANNEL_ID")
            if not channel:
                raise SystemExit("Set YT_CHANNEL_ID to the authorized channel ID.")
            env["YT_CHANNEL_ID"] = channel
            tool, arguments = "channel_status", {"channel": channel}
        else:
            tool, arguments = "popular", {"region": "US", "size": 1}

    server = StdioServerParameters(
        command=sys.executable, args=["-m", "youtube_mcp", "--mode", mode], env=env
    )
    async with stdio_client(server) as (reader, writer), ClientSession(reader, writer) as client:
        await client.initialize()
        tools = await client.list_tools()
        available = {item.name for item in tools.tools}
        result = await client.call_tool(tool, arguments) if tool in available else None

    if result is None:
        raise SystemExit(f"{tool} unavailable in {mode} mode.")
    if result.isError:
        raise SystemExit(f"{tool} failed. See README troubleshooting.")
    data = result.structuredContent or {}
    if target == "owner":
        valid = data.get("id") == arguments["channel"]
    else:
        valid = isinstance(data.get("usage" if target == "offline" else "items"), list)
    if not valid:
        raise SystemExit(f"Unexpected {tool} response.")
    print(f"OK: {tool} via MCP ({mode} mode)")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("target", choices=("offline", "public", "owner"))
    asyncio.run(check(parser.parse_args().target))
