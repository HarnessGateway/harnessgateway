# Building on the API

For developers who call HarnessGateway from their own code. The API is the OpenAI Responses API, unmodified, so
OpenAI's SDKs work as they are: point `base_url` at `<your installation>/v1` and send an API key.

## The model line

`model` says what answers a request, as four parts:

```
environment/harness/provider/model          dev/claude-code/anthropic/claude-sonnet-4-5
environment/harness/none/none               default/shell/none/none     (a harness that calls no model)
```

Each part is the name of something the installation has. The model may hold slashes. A line that names what is not
there is refused before anything starts, and the refusal says which part.

## Turns and sessions

- **A turn** is one `POST /v1/responses`. It runs in a fresh sandbox. `stream: true` streams its events;
  `background: true` returns at once, and you fetch or follow it later.
- **A session** is the chain of turns you make with `previous_response_id`. Its files and the agent's memory carry
  from turn to turn. The session's id is in every response, as `metadata.hg_session`.
- **Continuing from an earlier response** forks: a new session starts from the state saved after that response,
  and the earlier branch keeps its own.
- **Changing the line mid-session** hands the session over: the next harness has the same folders, and is told which
  harness ran each turn before it and where that harness keeps its memory.
- **`store: false`** leaves nothing once the response has answered.

A request reaches the harness as it was sent. A harness honours each field or fails the turn naming it: nothing is
ignored unsaid. Two fields of the Responses API name state OpenAI keeps, which there is none of here, and are
refused: `conversation` and `prompt`.

When a turn does not complete, the response says why in `metadata.hg_reason`: `timed_out`, `out_of_memory`,
`out_of_disk`, `too_much_output`, `invalid_output`, `install_failed`, `startup_failed`, `harness_failed` (with the
harness's own code in `metadata.hg_code`), and others.

## Routes

| | |
|---|---|
| `POST /v1/responses`, `GET`/`DELETE /v1/responses/{id}`, `POST …/cancel`, `GET …/input_items` | The Responses API |
| `POST`/`GET /v1/files`, `GET`/`DELETE /v1/files/{id}`, `GET …/content` | The Files API: what a request's input may name |
| `GET /v1/containers`, `GET …/{id}/files`, `GET …/files/{file}/content` | A session's work, as the Containers API reads it |
| `GET /v1/sessions`, `GET`/`DELETE /v1/sessions/{id}`, `GET …/turns`, `POST …/view` | Sessions, their turns with both payloads, and a link a browser can open their files with |
| `GET`/`PUT`/`DELETE /v1/providers/{name}`, `/v1/environments/{name}`, `/v1/harnesses/{name}` | The three resources. `PUT` makes or replaces. A harness is its package: send the archive |
| `GET /v1/harnesses/{name}/package` | A harness's package, as the archive `PUT` takes |
| `GET /v1/usage` | What sandboxes reserved and used, bytes through the proxy, and what is kept; `?start=&end=` for a period |
| `POST`/`GET /v1/keys`, `DELETE /v1/keys/{id}` | API keys |
| `GET /v1/me` | Who is calling, their role, every action they may do, and what the installation is |
| `GET`/`POST /v1/setup`, `POST`/`DELETE /v1/login`, `PUT /v1/me/password` | Setting up, signing in and out, and changing your password |

Lists page as OpenAI's do: `?limit=` (1 to 100) and `?after=`. A refusal is OpenAI's error envelope:
`{"error": {"message", "type", "param", "code"}}`.

## Identities, API keys, and scopes

An **identity** is who or what acts: a user (a person, who signs in) or a service account (an application). An
**API key** belongs to exactly one identity and acts as it, never as more. A key may be limited to **scopes**, and
given a last day.

A scope is `thing.verb`, where the verb is `use`, `read`, `write`, or `delete`:

- `use` on a provider, an environment, or a harness is to name it in a model line and see that it is there.
- `read` opens what it holds; `write` changes it; `delete` removes it.
- What you make is yours (a session, a file, a key). Reaching someone else's is the same scope with `:all`
  (`sessions.read:all`).
- Either part may be `*`: `responses.*`, `*.read`.

```sh
curl "$HG_URL/v1/keys" -H "Authorization: Bearer $HG_API_KEY" -H "Content-Type: application/json" \
  -d '{"name": "ci", "scopes": ["responses.*", "environments.use", "harnesses.use"], "expires_at": "2027-01-31T00:00:00Z"}'
```

A key that is limited, or ends, makes no key. `GET /v1/me` lists every action the caller may do.

## Usage

`GET /v1/usage` is raw, and never a price: `sandboxes`, `sandbox_seconds`, `cpu_reserved_seconds`,
`memory_reserved_byte_seconds` (what sandboxes held for as long as they existed), `cpu_seconds`,
`memory_byte_seconds` (what they used), `network_in_bytes`, `network_out_bytes` (through the egress proxy), and what
is kept now and over time, by kind: `state` (sessions' saved files), `file` (uploads), `package`, and `record`
(requests, responses, events, and logs).
