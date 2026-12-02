# Extending the core

An edition is the core plus one or more **extensions**. An extension is a Python package installed into the
core's image, with one class that subclasses `harnessgateway.edition.Extension` and overrides the seams it uses.
`HG_EXTENSIONS` names the classes as `module:Class`, comma-separated, in order; an edition's image sets it, so
nothing outside the image has to. The core is never forked or patched: if something cannot be done through a seam,
the seam is what is missing. [SPEC.md](../SPEC.md) section 15 is the whole of it; this page is the short form.

## What an extension may rely on

- **`harnessgateway.edition`** is everything of the core an extension imports. Anything else may move.
- **`harnessgateway.testing`** is what its tests are written with: a stand-in sandbox with real folders, the
  smallest package, a platform on a test database, and `run_next`, which runs the next waiting turn as a runner
  does.
- **An extension that stands on another finds it by name**: `platform.extensions.named("enterprise")`. The one
  below is named first in `HG_EXTENSIONS`, so it is asked first at every seam, and is started first.
- **The console's `lib/` and `components/`** are what its pages import.
- It has a `name` (`enterprise`) and a `version`. Its name owns its schema files, its console folder
  (`/console/x/<name>/`), and its line in `GET /v1/platform`. Its tables are named `<name>_…`, and every row of
  an organization's carries `org_id`.
- Its own settings are read when it is made, before the database is open; a wrong one raises `SettingsError`, and
  the process stops, as for the core's.
- Nothing it needs lives in one process's memory: the API and the runner both load every extension, and there may
  be several of each. A seam is asked wherever it is used: who is calling, whether they may, and routes and pages
  in the API; drivers, network rules, events, and housekeeping in the runner.

## The seams

Extensions are a chain, so every seam says what several of them together mean.

| Seam | The core alone | With several extensions |
|---|---|---|
| `drivers()` | Docker on one host (`HG_DRIVER=docker`) | All offered, by name. A name offered twice is refused at start |
| `blob_stores()` | A directory (`HG_BLOBS=/data/blobs`) | All offered, by URL scheme (`s3://…`). A scheme offered twice is refused |
| `sealer(settings)` | AES-256-GCM under `HG_SECRET_KEY`: the installation's own sealer | The first that gives one. With one, `HG_SECRET_KEY` is not needed |
| `migrations()` | None | Each extension's one folder, applied after the core's, recorded under its name |
| `start(platform)` | Nothing | Each, in order, once the schema is up to date and before anything is served |
| `authenticate(request)` | An API key | The first that answers; the API key is asked last |
| `authorize(who, action, on)` | Whoever is authenticated may do everything their key is not limited away from | Every one is asked, once the key's own scopes allow the action, and told what it is done to; any may refuse (`Forbidden`) |
| `before_turn(who, request)` | Nothing | Every one is asked; any may refuse (`Refused`) |
| `egress(org_id, policy)` | The environment's policy, as it is | Each narrows what the one before returned: more denied, never more allowed |
| `on_change(conn, change)` | Nothing | Each, in order, inside the change's own transaction |
| `on_event(name, about)` | Nothing | Each is told separately; one that fails is logged and fails nothing else |
| `housekeep(platform, elapsed_s)` | Nothing | Each, separately, at the end of every housekeeping round |
| `routes(api)` | None | All added after the core's. A path and method that already has a route is refused |
| `console()` | None | Each extension's folder, under `/console/x/<name>/` |

**Every check is an action on a target.** `authorize` is told what is done, and what it is done to: `on` is an
`On`, with the `kind` of thing (`environments`, `sessions`, `files`, …), its `name` or id, and its `owner` when it
is someone's. A route is asked about first for its kind as a whole (`on.name` is empty: may this caller do this to
any?), and then for each thing it touches: each part of a model line by name, a definition that is read or
written, each definition of a list (so a list holds what passes), a session, a response, a container, a file, a
key. So an extension that groups what an organization has (a team's environments, a project's providers) decides
by `on.kind` and `on.name`, and the core never knows what a group is: `tests/integration/edition.py` does it in
six lines.

What a caller makes is theirs: a session they started (with its responses and its files), an API key that acts as
them, a file they uploaded. When someone else does a thing to one, the action arrives with the scope `:all`
(`sessions.read:all`, `responses.read:all`, `containers.read:all`, `keys.delete:all`, `files.read:all`, …), on
that thing. The core alone allows them, and has one person; an extension with people says who may. A pattern without `:all` never allows an action with it: a role's `files.*`, or `*.*`, is everything
of one's own, and `*.*:all` is everything.

`who` is a `Principal`: its organization, its `subject` (who is calling), and, when they came with an API key,
that `key` and its `scopes`. A key acts as whoever made it: `owner` in the core, and whatever subject an extension's
`authenticate` named when one of its people made the key. A key's scopes are checked by the core before any
extension is asked, so an extension answers for the person, and never has to know the key. `permission.allows` and
`permission.within` are the rule of a pattern, for an extension whose roles are made of them, and
`permission.known` refuses a pattern that matches none of `api.actions`: every action this installation has.
`permit` and `may` ask the whole question (the key's scopes, then every extension) from an extension's own route.

Every route names what it does as `noun.read`, `noun.write`, or `noun.delete` (`responses.write`,
`providers.read`, `keys.delete`, …): reading for a `GET`, deleting for a `DELETE`, and writing otherwise. That is
what `authorize` is asked about, and a route that names anything else is refused when the platform starts.
Running a turn also asks to read the environment, the harness, and the provider its line names, each by name, and
continuing or forking a session asks `sessions.write`. Reading a provider or an environment is reading that it is
there; what it holds is `definitions.read`, and a harness's package `packages.read`. A session's conversation is
`responses.read`, and its files and its view link `containers.read`.

## Secrets

A turn's secrets (a provider's key, an environment's secrets, a request's credentials) are sealed for the runner,
and are not an extension's to open. What an extension seals and opens itself (a single sign-on client's secret, a
token it sends somewhere) it seals with `platform.sealer`, the installation's own, in whichever process needs it.
`sealer(settings)` replaces that sealer with one whose key is elsewhere (a key service); the runner's private key
is kept sealed by it too, so a key service still stands between a copy of the database and every secret.

## Changes and events

A **change** is something someone, or the platform itself, did to what an organization has. `on_change` is called
inside the transaction that makes it, with that transaction's connection: what an extension writes with it is kept
with the change, or neither is. Raising undoes the change and refuses the request. That is what an audit log is
built on.

| `name` | `target` | `about` |
|---|---|---|
| `providers.applied`, `environments.applied`, `harnesses.applied`, and `.deleted` of each | The definition's name | |
| `keys.created`, `keys.revoked` | The key's id | When created: its `name`, `subject`, `scopes`, and `expires_at` |
| `responses.created`, `responses.cancelled`, `responses.deleted` | The response's id | `session`, `model`, and `key` (the API key it was sent with, or `null`), when created |
| `sessions.deleted` | The session's id | |
| `files.created`, `files.deleted` | The file's id | `filename` and `bytes`, when created |

`by` is the caller's subject, `host` for what `harnessgateway init` does, or `platform` for what the platform does
by itself when it starts. A turn that was not to be stored is no change of anyone's.

A change says who made it. An extension that also records which API key they came with asks `calling()` while it
is told: the `Principal` of the request being answered, with its `key`, or nothing where no authenticated request
is being answered. It is set for as long as a request is answered, and no longer.

An **event** is what happened by itself. It is told after it happened, cannot be refused, and may be missed:
`turn.finished` (who sent it, the key they sent it with, how it ended, the tokens its harness reported, and what
its sandbox used) and
`egress.connection` (each connection a sandbox made or was refused: host, port, why, and the bytes).

## An example

`tests/integration/edition.py` is a complete extension that uses every seam, and `tests/integration/second.py` is
one loaded after it. `tests/integration/test_extensions.py` loads both the way an installation does. In short:

```python
from harnessgateway.edition import Change, Connection, Extension, Forbidden, On, Platform, Principal, calling


class Enterprise(Extension):
    name, version = "enterprise", "1.0.0"

    async def start(self, platform: Platform) -> None:
        self.platform = platform                           # where an extension is handed the platform

    async def authenticate(self, request):
        user = await my_sso(self.platform, request)        # None: the next way is tried, the last an API key
        return Principal(user.org_id, user.id) if user else None

    async def authorize(self, who: Principal, action: str, on: On) -> None:
        if not await my_roles(self.platform, who, action):
            raise Forbidden(f"{who.subject} may not {action}")
        if on.name and not await my_groups(self.platform, who, on.kind, on.name):      # a thing, by name: is it theirs to use?
            raise Forbidden(f"{on.kind}/{on.name} is not in a group {who.subject} belongs to")

    async def on_change(self, conn: Connection, change: Change) -> None:
        caller = calling()                                 # the request this change is made in, when there is one
        await conn.execute("INSERT INTO enterprise_audit (org_id, name, by, target, key) VALUES (%s, %s, %s, %s, %s)",
                           [change.org_id, change.name, change.by, change.target, caller.key if caller else None])

    def migrations(self):
        return Path(__file__).parent / "schema"
```

## Pages and sign-ins in the console

The console is plain JavaScript modules (the repository's `console/`). An extension's `console()` folder is served
under `/console/x/<name>/`, and its `edition.js` exports what it adds:

```js
import { top } from "../../components/layout.js";     // the console's own modules
import { get } from "../../lib/api.js";
import { add, clear, h } from "../../lib/dom.js";

async function audit(main) {                           // draws the page at #/audit
  add(clear(main), top("Audit", "Every change."), (await get("/v1/audit")).data.map(row => h("div", {}, row.name)));
}
export const pages = [{ group: "Activity", id: "audit", label: "Audit", icon: "M5 4h14v16H5z", action: "audit.read", page: audit }];
export const signIns = [{ label: "Sign in with single sign-on", href: "/v1/sso/start" }];
export const names = async () => Object.fromEntries((await get("/v1/users")).data.map(user => [user.id, user.email]));
```

A page is listed in the sidebar under its `group` and drawn at `#/<id>`, for whoever may do its `action`: the
console asks `GET /v1/permissions` once, at start, and a page that names no action is listed for everyone. An `id`
that is taken is refused. A
sign-in is a link on the sign-in form: it leads away, and comes back to `/console/#credential=<token>`, which the
console takes, removes from the address, and sends as `Authorization: Bearer …` from then on. A module may also
export `signOut`, a function the console calls before it forgets the credential; and `names`, a function that
answers who is here, by id: the console shows a name wherever it shows who (a session's owner, whose a key is, who
made it), and an id where nobody names one. `session.allows` (`lib/api.js`) holds the actions the person signed in
may do, so `names` reads only what is theirs to read. No file of an extension is served in place of one of the
console's.

## Many organizations

The core has one. Every row already carries `org_id` and every transaction on an organization's rows sets
`hg.org_id`, so an extension adds three things and changes none: how organizations are made (`routes`, then
`give(platform, org_id, by=…)` for what one starts with), how a caller is matched to one (`authenticate`), and
row-level policies on that setting (`migrations`).

## Writing a driver

A driver implements `Driver`: keep the folders a plan names, move a session's files between them and a
`ChunkStore`, run a `SandboxPlan`, and say what it used. A plan is plain data and says nothing about how to run
it. The Docker driver is the reference. What every driver must keep, whatever it runs on:

- **A sandbox reaches the egress proxy and nothing else**: not the host, not the platform, and not another sandbox.
- **`measure` says what folders hold** (`Held`: bytes, and entries) while a sandbox may be writing to them, without
  passing through a link: `LocalFolders` does, for a driver whose folders are on a disk it has mounted.
- **`stop` with a grace of 0 ends a sandbox at once.** It is how a sandbox that passed a limit is ended.
- **A plan whose `tmp_mb` is `None` mounts a folder at `/tmp` itself** (an install's, which is measured): the
  driver adds no `/tmp` of its own.
- A driver runs in the runner, and nowhere else.

## Holding an extension to the core

Run the core's own integration tests with the extension loaded: `HG_TEST_EXTENSIONS=module:Class`, or several,
in order, with commas between them. An extension that changes what the core does fails there.
