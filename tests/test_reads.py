import asyncio
import sys
from concurrent.futures import ThreadPoolExecutor

import httpx
import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.server.fastmcp.exceptions import ToolError

from youtube_mcp.api import Ledger, YouTube
from youtube_mcp.reads import METRICS, REACH
from youtube_mcp.server import build

CH = "UC" + "a" * 22
VID = "b" * 11


@pytest.fixture
def setup(tmp_path, monkeypatch):
    token = tmp_path / "cred"
    token.write_text("sentinel")
    for key in ["YT_API_KEY_FILE", "YT_ACCESS_TOKEN_FILE"]:
        monkeypatch.setenv(key, str(token))
    monkeypatch.setenv("YT_CHANNEL_ID", CH)
    monkeypatch.setenv("YT_ENABLE_SUGGESTIONS", "1")
    calls = []

    def google(req):
        calls.append(req)
        assert req.method == "GET"
        if req.url.host == "suggestqueries.google.com":
            assert "x-goog-api-key" not in req.headers and "authorization" not in req.headers
            return httpx.Response(200, json=["q", ["a", "b"]])
        if "authorization" not in req.headers:
            assert req.headers["x-goog-api-key"] == "sentinel"
            return httpx.Response(200, json={"items": [{"id": VID}], "nextPageToken": "p2"})
        assert req.headers["authorization"] == "Bearer sentinel"
        p = req.url.path
        if p.endswith("/channels"):
            return httpx.Response(
                200,
                json={
                    "items": [
                        {"id": CH, "contentDetails": {"relatedPlaylists": {"uploads": "fake"}}}
                    ]
                },
            )
        if p.endswith("/videos"):
            return httpx.Response(200, json={"items": [{"id": VID, "snippet": {"channelId": CH}}]})
        if p == "/v2/reports":
            assert req.url.params["ids"] == "channel==MINE"
            return httpx.Response(
                200,
                json={
                    "columnHeaders": [{"name": "views"}],
                    "rows": []
                    if req.url.params.get("dimensions") == "elapsedVideoTimeRatio"
                    else [[0]],
                },
            )
        if p == "/v1/jobs":
            return httpx.Response(200, json={"jobs": [{"id": "abc", "reportTypeId": REACH}]})
        if p.endswith("/reports"):
            return httpx.Response(
                200,
                json={
                    "reports": [
                        {
                            "startTime": "2026-01-01",
                            "downloadUrl": "https://youtubereporting.googleapis.com/v1/media/abc",
                        }
                    ]
                },
            )
        if p == "/v1/media/abc":
            return httpx.Response(
                200,
                text="video_id,date,video_thumbnail_impressions,video_thumbnail_impressions_ctr\n"
                + VID
                + ",20260101,5,0.2\n",
            )
        return httpx.Response(200, json={"items": []})

    return YouTube(Ledger(tmp_path / "db"), httpx.MockTransport(google)), calls


def call(m, tool, **kw):
    return asyncio.run(m.call_tool(tool, kw))[1]


def test_public(setup, monkeypatch):
    api, calls = setup
    m = build(api, "public")
    monkeypatch.setenv("YT_LIMIT_SEARCH", "2")
    args = {"query": "demo", "since": "2026-01-01T12:30:00Z"}
    assert call(m, "search_videos", **args)["next_page"] == "p2"
    assert calls[0].url.params["publishedAfter"] == args["since"]
    assert call(m, "search_videos", **args)["cached"]
    assert not call(m, "search_videos", token="p2", **args)["cached"]
    with pytest.raises(ToolError):
        call(m, "search_videos", token="p3", **args)
    assert len(calls) == 2
    assert call(m, "quota")["usage"][0]["estimated"] == 2
    for name, params in [
        ("popular", {}),
        ("channels", {"ids": [CH]}),
        ("playlist_items", {"playlist": "test"}),
        ("comments", {"video": VID}),
        ("videos", {"ids": [VID]}),
        ("suggestions", {"query": "demo"}),
    ]:
        assert call(m, name, **params)["items"]
    with pytest.raises(ToolError):
        call(m, "videos", ids=["invalid"])
    with pytest.raises(ToolError):
        call(m, "execute_approved")


def test_owner(setup):
    api, calls = setup
    m = build(api, "owner")
    for report in METRICS:
        params = {"video": VID} if report == "retention" else {}
        r = call(
            m,
            "analytics",
            channel=CH,
            report=report,
            start="2026-01-01",
            end="2026-02-01",
            **params,
        )
        assert r["sample"] == (report != "retention")
    assert call(m, "reach", channel=CH)["rows"][0]["ctr"] == 0.2
    assert call(m, "channel_status", channel=CH)["id"] == CH
    assert call(m, "video_status", channel=CH, ids=[VID])["items"]
    assert call(m, "uploads", channel=CH) == {"items": []}
    assert call(m, "captions", channel=CH, video=VID) == {"items": []}
    with pytest.raises(ToolError):
        call(m, "execute_approved")


def test_coalesce(setup):
    api, calls = setup
    with ThreadPoolExecutor(5) as pool:
        list(pool.map(lambda _: api.public("videos", id=VID), range(12)))
    assert len(calls) == 1


def test_redaction(setup):
    api, _ = setup
    api.transport = httpx.MockTransport(lambda req: httpx.Response(403, text="sentinel"))
    with pytest.raises(ToolError) as error:
        call(build(api, "public"), "popular")
    assert "sentinel" not in str(error.value)


def test_stdio(tmp_path):
    async def run():
        params = StdioServerParameters(
            command=sys.executable, args=["-m", "youtube_mcp"], env={"YT_STATE": str(tmp_path)}
        )
        async with stdio_client(params) as (rd, wr), ClientSession(rd, wr) as client:
            await client.initialize()
            assert len((await client.list_tools()).tools) == 7
            assert (await client.call_tool("quota", {})).structuredContent == {"usage": []}
            assert (await client.call_tool("popular", {})).isError

    asyncio.run(run())
