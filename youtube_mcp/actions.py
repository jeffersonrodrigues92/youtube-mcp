"""Write tickets are deposited by a trusted operator, never created through MCP."""

import hashlib
import json
import os
import secrets
import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import urlsplit
from uuid import UUID

from mcp.server.fastmcp.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

from .api import DATA, REPORT, UPLOAD, digest, now, require
from .reads import REACH, READ, Cid, Vid, jobs


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Translation(Strict):
    title: Annotated[str, Field(min_length=1, max_length=100)]
    description: str


class Metadata(Translation):
    defaultLanguage: str
    defaultAudioLanguage: str
    categoryId: Annotated[str, Field(pattern="^[0-9]+$")]
    tags: list[str] = []


class Asset(Strict):
    sha256: Annotated[str, Field(pattern="^[a-f0-9]{64}$")]


class Upload(Asset):
    action: Literal["upload_video", "upload_short"]
    snippet: Metadata
    localizations: dict[str, Translation] = {}
    made_for_kids: bool


class Target(Strict):
    video: Vid


class Update(Target):
    action: Literal["metadata"]
    snippet: Metadata
    localizations: dict[str, Translation] | None = None


class Status(Target):
    action: Literal["disclose_synthetic"]


class Schedule(Target):
    action: Literal["schedule"]
    publish_at: AwareDatetime


class Delete(Target):
    action: Literal["delete_private"]
    reason: Literal["replaced", "episode_removed"]


class BatchDelete(Strict):
    action: Literal["delete_private_batch"]
    videos: Annotated[list[Vid], Field(min_length=1, max_length=50)]


class Comment(Target):
    action: Literal["comment"]
    text: Annotated[str, Field(min_length=1, max_length=10000)]


class Caption(Asset, Target):
    action: Literal["caption"]
    language: str
    name: str


class Thumbnail(Asset, Target):
    action: Literal["thumbnail"]
    mime: Literal["image/png", "image/jpeg"]


class Branding(Strict):
    action: Literal["branding"]
    description: str
    keywords: str
    country: str
    defaultLanguage: str


class Localize(Strict):
    action: Literal["channel_localizations"]
    localizations: dict[str, Translation]


class Banner(Asset):
    action: Literal["banner"]
    mime: Literal["image/png", "image/jpeg"]


class Watermark(Asset):
    action: Literal["watermark"]


class Reach(Strict):
    action: Literal["enable_reach"]


class Ticket(Strict):
    operation: UUID
    channel: Cid
    revision: Annotated[str, Field(min_length=1, max_length=128)]
    expires_at: AwareDatetime
    request: Annotated[
        Upload
        | Update
        | Status
        | Schedule
        | Delete
        | BatchDelete
        | Comment
        | Caption
        | Thumbnail
        | Branding
        | Localize
        | Banner
        | Watermark
        | Reach,
        Field(discriminator="action"),
    ]


def get_ticket(operation, channel):
    folder = Path(os.environ["YT_APPROVALS"])
    path = folder / (str(operation) + ".json")
    require(not path.is_symlink() and path.is_file(), "Missing approval")
    try:
        t = Ticket.model_validate_json(path.read_bytes())
    except (ValueError, OSError):
        raise ToolError("Invalid approval") from None
    require(
        t.operation == operation and t.channel == channel == os.getenv("YT_CHANNEL_ID"),
        "Approval mismatch",
    )
    require(t.request.action in os.getenv("YT_ACTIONS", "").split(","), "Action disabled")
    return t


def check_expiry(ticket):
    require(ticket.expires_at > datetime.now(UTC), "Approval expired")


def media_file(action):
    path = Path(os.environ["YT_MEDIA"]) / action.sha256
    require(not path.is_symlink() and path.is_file(), "Missing approved media")
    with path.open("rb") as src:
        require(
            hashlib.file_digest(src, "sha256").hexdigest() == action.sha256, "Media digest mismatch"
        )
    size = path.stat().st_size
    require(
        0 < size and (isinstance(action, Upload) or size <= 32 * 1024 * 1024), "Invalid media size"
    )
    return path


def media_post(api, auth, route, params, path, mime, cost, metadata=None):
    content = path.read_bytes()
    if metadata is not None:
        boundary = secrets.token_hex(20)
        content = (
            (
                f"--{boundary}\r\nContent-Type: application/json; charset=UTF-8\r\n\r\n"
                + json.dumps(metadata)
                + f"\r\n--{boundary}\r\nContent-Type: {mime}\r\n\r\n"
            ).encode()
            + content
            + f"\r\n--{boundary}--\r\n".encode()
        )
        mime = "multipart/related; boundary=" + boundary
    return api.request(
        UPLOAD + route,
        auth=auth,
        method="POST",
        cost=cost,
        params={**params, "uploadType": "multipart" if metadata else "media"},
        headers={"Content-Type": mime},
        content=content,
    )


def upload(api, auth, a, path):
    size = path.stat().st_size
    body = {
        "snippet": a.snippet.model_dump(),
        "status": {
            "privacyStatus": "private",
            "selfDeclaredMadeForKids": a.made_for_kids,
            "containsSyntheticMedia": True,
        },
    }
    if a.localizations:
        body["localizations"] = a.model_dump()["localizations"]
    session = api.request(
        UPLOAD + "videos",
        auth=auth,
        method="POST",
        cost="videos.insert",
        params={"uploadType": "resumable", "part": ",".join(body), "notifySubscribers": "false"},
        headers={"X-Upload-Content-Type": "video/mp4", "X-Upload-Content-Length": str(size)},
        json=body,
    )
    url = session.headers["location"]
    parts = urlsplit(url)
    require(
        parts.scheme == "https"
        and parts.netloc in {"www.googleapis.com", "youtube.googleapis.com"}
        and parts.path == "/upload/youtube/v3/videos",
        "Unexpected upload destination",
    )
    with path.open("rb") as src:
        result = api.request(
            url,
            auth=auth,
            method="PUT",
            headers={"Content-Length": str(size), "Content-Type": "video/mp4"},
            content=src,
        ).json()
    require(
        result["status"]["privacyStatus"] == "private"
        and result["status"].get("containsSyntheticMedia") is True,
        "Reconcile upload flags",
    )
    return {"video": result["id"], "private": True, "sha256": a.sha256}


def dispatch(api, t, auth, info, path):
    a = t.request
    channel = t.channel

    def update(resource, **body):
        return api.request(
            DATA + resource,
            auth=auth,
            method="PUT",
            params={"part": ",".join(k for k in body if k != "id")},
            json=body,
            cost=resource + ".update",
        )

    if isinstance(a, Upload):
        return upload(api, auth, a, path)
    if isinstance(a, Reach):
        job = jobs(api, auth)
        if job:
            return {"job": job, "existing": True}
        check_expiry(t)
        return {
            "job": api.request(
                REPORT + "jobs",
                auth=auth,
                method="POST",
                json={"reportTypeId": REACH, "name": "Daily channel reach"},
            ).json()["id"]
        }
    if isinstance(a, Watermark):
        media_post(
            api,
            auth,
            "watermarks/set",
            {"channelId": channel},
            path,
            "image/png",
            "watermarks.set",
            {"timing": {"type": "offsetFromStart", "offsetMs": "0"}},
        )
        return {"channel": channel}
    if isinstance(a, (Branding, Localize, Banner)):
        settings = info.get("brandingSettings", {})
        if isinstance(a, Localize):
            update(
                "channels",
                id=channel,
                localizations={**info.get("localizations", {}), **a.model_dump()["localizations"]},
            )
        else:
            if isinstance(a, Banner):
                url = media_post(
                    api, auth, "channelBanners/insert", {}, path, a.mime, "channelBanners.insert"
                ).json()["url"]
                settings["image"] = {"bannerExternalUrl": url}
                check_expiry(t)
            else:
                settings.setdefault("channel", {}).update(a.model_dump(exclude={"action"}))
            update("channels", id=channel, brandingSettings=settings)
        return {"channel": channel}
    if isinstance(a, (Delete, BatchDelete)):
        ids = a.videos if isinstance(a, BatchDelete) else [a.video]
        require(len(set(ids)) == len(ids), "Repeated target")
        videos = api.owned(auth, channel, ids)
        require(
            all(
                v["status"].get("privacyStatus") == "private" and not v["status"].get("publishAt")
                for v in videos
            ),
            "Unsafe deletion",
        )
        for vid in ids:
            check_expiry(t)
            api.request(
                DATA + "videos",
                auth=auth,
                method="DELETE",
                params={"id": vid},
                cost="videos.delete",
            )
        return {"deleted": ids}
    video = api.owned(auth, channel, [a.video])[0]
    status = video["status"]
    check_expiry(t)
    if isinstance(a, Update):
        body = {"snippet": a.snippet.model_dump()}
        if a.localizations is not None:
            body["localizations"] = {
                **video.get("localizations", {}),
                **a.model_dump()["localizations"],
            }
        update("videos", id=a.video, **body)
    elif isinstance(a, (Status, Schedule)):
        fields = (
            "privacyStatus",
            "publishAt",
            "embeddable",
            "license",
            "publicStatsViewable",
            "selfDeclaredMadeForKids",
        )
        flags = {k: status[k] for k in fields if k in status}
        flags["containsSyntheticMedia"] = True
        if isinstance(a, Schedule):
            require(
                status.get("privacyStatus") == "private" and a.publish_at > datetime.now(UTC),
                "Expected private video and future schedule",
            )
            flags["publishAt"] = a.publish_at.astimezone(UTC).isoformat().replace("+00:00", "Z")
        if flags.get("publishAt"):
            require(
                datetime.fromisoformat(flags["publishAt"]) > datetime.now(UTC),
                "Stale schedule",
            )
        updated = update("videos", id=a.video, status=flags).json()["status"]
        require(
            updated.get("containsSyntheticMedia") is True
            and updated.get("privacyStatus") == flags["privacyStatus"],
            "Reconcile status",
        )
        if isinstance(a, Schedule):
            require(
                datetime.fromisoformat(updated["publishAt"]) == a.publish_at, "Reconcile schedule"
            )
    elif isinstance(a, Thumbnail):
        media_post(
            api, auth, "thumbnails/set", {"videoId": a.video}, path, a.mime, "thumbnails.set"
        )
    elif isinstance(a, Caption):
        tracks = api.data("captions", auth, part="snippet", videoId=a.video).get("items", [])
        for track in tracks:
            if track["snippet"]["language"] == a.language:
                return {"caption": track["id"], "existing": True}
        check_expiry(t)
        meta = {"snippet": {"videoId": a.video, "language": a.language, "name": a.name}}
        result = media_post(
            api,
            auth,
            "captions",
            {"part": "snippet"},
            path,
            "application/octet-stream",
            "captions.insert",
            meta,
        )
        return {"caption": result.json()["id"]}
    elif isinstance(a, Comment):
        require(status["privacyStatus"] != "private", "Comment deferred until video is visible")
        threads = api.data(
            "commentThreads",
            auth,
            part="snippet",
            videoId=a.video,
            maxResults=100,
            textFormat="plainText",
            order="time",
        )
        for thread in threads.get("items", []):
            top = thread["snippet"]["topLevelComment"]
            sn = top["snippet"]
            if (
                sn.get("authorChannelId", {}).get("value") == channel
                and sn.get("textOriginal", sn.get("textDisplay")) == a.text
            ):
                return {"comment": top["id"], "existing": True}
        check_expiry(t)
        meta = {
            "snippet": {
                "videoId": a.video,
                "topLevelComment": {"snippet": {"textOriginal": a.text}},
            }
        }
        res = api.request(
            DATA + "commentThreads",
            method="POST",
            auth=auth,
            cost="commentThreads.insert",
            params={"part": "snippet"},
            json=meta,
        )
        return {"comment": res.json()["id"]}
    else:
        raise ToolError("Unsupported action")
    return {"video": a.video}


def receipt(api, operation, channel):
    require(channel == os.getenv("YT_CHANNEL_ID"), "Channel denied")
    with api.ledger.db() as db:
        row = db.execute(
            "SELECT hash,result FROM operations WHERE id=? AND channel=?", (str(operation), channel)
        ).fetchone()
    if not row:
        return {"state": "absent"}
    return {
        "state": "complete" if row[1] else "reconcile",
        "fingerprint": row[0],
        "result": json.loads(row[1]) if row[1] else None,
    }


def execute(api, operation, channel, fingerprint):
    ticket = get_ticket(operation, channel)
    require(fingerprint == digest(ticket.model_dump(mode="json")), "Approval changed")
    prev = receipt(api, operation, channel)
    if prev["state"] != "absent":
        require(prev["fingerprint"] == fingerprint, "Conflicting operation")
        return prev
    check_expiry(ticket)
    path = media_file(ticket.request) if isinstance(ticket.request, Asset) else None
    auth, info = api.identity(channel)
    check_expiry(ticket)
    try:
        with api.ledger.db() as db:
            db.execute(
                "INSERT INTO operations VALUES(?,?,?,NULL,?)",
                (str(operation), channel, fingerprint, now()),
            )
    except sqlite3.IntegrityError:
        raise ToolError("Operation already reserved. Check receipt.") from None
    try:
        result = dispatch(api, ticket, auth, info, path)
        with api.ledger.db() as db:
            db.execute(
                "UPDATE operations SET result=? WHERE id=?", (json.dumps(result), str(operation))
            )
    except Exception:
        raise ToolError("Check receipt and reconcile remote state before another action") from None
    return receipt(api, operation, channel)


def writers(m, api):
    @m.tool(annotations=READ)
    def preview_action(channel: Cid, operation: UUID) -> dict[str, object]:
        """Inspect an externally approved operation and fingerprint without contacting Google."""
        t = get_ticket(operation, channel)
        check_expiry(t)
        data = t.model_dump(mode="json")
        return {"approval": data, "fingerprint": digest(data)}

    @m.tool(annotations=READ)
    def action_receipt(channel: Cid, operation: UUID) -> dict[str, object]:
        """Look up an operation. Reconcile uncertain outcomes, never automatically retry."""
        return receipt(api, operation, channel)

    @m.tool(
        annotations=ToolAnnotations(
            readOnlyHint=False, destructiveHint=True, idempotentHint=True, openWorldHint=True
        )
    )
    def execute_approved(
        channel: Cid, operation: UUID, fingerprint: Annotated[str, Field(pattern="^[a-f0-9]{64}$")]
    ) -> dict[str, object]:
        """Execute one external ticket. Can upload, schedule publication or delete. Inspect preview_action first."""
        return execute(api, operation, channel, fingerprint)
