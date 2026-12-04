#!/bin/sh
# Extensions as a chain, in a real browser: the checkout's server, run with the sample edition and a second
# extension after it (tests/integration/edition.py, second.py), a stand-in sandbox, and a database the tests may
# empty (HG_TEST_DATABASE_URL). Then tests/e2e/chain.cjs opens its console. The core's image carries no extension,
# so this is where the console's side of the chain is shown.
set -eu
cd "$(dirname "$0")/../.."
[ -n "${HG_TEST_DATABASE_URL:-}" ] || { echo "FAIL  HG_TEST_DATABASE_URL is not set: this check needs a database it may empty" >&2; exit 1; }
port=${HG_CHAIN_PORT:-8791}
data=$(mktemp -d)
export PYTHONPATH=. HG_DATABASE_URL="$HG_TEST_DATABASE_URL" HG_PROXY_KEY=chain HG_DATA="$data" HG_PORT="$port" HG_INTERNAL_PORT=$((port + 1)) \
  HG_SECRET_KEY="$(uv run harnessgateway secrets | sed -n 's/^HG_SECRET_KEY=//p')" \
  HG_EXTENSIONS=tests.integration.edition:Edition,tests.integration.second:Second HG_DRIVER=sample HG_BLOBS=memory://chain
uv run python - <<'EMPTY'
import asyncio
import os

from harnessgateway.testing import emptied


async def main() -> None:
    await (await emptied(os.environ["HG_DATABASE_URL"])).close()

asyncio.run(main())
EMPTY
uv run harnessgateway runner > "$data/runner.log" 2>&1 &
runner=$!
HG_PROXY_KEY= uv run harnessgateway api > "$data/api.log" 2>&1 &           # the API is given no proxy key
server=$!
stopped() { code=$?; kill "$server" "$runner" 2>/dev/null || true; wait "$server" "$runner" 2>/dev/null || true; [ "$code" = 0 ] || tail -30 "$data/api.log" "$data/runner.log"; rm -rf "$data"; exit "$code"; }
trap stopped EXIT INT TERM
for _ in $(seq 60); do curl -fsS -o /dev/null "http://127.0.0.1:$port/readyz" 2>/dev/null && break; sleep 0.5; done
field() { python3 -c "import json, sys; print(json.load(sys.stdin)['$1'])"; }      # set up as its first visitor would, then a key
token=$(curl -fsS -X POST -H "Content-Type: application/json" "http://127.0.0.1:$port/v1/setup" -d '{"name": "admin", "password": "a-chain-of-extensions"}' | field token)
key=$(curl -fsS -X POST -H "Authorization: Bearer $token" -H "Content-Type: application/json" "http://127.0.0.1:$port/v1/keys" -d '{"name": "chain"}' | field key)
HG_URL="http://127.0.0.1:$port" HG_KEY="$key" node tests/e2e/chain.cjs
