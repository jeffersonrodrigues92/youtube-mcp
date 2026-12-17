#!/bin/sh
# Run from the repository root after building local/youtube-mcp:dev.
set -eu
name="yt-test-$$"
image=local/youtube-mcp:dev
export MCP_TEST_TOKEN="$(openssl rand -hex 32)"
docker network create --internal "$name" >/dev/null
cleanup() {
  docker rm -f "$name-api" "$name-gw" >/dev/null 2>&1 || true
  docker network rm "$name" >/dev/null
}
trap cleanup EXIT
export TEST_MODE="${1:-public}"
export TEST_FIXTURE="$(cat tests/synthetic.py)"
docker create -e TEST_FIXTURE -e TEST_MODE --name "$name-api" --network "$name" --network-alias youtube-mcp --read-only --tmpfs /tmp --cap-drop ALL -e NO_PROXY="*" -e no_proxy="*" -e MCP_TEST_TOKEN -e MCP_BEARER_FILE=/tmp/bearer -e YT_STATE=/tmp/state --entrypoint sh "$image" -c 'umask 077; echo "$MCP_TEST_TOKEN" >/tmp/bearer; if test "$TEST_MODE" = writer; then exec .venv/bin/python -c "$TEST_FIXTURE"; fi; exec .venv/bin/python -m youtube_mcp --http --host 0.0.0.0' >/dev/null
docker start "$name-api" >/dev/null
docker create --name "$name-gw" --network "$name" --network-alias gateway -e NO_PROXY="*" -e no_proxy="*" -e MCP_TEST_TOKEN ghcr.io/agentgateway/agentgateway:v1.8.1 -f /tmp/gateway.yaml >/dev/null
tar --mode=0644 -cf - -C tests gateway.yaml | docker cp - "$name-gw:/tmp/"
docker start "$name-gw" >/dev/null
sleep 3
docker exec -i "$name-api" .venv/bin/python - <tests/probe.py || { docker logs "$name-api"; docker logs "$name-gw" | tail -10; exit 1; }
