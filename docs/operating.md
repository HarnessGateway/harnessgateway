# Running an installation

For whoever installs HarnessGateway and keeps it running.

## What runs

One Compose project of four containers. Each is given what its work needs, and nothing else.

| Container | Does | Holds |
|---|---|---|
| `api` | Serves the public API and the console | The database address and the blob store. No Docker socket, no folder a sandbox is given, and no key that opens a turn's secret |
| `runner` | Runs turns, installs, and housekeeping; answers the egress proxy | The Docker socket, the data volume, and the key that opens secrets. It faces nothing outside |
| `proxy` | The egress proxy: the only thing a sandbox can connect to | Its own key. No database address and no sealing key |
| `db` | PostgreSQL | The `db` volume |

Each sandbox is a sibling container with a network of its own, whose only other member is the proxy. Two sandboxes
are never on one network.

## Install, and update

```sh
docker run --rm ghcr.io/harnessgateway/harnessgateway:1.0.0 harnessgateway compose > compose.yaml
docker run --rm ghcr.io/harnessgateway/harnessgateway:1.0.0 harnessgateway secrets > .env     # once: keep this file
docker compose up --detach --wait
```

To update within a major version, print the new version's `compose.yaml` over the old one and run `up` again. The
`.env` file stays. A major version is installed fresh.

`.env` holds the installation's three secrets (`HG_SECRET_KEY`, `HG_PROXY_KEY`, `HG_DB_PASSWORD`). Keep a copy:
without `HG_SECRET_KEY` and `HG_PROXY_KEY`, no stored secret opens.

## Settings (`.env`)

| Setting | Default | What it is |
|---|---|---|
| `HG_PORT` | `8000` | The host port the API and the console are served on |
| `HG_BIND` | `127.0.0.1` | The host address it is bound to. `0.0.0.0` serves your network: put TLS in front of it |
| `HG_NAMESPACE` | `hg` | Names everything the installation makes on its host, so two can share one |
| `HG_RUNTIME` | `runsc` | `runsc` is gVisor, which isolates a sandbox from the host's kernel. `runc` does not, and must be said |
| `HG_MAX_TURNS` | `8` | Turns one runner runs at once |
| `HG_IDLE_S` | `3600` | How long a session's folders stay warm after its last turn; its snapshot holds everything |
| `HG_PRIVATE_HOSTS` | | Hosts on private addresses a sandbox may reach: a model server on your network, say |
| `HG_SANDBOX_SUBNET` | `198.18.0.0/16` | What each sandbox's own network is cut from |
| `HG_CONSOLE` | `on` | `off` serves the API alone |
| `HG_LOG_LEVEL` | `info` | |

## Isolation

With gVisor installed on the host, every sandbox runs under it. Without it the runner starts no sandbox and says
what to do: install gVisor, or set `HG_RUNTIME=runc`. With `runc`, sandboxes share the host's kernel, and the
platform says so at every start and in the console's footer (`isolation none`). Use it for development and for code
you trust.

## The first user, and a lost password

The first visit to the console sets the installation up: whoever opens it chooses a name and a password, and is
its admin. Set it up before you expose it to a network.

```sh
docker compose exec api harnessgateway password <name>      # prints a new password, once; every sign-in of theirs ends
```

## Backups

Everything is in two volumes: `<namespace>-db` (PostgreSQL) and `<namespace>-data` (sessions' snapshots, packages,
and uploads). Back up both, together with `.env`. A session's live folders are rebuilt from its snapshot.

## Health

`GET /healthz` says the API is up. `GET /readyz` says it can take a request: it reaches its database, and a runner
has started. `docker compose logs api runner proxy` is where each says what it is doing.

## Usage

The console's **Usage** page and `GET /v1/usage` show what the installation's sandboxes reserved and used, the
bytes through the egress proxy, and what is kept. It is raw, and never a price.
