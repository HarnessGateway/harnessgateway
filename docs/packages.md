# Writing a harness package

For whoever builds agents. A harness package is how an agent harness (an agent CLI, or a program of your own) runs
on HarnessGateway. It is a folder with two executable programs:

```
my-agent/
  install     runs once for each environment image: puts the agent CLI in place
  run         runs once a turn: reads the request, drives the CLI, prints the response
  …           anything else your agent needs: instructions, skills, settings
```

That is the whole format. A package declares nothing: there is no manifest. It is an asset you own: plain files,
identified by the digest of their content, exported and imported as one `tar.gz`, and run unchanged on every
edition of the platform. The server holds no code for any particular agent.

If you think of a harness as five primitives (input, context, model interface, output, and control flow, as in
[harness-engineering](https://github.com/averagejoeslab/harness-engineering)), `run` is where you map each of them
from a Responses request onto your CLI's flags, files, and variables. The package that ships,
`packages/harness-package-builder/example/run`, is written that way, one function a primitive, and
[quark](https://github.com/averagejoeslab/quark) is a good size of harness to try first.

## The contract (version 1)

The contract is everything a package may rely on. `GET /v1/me` reports its version as `contract`.

### What a sandbox is

One container for one turn: user 10000, a read-only root filesystem, no capabilities, `/tmp` in memory, and the
limits its environment sets (processors, memory, processes, disk, and time). Its only way out is the egress proxy.

| Path | What it is |
|---|---|
| `/harness` | Your package, as `install` left it. Read-only while a turn runs. |
| `/turn` | This turn's inputs, read-only (below). |
| `/mind` | `$HOME`. The agent's own state, kept from turn to turn for the whole session. `~/.cache` is never saved. |
| `/work` | The working directory. What the session is working on, kept from turn to turn. |
| `/etc/hg/ca.pem` | The certificates to trust: the public roots, and the platform's own authority. |

| File in `/turn` | What it holds |
|---|---|
| `request.json` | The caller's Responses request, as it was sent. |
| `previous.json` | The response this turn continues from, or `null`. |
| `handover.txt` | After a session's first turn: which harness ran each turn before this one, and where each keeps its memory. Empty on the first turn. |
| `files/<id>/<name>` | Each uploaded file the request's input names. |
| `startup.sh` | The environment's startup script, when it has one. The platform runs it before `run`. |

| Variable | What it holds |
|---|---|
| `HG_TURN`, `HG_MIND`, `HG_WORK`, `HG_HARNESS` | The four paths above |
| `HG_STATE` | `/mind/.harnessgateway/<harness>`: where your package keeps small values of its own |
| `HG_SESSION`, `HG_RESPONSE`, `HG_HARNESS_NAME`, `HG_ENVIRONMENT` | Ids and names of this turn |
| `HG_PROVIDER`, `HG_MODEL` | The provider and model the line names; empty for `none/none` |
| `HG_PROVIDER_ANTHROPIC`, `HG_PROVIDER_OPENAI_RESPONSES`, `HG_PROVIDER_OPENAI_CHAT`, `HG_PROVIDER_GEMINI` | The provider's base URL for each API shape it speaks. Use the one your CLI speaks; fail the turn if it is not there |
| `HG_PROVIDER_KEY` | A placeholder for the provider's key. Send it as the key: the egress proxy puts the real one in, over TLS, to the provider's host only |

The proxy and certificate variables (`HTTPS_PROXY`, `SSL_CERT_FILE`, `NODE_EXTRA_CA_CERTS`, and the like) are set for
you. The environment's variables are set as it names them, and each of its secrets is a placeholder.

### `install`

Runs once for each package and image, in a sandbox of its own, with `/harness` writable and as its working
directory. Install your CLI there, at a pinned version, and check the version you got. It may reach package
registries and what the environment allows. It is given no provider, no secret, and no variable, and it has 15
minutes.

### `run`

Runs once a turn. It must:

1. **Read the request** from `/turn/request.json`. Honour each field or fail the turn naming it: nothing is ignored
   unsaid.
2. **Print Responses output**, one JSON object a line on standard output. There is no other schema:
   - an output item, whole: `{"type": "message", "role": "assistant", "status": "completed", "content": [{"type": "output_text", "text": "…", "annotations": []}]}`, a `shell_call`, a `function_call`, and so on;
   - or a stream event, for what arrives in pieces: `{"type": "response.output_text.delta", "delta": "…"}`. With no `item_id`, the platform keeps the item for you.
3. **Say where the agent's memory is**: write one or two lines to `$HG_STATE/memory` saying where under `/mind` your
   CLI keeps its record of the session, and in what form. The harness that takes the session over is pointed at it.
4. **End with the stream's last event**, and exit 0:
   `{"type": "response.completed"}`, `{"type": "response.incomplete", "response": {"incomplete_details": {"reason": "max_output_tokens"}}}`, or
   `{"type": "response.failed", "response": {"error": {"code": "my_code", "message": "What went wrong."}}}`.
   Any of them may carry `"usage": {"input_tokens": …, "output_tokens": …}`.

Everything is checked against the Responses API's own types, so what reaches a caller is always the wire format.
The platform numbers the events and places the items; whatever you give for `sequence_number` and `output_index` is
replaced. Standard error is the turn's log. A stop is `SIGTERM` to every process, then 15 seconds.

The three JSON Schemas of the Responses API, generated from the pinned SDK, ship in
`packages/harness-package-builder/contract/`.

## Check a package on your own machine

```sh
harnessgateway check ./my-agent
harnessgateway check ./my-agent --model dev/my-agent/anthropic/some-model --request request.json
```

It runs your `run` once, here, with the contract's folders and variables, and reads everything it prints with the
platform's own reader:

```
PASS  it is a package: a folder with an executable install and run: 2 files
PASS  its run started
PASS  every line it printed is Responses output: 6 events of the stream
PASS  it said how the turn ended: completed
PASS  it exited 0: exit code 0
PASS  it left a note of where its memory is
```

It is not a sandbox: check packages you would run yourself. `HG_PROVIDER_*` and `HG_MODEL` are passed through from
your shell, for a harness that calls a model.

## Add it, and run it

In the console, under **Harnesses**: write it in place, import its `tar.gz`, or take a folder an agent wrote in a
session. Or with the API:

```sh
tar -czf my-agent.tar.gz -C my-agent .
curl -X PUT "$HG_URL/v1/harnesses/my-agent" -H "Authorization: Bearer $HG_API_KEY" --data-binary @my-agent.tar.gz
```

Then add `my-agent` to an environment's harnesses, and name it in a model line. A package holds at most 5,000
files and 256 MiB, and plain files only.

## Let an agent write it

`harness-package-builder` ships with the platform. Give it a provider that speaks the Anthropic API, and ask it in
the chat to build a package for an agent CLI: it researches the CLI, writes the package in the session, runs it,
and offers it to you as a harness in one click.
