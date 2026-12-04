# HarnessGateway

**Agent infrastructure: any agent harness, run in a sandbox, behind the OpenAI Responses API.**

An agent harness is a command-line program someone already built: Claude Code, Codex, a shell script, or the
81-line harness you wrote last week. HarnessGateway does not rebuild it and does not wrap it in a driver. You bring
it as a **package** of two programs, `install` and `run`, and the platform supplies everything around it: the
sandbox, the session's state, the secrets, the network, and the API.

```python
from openai import OpenAI

client = OpenAI(base_url="http://127.0.0.1:8000/v1", api_key="hg_…")
first = client.responses.create(model="default/shell/none/none", input="echo hello > notes.txt")
again = client.responses.create(model="default/shell/none/none", input="cat notes.txt",
                                previous_response_id=first.id)
```

Any client that speaks the Responses API already speaks to any agent. Changing the agent, the model, or where it
runs is a change to one string.

## How it works

The API is the unmodified OpenAI Responses API. The one thing HarnessGateway adds is the meaning of `model`:

```
environment / harness / provider / model
```

| Resource | What it is |
|---|---|
| **Provider** | Where models are served: the API shapes it speaks, each at a base URL, and a key. |
| **Environment** | Where a turn runs: an image, limits, what the sandbox may reach, variables, secrets, a startup script, and the harnesses it carries. |
| **Harness** | The agent itself: a package you own, of `install` and `run`. |

| Unit of work | What it is |
|---|---|
| **Turn** | One request and its response, run in a fresh sandbox. |
| **Session** | A chain of turns over the same two folders: the agent's memory (`/mind`) and the files it works on (`/work`). Any harness can continue a session another one started. |

A session carries state and never authority. A secret never enters a sandbox: the sandbox holds a placeholder, and
the egress proxy puts the real value into requests to the host it is bound to, over TLS, and nowhere else.

## Quickstart

You need Docker with Compose v2. Sandboxes are isolated with [gVisor](https://gvisor.dev/docs/user_guide/install/);
on a host without it, add `HG_RUNTIME=runc` to `.env` to say that sandboxes may share the host's kernel (for
development, and for code you trust).

```sh
mkdir harnessgateway && cd harnessgateway
docker run --rm ghcr.io/harnessgateway/harnessgateway:1.0.0 harnessgateway compose > compose.yaml
docker run --rm ghcr.io/harnessgateway/harnessgateway:1.0.0 harnessgateway secrets > .env
docker compose up --detach --wait
```

Open <http://127.0.0.1:8000>. The first visit sets the installation up: you choose a name and a password, and you
are its admin. Then:

1. **Chat** works at once: pick the `shell` harness, which ships and calls no model, and type `echo hello`.
2. **Providers**: add one (a name, an API shape and base URL, and a key) to use a harness that calls a model.
3. **API keys**: make a key for a program, and call the API as above.

## What ships

- **The API**: Responses (create, stream, background, retrieve, cancel, delete, input items), Files, and Containers
  (a session's work, read as OpenAI's Containers API reads it).
- **The console**, at `/console`: chat with files and previews, providers, environments, harnesses (edited in
  place), sessions, usage, and API keys. It is a client of the public API and nothing more, and it works on a phone.
- **Two packages**: `shell`, the contract at its smallest, and `harness-package-builder`, an agent that researches
  an agent CLI and writes its package for you.
- **Usage**, captured raw and never priced: processors and memory reserved and used, network bytes in and out, and
  storage, for every sandbox.

## Documentation

| If you are… | Read |
|---|---|
| Building on the API | [docs/api.md](docs/api.md): the model line, every route, API keys and their scopes |
| Writing a harness package | [docs/packages.md](docs/packages.md): the contract, and `harnessgateway check` |
| Running an installation | [docs/operating.md](docs/operating.md): settings, updating, backups, and what each process holds |
| Extending the platform | [docs/extending.md](docs/extending.md): the seams an edition is built on |
| Contributing | [CONTRIBUTING.md](CONTRIBUTING.md) and [SECURITY.md](SECURITY.md) |

## Editions

The core is the whole platform, for one person. Editions change the audience, not the platform, and each is an
extension loaded through the core's seams:

| Edition | Serves | Adds |
|---|---|---|
| **Community** (this repository, Apache-2.0) | One builder | Everything above |
| **Enterprise** (commercial, self-hosted) | One organization | Many users, single sign-on and provisioning, service accounts, roles, an audit log, organization network rules, Kubernetes, object storage, and a key service |

## Why packages, not drivers

A harness package is an asset its builder owns: plain files, addressed by their content, exported and imported as
one archive, and run unchanged on every edition. The server holds no code for any particular agent, so there is no
driver to wait for when an agent CLI ships a new version: you change your package. The contract a package is written
to is small, versioned, and published in [docs/packages.md](docs/packages.md), and `harnessgateway check` holds any
package to it on your own machine.

## Licence

Apache-2.0. See [LICENSE](LICENSE).
