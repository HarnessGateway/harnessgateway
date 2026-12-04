# Changelog

## 1.0.0

The first release.

- **The API** is the unmodified OpenAI Responses API, with Files and Containers. `model` is
  `environment/harness/provider/model`.
- **Three resources**: providers, environments (image, limits, network, variables, secrets, a startup script, and
  the harnesses they carry), and harnesses, each a package of `install` and `run`.
- **Turns in sandboxes**: one hardened container a turn, gVisor unless said otherwise, a network of its own, and
  an egress proxy that holds every secret.
- **Sessions** that carry state and never authority: snapshots after every turn, forks from any response, and a
  handover log for the harness that takes a session over.
- **Identities**: users and service accounts, each with a role. The first visit sets the installation up with a
  name and a password. An API key belongs to one identity, and may be limited to scopes (`thing.verb`, with the
  verbs `use`, `read`, `write`, and `delete`) and a last day.
- **Usage**, captured raw and never priced: processors and memory reserved and used, network in and out, and
  storage by kind, for every sandbox.
- **The console**: chat, providers, environments, harnesses, sessions, usage, and API keys, drawn from what the
  person signed in may do, on a desk and on a phone.
- **The harness contract**, version 1, and `harnessgateway check`, which holds a package to it.
- **Seams** an edition is built on, with `harnessgateway.edition` as their surface.
