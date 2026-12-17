# Approved operations

The default reader has no write tools. Only a dedicated writer can execute an external ticket. The service never accepts raw OAuth credentials, file paths, arbitrary URLs, commands or a self-declared approval in a tool call.

## Trust boundary

Start with --mode writer and all of the following supplied by the operator.

| Setting | Meaning |
|---|---|
| YT_CHANNEL_ID | One verified channel ID |
| YT_ACCESS_TOKEN_FILE | Short-lived OAuth access from the writer grant |
| YT_APPROVALS | Read-only directory of externally approved UUID.json tickets |
| YT_MEDIA | Read-only immutable objects named by lowercase SHA-256, without extensions |
| YT_ACTIONS | Comma-separated allowlist of individual action names, no spaces |
| YT_STATE | Durable directory for quota reservations and operation receipts |
| MCP_BEARER_FILE | Separate server token for HTTP |

Approval authority comes from the protected ticket directory. A trusted issuer must verify the human decision, exact revision, ownership, media rights, upload or publication permission, schedule and target eligibility before writing a ticket. Only the issuer may modify that directory. The hash binds a preview to a ticket. It is not a signature. Keep files immutable and remove unexecuted tickets when revoked. Never give the model access to the issuer. Reuse exactly one operation UUID per approved action across retries.

1. The issuer deposits an approved ticket. The caller sends its channel and operation UUID to preview_action.
2. The executor checks the resolved request and passes channel, operation and the returned fingerprint to execute_approved. Every action needs a separate permission. Scheduling can make a video public in the future.
3. Use action_receipt to check absent, complete or reconcile. Reservations are committed before dispatch. A repeated UUID cannot trigger a second dispatch in the same ledger. A different UUID is a different authorization. Record the returned IDs in the caller.
4. Reconcile uncertain outcomes against uploads, video_status, captions, comments, reach or channel_status. Never retry an unknown upload with a fresh UUID. After an operator verifies no effect, the issuer can authorize a new attempt. No automated reset exists. A failed precondition after reservation also requires reconciliation.

An expired synthetic example illustrates the shape of an approval.

```json
{
  "operation": "21d1af6c-91ca-4d47-9ac9-17f4c1a0333d",
  "channel": "UCaaaaaaaaaaaaaaaaaaaaaa",
  "revision": "demo-r1",
  "expires_at": "2020-01-01T00:00:00Z",
  "request": {
    "action": "caption",
    "video": "bbbbbbbbbbb",
    "language": "pt",
    "name": "Português",
    "sha256": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
  }
}
```

Inspect the precise discriminated schema locally with the following command.

```sh
uv run --frozen python -c 'import json; from youtube_mcp.actions import Ticket; print(json.dumps(Ticket.model_json_schema(), indent=2))'
```

## Action catalog

| Action | Inputs and effect |
|---|---|
| upload_video, upload_short | MP4 sha256, snippet, made_for_kids, optional localizations. Both use videos.insert, private, no subscriber notification and synthetic disclosure enabled. YouTube determines Shorts eligibility. |
| metadata | video, complete approved snippet, optional translated titles and descriptions. Merge translations with existing locales. The caller supplies any title casing. |
| schedule | video and future publish_at with time zone. For a private video or Short only. Verify the returned schedule. |
| disclose_synthetic | video. Preserve supported status fields and enable containsSyntheticMedia. |
| thumbnail | video, sha256 and image/png or image/jpeg mime. |
| caption | video, language, name and sha256. Skip a language already present. |
| comment | video and text. Defer while private. Check the most recent 100 threads for the same channel and text. A ticket ID remains the primary duplicate guard. |
| branding | description, keywords, country, defaultLanguage. Preserve existing branding fields. |
| channel_localizations | localizations keyed by locale. |
| banner | sha256 and image mime. Upload the banner and apply it to channel branding. |
| watermark | PNG sha256. Apply from the start of playback. |
| enable_reach | Create the daily channel reach job only when absent. |
| delete_private | video and reason (replaced or episode_removed). Refuse scheduled, public or unlisted targets. |
| delete_private_batch | videos, up to 50 distinct IDs. Verify the entire set is owned, private and unscheduled before the first deletion. |

The snippet contains title, description, categoryId, defaultLanguage, defaultAudioLanguage and optional tags. Each localization contains title and description. Authorize complete replacements carefully. See tests/test_actions.py for synthetic payloads.

The upload opens a resumable Google session and streams the file in one PUT. Automatic partial resumption is not implemented. The service never replays an ambiguous write. Multi-step operations such as banner application or batch deletion are not atomic at Google. A failure may leave partial effects. Keep the original inventory, inspect each target before reauthorizing, and prevent concurrent changes through another client. Uploads, thumbnails, captions, comments and scheduling are independent tickets so that completing an upload does not resend the video.
