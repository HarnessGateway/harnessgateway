#!/bin/sh
# Installs the platform as its README says: from the image alone, with three commands, into the folder HG_E2E_DIR,
# and sets it up as its first visitor would. Leaves there the admin's name and password (`name`, `password`) and an
# API key of theirs (`key`). Run by tests/e2e/run.sh, which removes the installation.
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

# A new installation is set up once, by whoever opens it first: they choose a name and a password, and are its admin.
url="http://127.0.0.1:$port"
json() { python3 -c "import json, sys; print(json.load(sys.stdin)$1)"; }
post() { curl -sS -X POST -H "Content-Type: application/json" "$@"; }
[ "$(curl -fsS "$url/v1/setup" | json '["needed"]')" = True ] || fail "a new installation does not say it has to be set up"
password=$(python3 -c "import secrets; print(secrets.token_urlsafe(12))")
login=$(post "$url/v1/setup" -d "{\"name\": \"admin\", \"password\": \"$password\"}")
token=$(printf '%s' "$login" | json '["token"]')
case "$token" in hgu_*) ;; *) fail "setting up did not sign the first user in: $login" ;; esac
[ "$(printf '%s' "$login" | json '["identity"]["role"]')" = admin ] || fail "the first user is not the admin: $login"
[ "$(curl -fsS "$url/v1/setup" | json '["needed"]')" = False ] || fail "it still says it has to be set up"
again=$(post -o /dev/null -w '%{http_code}' "$url/v1/setup" -d '{"name": "second", "password": "another-password"}')
[ "$again" = 409 ] || fail "it was set up a second time: $again"
pass "the first visit sets the installation up, once: its first user chooses a name and a password, and is its admin"
wrong=$(post -o /dev/null -w '%{http_code}' "$url/v1/login" -d '{"name": "admin", "password": "not the password"}')
[ "$wrong" = 401 ] || fail "a wrong password was not refused: $wrong"
key=$(post -H "Authorization: Bearer $token" "$url/v1/keys" -d '{"name": "end to end"}' | json '["key"]')
case "$key" in hg_*) ;; *) fail "the admin could not make an API key" ;; esac
printf '%s' "$key" > key
pass "the admin signs in with them, and makes an API key for a program"
# A lost password is reset on the host: a new one is printed once, and every sign-in of theirs ends.
password=$(docker compose exec -T api harnessgateway password admin </dev/null | awk 'END {print $NF}')
[ "$(curl -sS -o /dev/null -w '%{http_code}' -H "Authorization: Bearer $token" "$url/v1/me")" = 401 ] || fail "a sign-in outlived its password"
token=$(post "$url/v1/login" -d "{\"name\": \"admin\", \"password\": \"$password\"}" | json '["token"]')
case "$token" in hgu_*) ;; *) fail "the password printed on the host does not sign in" ;; esac
printf 'admin' > name; printf '%s' "$password" > password
pass "a lost password is reset on the host: the new one signs in, and the sign-ins before it have ended"
! docker compose logs api runner proxy 2>/dev/null | grep -q -e "$key" -e "$password" -e "$token" || fail "a key, a password, or a sign-in's token is in a log"
pass "no key, password, or sign-in token is in any log"

# Each part holds what its work needs, and the API, which callers reach, holds nothing a sandbox needs.
docker compose exec -T api sh -c '[ ! -e /var/run/docker.sock ] && [ ! -e /data/folders ] && [ -z "$HG_PROXY_KEY" ] && ! touch /probe 2>/dev/null && ! docker ps >/dev/null 2>&1' \
  || fail "the API holds a socket, a sandbox's folders, the proxy's key, or a root it can write"
docker compose exec -T runner sh -c '[ -S /var/run/docker.sock ] && [ -d /data/folders ] && [ -n "$HG_PROXY_KEY" ]' || fail "the runner lacks what it runs sandboxes with"
docker compose exec -T proxy sh -c '[ "$(id -u)" = 10000 ] && [ -z "${HG_SECRET_KEY:-}" ] && [ -z "${HG_DATABASE_URL:-}" ] && ! touch /probe 2>/dev/null' \
  || fail "the proxy is root, or holds the sealing key or the database's address"
pass "the API has no socket, no folder of a sandbox's, and no proxy key; the runner alone has them; the proxy has neither database nor sealing key"

about=$(curl -fsS -H "Authorization: Bearer $key" "$url/v1/me")
printf '%s' "$about" | grep -q '"extensions": *\[\]' || fail "the core's image loaded an extension: $about"
printf '%s' "$about" | grep -q "\"version\": *\"$(docker run --rm "$image" harnessgateway --version)\"" || fail "the platform is not the image's version: $about"
pass "the installation is the core, at the image's version, with no extension"
shipped=$(curl -fsS -H "Authorization: Bearer $key" "http://127.0.0.1:$port/v1/environments/default")
printf '%s' "$shipped" | grep -q '"harness-package-builder"' || fail "the default environment was not given: $shipped"
pass "a new installation starts with the default environment and the packages that ship"
