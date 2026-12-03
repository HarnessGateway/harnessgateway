#!/bin/sh
# Installs the platform as SPEC.md section 14.2 says: from the image alone, with four commands, into the folder
# HG_E2E_DIR. Leaves the first API key there, as `key`. Run by tests/e2e/run.sh, which removes the installation.
set -eu
image=${HG_E2E_IMAGE:?} port=${HG_E2E_PORT:?}
cd "${HG_E2E_DIR:?}"
fail() { echo "FAIL  $*" >&2; exit 1; }
pass() { echo "PASS  $*"; }

docker run --rm "$image" harnessgateway compose > compose.yaml
docker run --rm "$image" harnessgateway secrets > .env
grep -q "image: \${HG_IMAGE:-$image}" compose.yaml || fail "the Compose file does not name the image it came from"
! grep -q "build:" compose.yaml || fail "the Compose file builds something"
pass "the image prints the Compose file it is run with, which names it and builds nothing"
[ "$(wc -l < .env | tr -d ' ')" = 6 ] && grep -q "^HG_SECRET_KEY=.\{40,\}" .env || fail "the secrets are not a new installation's .env"
pass "the image prints a new installation's secrets"
# A namespace and a port of its own, so that it runs beside whatever else this host has.
sed -i.bak -e "s/^HG_NAMESPACE=.*/HG_NAMESPACE=${HG_E2E_NAMESPACE:?}/" -e "s/^HG_PORT=.*/HG_PORT=$port/" .env && rm .env.bak

# Sandboxes are isolated by gVisor, and a host without it runs none until someone says that is meant.
if ! docker info --format '{{json .Runtimes}}' | grep -q runsc; then
  docker compose up --detach --quiet-pull db runner > up.log 2>&1 || true
  for _ in $(seq 30); do docker compose logs runner 2>/dev/null | grep -q "no runsc runtime (gVisor)" && break; sleep 1; done
  docker compose logs runner 2>/dev/null | grep -q "set HG_RUNTIME=runc to run sandboxes on this host's kernel" || fail "a host without gVisor did not say what to do: $(docker compose logs --tail 5 runner 2>&1)"
  pass "on a host without gVisor the runner starts no sandbox, and says what to install or to set"
  docker compose down >/dev/null 2>&1
  echo "HG_RUNTIME=runc" >> .env                        # this host's: it is said, and the platform says so at every start
fi

docker compose up --detach --wait --quiet-pull > up.log 2>&1 || { tail -5 up.log >&2; fail "the installation did not become ready"; }
curl -fsS "http://127.0.0.1:$port/readyz" | grep -q '"ready"' || fail "it is up and says it is not ready"
pass "docker compose up --wait returns when the platform can work"

said=$(docker compose exec -T api harnessgateway init </dev/null)
key=$(printf '%s\n' "$said" | awk 'END {print $NF}')
case "$key" in hg_*) ;; *) fail "init did not print a key: $said" ;; esac
printf '%s' "$key" > key
pass "init gives the defaults and prints the first API key"
docker compose exec -T api harnessgateway init </dev/null | grep -q "Already set up" || fail "a second init made a second key"
other=$(docker compose exec -T api harnessgateway init --new-key </dev/null | awk 'END {print $NF}')
[ "$other" != "$key" ] && case "$other" in hg_*) ;; *) fail "init --new-key made no key" ;; esac
pass "a second init makes no second key, and --new-key is the way back in"
! docker compose logs api runner 2>/dev/null | grep -q "$key" || fail "the first key is in a log"
pass "the key is in no log"

# Each part holds what its work needs, and the API, which callers reach, holds nothing a sandbox needs.
docker compose exec -T api sh -c '[ ! -e /var/run/docker.sock ] && [ ! -e /data/folders ] && [ -z "$HG_PROXY_KEY" ] && ! touch /probe 2>/dev/null && ! docker ps >/dev/null 2>&1' \
  || fail "the API holds a socket, a sandbox's folders, the proxy's key, or a root it can write"
docker compose exec -T runner sh -c '[ -S /var/run/docker.sock ] && [ -d /data/folders ] && [ -n "$HG_PROXY_KEY" ]' || fail "the runner lacks what it runs sandboxes with"
docker compose exec -T proxy sh -c '[ "$(id -u)" = 10000 ] && [ -z "${HG_SECRET_KEY:-}" ] && [ -z "${HG_DATABASE_URL:-}" ] && ! touch /probe 2>/dev/null' \
  || fail "the proxy is root, or holds the sealing key or the database's address"
pass "the API has no socket, no folder of a sandbox's, and no proxy key; the runner alone has them; the proxy has neither database nor sealing key"

about=$(curl -fsS -H "Authorization: Bearer $key" "http://127.0.0.1:$port/v1/platform")
printf '%s' "$about" | grep -q '"extensions": *\[\]' || fail "the core's image loaded an extension: $about"
printf '%s' "$about" | grep -q "\"version\": *\"$(docker run --rm "$image" harnessgateway --version)\"" || fail "the platform is not the image's version: $about"
pass "the installation is the core, at the image's version, with no extension"
shipped=$(curl -fsS -H "Authorization: Bearer $key" "http://127.0.0.1:$port/v1/environments/default")
printf '%s' "$shipped" | grep -q '"harness-package-builder"' || fail "the default environment was not given: $shipped"
pass "a new installation starts with the default environment and the packages that ship"
