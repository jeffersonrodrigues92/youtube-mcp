import asyncio
import hashlib
import json
from uuid import uuid4

import httpx
import pytest
from mcp.server.fastmcp.exceptions import ToolError

from youtube_mcp.actions import execute, get_ticket, receipt
from youtube_mcp.api import Ledger, YouTube, digest
from youtube_mcp.server import build

CH = "UC" + "a" * 22
VID = "b" * 11
MEDIA = b"synthetic"
ASSET = hashlib.sha256(MEDIA).hexdigest()
META = {
    "title": "Synthetic",
    "description": "Example",
    "categoryId": "20",
    "defaultLanguage": "pt",
    "defaultAudioLanguage": "pt",
}
TARGET = {"video": VID}
IMAGE = {"sha256": ASSET, "mime": "image/png"}
PRIVATE = {"privacyStatus": "private", "containsSyntheticMedia": True}
UPLOAD = {"sha256": ASSET, "snippet": META, "made_for_kids": False}
CASES = {
    "upload_video": UPLOAD,
    "upload_short": UPLOAD,
    "metadata": {
        **TARGET,
        "snippet": META,
        "localizations": {"en": {"title": "English", "description": "Example"}},
    },
    "schedule": {**TARGET, "publish_at": "2099-03-01T00:00:00Z"},
    "delete_private_batch": {"videos": [VID, "c" * 11]},
    "delete_private": {**TARGET, "reason": "replaced"},
    "disclose_synthetic": TARGET,
    "caption": {**TARGET, "sha256": ASSET, "language": "pt", "name": "Português"},
    "thumbnail": {**TARGET, **IMAGE},
    "comment": {**TARGET, "text": "Test"},
    "banner": IMAGE,
    "watermark": {"sha256": ASSET},
    "branding": {
        "description": "Demo",
        "keywords": "Demo",
        "country": "BR",
        "defaultLanguage": "pt",
    },
    "channel_localizations": {
        "localizations": {"pt": {"title": "Canal", "description": "Exemplo"}}
    },
    "enable_reach": {},
}


class Fake:
    def __init__(self):
        self.calls = []
        self.owner = CH
        self.status = dict(PRIVATE)
        self.timeout = False
        self.unsafe_last = False
        self.redirect = False

    def __call__(self, r):
        self.calls.append(r)
        path = r.url.path
        assert r.headers["Authorization"] == "Bearer synthetic"
        if r.method == "GET":
            if path.endswith("/channels"):
                return httpx.Response(200, json={"items": [{"id": self.owner}]})
            if path.endswith("/videos"):
                return httpx.Response(
                    200,
                    json={
                        "items": [
                            {
                                "id": id_,
                                "snippet": {"channelId": CH},
                                "status": self.status
                                if not self.unsafe_last or id_ == VID
                                else {"privacyStatus": "public"},
                            }
                            for id_ in r.url.params["id"].split(",")
                        ]
                    },
                )
            if path.endswith("/reports"):
                return httpx.Response(200, json={"rows": []})
            return httpx.Response(200, json={})
        if self.timeout:
            raise httpx.ReadTimeout("synthetic")
        if path.endswith("/videos") and r.method == "POST":
            body = json.loads(r.content)
            assert body["status"] == {**PRIVATE, "selfDeclaredMadeForKids": False}
            host = "example.invalid" if self.redirect else "www.googleapis.com"
            return httpx.Response(
                200,
                headers={"location": f"https://{host}/upload/youtube/v3/videos?upload_id=opaque"},
            )
        if path.endswith("/videos") and r.method == "PUT":
            if "upload_id" in r.url.params:
                assert r.content == MEDIA
                return httpx.Response(200, json={"id": VID, "status": PRIVATE})
            return httpx.Response(200, json=json.loads(r.content))
        if "upload" in path:
            assert MEDIA in r.content
        return httpx.Response(200, json={"id": "synthetic", "url": "https://example.invalid/image"})


@pytest.fixture
def ctx(tmp_path, monkeypatch):
    for k in ("YT_APPROVALS", "YT_MEDIA", "YT_STATE"):
        monkeypatch.setenv(k, str(tmp_path))
    monkeypatch.setenv("YT_CHANNEL_ID", CH)
    monkeypatch.setenv("YT_ACTIONS", ",".join(CASES))
    (tmp_path / "token").write_text("synthetic")
    monkeypatch.setenv("YT_ACCESS_TOKEN_FILE", str(tmp_path / "token"))
    (tmp_path / ASSET).write_bytes(MEDIA)
    fake = Fake()
    api = YouTube(Ledger(tmp_path / "db"), httpx.MockTransport(fake))
    return tmp_path, api, fake


def approve(folder, action):
    op = uuid4()
    ticket = {
        "operation": str(op),
        "channel": CH,
        "revision": "r1",
        "expires_at": "2099-01-01T00:00:00Z",
        "request": {"action": action, **CASES[action]},
    }
    (folder / f"{op}.json").write_text(json.dumps(ticket))
    return op, digest(get_ticket(op, CH).model_dump(mode="json"))


@pytest.mark.parametrize("action", CASES)
def test_action(ctx, action):
    root, api, fake = ctx
    op, h = approve(root, action)
    if action == "comment":
        fake.status["privacyStatus"] = "public"
    result = execute(api, op, CH, h)
    assert result["state"] == "complete"
    count = len(fake.calls)
    assert any(r.method != "GET" for r in fake.calls)
    assert execute(api, op, CH, h) == result
    assert len(fake.calls) == count


@pytest.mark.parametrize(
    "mode", ["expired", "unapproved", "tampered", "changed", "wrong_owner", "disabled", "foreign"]
)
def test_denied(ctx, mode, monkeypatch):
    root, api, fake = ctx
    op, h = approve(root, "upload_video")
    path = root / f"{op}.json"
    if mode == "expired":
        t = json.loads(path.read_text())
        t["expires_at"] = "2020-01-01T00:00:00Z"
        path.write_text(json.dumps(t))
        h = digest(get_ticket(op, CH).model_dump(mode="json"))
    if mode == "unapproved":
        path.unlink()
    if mode == "tampered":
        (root / ASSET).write_bytes(b"changed")
    if mode == "changed":
        h = "0" * 64
    if mode == "wrong_owner":
        fake.owner = "other"
    if mode == "disabled":
        monkeypatch.setenv("YT_ACTIONS", "comment")
    with pytest.raises(ToolError):
        execute(api, op, CH if mode != "foreign" else "UC" + "z" * 22, h)
    assert all(r.method == "GET" for r in fake.calls)


@pytest.mark.parametrize(
    "status", [{"privacyStatus": "public"}, {**PRIVATE, "publishAt": "2099-01-01T00:00:00Z"}]
)
def test_protect_delete(ctx, status):
    root, api, fake = ctx
    fake.status = status
    op, h = approve(root, "delete_private")
    with pytest.raises(ToolError):
        execute(api, op, CH, h)
    assert all(r.method == "GET" for r in fake.calls)


@pytest.mark.parametrize("flag", ["timeout", "redirect"])
def test_uncertain(ctx, flag):
    root, api, fake = ctx
    setattr(fake, flag, True)
    op, h = approve(root, "upload_short")
    with pytest.raises(ToolError):
        execute(api, op, CH, h)
    assert receipt(api, op, CH)["state"] == "reconcile"
    assert execute(api, op, CH, h)["state"] == "reconcile"
    assert len(fake.calls) == 2


def test_mcp(ctx):
    root, api, fake = ctx
    op, h = approve(root, "upload_video")

    async def check():
        m = build(api, "writer")
        args = {"channel": CH, "operation": str(op)}
        result = await m.call_tool("preview_action", args)
        assert result[1]["fingerprint"] == h
        result = await m.call_tool("execute_approved", {**args, "fingerprint": h})
        assert result[1]["state"] == "complete"
        assert (await m.call_tool("action_receipt", args))[1] == result[1]

    asyncio.run(check())


def test_batch_preflight(ctx):
    folder, api, fake = ctx
    fake.unsafe_last = True
    op, h = approve(folder, "delete_private_batch")
    with pytest.raises(ToolError):
        execute(api, op, CH, h)
    assert all(r.method == "GET" for r in fake.calls)


def test_restart_after_timeout(ctx):
    root, api, fake = ctx
    fake.timeout = True
    op, h = approve(root, "upload_video")
    with pytest.raises(ToolError):
        execute(api, op, CH, h)
    second = YouTube(Ledger(root / "db"), httpx.MockTransport(fake))
    assert execute(second, op, CH, h)["state"] == "reconcile"
    assert len(fake.calls) == 2
