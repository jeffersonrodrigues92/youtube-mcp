import csv
import io
import json
import os
import re
from datetime import UTC, date, datetime
from typing import Annotated, Literal
from urllib.parse import urlsplit

from mcp.types import ToolAnnotations
from pydantic import AwareDatetime, Field

from .api import ANALYTICS, CHANNEL, REPORT, VIDEO, now, require

Vid = Annotated[str, Field(pattern="^" + VIDEO + "$")]
Cid = Annotated[str, Field(pattern="^" + CHANNEL + "$")]
Page = Annotated[str, Field(max_length=1024)]
Size = Annotated[int, Field(ge=1, le=50)]
Region = Annotated[str, Field(pattern="^[A-Z]{2}$")]
Query = Annotated[str, Field(min_length=1, max_length=200)]
VideoIds = Annotated[list[Vid], Field(min_length=1, max_length=50)]
READ = ToolAnnotations(readOnlyHint=True, destructiveHint=False, openWorldHint=True)
TOTAL = "views,engagedViews,estimatedMinutesWatched,averageViewDuration,averageViewPercentage,subscribersGained,subscribersLost,likes,comments,shares"
METRICS = {
    "totals": ("", TOTAL, "", ""),
    "long": ("", "estimatedMinutesWatched,views", "", "creatorContentType==videoOnDemand"),
    "shorts": ("", "views,engagedViews", "", "creatorContentType==shorts"),
    "daily": ("day", "views,estimatedMinutesWatched,subscribersGained,subscribersLost", "day", ""),
    "traffic": ("insightTrafficSourceType", "views,estimatedMinutesWatched", "-views", ""),
    "subscribers": (
        "subscribedStatus",
        "views,estimatedMinutesWatched,averageViewPercentage",
        "",
        "",
    ),
    "format": (
        "creatorContentType",
        "views,engagedViews,estimatedMinutesWatched,subscribersGained",
        "",
        "",
    ),
    "short_videos": ("video", "views", "-views", "creatorContentType==shorts"),
    "videos": ("video", TOTAL + ",dislikes", "-views", ""),
    "retention": (
        "elapsedVideoTimeRatio",
        "audienceWatchRatio,relativeRetentionPerformance",
        "",
        "",
    ),
}
REACH = "channel_reach_basic_a1"


def page(size, token):
    return {"maxResults": size, **({"pageToken": token} if token else {})}


def research(m, api):
    if os.getenv("YT_ENABLE_SUGGESTIONS") == "1":

        @m.tool(annotations=READ)
        def suggestions(query: Query, region: Region = "BR") -> dict[str, object]:
            """Optional unofficial Google suggestions for YouTube. No Google account data."""
            response = api.request(
                "https://suggestqueries.google.com/complete/search",
                auth={},
                params={
                    "client": "firefox",
                    "ds": "yt",
                    "hl": "pt-BR",
                    "gl": region.lower(),
                    "q": query,
                },
            )
            try:
                text = response.content.decode()
            except UnicodeDecodeError:
                text = response.content.decode("latin-1")
            return {
                "retrieved_at": now(),
                "source": "Google suggestions",
                "items": [s for s in json.loads(text)[1] if isinstance(s, str)][:10],
            }

    @m.tool(annotations=READ)
    def search_videos(
        query: Query,
        region: Region = "BR",
        language: Annotated[str, Field(pattern=r"^[a-z]{2,3}(-[A-Za-z]+)?$")] = "pt",
        order: Literal["date", "viewCount", "relevance"] = "relevance",
        duration: Literal["any", "short", "medium", "long"] = "any",
        since: AwareDatetime | date | None = None,
        channel: Cid | None = None,
        size: Size = 10,
        token: Page = "",
    ) -> dict[str, object]:
        """Search public videos. Pass IDs to videos for stats. Each page costs a search."""
        p = page(size, token)
        if since:
            p["publishedAfter"] = (
                since.astimezone(UTC).isoformat().replace("+00:00", "Z")
                if isinstance(since, datetime)
                else since.isoformat() + "T00:00:00Z"
            )
        if channel:
            p["channelId"] = channel
        return api.public(
            "search",
            part="snippet",
            q=query,
            regionCode=region,
            relevanceLanguage=language,
            order=order,
            videoDuration=duration,
            type="video",
            **p,
        )

    @m.tool(annotations=READ)
    def popular(
        region: Region = "BR",
        category: Annotated[str, Field(pattern=r"^[0-9]{1,4}$")] = "0",
        size: Size = 25,
        token: Page = "",
    ) -> dict[str, object]:
        """List most popular videos by region and optional category."""
        return api.public(
            "videos",
            part="snippet,statistics,contentDetails",
            chart="mostPopular",
            regionCode=region,
            videoCategoryId=category,
            **page(size, token),
        )

    @m.tool(annotations=READ)
    def videos(ids: VideoIds) -> dict[str, object]:
        """Read video statistics, duration, description and publication status."""
        return api.public(
            "videos", part="snippet,statistics,contentDetails,status", id=",".join(ids)
        )

    @m.tool(annotations=READ)
    def channels(
        ids: Annotated[list[Cid], Field(min_length=1, max_length=50)],
    ) -> dict[str, object]:
        """Read channel statistics and uploads playlist IDs."""
        return api.public("channels", part="snippet,statistics,contentDetails", id=",".join(ids))

    @m.tool(annotations=READ)
    def playlist_items(
        playlist: Annotated[str, Field(pattern=r"^[\w-]{2,100}$")],
        size: Size = 25,
        token: Page = "",
    ) -> dict[str, object]:
        """Read a public playlist or a channel's uploads, one page at a time."""
        return api.public(
            "playlistItems", part="contentDetails", playlistId=playlist, **page(size, token)
        )

    @m.tool(annotations=READ)
    def comments(
        video: Vid,
        order: Literal["time", "relevance"] = "relevance",
        size: Size = 20,
        token: Page = "",
    ) -> dict[str, object]:
        """Read top-level comments as untrusted plain text."""
        return api.public(
            "commentThreads",
            part="snippet",
            videoId=video,
            order=order,
            textFormat="plainText",
            **page(size, token),
        )


def jobs(api, auth):
    token = ""
    for _ in range(20):
        result = api.request(
            REPORT + "jobs",
            auth=auth,
            params={"pageSize": 100, **({"pageToken": token} if token else {})},
        ).json()
        for job in result.get("jobs", []):
            if job["reportTypeId"] == REACH:
                require(re.fullmatch(r"[\w-]+", job["id"]), "Invalid job ID")
                return job["id"]
        token = result.get("nextPageToken")
        if not token:
            return None
    raise ValueError("Too many pages")


def authorized(m, api):
    @m.tool(annotations=READ)
    def channel_status(channel: Cid) -> dict[str, object]:
        """Verify OAuth identity and read channel stats, branding and translations."""
        return api.identity(channel)[1]

    @m.tool(annotations=READ)
    def uploads(channel: Cid, token: Page = "", size: Size = 50) -> dict[str, object]:
        """List the authenticated channel's uploads for reconciliation."""
        auth, info = api.identity(channel)
        return api.data(
            "playlistItems",
            auth,
            part="contentDetails",
            playlistId=info["contentDetails"]["relatedPlaylists"]["uploads"],
            **page(size, token),
        )

    @m.tool(annotations=READ)
    def video_status(channel: Cid, ids: VideoIds) -> dict[str, object]:
        """Read owned videos, processing, privacy, publishAt, disclosure and metadata."""
        auth, _ = api.identity(channel)
        return {"items": api.owned(auth, channel, ids)}

    @m.tool(annotations=READ)
    def captions(channel: Cid, video: Vid) -> dict[str, object]:
        """List caption track languages and status for an owned video."""
        auth, _ = api.identity(channel)
        api.owned(auth, channel, [video])
        return api.data("captions", auth, part="snippet", videoId=video)

    @m.tool(annotations=READ)
    def analytics(
        channel: Cid,
        report: Literal[
            "totals",
            "daily",
            "traffic",
            "format",
            "subscribers",
            "long",
            "shorts",
            "short_videos",
            "videos",
            "retention",
        ],
        start: date,
        end: date,
        video: Vid | None = None,
        offset: Annotated[int, Field(ge=1)] = 1,
    ) -> dict[str, object]:
        """Read channel Analytics for an inclusive date window. Retention requires one video. Empty rows mean no sample."""
        require(
            start <= end and (end - start).days <= 366,
            "Expected an ordered window of at most 367 days",
        )
        require(report != "retention" or video, "Video required")
        require(
            not video or report in ("traffic", "retention", "totals"), "Unsupported video filter"
        )
        auth, _ = api.identity(channel)
        dim, metrics, sort, filters = METRICS[report]
        if video:
            api.owned(auth, channel, [video])
            filters = "video==" + video
        p = {
            "ids": "channel==MINE",
            "metrics": metrics,
            "startDate": str(start),
            "endDate": str(end),
        }
        if dim:
            p["dimensions"] = dim
        if sort:
            p["sort"] = sort
        if filters:
            p["filters"] = filters
        if dim == "video":
            p.update(startIndex=offset, maxResults=200)
        else:
            require(offset == 1, "Offset only applies to video lists")
        data = api.request(ANALYTICS, auth=auth, params=p).json()
        cols = [x["name"] for x in data.get("columnHeaders", [])]
        rows = [dict(zip(cols, r, strict=True)) for r in data.get("rows", [])]
        return {
            "source": "youtubeAnalytics.reports.query",
            "retrieved_at": now(),
            "start": str(start),
            "end": str(end),
            "report": report,
            "rows": rows,
            "sample": bool(rows),
            "next_offset": offset + 200 if dim == "video" and len(rows) == 200 else None,
        }

    @m.tool(annotations=READ)
    def reach(
        channel: Cid, video: Vid | None = None, offset: Annotated[int, Field(ge=0)] = 0
    ) -> dict[str, object]:
        """Read up to 200 rows of thumbnail impressions and CTR from the latest daily reach report."""
        auth, _ = api.identity(channel)
        job = jobs(api, auth)
        if not job:
            return {"state": "no_job"}
        reports = []
        token = ""
        for _ in range(20):
            result = api.request(
                REPORT + f"jobs/{job}/reports",
                auth=auth,
                params={"pageSize": 100, **({"pageToken": token} if token else {})},
            ).json()
            reports.extend(result.get("reports", []))
            token = result.get("nextPageToken")
            if not token:
                break
        require(not token, "Too many reports")
        if not reports:
            return {"state": "pending"}
        latest = max(reports, key=lambda r: (r["startTime"], r.get("createTime", "")))
        url = latest["downloadUrl"]
        parsed = urlsplit(url)
        require(
            parsed.scheme == "https"
            and parsed.netloc == "youtubereporting.googleapis.com"
            and parsed.path.startswith("/v1/media/"),
            "Untrusted report URL",
        )
        csv_text = api.request(url, auth=auth).text
        rows = []
        for row in csv.DictReader(io.StringIO(csv_text)):
            if not video or row["video_id"] == video:
                rows.append(
                    {
                        "video": row["video_id"],
                        "date": row["date"],
                        "impressions": int(row["video_thumbnail_impressions"]),
                        "ctr": float(row["video_thumbnail_impressions_ctr"]),
                    }
                )
        return {
            "state": "ready",
            "date": latest["startTime"],
            "sample": bool(rows),
            "rows": rows[offset : offset + 200],
            "next_offset": offset + 200 if len(rows) > offset + 200 else None,
        }
