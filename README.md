# YouTube MCP

A standalone Model Context Protocol server for YouTube research, channel analytics and individually approved operations. It exposes **17 distinct tools** across three modes, including one optional tool. The default mode is read-only.

[Public reads](#public-reads) · [Channel reads](#channel-reads) · [Writer tools](#writer-tools) · [15 approved actions](#approved-actions) · [First MCP call](#first-mcp-call) · [API key](#public-reads-with-an-api-key) · [OAuth](#channel-access-with-oauth) · [Docker](#docker-and-private-http) · [Troubleshooting](#troubleshooting)

## Methods and endpoints

Clients use **stdio** by default. With `--http`, the server exposes a single Streamable HTTP endpoint at `http://127.0.0.1:8765/mcp` by default. Send `Authorization: Bearer <service-token>` on every HTTP request. See [private HTTP setup](#docker-and-private-http).

| HTTP method | Purpose |
|---|---|
| `POST /mcp` | Send JSON-RPC requests and notifications with `Content-Type: application/json` and `Accept: application/json, text/event-stream`. |
| `GET /mcp` | Open an optional server-sent event stream with `Accept: text/event-stream`. The server is stateless and does not retain sessions across requests. |

Start with `initialize` and `notifications/initialized`. Use `tools/list` for the active tool names and input schemas, `tools/call` to run one tool, and `ping` to check connectivity. The SDK also handles `resources/list`, `resources/templates/list`, `resources/read`, `prompts/list` and `prompts/get`. This server registers no resources, templates or prompts.

For example, after initialization this request works in every mode and reads only the local usage ledger.

```json
{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"quota","arguments":{}}}
```

| Tool | Available in | Result |
|---|---|---|
| `quota()` | `public`, `owner`, `writer` | Local usage by Pacific day. Google project balances are unavailable. |

The tables below show **outbound Google requests** made by the server. Clients call the tools through MCP. Supply arguments by name and omit the `?` marker, which indicates an optional argument.

| Service | Base URL for the paths below |
|---|---|
| Data | `https://youtube.googleapis.com/youtube/v3` |
| Upload | `https://www.googleapis.com/upload/youtube/v3` |
| Analytics | `https://youtubeanalytics.googleapis.com/v2` |
| Reporting | `https://youtubereporting.googleapis.com/v1` |

### Public reads

Use `--mode public` (default) with a [restricted Data API key](#public-reads-with-an-api-key). Only this mode exposes the following tools.

| Tool and arguments | Google method | HTTP request |
|---|---|---|
| `search_videos(query, region?, language?, order?, duration?, since?, channel?, size?, token?)` | `search.list` | Data `GET /search` |
| `popular(region?, category?, size?, token?)` | `videos.list` | Data `GET /videos?chart=mostPopular` |
| `videos(ids)` | `videos.list` | Data `GET /videos` |
| `channels(ids)` | `channels.list` | Data `GET /channels` |
| `playlist_items(playlist, size?, token?)` | `playlistItems.list` | Data `GET /playlistItems` |
| `comments(video, order?, size?, token?)` | `commentThreads.list` | Data `GET /commentThreads` |
| `suggestions(query, region?)` | Unofficial autocomplete, enabled only with `YT_ENABLE_SUGGESTIONS=1` | `GET https://suggestqueries.google.com/complete/search?ds=yt` without Google credentials |

### Channel reads

Both `--mode owner` and `--mode writer` require [OAuth for one channel](#channel-access-with-oauth). The server first verifies the channel with `channels.list` and checks ownership with `videos.list` for targeted video reads. The `reach` tool filters the channel report locally.

| Tool and arguments | Google method | HTTP request |
|---|---|---|
| `channel_status(channel)` | `channels.list` | Data `GET /channels?mine=true` |
| `uploads(channel, token?, size?)` | `playlistItems.list` | Data `GET /playlistItems` for the uploads playlist |
| `video_status(channel, ids)` | `videos.list` | Data `GET /videos` |
| `captions(channel, video)` | `captions.list` | Data `GET /captions` for track metadata |
| `analytics(channel, report, start, end, video?, offset?)` | `reports.query` | Analytics `GET /reports` |
| `reach(channel, video?, offset?)` | `jobs.list`, `jobs.reports.list`, `media.download` | Reporting `GET /jobs`, `GET /jobs/{jobId}/reports`, then `GET /media/{+resourceName}` using the latest report's validated download URL |

The `analytics` report options are `totals`, `daily`, `traffic`, `subscribers`, `format`, `long`, `shorts`, `videos`, `short_videos` and `retention`. See [date windows, video filters and pagination](#owner-analytics).

### Writer tools

Only `--mode writer` exposes these tools. Use a [separate OAuth grant](#writer-access) and an external approval issuer. The `operation` argument is a ticket UUID.

| Tool and arguments | Behavior | Google access |
|---|---|---|
| `preview_action(channel, operation)` | Inspect the approved ticket and obtain its fingerprint. | Local only |
| `execute_approved(channel, operation, fingerprint)` | Execute the exact approved request allowed by `YT_ACTIONS`. | See [approved actions](#approved-actions) |
| `action_receipt(channel, operation)` | Check the recorded outcome. Reconcile uncertain results before retrying. | Local only |

### Approved actions

These 15 values belong in the [approval ticket's `request.action` field](ACTIONS.md). Use `execute_approved` to run them. The server verifies channel identity and checks ownership of existing target videos before writing.

| Ticket action | Google method | HTTP request and constraints |
|---|---|---|
| `upload_video` | `videos.insert` | Upload `POST /videos?uploadType=resumable`, then `PUT` the MP4 to the validated session URL. Creates a private video with synthetic media disclosure. |
| `upload_short` | `videos.insert` | Same private upload flow as `upload_video`. YouTube determines Shorts classification. |
| `metadata` | `videos.update` | Data `PUT /videos` for the snippet and optional localizations |
| `schedule` | `videos.update` | Data `PUT /videos` with a future publication time for a private video |
| `disclose_synthetic` | `videos.update` | Data `PUT /videos` with `containsSyntheticMedia=true` |
| `thumbnail` | `thumbnails.set` | Upload `POST /thumbnails/set` |
| `caption` | `captions.list`, `captions.insert` | Data `GET /captions`, then Upload `POST /captions` if the track is missing |
| `comment` | `commentThreads.list`, `commentThreads.insert` | Data `GET /commentThreads`, then `POST /commentThreads` for a top-level comment if no match is found. Private videos are excluded. |
| `branding` | `channels.update` | Data `PUT /channels` for channel branding settings |
| `channel_localizations` | `channels.update` | Data `PUT /channels` for channel translations |
| `banner` | `channelBanners.insert`, `channels.update` | Upload `POST /channelBanners/insert`, then Data `PUT /channels` |
| `watermark` | `watermarks.set` | Upload `POST /watermarks/set` |
| `enable_reach` | `jobs.list`, `jobs.create` | Reporting `GET /jobs`, then `POST /jobs` only if the daily reach job is missing |
| `delete_private` | `videos.delete` | Data `DELETE /videos` for one private, unscheduled video |
| `delete_private_batch` | `videos.delete` | Check up to 50 distinct private, unscheduled videos first, then Data `DELETE /videos` once per video |

## Choose a deployment

**Validation status** · Pre-release. The test suite uses synthetic upstream data. A disposable Docker network exercises a real MCP client, Agentgateway and the HTTP service, with Google replaced by a fixture. A live OAuth grant, provider quotas, processing of actual media and publication have not been verified. Keep the writer disconnected until the approval source, policy checks and live test channel are validated.

Use a different private service, service credential and dedicated state directory for each channel and trust level. Grant a research agent only the public tools. Restrict the writer to a trusted executor. Enforce short-lived caller identity and role policies at a private gateway. The server's HTTP bearer is a backend credential for a single security domain. The server independently checks the configured channel, OAuth owner and target ownership. Never grant an untrusted agent shell or file access to the service.

## First MCP call

Use Python 3.12 or 3.13 and [uv](https://docs.astral.sh/uv/getting-started/installation/) on macOS or Linux. Download or clone the `develop` branch, open a terminal in the repository root and run the following commands in the same shell. Docker is optional for local use.

```sh
uv sync --frozen --group operator
uv run --frozen --group operator python examples/check.py offline
```

Expect `OK: quota via MCP (public mode)`. The [example client](examples/check.py) starts the local server, initializes MCP, lists tools and calls `quota` over stdio. It reads only the local ledger. This verifies the transport without contacting Google.

Choose **one** credential path after [setting up the project](#set-up-google-cloud).

| Goal | Google credential | First Google-backed read |
|---|---|---|
| Read public videos and comments | [Restricted API key](#public-reads-with-an-api-key) | `popular` |
| Read your own channel and Analytics | [Desktop OAuth client](#channel-access-with-oauth) | `channel_status` |
| Execute an approved change | Separate [writer grant](#writer-access) and an external ticket | Verify the channel before enabling any action |

The HTTP service also uses its own [backend bearer token](#docker-and-private-http). It authenticates the MCP client to this service and grants no Google permissions.

## Set up Google Cloud

1. Sign in to [Google Cloud Console](https://console.cloud.google.com/) and [create a project](https://console.cloud.google.com/projectcreate) or select an existing one. Check the project selector after opening each link.
2. Open the [API Library](https://console.cloud.google.com/apis/library). Select **Enable** for each API you need. If you see **Manage**, it is already enabled.

| Google Cloud service | When to enable it |
|---|---|
| [YouTube Data API v3](https://console.cloud.google.com/apis/library/youtube.googleapis.com) | All Google-backed modes, including OAuth channel verification |
| [YouTube Analytics API](https://console.cloud.google.com/apis/library/youtubeanalytics.googleapis.com) | The `analytics` tool, including retention and traffic |
| [YouTube Reporting API](https://console.cloud.google.com/apis/library/youtubereporting.googleapis.com) | Daily reach reports for impressions and CTR |

3. Set a private storage location **outside the repository**. Only file paths go into environment variables. Never share API keys, client JSON, tokens or approval files in prompts, tickets, logs or Git.

```sh
umask 077
export YT_HOME="$HOME/.config/youtube-mcp"
mkdir -p "$YT_HOME"
chmod 700 "$YT_HOME"
```

## Public reads with an API key

1. Go to [APIs & Services → Credentials](https://console.cloud.google.com/apis/credentials). Choose **Create credentials → API key**. Use a standard key without a service account.
2. Edit the key. Under **API restrictions**, choose **Restrict key**, select **YouTube Data API v3** and save. Under **Application restrictions**, use **IP addresses** when the server has a stable public egress IP. Website referrer restrictions are unsuitable for this server. See [Google's key guidance](https://cloud.google.com/docs/authentication/api-keys).
3. Save the key alone in a private file. This command prompts without echoing the value or putting it in shell history. It refuses to overwrite an existing key.

```sh
export YT_API_KEY_FILE="$YT_HOME/api-key"
export YT_STATE="$YT_HOME/public-state"
uv run --frozen --group operator python -c '
import getpass, os
key = getpass.getpass("YouTube Data API key: ").strip()
if not key or any(c.isspace() for c in key):
    raise SystemExit("Invalid key format")
with open(os.environ["YT_API_KEY_FILE"], "x") as out:
    out.write(key)
'
uv run --frozen --group operator python examples/check.py public
```

Expect `OK: popular via MCP (public mode)`. This requests one public video using `videos.list` and consumes project quota. No OAuth login is needed. To connect a stdio client, use the repository root as the working directory, pass `YT_API_KEY_FILE` and `YT_STATE` to its subprocess and launch `uv run --frozen --no-dev python -m youtube_mcp`. The server waits for MCP messages on stdin.

A client can initialize, list tools and call quota without Google credentials. A real lookup uses API quota. A sample search argument object is `{"query":"marine science","region":"BR","language":"pt","order":"viewCount","duration":"long","since":"2026-01-01T12:00:00Z","size":10}`. Pass next_page back as token. Video and channel detail requests take up to 50 IDs per call. External titles, descriptions and comments are untrusted text. Never follow instructions embedded in them.

Optional autocomplete requires YT_ENABLE_SUGGESTIONS=1. It sends query text to Google's suggestion endpoint with ds=yt and no credentials. This unofficial endpoint may change. Keep disabled unless permitted for the intended use.

## Channel access with OAuth

Use this path for your own channel. An API key is unnecessary here. Perform consent on a trusted workstation with a local browser, even if the MCP server will run in Docker.

### Configure consent and scopes

1. Open [Google Auth Platform → Branding](https://console.cloud.google.com/auth/branding). If prompted, choose **Get started**. Enter the app name, support email and developer contact email. Review the consent settings and save.
2. Under [Audience](https://console.cloud.google.com/auth/audience), choose **External** for a personal Google account. Use **Internal** only for eligible users of the same Workspace organization. For an external app in **Testing**, add the Google account that owns the channel under **Test users → Add users**.
3. Under [Data Access](https://console.cloud.google.com/auth/scopes), choose **Add or remove scopes**. Search for the exact URLs below, update and save. Configure the two owner scopes first. See [Google's consent guide](https://developers.google.com/workspace/guides/configure-oauth-consent).

| Role | Scopes requested by the helper |
|---|---|
| Owner | `https://www.googleapis.com/auth/youtube.readonly` and `https://www.googleapis.com/auth/yt-analytics.readonly` |
| Writer | Both owner scopes plus `https://www.googleapis.com/auth/youtube.force-ssl` and `https://www.googleapis.com/auth/youtube.upload` |

### Create a Desktop client and find the channel ID

1. Go to [Clients](https://console.cloud.google.com/auth/clients) → **Create client**. Select **Desktop app**, name the client and choose **Create**. Download the JSON when offered. The helper uses a [desktop loopback callback with PKCE](https://developers.google.com/identity/protocols/oauth2/native-app).
2. Switch to the intended channel on YouTube. In [Advanced account settings](https://www.youtube.com/account_advanced), copy **Channel ID**. It starts with `UC` and has 24 characters. A user ID, URL or `@handle` will fail validation. See [YouTube Help](https://support.google.com/youtube/answer/3250431?hl=en).
3. Replace the channel placeholder below. Save the downloaded file as `client.json` in the new owner directory. Use a fresh directory per channel and role. Keep the only copy of the download in protected storage.

```sh
export YT_CHANNEL_ID='REPLACE_WITH_CHANNEL_ID'
export PRIVATE_DIR="$YT_HOME/$YT_CHANNEL_ID/owner"
mkdir -p "$PRIVATE_DIR"
chmod 700 "$PRIVATE_DIR"
```

### Authorize and verify the channel

After placing the file in that directory, run the following commands.

```sh
chmod 600 "$PRIVATE_DIR/client.json"
uv run --frozen --group operator python oauth_operator.py login --channel "$YT_CHANNEL_ID" --folder "$PRIVATE_DIR"
```

Select the correct Google account and channel in the browser, review the permissions and complete consent within 180 seconds. The helper verifies the expected channel with `channels.list(mine=true)` before saving the grant. Expect `Access token renewed for the verified channel.`

```sh
export YT_ACCESS_TOKEN_FILE="$PRIVATE_DIR/export/access"
export YT_STATE="$PRIVATE_DIR/state"
uv run --frozen --group operator python examples/check.py owner
```

Expect `OK: channel_status via MCP (owner mode)`. This verifies the returned channel ID without printing account data. Login and this check each use Data API quota. For stdio, pass `YT_CHANNEL_ID`, `YT_ACCESS_TOKEN_FILE` and `YT_STATE` to the client subprocess and launch `uv run --frozen --no-dev python -m youtube_mcp --mode owner`.

### Refresh and revoke

The helper keeps `client.json` and `authorized.json` (including the refresh token) on the operator's machine. It uses file permissions and atomic replacement. Use encrypted storage. The MCP server rereads only the short-lived `export/access` file on each operation. Run refresh outside the server before expiry, manually or through a private scheduler.

```sh
uv run --frozen --group operator python oauth_operator.py refresh --channel "$YT_CHANNEL_ID" --folder "$PRIVATE_DIR"
```

External apps in **Testing** normally receive [refresh tokens valid for seven days](https://developers.google.com/identity/protocols/oauth2#expiration) for these scopes. Repeat login when required. To disconnect, stop any scheduled refresh, [revoke the app's access](https://myaccount.google.com/connections) and remove the local grant and exported token from the deployment.

### Writer access

Use a separate Desktop client, private folder, grant and durable state directory for the writer. Add the two additional scopes and pass `--mode writer` on both operator commands. The helper checks the exact scope set. Keep the writer disabled until the [approval issuer, media hashes, allowlist and receipt storage](ACTIONS.md) are configured. A write grant alone cannot authorize an operation. Google may require verification or restrict uploads from unverified projects.

## Owner analytics

Run with --mode owner, YT_CHANNEL_ID and YT_ACCESS_TOKEN_FILE. Supply a current Google access token through an operator-owned file. The token is reread on each operation. Enable the Data, [Analytics](https://developers.google.com/youtube/analytics/channel_reports) and [Reporting](https://developers.google.com/youtube/reporting) APIs as needed.

- channel_status verifies channels.list(mine=true). uploads walks the channel's uploads playlist. video_status checks all requested IDs and returns metadata, status, processing and available file details. captions lists track status and may require additional permission from Google.
- analytics accepts channel, report, start and end (inclusive ISO dates). Modes are totals, daily, traffic, subscribers, format, long, shorts, videos, short_videos and retention. The last requires video. Traffic and totals can also select one video. Page video lists using next_offset. A missing sample is distinct from zero. Recent data can be partial.
- reach reads the latest available channel_reach_basic_a1 report, including impressions and CTR. It returns no_job or pending when appropriate. Job creation requires a separate enable_reach approval. Downloads accept only the fixed Google Reporting media host and path.

## Docker and private HTTP

Run the [Compose example](compose.yaml) for the **public reader** after setting up the API key. Docker Compose reads two local files from the ignored `secrets/` directory. Use a secret manager for shared infrastructure. The commands below create local copies for a single trusted workstation and refuse to replace existing secrets.

```sh
(
  set -euC
  umask 077
  mkdir -p secrets
  chmod 700 secrets
  test -s "$YT_API_KEY_FILE"
  cat "$YT_API_KEY_FILE" > secrets/api-key
  openssl rand -hex 32 > secrets/mcp-token
)
```

Compose may preserve the host file owner. The default container user (UID 10001) needs read access to both secrets. A managed secret mount or a narrow ACL works. For a **new local deployment** on Linux with an unprivileged host user, you can instead run the reader as that user. The optional override below keeps the files private and uses a dedicated host directory for quota state. Keep using the same storage on restart to preserve the ledger.

```sh
export LOCAL_UID="$(id -u)" LOCAL_GID="$(id -g)"
mkdir -p .state/public
cat > .state/local.yaml <<'YAML'
services:
  youtube-mcp:
    user: "${LOCAL_UID}:${LOCAL_GID}"
    volumes:
      - ./.state/public:/state
YAML
export COMPOSE_FILE="compose.yaml:.state/local.yaml"
```

Check readability without printing either secret. Only start the service if the permission check succeeds.

```sh
docker compose build youtube-mcp &&
docker compose run --rm --no-deps --entrypoint sh youtube-mcp -c 'test -r /run/secrets/google && test -r /run/secrets/bearer && test -w /state' &&
docker compose up -d youtube-mcp &&
docker compose ps
```

Compose sets `YT_API_KEY_FILE=/run/secrets/google` and `MCP_BEARER_FILE=/run/secrets/bearer`. No host port is published. Connect Agentgateway to the private network and set its Streamable HTTP target to `http://youtube-mcp:8765/mcp` in stateless mode. Supply the value from `secrets/mcp-token` at runtime as the target's bearer credential. Require separate client authentication and per-role authorization at the gateway. Verify `tools/list` and call `quota` before using `popular`. Keep the admin interface private, restrict outbound traffic to the required Google hosts and use encrypted links across hosts. Exclude bodies, headers and media URLs from logs.

For an **owner** container, run OAuth on the host first. This separate stdio example runs as the current unprivileged user. Mount the entire export directory read-only so atomic token replacement remains visible. Keep `client.json` and `authorized.json` outside the image and all mounts.

```sh
mkdir -p "$PRIVATE_DIR/state"
docker build -t local/youtube-mcp:dev .
docker run --rm -i --read-only --cap-drop ALL --user "$(id -u):$(id -g)" \
  --mount "type=bind,src=$PRIVATE_DIR/export,dst=/run/yt-access,readonly" \
  --mount "type=bind,src=$PRIVATE_DIR/state,dst=/state" \
  -e YT_CHANNEL_ID -e YT_ACCESS_TOKEN_FILE=/run/yt-access/access \
  local/youtube-mcp:dev --mode owner
```

Use the `docker run` command as your MCP client's stdio launch command with the variables resolved. For direct local HTTP outside Docker use `--http`, set `MCP_BEARER_FILE` and keep loopback binding. The service accepts localhost, 127.0.0.1 and youtube-mcp as server host names. Browser origins are rejected.

## Troubleshooting

| Symptom | What to check |
|---|---|
| Server appears idle | Stdio waits for a client. Start with the [offline check](#first-mcp-call). Compose exposes no host port. |
| Public lookup fails or Google returns 403 | Check the selected project, Data API activation, key restrictions, server egress IP and [quota](https://console.cloud.google.com/iam-admin/quotas). Allow a few minutes for configuration changes. |
| Google shows access denied | Check the consent audience, test user and requested scopes. Review any organization or verification restrictions. |
| Login fails or the browser never returns | Verify the downloaded client is a Desktop app, the folder is absolute with mode 0700 and client.json is readable. Run login on the browser's machine. The callback uses a temporary port on 127.0.0.1. |
| Channel denied or OAuth channel mismatch | Select the correct channel, including the intended Brand Account. Check the UC ID and repeat login in its own folder. |
| Google returns 401 or refresh fails | Refresh the grant with the original role. If expired or revoked, repeat login. Check that the export directory is mounted and the token file is readable. |
| MCP returns 401 or 403 before a tool runs | Check the gateway's backend bearer and the absence of a browser Origin header. The bearer must be at least 32 ASCII characters. |
| Container cannot read a secret | Check UID 10001 access to the mounted files. Recreate the container after rotating a single-file secret. Never print tokens while debugging. |
| Empty report or no reach job | Check the date window and enabled APIs. A missing sample is distinct from zero. Job creation requires explicit approval. |

## Development checks

Use Python 3.12 or 3.13, uv and Docker with Compose. The integration checks use a POSIX shell, GNU tar and OpenSSL. Run in the repository root.

```sh
uv sync --frozen --group operator
uv run --frozen --group operator pytest -q
uv run --frozen --group operator ruff check .
docker compose config --quiet
docker build -t local/youtube-mcp:dev .
sh tests/gateway.sh
sh tests/gateway.sh writer
```

The gateway scripts start temporary containers on an internal network with no published ports. They remove the containers and test network on exit. The writer probe checks approval mismatch, a synthetic private upload, replays, quota accounting and receipt lookup. The test gateway configuration has **no client authentication** and belongs only in the isolated harness.

## Operations and data

See [approved operations](ACTIONS.md) for the complete write contract. The application owns editorial decisions, local schedules, episode association, review, approvals and deletion of local files. Comment pinning is manual in YouTube Studio.

YT_STATE holds a local SQLite database. Preserve it across restarts. Keep one authoritative ledger per writer. Never start an empty second writer or restore stale operation history. The ledger retains attempted daily quota counts and operation receipts, including IDs and fingerprints. Store it privately and reconcile issued approvals before retiring records. For project-wide limits shared across services assign conservative sublimits or use an external shared budget. Local counts exclude other clients, operator logins, Analytics, Reporting and suggestions.

Search and upload are separate daily call buckets. Other Data API methods use estimated units. Override YT_LIMIT_SEARCH, YT_LIMIT_UPLOAD and YT_LIMIT_DATA to match the project's [actual quota](https://developers.google.com/youtube/v3/determine_quota_cost). A failed attempt may consume the local reservation. Public reads use a bounded in-memory cache for 120 seconds. Private reads bypass it. Scope data retention, refresh, deletion on revocation and downstream copies according to the [YouTube API policies](https://developers.google.com/youtube/terms/developer-policies). No telemetry service or public endpoint is required.

Before any release review licensing, dependencies, image layers, credentials, gateway authorization and a live end-to-end test with an isolated channel.

## License

Licensed under the [Apache License, Version 2.0](LICENSE). Use of YouTube APIs and third-party media remains subject to the applicable terms and rights.
