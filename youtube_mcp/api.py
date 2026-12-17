"""Fixed Google destinations and per-channel authorization."""

import hashlib
import json
import os
import re
import sqlite3
import time
from datetime import UTC, datetime
from pathlib import Path
from threading import Lock
from zoneinfo import ZoneInfo

import httpx
from mcp.server.fastmcp.exceptions import ToolError

DATA = "https://youtube.googleapis.com/youtube/v3/"
UPLOAD = "https://www.googleapis.com/upload/youtube/v3/"
REPORT = "https://youtubereporting.googleapis.com/v1/"
ANALYTICS = "https://youtubeanalytics.googleapis.com/v2/reports"
CHANNEL = r"UC[A-Za-z0-9_-]{22}"
VIDEO = r"[a-zA-Z0-9_-]{11}"
COSTS = {
    "captions.list": 50,
    "captions.insert": 400,
    "videos.update": 50,
    "videos.delete": 50,
    "thumbnails.set": 50,
    "channels.update": 50,
    "channelBanners.insert": 50,
    "watermarks.set": 50,
    "commentThreads.insert": 50,
}


def require(ok, message):
    if not ok:
        raise ToolError(message)


def secret(name):
    try:
        value = Path(os.environ[name + "_FILE"]).read_text().strip()
    except (OSError, KeyError, ValueError):
        raise ToolError("Credential unavailable") from None
    require(value and value.isascii() and not any(c.isspace() for c in value), "Invalid credential")
    return value


def now():
    return datetime.now(UTC).isoformat()


def digest(value):
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


class Ledger:
    """One private SQLite file per deployment. Reserve before sending a request."""

    def __init__(self, path):
        self.path = path
        with self.db() as db:
            db.executescript("""
            CREATE TABLE IF NOT EXISTS usage(day TEXT,bucket TEXT,units INTEGER,PRIMARY KEY(day,bucket));
            CREATE TABLE IF NOT EXISTS operations(
              id TEXT PRIMARY KEY, channel TEXT, hash TEXT, result TEXT, created TEXT);
            """)

    def db(self):
        return sqlite3.connect(self.path, timeout=10)

    def reserve(self, method):
        day = datetime.now(ZoneInfo("America/Los_Angeles")).date().isoformat()
        bucket = {"search.list": "search", "videos.insert": "upload"}.get(method, "data")
        units = COSTS.get(method, 1)
        default = {"data": 10000, "search": 100, "upload": 100}[bucket]
        cap = int(os.getenv("YT_LIMIT_" + bucket.upper(), default))
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("INSERT OR IGNORE INTO usage VALUES(?,?,0)", (day, bucket))
            result = db.execute(
                "UPDATE usage SET units=units+? WHERE day=? AND bucket=? AND units+?<=?",
                (units, day, bucket, units, cap),
            )
            require(result.rowcount == 1, "Local quota limit reached")

    def usage(self):
        with self.db() as db:
            rows = db.execute(
                "SELECT day,bucket,units FROM usage ORDER BY day DESC LIMIT 3"
            ).fetchall()
        return [{"date_pt": d, "bucket": b, "estimated": u} for d, b, u in rows]


class YouTube:
    def __init__(self, ledger, transport=None):
        self.ledger = ledger
        self.transport = transport
        self.cache = {}
        self.public_lock = Lock()

    def request(self, url, *, auth, method="GET", params=None, cost=None, **kwargs):
        if cost:
            self.ledger.reserve(cost)
        try:
            with httpx.Client(
                transport=self.transport, trust_env=False, follow_redirects=False, timeout=90
            ) as client:
                response = client.request(
                    method,
                    url,
                    params=params,
                    headers={**auth, **kwargs.pop("headers", {})},
                    **kwargs,
                )
        except httpx.HTTPError:
            raise ToolError("Google transport failure. Reconcile any pending write.") from None
        if not response.is_success:
            reason = ""
            try:
                code = response.json()["error"]["errors"][0]["reason"]
                if code in {
                    "quotaExceeded",
                    "dailyLimitExceeded",
                    "commentsDisabled",
                    "insufficientPermissions",
                    "forbidden",
                    "rateLimitExceeded",
                    "videoNotFound",
                    "uploadLimitExceeded",
                }:
                    reason = " " + code
            except (ValueError, KeyError, TypeError, IndexError):
                pass
            raise ToolError(f"Google HTTP {response.status_code}{reason}")
        return response

    def data(self, resource, auth, **params):
        return self.request(
            DATA + resource, auth=auth, params=params, cost=resource + ".list"
        ).json()

    def public(self, resource, **params):
        with self.public_lock:
            return self._cached(resource, **params)

    def _cached(self, resource, **params):
        auth = {"X-Goog-Api-Key": secret("YT_API_KEY")}
        key = digest([resource, params, auth])
        item = self.cache.get(key)
        if item and item[0] > time.monotonic():
            return {**item[1], "cached": True}
        data = self.data(resource, auth, **params)
        result = {
            "source": resource + ".list",
            "retrieved_at": now(),
            "cached": False,
            "items": data.get("items", []),
            "next_page": data.get("nextPageToken"),
        }
        if len(self.cache) >= 64:
            del self.cache[next(iter(self.cache))]
        self.cache[key] = (time.monotonic() + 120, result)
        return result

    def identity(self, channel):
        require(
            re.fullmatch(CHANNEL, channel) and channel == os.getenv("YT_CHANNEL_ID"),
            "Channel denied",
        )
        auth = {"Authorization": "Bearer " + secret("YT_ACCESS_TOKEN")}
        items = self.data(
            "channels",
            auth,
            part="id,snippet,statistics,contentDetails,brandingSettings,localizations",
            mine="true",
        ).get("items", [])
        require(len(items) == 1 and items[0]["id"] == channel, "OAuth channel mismatch")
        return auth, items[0]

    def owned(self, auth, channel, ids):
        require(
            1 <= len(ids) <= 50 and all(re.fullmatch(VIDEO, i) for i in ids), "Invalid video IDs"
        )
        items = self.data(
            "videos",
            auth,
            id=",".join(ids),
            part="snippet,statistics,status,contentDetails,localizations,processingDetails,fileDetails",
        ).get("items", [])
        require(
            {x["id"] for x in items} == set(ids)
            and all(x["snippet"]["channelId"] == channel for x in items),
            "Missing or foreign video",
        )
        return items
