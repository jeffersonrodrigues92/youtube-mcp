"""A synthetic upstream for the disposable Docker writer test only."""

import hashlib
import json
import os
from pathlib import Path

import httpx
import uvicorn

from youtube_mcp.api import Ledger, YouTube
from youtube_mcp.server import Bearer, build

ROOT = Path("/tmp/state")
ROOT.mkdir(mode=0o700)
CHANNEL = "UC" + "a" * 22
OP = "21d1af6c-91ca-4d47-9ac9-17f4c1a0333d"
data = b"synthetic"
sha = hashlib.sha256(data).hexdigest()
(ROOT / sha).write_bytes(data)
(ROOT / "access").write_text("synthetic")
(ROOT / (OP + ".json")).write_text(
    json.dumps(
        {
            "channel": CHANNEL,
            "operation": OP,
            "revision": "r1",
            "expires_at": "2099-01-01T00:00:00Z",
            "request": {
                "action": "upload_short",
                "sha256": sha,
                "made_for_kids": False,
                "snippet": {
                    "title": "Example",
                    "description": "Offline",
                    "categoryId": "20",
                    "defaultLanguage": "en",
                    "defaultAudioLanguage": "en",
                },
            },
        }
    )
)
os.environ.update(
    YT_CHANNEL_ID=CHANNEL,
    YT_ACTIONS="upload_short",
    YT_MEDIA=str(ROOT),
    YT_APPROVALS=str(ROOT),
    YT_ACCESS_TOKEN_FILE=str(ROOT / "access"),
)


def upstream(req):
    assert req.headers["Authorization"] == "Bearer synthetic"
    if req.method == "GET" and req.url.path.endswith("/channels"):
        return httpx.Response(200, json={"items": [{"id": CHANNEL}]})
    if req.method == "POST":
        assert json.loads(req.content)["status"]["privacyStatus"] == "private"
        return httpx.Response(
            200,
            headers={
                "location": "https://www.googleapis.com/upload/youtube/v3/videos?upload_id=test"
            },
        )
    assert req.method == "PUT" and req.content == data
    (ROOT / "uploaded").touch(exist_ok=False)
    return httpx.Response(
        200,
        json={
            "id": "b" * 11,
            "status": {"privacyStatus": "private", "containsSyntheticMedia": True},
        },
    )


api = YouTube(Ledger(ROOT / "operations.sqlite"), httpx.MockTransport(upstream))
uvicorn.run(
    Bearer(build(api, "writer").streamable_http_app()),
    host="0.0.0.0",
    port=8765,
    access_log=False,
    log_level="error",
)
