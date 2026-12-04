# Security

## Reporting a vulnerability

Please report it privately, through this repository's **Security** tab ("Report a vulnerability"), and not in a
public issue. Say what you found, how to reproduce it, and what it lets someone do. We will answer, and tell you what
we do about it.

## What the platform defends

- **The host, from a sandbox.** A sandbox runs as user 10000 on a read-only root with no capabilities, under gVisor
  unless the installation says otherwise, on a network of its own whose only other member is the egress proxy.
- **Secrets, from a sandbox.** A provider's key, an environment's secret, and a request's credentials never enter a
  sandbox. It holds a placeholder; the proxy puts the real value into requests to the host the secret is bound to,
  over TLS it verified, and refuses a placeholder on its way anywhere else.
- **Private networks, from a sandbox.** The proxy connects only to addresses the whole internet routes to, unless
  the operator names a private host.
- **The platform, from its own API.** The process that takes callers' requests holds no Docker socket, no folder a
  sandbox is given, and no key that opens a stored secret.
- **Each identity's own.** What someone makes is theirs; an API key acts as one identity, within its scopes, and
  stops when that identity does. Passwords are kept as Argon2id hashes, and keys and logins as hashes of their tokens.

## What it does not

With `HG_RUNTIME=runc`, sandboxes share the host's kernel: use it for code you trust. The console and the API are
served over plain HTTP: put TLS in front of an installation that a network can reach.
