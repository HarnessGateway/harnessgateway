# Architecture

## One sentence

A Responses request becomes a **turn**; a turn runs one **harness package** in one **sandbox**; what the harness
prints becomes the response.

## One rule

A session carries state, and never authority. Its two folders go wherever it goes, to any environment, harness,
provider, or model. Everything a turn may do is granted to that turn alone, by name, and ends with it. So nothing
is trusted for where it is, nothing is allowed unless it is named, and each part holds only what its work needs:
the last section says what that makes of each boundary.

## The four contracts

Everything else may change. These are what users, packages and editions are written against.

1. **The wire format** is the OpenAI Responses API, unmodified. A request is validated against the OpenAI SDK's own
   description of one, every event a harness prints against the SDK's model of that event, and every response
   against the SDK's response type. The only field with a meaning of the platform's own is `model`.
2. **The three definitions** (providers, environments, harnesses) share one shape: a name, a definition, and
   secrets sealed beside it. They have one set of verbs.
3. **The harness package** is two programs, `install` and `run`
   ([the example package](../packages/harness-package-builder/example/README.md)). The
   platform knows no agent CLI: everything about one is in its package. A package declares nothing: what a turn
   may reach and hold is its environment's to say.
4. **The sandbox** is what a package finds inside it: `/mind`, `/work`, `/turn`, `/harness`, the variables, the
   proxy. It has a version, which the platform reports.

## A turn, start to finish

```
the API ── POST /v1/responses ──▶ validate ──▶ may the caller use each part of the line, by name? ──▶ a row in
                                                  `turns`, status queued      (announced on a channel)
                                                                      │
   the runner claims it with a row lock ◀─────────────────────────────┘
        │
        ├─ install     the harness's package for the environment's image, once ever, in a sandbox of its own
        ├─ restore     the session's two folders from its last snapshot, unless they already hold it
        ├─ inputs      request.json, previous.json, handover.txt, uploaded files, the startup script
        ├─ grant       what this one sandbox may reach, the secrets that may be sent for it, sealed until it ends
        ├─ sandbox     one hardened container on a network of its own; each line it prints is checked and counted
        ├─ save        the two folders as a snapshot: only chunks not already kept are written (unless store is false)
        └─ conclude    the response, once; the event that ends its stream; the grant is gone
```

Whoever is waiting on the request (blocking, or on a stream) is following the turn's events in the database. The
process that answers never runs the turn: the API takes requests and holds nothing a sandbox needs, and the runner
runs sandboxes and takes no request.

## Why each part is where it is

| Part | What it does | Why it is separate |
|---|---|---|
| `domain/` | Every rule, as pure functions and data | A rule that touches nothing can be tested exhaustively and read alone |
| `store/` | PostgreSQL and blobs | One module per group of tables: a table has one owner |
| `driver/` | Folders in and out, and running a sandbox | The only code that knows the infrastructure. Docker here; a cluster elsewhere |
| `runner/` | The order of a turn's steps, and a sandbox under its limits | It knows the steps and none of the mechanisms. A process of its own: the only one that can start a sandbox or open a secret, and it faces nothing outside |
| `proxy/` | The sandbox's only way out | A process of its own, with no database and no sealing key: what faces untrusted code holds nothing worth stealing but the secrets of sandboxes running right now |
| `api/` | HTTP in, HTTP out | It validates and delegates; it decides nothing. A process of its own: what faces callers has no socket, no sandbox's folder, and no key that opens a secret |
| `extensions.py` | The seams, and what several extensions together mean at each | So that an edition adds to the core instead of changing it |
| `edition.py`, `testing.py` | Everything of the core an extension imports, and what its tests are written with | So that the rest of the core may move without breaking an edition. Nothing in the core imports them |
| `packages/`, `environments/` (the repository's, beside `src/`) | The packages that ship, and the environment an organization starts with | Given through the same stores as anything an organization adds: the platform still knows no harness |
| `console/` (the repository's, beside `src/`) | The pages people use the platform through | A client of the API, served beside it: it has no route of its own, so the API is whole without it |

Dependencies point one way: `api` and `runner` use `store`, `driver` and `domain`; `store` and `driver` use
`domain`; `domain` uses nothing.

## What ships beside the program

Three of the repository's folders are not the server's code: `console/`, `packages/` and `environments/`. The last
two are on the other side of the contract. They know the platform only by the contract and import nothing of it;
the server reaches all three only through `shipped.py`, to serve the console, to keep the packages that ship at the
running version's, and to give a new organization its environment. Their tests are `tests/shipped/`, which hold
them to the contract. So they can be lifted out to a repository of their own without the server changing: only
where `shipped.py` looks.

The contract itself (how the platform runs a package, the three schemas, an example package, and a session of
requests) is inside one of those packages, `harness-package-builder`: building a package is the one thing done
from it. The packages that ship are the platform's, and every start puts each at the running version's, so the
builder an installation has always holds the contract and the schemas of the platform it runs on.

## One schema

A package has no library of the platform's to import and no line of the platform's to print. Its `run` reads the
caller's Responses request as it was sent, and prints pieces of a Responses response: an output item whole, a
stream event, and last the stream's own last event. `domain/events.py` reads those lines and does the
bookkeeping a response needs (the events' numbers, the items' places and ids, the item that text arriving by
itself is kept in), checking each against the OpenAI SDK's model of it.

"The Responses API" means one pinned version of the OpenAI SDK, named in `pyproject.toml` and reported by
`GET /v1/platform`. `domain/schema.py` writes that version as three JSON Schemas, kept in the builder's package: a
request, a response, and the stream's events, which are OpenAI's own and unchanged. A test fails when the kept files
are not what the pin gives, so a change of the pin shows as a change of them: `harnessgateway schema` writes them.
The server never reads those files: it checks requests and printed lines against the SDK's types themselves.

The platform names no agent CLI: not in its code, not in the console, not in what the builder is told. A test keeps
that so.
What is known about any one CLI is in its package, and how packages are built is what `harness-package-builder`
is told.

## Sessions and storage

A session is a chain of turns on two folders: `/mind` (the agent CLI's own state, which is how it remembers) and
`/work` (what it is asked to work on). After every turn both are saved as a **snapshot**: a manifest of files, each
a list of chunk hashes. A chunk is kept once per organization and counts the snapshots that name it, so a turn that
changed one file costs one file, and a fork costs nothing until it changes something.

A driver keeps a session's folders warm between turns; `sessions.folder_snapshot_id` says which snapshot they hold.
When that is not the one a turn continues from (a fork, an evicted idle session, a save that failed), the driver
restores them first.

The Docker driver keeps every folder as a sub-folder of one data volume, each under its organization, and does the
file work itself. A sandbox is given its own sub-folders with `volume-subpath`, and never the volume. The driver
never passes through a link an agent made: not when it saves, and not when it measures folders a sandbox is
writing to.

## Handover

A session may change harness from one turn to the next, and the platform hands the new one nothing that was said.
It writes the session's handover log into every turn's inputs after the first (`handover.txt`): one entry for each
turn before this one, with its response, the harness that ran it, the model line it ran on, and the note that
harness's own package left of where it stores its mind (`$HG_STATE/memory`, read from the snapshot the turn
continues from). The harness reads what it needs from the mind, which every harness of a session shares.

The log is derived from the turn chain, so it is stored nowhere and follows a fork by itself. Only a package
knows where its harness keeps its record, so only a package says; the words around what it says are in
`domain/handover.py`, the one place, and are the same for every harness.

## Who keeps the conversation

Both of the Responses API's ways work. With `previous_response_id` the server keeps it: the session continues (or
forks, from an earlier response), its folders are restored, and the harness resumes its own memory. Or the caller
keeps it and sends the whole of it in `input`; with `store: false` nothing is held here at all: the turn runs in a
session of its own, no snapshot is taken, and the session is removed once the answer is given.

## Many processes

Three kinds of process, each given what its work needs and nothing else: the API (callers), the runner (turns,
housekeeping, and what the proxy asks), and the proxy (sandboxes). Nothing a turn needs lives in one process's
memory.

- **The queue** is the `turns` table: `FOR UPDATE SKIP LOCKED` claims a turn for one runner.
- **Liveness** is a heartbeat: a turn whose runner has been silent is ended by any other runner, and what is left of
  its sandbox is discarded.
- **The stream** is the `events` table plus `NOTIFY`: any API process can serve any turn's stream from any point,
  and hears every turn on one connection, however many callers follow.
- **Grants** (what a running sandbox may reach) are rows, sealed for the runner, so the proxy can ask any runner.
- **Installs** are held by an advisory lock, so two runners never install the same package for the same image.
- **Housekeeping** is a round taken by whichever runner asks first.

One of each on one host is the community deployment. The same code runs as several.

## Installing and updating

The image is the whole distribution: it prints the Compose file it is run with (`harnessgateway compose`) and a new
installation's secrets (`harnessgateway secrets`), and `harnessgateway init` prints the first API key, once, to
whoever runs it, and never into a log. An update is the same Compose command with a newer image: each process
brings the schema up to date before it does anything. That is within a major version: a major version is installed
fresh, and the platform holds no code for an earlier one.

## Organizations

Every row carries `org_id`, every blob key begins with it, and every transaction on an organization's rows sets
`hg.org_id`. The core creates one organization and has no way to make another. It has one person, too: its owner,
whom every API key acts as. What a caller makes is theirs (a session, an uploaded file, a key), and each key says
who made it and how it ends. Every check is of an action on a target (the kind of thing, which one, and whose it
is), in one place. A key may be limited to some actions and given a time it ends, and that is checked before an
edition is asked anything: an edition adds who people are, what their roles allow, in the same patterns, and any
grouping of what an organization has, which it decides by the target it is told. An edition with many adds how they
are made, how a caller is matched to one, and row-level policies on that setting; the core's queries do not change.

## Editions

An edition is the core's image with one or more extensions installed, named in order by the image's own
`HG_EXTENSIONS`. Extensions are a chain: a part (a driver, a blob store) is offered once, a question (who is
calling, whether they may, whether a turn may start) is put to every one and any may refuse, and what one adds (a
route, a table, a page) never takes the place of another's or of the core's. Two things an edition is built on:

- **A change and its record commit together.** The stores make every change, and tell the extensions of it inside
  the same transaction, with who made it. An extension that cannot keep its record undoes the change.
- **The schema belongs to its owners.** Each applied file is recorded with the layer it came from, so every layer
  numbers its own files, and a database a later version changed is refused at start.

## Security: every boundary, and what holds it

Whatever runs in a sandbox is untrusted by design: a harness is run with nobody there, acting without asking. So
security is the boundary around it, and around each part of the platform.

| Boundary | What holds it |
|---|---|
| **A sandbox and the host** | Read-only root, all capabilities dropped, no new privileges, a non-root user, limits on CPU, memory, and processes, and gVisor, which the platform requires unless an installation says its sandboxes share the host's kernel |
| **A sandbox and the network** | A network of its own, whose only other member is the proxy. The environment names what may be reached, and a new one names nothing. A host is decided as what it is however it is written, and again as each address it resolves to. Only an address the whole internet routes to is reached, unless the operator names a host |
| **A sandbox and another sandbox** | Nothing joins them: no network, no folder. A view link opens one session |
| **A sandbox and a secret** | No secret enters one. A secret is put in by the proxy, only to the host it is bound to, only over TLS the proxy verified; a placeholder on its way anywhere else is refused. A sandbox that prints its "key" prints a placeholder |
| **A turn and the platform** | Hard limits on what one turn may use of it: its time, its disk (an install's too), what it may print, and the connections it holds. Folders are measured without passing through a link |
| **A caller and a thing** | One check, of an action on a target: the key's scopes, whose the thing is, and every extension. Using a definition opens nothing of what it holds |
| **The API and a secret** | The API stores every secret a caller sends and can open none: a turn's secrets are sealed for the runner, each to where it goes, so one moved in the database does not open |
| **The API and the host** | The API has no socket that starts a sandbox, no folder one is given, no capability, and a root it cannot write. The runner, which has them, takes no caller's request |
| **What an agent made and a person** | It is saved without following links and without running anything. A browser is shown it only through a link that is the permission (one session, an hour, and no longer than the key that made it), and only sandboxed: a page an agent built runs in an origin of its own, and can neither read the page that shows it nor call the API |

Validation is at every boundary, with a refusal that names what was wrong.

## Usage

The platform is infrastructure, so what it measures is infrastructure: processor time and memory of every sandbox
(read from the runtime while it runs), bytes through the proxy, and bytes stored times how long. Each amount is
kept by day, by who used it, and by the key they used it with. `GET /v1/usage` sums an organization's; an edition
that bills, or shows people their own use, reads the same rows.
