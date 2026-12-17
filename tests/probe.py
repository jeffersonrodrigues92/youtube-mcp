"""Run inside an isolated test network with no internet access."""

import asyncio
import os

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client


async def run():
    base = "http://youtube-mcp:8765/mcp"
    async with httpx.AsyncClient(trust_env=False) as client:
        assert (await client.post(base)).status_code == 401
        headers = {
            "Authorization": "Bearer " + os.environ["MCP_TEST_TOKEN"],
            "Origin": "https://invalid.example",
        }
        assert (await client.post(base, headers=headers)).status_code == 403
    for url in (base, "http://gateway:3000/mcp"):
        headers = {"Authorization": "Bearer " + os.environ["MCP_TEST_TOKEN"]} if url == base else {}
        async with (
            httpx.AsyncClient(headers=headers, trust_env=False) as client,
            streamable_http_client(url, http_client=client) as (rd, wr, _),
            ClientSession(rd, wr) as session,
        ):
            await session.initialize()
            tools = (await session.list_tools()).tools
            print(url, [t.name for t in tools], flush=True)
            if os.environ.get("TEST_MODE") == "writer":
                args = {
                    "channel": "UC" + "a" * 22,
                    "operation": "21d1af6c-91ca-4d47-9ac9-17f4c1a0333d",
                }
                assert (
                    await session.call_tool("execute_approved", {**args, "fingerprint": "0" * 64})
                ).isError
                if url == base:
                    continue
                preview = await session.call_tool("preview_action", args)
                assert not preview.isError
                approved = {**args, "fingerprint": preview.structuredContent["fingerprint"]}
                for _ in range(2):
                    result = await session.call_tool("execute_approved", approved)
                    assert result.structuredContent["result"]["private"] is True
                assert (
                    await session.call_tool("action_receipt", args)
                ).structuredContent == result.structuredContent
                usage = (await session.call_tool("quota", {})).structuredContent["usage"]
                assert sum(x["estimated"] for x in usage if x["bucket"] == "upload") == 1
                print("Approved synthetic Short, replay and receipt verified", flush=True)
                continue
            assert all(t.annotations.readOnlyHint for t in tools)
            quota = next(t.name for t in tools if t.name.endswith("quota"))
            answer = await session.call_tool(quota, {})
            assert not answer.isError and answer.structuredContent["usage"] == []
            videos = next(
                t.name for t in tools if t.name.endswith("videos") and "search" not in t.name
            )
            assert (await session.call_tool(videos, {"ids": ["a" * 11]})).isError
            assert (await session.call_tool("execute_approved", {})).isError


asyncio.run(run())
