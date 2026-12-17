from types import SimpleNamespace

import httpx
import pytest

import oauth_operator as operator


def test_operator(tmp_path, monkeypatch):
    tmp_path.chmod(0o700)
    scopes = [
        "https://www.googleapis.com/auth/" + s
        for s in ("youtube.readonly", "yt-analytics.readonly")
    ]
    creds = SimpleNamespace(
        refresh_token="private",
        token="initial",
        scopes=scopes,
        granted_scopes=scopes,
        to_json=lambda: "private",
        refresh=lambda req: None,
    )
    flow = SimpleNamespace(run_local_server=lambda **kw: creds)
    monkeypatch.setattr(
        operator.InstalledAppFlow, "from_client_secrets_file", lambda *args, **kw: flow
    )
    monkeypatch.setattr(operator.Credentials, "from_authorized_user_file", lambda p: creds)
    monkeypatch.setattr(
        operator.httpx,
        "get",
        lambda url, **kw: httpx.Response(
            200, json={"items": [{"id": "expected"}]}, request=httpx.Request("GET", url)
        ),
    )
    operator.issue(tmp_path, "expected", "owner", True)
    token = tmp_path / "export" / "access"
    assert token.read_text() == "initial"
    assert token.stat().st_mode & 0o077 == 0
    creds.token = "rotated"
    with pytest.raises(ValueError):
        operator.issue(tmp_path, "other", "owner", False)
    with pytest.raises(ValueError):
        operator.issue(tmp_path, "expected", "writer", False)
    assert token.read_text() == "initial"
    operator.issue(tmp_path, "expected", "owner", False)
    assert token.read_text() == "rotated"
    assert list(token.parent.iterdir()) == [token]
