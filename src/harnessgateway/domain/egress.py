"""What a sandbox may reach: host entries, the decision for one connection, and what the egress proxy is told
about a running sandbox."""

import ipaddress
import re
import socket
from collections.abc import Sequence
from dataclasses import asdict, dataclass, field
from typing import Any, Literal

from harnessgateway.errors import Invalid

DEFAULT_PORTS = (80, 443)                      # what an entry without a port allows
TLS_PORT, PLAIN_PORT = 443, 80                 # where a secret bound to a host with no port goes
ENTRIES_MAX = 256
_NUMBER = r"(?:0[xX][0-9a-fA-F]+|[0-9]+)"
_NUMERIC = re.compile(rf"{_NUMBER}(?:\.{_NUMBER}){{0,3}}")   # an IPv4 address as a resolver also takes it: 16909060
_LABEL = r"[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?"
_HOSTNAME = re.compile(rf"(\*\.)?{_LABEL}(\.{_LABEL})*")

# Where dependencies and tools are fetched from. A limited environment allows them as one set unless it says
# not; a package's install always may reach them. No general storage service is here: its wildcard would reach
# anyone's bucket.
PACKAGE_MANAGER_HOSTS = (
    "registry.npmjs.org", "registry.yarnpkg.com", "nodejs.org", "jsr.io", "npm.jsr.io",
    "pypi.org", "files.pythonhosted.org", "astral.sh",
    "github.com", "api.github.com", "codeload.github.com", "raw.githubusercontent.com",
    "objects.githubusercontent.com", "release-assets.githubusercontent.com", "ghcr.io",
    "pkg-containers.githubusercontent.com",
    "gitlab.com", "bitbucket.org",
    "crates.io", "index.crates.io", "static.crates.io", "static.rust-lang.org", "sh.rustup.rs",
    "proxy.golang.org", "sum.golang.org", "go.dev", "dl.google.com",
    "rubygems.org", "index.rubygems.org",
    "repo.maven.apache.org", "repo1.maven.org", "plugins.gradle.org", "services.gradle.org",
    "packagist.org", "repo.packagist.org", "api.nuget.org",
    "deb.debian.org", "security.debian.org", "archive.ubuntu.com", "security.ubuntu.com", "ports.ubuntu.com",
    "dl-cdn.alpinelinux.org",
    "registry-1.docker.io", "auth.docker.io", "production.cloudflare.docker.com",
)


def _address(text: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    try:
        return ipaddress.ip_address(text)
    except ValueError:
        return None


def normalized(host: str) -> str:
    """A host as the one thing it is, however it was written: without the brackets an address may have, in lower
    case, without the dot a name may end in, and an address in the one way an address is written (an IPv4 address
    written as one number, in hexadecimal, or inside an IPv6 one is that IPv4 address). Everything is decided
    about a host as this, so no rule about a host can be written around."""
    text = host.strip("[]").lower()
    if text.endswith(".") and text.strip("."):
        text = text[:-1]
    address = _address(text)
    if address is None and _NUMERIC.fullmatch(text):
        try:
            address = ipaddress.IPv4Address(socket.inet_aton(text))
        except OSError:                            # a number no address has
            return text
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped is not None:
        address = address.ipv4_mapped
    return text if address is None else str(address)


@dataclass(frozen=True)
class HostEntry:
    """One entry of an allow or deny list: `host`, `*.suffix`, or either with `:port`."""

    host: str
    port: int | None = None

    @classmethod
    def parse(cls, value: object) -> "HostEntry":
        if not isinstance(value, str) or not value or value != value.strip() or "/" in value:
            raise Invalid(f"a host entry is host, *.suffix or host:port, with no scheme and no path: {value!r}")
        text = value.lower()
        host, colon, port = text.rpartition(":")
        if not colon or _address(text) is not None:          # no port, or a bare IPv6 address
            host, port = text, ""
        if port and not (port.isdigit() and 1 <= int(port) <= 65535):
            raise Invalid(f"a port is 1 to 65535: {value!r}")
        if _address(host) is None and not _HOSTNAME.fullmatch(host):
            raise Invalid(f"a host entry is host, *.suffix or host:port: {value!r}")
        return cls(host if host.startswith("*.") else normalized(host), int(port) if port else None)

    def __str__(self) -> str:
        return self.host if self.port is None else f"{self.host}:{self.port}"

    def matches(self, host: str, port: int, default: tuple[int, ...] = DEFAULT_PORTS) -> bool:
        """Whether this entry is about a host and a port. `default` is the ports an entry that names none means."""
        if port not in (default if self.port is None else (self.port,)):
            return False
        host = normalized(host)
        if self.host.startswith("*."):
            return _address(host) is None and host.endswith(self.host[1:])
        return host == self.host


def entries(values: object) -> tuple[str, ...]:
    """A list of host entries, each checked and written one way. A ValueError says what is wrong with it: whoever
    asked knows which list it was."""
    if not isinstance(values, list | tuple) or len(values) > ENTRIES_MAX:
        raise ValueError(f"a list of at most {ENTRIES_MAX} host entries is needed")
    try:
        return tuple(str(HostEntry.parse(value)) for value in values)
    except Invalid as refusal:
        raise ValueError(refusal.message) from None


def is_forbidden_address(text: str) -> bool:
    """Whether an address must never be connected to, whatever a policy allows: anything but an address the whole
    internet routes to. Private, local, shared (a carrier's, or a cluster's own), a cloud's metadata service, and
    every range set aside are all refused: it is what keeps a sandbox off the network its host is on."""
    address = ipaddress.ip_address(text)
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped is not None:
        address = address.ipv4_mapped
    return (not address.is_global or address.is_private or address.is_loopback or address.is_link_local
            or address.is_multicast or address.is_unspecified or address.is_reserved)


def _listed(names: tuple[str, ...], host: str, port: int) -> bool:
    return any(HostEntry.parse(name).matches(host, port) for name in names)


@dataclass(frozen=True)
class EgressPolicy:
    """An environment's network, as one decision: closed (what is allowed here and nothing else, which for a
    closed environment is only its turn's provider), limited (what is allowed), or open (anything not denied)."""

    mode: Literal["closed", "limited", "open"]
    allow: tuple[str, ...] = ()
    deny: tuple[str, ...] = ()

    def refuses_address(self, address: str, port: int) -> str:
        """Why a host that resolves to this address is refused, or nothing: a host denied by its address is
        denied by every name that leads to it."""
        return f"{address}:{port} is on the environment's deny list" if _listed(self.deny, address, port) else ""

    def decide(self, host: str, port: int) -> str:
        """Empty when the connection may be made; otherwise why not, in words for whoever set the policy."""
        if _listed(self.deny, host, port):
            return f"{host}:{port} is on the environment's deny list"
        if self.mode == "open" or _listed(self.allow, host, port):
            return ""
        if self.mode == "closed":
            return f"{host}:{port} is not reachable from a closed environment"
        return f"{host}:{port} is not in the environment's network.allow"

    def narrowed_to(self, other: "EgressPolicy") -> bool:
        """Whether `other` is this policy narrowed: it reaches nothing this one does not, and denies everything
        this one denies. It is what an extension may make of a policy, and all it may."""
        within = self.mode == "open" or (other.mode != "open" and set(other.allow) <= set(self.allow))
        return within and set(self.deny) <= set(other.deny)


@dataclass(frozen=True)
class BoundSecret:
    """A secret's value, the placeholder a sandbox holds for it, and the hosts it may be sent to. With a header,
    it is also set as that header on every request to those hosts. It is sent only over TLS the proxy itself
    verified, to the port named or to 443; one bound without TLS (a provider whose address is http://) is sent
    only as plain HTTP, to the port named or to 80. A secret is never sent any way it was not bound."""

    hosts: tuple[str, ...]
    value: str
    placeholder: str
    header: str | None = None
    prefix: str = ""
    tls: bool = True

    def goes_to(self, host: str, port: int) -> bool:
        default = (TLS_PORT if self.tls else PLAIN_PORT,)
        return any(HostEntry.parse(name).matches(host, port, default) for name in self.hosts)


@dataclass(frozen=True)
class Policy:
    """Everything the egress proxy is told about one running sandbox: a turn's, or an install's."""

    org_id: str
    subject_id: str                            # the turn, or the install
    environment: str
    egress: EgressPolicy
    secrets: tuple[BoundSecret, ...] = field(default=())

    def secrets_for(self, host: str, port: int, *, encrypted: bool) -> list[BoundSecret]:
        """The secrets to put into a request to this host and port, spoken to with or without TLS."""
        return [secret for secret in self.secrets if secret.tls == encrypted and secret.goes_to(host, port)]

    def read_at(self, host: str, port: int) -> bool:
        """Whether what a sandbox sends to this host and port is read by the proxy: a secret is bound there."""
        return any(secret.goes_to(host, port) for secret in self.secrets)

    def misplaced(self, text: str, putting: Sequence[BoundSecret]) -> str:
        """The placeholder in a request's head that is not about to become its secret, or nothing: it is on
        its way to a host it is not bound to, or to its own host without TLS."""
        going = {secret.placeholder for secret in putting}
        return next((secret.placeholder for secret in self.secrets
                     if secret.placeholder not in going and secret.placeholder in text), "")

    def to_json(self) -> dict[str, Any]:
        return {"org_id": self.org_id, "subject_id": self.subject_id, "environment": self.environment,
                "mode": self.egress.mode, "allow": list(self.egress.allow), "deny": list(self.egress.deny),
                "secrets": [{**vars(secret), "hosts": list(secret.hosts)} for secret in self.secrets]}

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> "Policy":
        return cls(data["org_id"], data["subject_id"], data["environment"],
                   EgressPolicy(data["mode"], tuple(data["allow"]), tuple(data["deny"])),
                   tuple(BoundSecret(**{**secret, "hosts": tuple(secret["hosts"])}) for secret in data["secrets"]))


@dataclass(frozen=True)
class Connection:
    """One connection a sandbox made through the egress proxy, or was refused: what the proxy tells the platform."""

    org_id: str
    subject_id: str                            # the turn, or the install
    environment: str
    host: str
    port: int
    refused: str = ""                          # why it was refused; empty when it was made
    sent: int = 0                              # bytes
    received: int = 0

    def __post_init__(self) -> None:
        words = all(isinstance(value, str) for value in (self.org_id, self.subject_id, self.environment, self.host,
                                                         self.refused))
        counts = all(type(value) is int and value >= 0 for value in (self.port, self.sent, self.received))
        if not (words and counts):
            raise ValueError("a connection is its organization, sandbox, environment and host, a port, and bytes")

    def to_json(self) -> dict[str, Any]:
        return asdict(self)
