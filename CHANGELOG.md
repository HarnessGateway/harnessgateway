# Changelog

What changed in each version, for someone who runs the platform. A version that asks anything of them beyond the
two commands of an update is a new major version, and says what.

## 2.0.1

- A test of view links no longer fails one run in 256: it changed a link by giving its signature the last two
  characters `0a`, which left the link as it was whenever the signature already ended so.
- Two narrated videos, recorded on this version with a real provider: `docs/walkthrough.mp4`, what the platform
  is, in a few minutes, and `docs/onboarding.mp4`, how it works, for whoever will work on it.

## 2.0.0

The session is the boundary: a turn runs in a session, on the environment, the harness, the provider, and the model
its line names, and whoever sends it must be allowed each of them. **2.0.0 is installed fresh**: an installation of
1.x is not upgraded, and a key's scopes are written anew.

- **Three verbs.** Every route names what it does as `noun.read`, `noun.write`, or `noun.delete`: a `GET` reads,
  a `DELETE` deletes, and anything else writes. A scope `providers.write` no longer deletes.
- **Everyone's is a scope, not a verb.** Reaching a session, a key, or an uploaded file that is someone else's is
  the same action with `:all` (`sessions.read:all`), where it was `sessions.read_all`. A pattern without `:all`
  never allows an action with it, so `*.*` is everything of one's own and `*.*:all` is everything.
- **Running a turn is using what its line names.** `POST /v1/responses` asks to read the environment, the harness,
  and the provider (`environments.read`, `harnesses.read`, `providers.read`), before any of them is said to exist.
  A key limited to `responses.*` alone runs nothing.
- **Continuing a session is changing it.** A request with `previous_response_id` asks `sessions.write`, and
  `DELETE /v1/sessions/{id}` asks `sessions.delete`.
- **A scope that matches nothing is refused.** `POST /v1/keys` refuses a pattern that matches no action this
  installation has (a misspelt noun), where it kept it and allowed nothing.
- **The handover is a log, given every turn.** `handover.txt` holds one entry for each turn before this one: its
  response, the harness that ran it, the model line it ran on, and where that harness stores its mind. It is
  written for every turn after a session's first, where it was written only when the harness changed. The
  package contract is version 4.
- **OpenAI's Containers API lists and deletes.** `GET /v1/containers` is every session's work, and
  `DELETE /v1/containers/{id}` deletes the session. The routes of OpenAI's APIs that are not served
  (`POST /v1/containers`, a container's file made or deleted, `POST /v1/responses/input_tokens`,
  `POST /v1/responses/compact`) answer with why, where they answered 404.
- **A session's work is listed with hidden files last.** An agent CLI's test install or cache under a hidden
  folder can be thousands of files; a client that lists the first pages now sees what the agent made. Before, a
  package an agent wrote could be past the console's listing, and the chat did not offer it.
- **The view link is the platform's own**, at `POST /v1/sessions/{id}/view`, where it was under OpenAI's
  Containers path. A test holds the three OpenAI APIs to exactly the routes the pinned SDK has.
- **A harness's package is read as `packages.read`**, where it asked for `harnesses.write`.
- **Every secret a request can carry is hidden.** A container's secret for a domain (`domain_secrets`, on the
  shell and code interpreter tools) and an MCP tool inside an input item are replaced by placeholders, as an MCP
  tool's credentials already were.
- **The console shows each person what they may read, and offers what they may do.** A page is listed for whoever
  may read what it shows; making, saving, and deleting are offered to whoever may. A key's limits are picked from
  the actions there are, not typed.
- **One schema file.** `0002_keys.sql` and `0003_files.sql` are folded into `0001_core.sql`.
- **For an edition:** `make_key` takes the `Api` (it checks scopes against `api.actions`); `theirs` and `reaches`
  take the action, and ask for it with `:all`; `permission.known`, `permission.everyones`, and
  `permission.is_action` are new; `api.refuses(path, method, why)` makes a route that says why it is not served.
  A route whose action is not `noun.read`, `noun.write`, or `noun.delete` stops the start.
- The walkthrough, `docs/walkthrough.mp4`, is recorded again on this version, on a real provider: the harness
  package builder builds packages for two agent CLIs, and those do real work in one session. It is narrated.

## 1.2.0

The core is for one person, and a key acts as them. What a caller makes is theirs, and every key is accountable.
Nothing is asked of whoever runs the platform: the two commands of an update, which add columns to `keys`,
`turns`, and `files`.

- **Every key is the owner's.** A key acts as whoever made it, and the core has one person, its owner. So the
  chats and the sessions someone has are theirs whichever key they sign in with: `hg-subject`, and a session's
  `owner`, are `owner`, where they were the key's id. A session an earlier version recorded keeps the owner it
  was given.
- **A key may be limited.** `POST /v1/keys` takes `expires_at`, a time from which the key is refused, and
  `scopes`, patterns of the actions it is limited to (`responses.*`, `*.read`). A key that is limited makes no key.
  A field of that request the platform does not know is now refused.
- **A key is accountable.** A key says who made it (`created_by`) and how the key itself ends (`hint`: its last
  four characters), so one that turns up in a log is told and revoked. A turn says which key sent it (`key`, with
  a session's turns).
- **An uploaded file is its uploader's**, as a session is whoever started it's. With the core alone every file is
  still the owner's; an edition with people now keeps a file private to whoever uploaded it. A file uploaded
  before this is the owner's.
- **A harness's package is taken by whoever may change harnesses**: `GET /v1/harnesses/{name}/package` asks for
  `harnesses.write`, where it asked for `harnesses.read`. With the core alone nothing changes.
- **`GET /v1/permissions`** answers what the caller may do, of every action this installation's routes name.
- **The console has an API keys page**, and its sidebar lists the pages the person signed in may use. Wherever it
  shows who (a session's owner, whose a key is, who made it), it shows a name, not an id.
- The captioned walkthrough, `docs/walkthrough.mp4`, is recorded again on this version.
- **For an edition:** a `Principal` carries the key a caller came with and its scopes; another's keys are asked
  about as `keys.read_all` and `keys.write_all`; `Keys.create` takes who the key acts as, and `Keys.revoke_of`
  revokes everything that acts as someone; the rule of a pattern (`permission`) and `permit`, `may`, `make_key`,
  and `OWNER` are in `harnessgateway.edition`. Another's uploaded files are asked about as `files.read_all` and
  `files.write_all`: a role's `files.*` now allows them, so a role that is to keep files private names `files.read`
  and `files.write`. `calling()` answers which request, and so which key, a change is being made in.
  `responses.created` and `turn.finished` carry the key. An extension's `edition.js` may export `names`: who is
  here, by id, for the console to show.

## 1.1.0

A session is its owner's, and each person's chats are their own. Nothing is asked of whoever runs the platform:
the two commands of an update, and no change to the schema.

- **A session names who started it** (`owner`). Its owner reaches it as before. Anyone else who reads or changes
  it is asked for as `sessions.read_all` or `sessions.write_all`, at the `authorize` seam. With API keys alone
  nothing changes: every key still reaches every session. An edition with roles now keeps a session private to
  whoever started it, unless their role allows everyone's.
- **`GET /v1/sessions` lists what the caller may read**: every session for a caller who may read all of them,
  their own otherwise.
- **Every answer to an authenticated caller names that caller** in the header `hg-subject`.
- **The console keeps each person's chats apart.** The chat's list is kept in the browser under who is signed in,
  so two people who use one browser no longer see each other's, and someone who may read every session sees only
  their own chats. The Sessions page shows who started each session. Chats a browser kept under an earlier version
  are no longer shown.

## 1.0.0

The first version whose installations are updated in place, and the base of every edition
([SPEC.md](SPEC.md) is the specification). It is installed fresh: nothing upgrades an earlier build. What the
platform does for a caller is as it was (the Responses API, the three definitions, the package contract 3, the
sandbox, sessions, handover, the console's pages). What is new is how it is installed and updated, and what an
edition is given.

- **The image is the whole distribution.** A host needs Docker and nothing from the repository: `harnessgateway
  compose` prints the Compose file a version is run with, `harnessgateway secrets` a new installation's `.env`, and
  `harnessgateway init` gives the defaults and the first API key. There is no installer script, and nothing is
  built on the host.
- **Updated in place.** The same two commands with a newer image: the schema is brought up to date before anything
  is served, and a version started on a database a later one changed refuses to start, and says so.
- **Editions are a chain.** The extensions an image names are asked in order at every seam, and what one adds never
  takes the place of another's or of the core's: a driver, a blob store, a route, or a page offered twice is refused
  at start; each extension's schema files are recorded under its own name; each one's console pages and sign-ins are
  added under `/console/x/<name>/`.
- **A change and its record commit together.** An extension is told of every change inside the transaction that
  makes it (`on_change`), with who made it: an audit log built on it has no change without a row, and no row
  without a change.
- **An extension is given more.** `harnessgateway.edition` is everything of the core it may import. It is handed
  the platform when it starts, has a turn in every housekeeping round, may narrow what a sandbox reaches, and hears
  of each connection a sandbox made or was refused.
- **What a turn's sandbox used is kept on the turn** (`used`: how long it ran, what it was allowed, what was
  measured), shown with a session's turns and told with `turn.finished`.
- **`GET /v1/platform` lists the extensions loaded.** The core's image loads none.
- **View links are signed with a key of the installation's own**, made once and kept sealed, so a key service can
  stand in for `HG_SECRET_KEY`.
