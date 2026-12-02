# Security

HarnessGateway runs code an agent wrote, with nobody there. Please report anything that lets that code do more
than its environment allows, anything that exposes a secret, and anything that lets a caller do what they may not.

**Report privately**, through this repository's security advisories ("Report a vulnerability"), not in a public
issue. Say what you did, what happened and what you expected.

## The rule

Nothing is trusted for where it is, nothing is allowed unless it is named, and each part holds only what its work
needs. A session carries state from turn to turn, and never authority: everything a turn may do is granted to
that turn alone, and ends with it.

## What the core promises

- **A sandbox and the host.** A sandbox runs under gVisor, as a non-root user on a read-only root, with no
  capability, and its own limits on CPU, memory, processes, disk, time, and what it may print. The platform starts
  none without gVisor unless the installation says `HG_RUNTIME=runc`.
- **A sandbox and the network.** A sandbox is on a network of its own, whose only other member is the egress
  proxy. It reaches only what its environment names, however a host is written, and never an address that is not
  routed by the whole internet, unless the operator named the host in `HG_PRIVATE_HOSTS`. One sandbox has no route
  to another.
- **A sandbox and a secret.** A secret's value is sealed at rest and is never in a sandbox, a response, a log or
  an error. A sandbox holds a placeholder; the egress proxy puts the value in, only for the host the secret is
  bound to, and only over TLS it verified itself. A placeholder sent any other way is refused.
- **A sandbox and the installation's data.** A sandbox is given its own folders and nothing else. The platform
  never follows a link an agent made, in what it saves or in what it measures.
- **A caller and a thing.** Every check is of an action on a named thing: the key's scopes, whose the thing is,
  and every extension must all allow it. A list holds only what the caller may read.
- **The API and everything else.** The process that takes callers' requests has no socket that starts a sandbox,
  no folder a sandbox is given, no capability, and no key that opens a secret it stored. A secret is sealed to
  where it goes: one whose definition is changed in the database does not open.
- **A link to a session's files** opens one session, for an hour, and no longer than the key that made it.

## What it does not

- With `HG_RUNTIME=runc`, sandboxes share the host's kernel: isolation is `none`, the platform says so at every
  start and to whoever asks, and that is for development and trusted code only.
- The runner holds the Docker socket. Whoever can change its settings or its image controls the host.
- Under Docker, a turn's disk limit is measured twice a second, not enforced by the filesystem: a sandbox can
  write for the time between two measurements before it is ended.
- A secret is sent to the host it is bound to. A host that sends back what it was sent (in an error, a redirect,
  an echo) hands the value to whatever asked. Bind a secret to a host you trust with it.
- A page an agent wrote, opened through a view link, runs in a browser in an origin of its own, and may load from
  and send to anywhere. It cannot read the console or call the API, but it can send its own session's files
  wherever it likes, whatever the environment's network says. Open what an agent made as you would any page you
  did not write.
- An environment whose network is `open` reaches any public host on any port. The `default` environment that
  ships is open, for the builder; an environment you make reaches nothing until you name a host. A host named in a
  limited environment is trusted with whatever a sandbox sends it: a host where anyone can publish (a code host, a
  package registry) is a way out for data.
- A harness package is code you chose to run. It runs inside the sandbox, with the sandbox's limits, and sees the
  placeholders for the secrets you gave it.
