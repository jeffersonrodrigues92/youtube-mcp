"""Operator-only Google Desktop OAuth helper for Linux/macOS. Excluded from the image."""

import argparse
import fcntl
import logging
import os
import tempfile
from pathlib import Path

import httpx
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow

from youtube_mcp.api import DATA


def atomic(path, text):
    with tempfile.NamedTemporaryFile(dir=path.parent, mode="w", delete=False) as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())
    os.replace(f.name, path)


def issue(root, channel, mode, login):
    if not root.is_absolute() or root.is_symlink():
        raise ValueError("Unsafe credentials folder")
    root.mkdir(mode=0o700, exist_ok=True, parents=True)
    if root.stat().st_mode & 0o077:
        raise ValueError("Directory must be private")
    scopes = ["youtube.readonly", "yt-analytics.readonly"]
    if mode == "writer":
        scopes.extend(["youtube.force-ssl", "youtube.upload"])
    scopes = ["https://www.googleapis.com/auth/" + s for s in scopes]
    source = root / "authorized.json"
    with (root / "lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if login:
            flow = InstalledAppFlow.from_client_secrets_file(
                str(root / "client.json"), scopes, autogenerate_code_verifier=True
            )
            creds = flow.run_local_server(
                host="127.0.0.1",
                port=0,
                timeout_seconds=180,
                prompt="consent",
                authorization_prompt_message="Complete authentication in your local browser.",
            )
        else:
            creds = Credentials.from_authorized_user_file(str(source))
            if set(creds.scopes or []) != set(scopes):
                raise ValueError("Scope mismatch")
            creds.refresh(Request())
        if (
            not creds.refresh_token
            or not creds.token
            or set(creds.granted_scopes or creds.scopes or []) != set(scopes)
        ):
            raise ValueError("Invalid grant")
        r = httpx.get(
            DATA + "channels",
            params={"part": "id", "mine": "true"},
            headers={"Authorization": "Bearer " + creds.token},
            trust_env=False,
        )
        r.raise_for_status()
        if [x["id"] for x in r.json()["items"]] != [channel]:
            raise ValueError("Channel mismatch")
        atomic(source, creds.to_json())
        access = root / "export"
        access.mkdir(mode=0o700, exist_ok=True)
        atomic(access / "access", creds.token)


if __name__ == "__main__":
    logging.disable(logging.CRITICAL)
    os.umask(0o077)
    p = argparse.ArgumentParser()
    p.add_argument("command", choices=["login", "refresh"])
    p.add_argument("--mode", choices=["owner", "writer"], default="owner")
    p.add_argument("--channel", required=True)
    p.add_argument("--folder", type=Path, required=True)
    args = p.parse_args()
    try:
        issue(args.folder, args.channel, args.mode, args.command == "login")
    except Exception:
        raise SystemExit(
            "Grant failed. Verify the private directory, client, channel and scopes."
        ) from None
    print("Access token renewed for the verified channel.")
