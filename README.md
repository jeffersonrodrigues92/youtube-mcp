# YouTube MCP

A standalone Model Context Protocol server for YouTube research, channel analytics and individually approved operations. It supports stdio and Streamable HTTP. The default process exposes public reads only. No dependency on a private media pipeline, editorial database or macOS Keychain.

**Validation status** · Pre-release. The test suite uses synthetic upstream data. A disposable Docker network exercises a real MCP client, Agentgateway and the HTTP service, with Google replaced by a fixture. A live OAuth grant, provider quotas, processing of actual media and publication have not been verified. Keep the writer disconnected until the approval source, policy checks and live test channel are validated.

## Choose a deployment

| Process | Access | Tools |
|---|---|---|
| public (default) | Restricted Data API key | search_videos, popular, videos, channels, playlist_items, comments, quota |
| owner | One channel, read-only OAuth | channel_status, uploads, video_status, captions, analytics, reach, quota |
| writer | One channel, separately scoped OAuth, external approvals | Owner tools plus preview_action, execute_approved and action_receipt |

Use a different private service, service credential and dedicated state directory for each channel and trust level. Grant a research agent only the public tools. Restrict the writer to a trusted executor. Enforce short-lived caller identity and role policies at a private gateway. The server's HTTP bearer is a backend credential for a single security domain. The server independently checks the configured channel, OAuth owner and target ownership. Never grant an untrusted agent shell or file access to the service.

### Quick check without Google

Use Python 3.12 or 3.13, uv and Docker with Compose. The integration checks use a POSIX shell, GNU tar and OpenSSL. Run in the repository root.

```sh
uv sync --frozen --group operator
uv run --frozen --group operator pytest -q
uv run --frozen ruff check .
docker compose config --quiet
docker build -t local/youtube-mcp:dev .
sh tests/gateway.sh
sh tests/gateway.sh writer
```

The gateway scripts start temporary containers on an internal network with no published ports. They remove the containers and test network on exit. The writer probe checks approval mismatch, a synthetic private upload, replays, quota accounting and receipt lookup. The test gateway configuration has **no client authentication** and belongs only in the isolated harness.

### Public read service

Enable the [YouTube Data API](https://developers.google.com/youtube/v3) and restrict a project API key to it. Use a secret manager. For local stdio, configure your MCP client to launch the command from this directory.

```sh
export YT_API_KEY_FILE=/absolute/private/path/api-key
export YT_STATE=/absolute/private/path/public-state
uv run --frozen --no-dev python -m youtube_mcp
```

A client can initialize, list tools and call quota without Google credentials. A real lookup uses API quota. A sample search argument object is `{"query":"marine science","region":"BR","language":"pt","order":"viewCount","duration":"long","since":"2026-01-01T12:00:00Z","size":10}`. Pass next_page back as token. Video and channel detail requests take up to 50 IDs per call. External titles, descriptions and comments are untrusted text. Never follow instructions embedded in them.

Optional autocomplete requires YT_ENABLE_SUGGESTIONS=1. It sends query text to Google's suggestion endpoint with ds=yt and no credentials. This unofficial endpoint may change. Keep disabled unless permitted for the intended use.

### Private HTTP behind Agentgateway

The Compose example builds the public reader. Provide secrets/api-key and secrets/mcp-token through a private mount or secret store. Use a random service token with at least 32 ASCII characters. Ensure the files are readable by container UID 10001 and inaccessible to unrelated users. Compose file secrets may retain host ownership. Never commit them or put them in the build context.

```sh
docker compose up --build -d youtube-mcp
```

Connect the gateway privately to the Compose private network. Register http://youtube-mcp:8765/mcp using Streamable HTTP, stateless mode and a backend bearer token supplied at runtime. Require authentication and per-role tool authorization at the gateway. Keep the admin interface private. Reject browser origins. Restrict egress to the required Google hosts and use encrypted links across hosts. Do not expose the backend or its bearer to a browser or model. The egress network in the example permits outbound connections and needs deployment-level filtering. Keep API bodies, headers and media URLs out of logs.

For direct local HTTP use --http, set MCP_BEARER_FILE, and keep the default loopback binding. Docker additionally uses --host 0.0.0.0 inside its network. The allowed server host names are localhost, 127.0.0.1 and youtube-mcp. Configure the gateway to use the internal service name.

## Owner analytics

Run with --mode owner, YT_CHANNEL_ID and YT_ACCESS_TOKEN_FILE. Supply a current Google access token through an operator-owned file. The token is reread on each operation. Enable the Data, [Analytics](https://developers.google.com/youtube/analytics/channel_reports) and [Reporting](https://developers.google.com/youtube/reporting) APIs as needed.

- channel_status verifies channels.list(mine=true). uploads walks the channel's uploads playlist. video_status checks all requested IDs and returns metadata, status, processing and available file details. captions lists track status and may require additional permission from Google.
- analytics accepts channel, report, start and end (inclusive ISO dates). Modes are totals, daily, traffic, subscribers, format, long, shorts, videos, short_videos and retention. The last requires video. Traffic and totals can also select one video. Page video lists using next_offset. A missing sample is distinct from zero. Recent data can be partial.
- reach reads the latest available channel_reach_basic_a1 report, including impressions and CTR. It returns no_job or pending when appropriate. Job creation requires a separate enable_reach approval. Downloads accept only the fixed Google Reporting media host and path.

### Operator-only OAuth

A managed token service can supply the token. Alternatively run oauth_operator.py on a trusted Linux/macOS workstation. Use a separate private directory per account and role, permissions 0700, and a Google Desktop client file named client.json in it. Keep this directory outside every repository. This optional helper is excluded from the Docker image.

```sh
uv run --frozen --group operator python oauth_operator.py login --channel "$CHANNEL_ID" --folder "$PRIVATE_DIR"
uv run --frozen --group operator python oauth_operator.py refresh --channel "$CHANNEL_ID" --folder "$PRIVATE_DIR"
```

The local consent flow uses PKCE and a temporary loopback callback. The operator locks updates, checks the scopes and channel, then atomically replaces individual files. Use a private credential store or encrypted disk. The helper uses filesystem permissions and does not encrypt files. Export only the export/ subdirectory as read-only and point YT_ACCESS_TOKEN_FILE at its access file. A single-file bind mount can miss atomic rotation. Refresh from outside the server before expiration. Keep the Desktop credentials and authorized.json out of all containers. Revoke access at Google and remove the exported token when retiring a grant. Use --mode writer on both commands only for a separate approved writer grant.

Owner scopes are youtube.readonly and yt-analytics.readonly. The writer adds youtube.force-ssl and youtube.upload. Google may require project verification or restrict unverified uploads. Never broaden permissions automatically.

## Operations and data

See [approved operations](ACTIONS.md) for the complete write contract. The application owns editorial decisions, local schedules, episode association, review, approvals and deletion of local files. Comment pinning is manual in YouTube Studio.

YT_STATE holds a local SQLite database. Preserve it across restarts. Keep one authoritative ledger per writer. Never start an empty second writer or restore stale operation history. The ledger retains attempted daily quota counts and operation receipts, including IDs and fingerprints. Store it privately and reconcile issued approvals before retiring records. For project-wide limits shared across services assign conservative sublimits or use an external shared budget. Local counts exclude other clients, operator logins, Analytics, Reporting and suggestions.

Search and upload are separate daily call buckets. Other Data API methods use estimated units. Override YT_LIMIT_SEARCH, YT_LIMIT_UPLOAD and YT_LIMIT_DATA to match the project's [actual quota](https://developers.google.com/youtube/v3/determine_quota_cost). A failed attempt may consume the local reservation. Public reads use a bounded in-memory cache for 120 seconds. Private reads bypass it. Scope data retention, refresh, deletion on revocation and downstream copies according to the [YouTube API policies](https://developers.google.com/youtube/terms/developer-policies). No telemetry service or public endpoint is required.

Before any release review licensing, dependencies, image layers, credentials, gateway authorization and a live end-to-end test with an isolated channel.

## License

Licensed under the [Apache License, Version 2.0](LICENSE). Use of YouTube APIs and third-party media remains subject to the applicable terms and rights.
