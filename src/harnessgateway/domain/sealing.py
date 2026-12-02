"""Secrets at rest: sealed, each bound to the place it belongs. Two sealers do it. The installation's key seals
what the process that sealed it also opens. A turn's secrets (a provider's key, an environment's secrets, a
request's credentials, what a sandbox may reach, the installation's authority) are sealed for the runner: any
process seals one, and the runner alone opens it, so the process that takes callers' requests holds none."""

import base64
import os
from typing import Protocol

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey, X25519PublicKey
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

_NONCE = 12
_RAW = 32                                      # an X25519 key, either half
_FOR_THE_RUNNER = "t1."                        # how a value sealed for the runner begins: no other sealed value does


class Sealer(Protocol):
    """What seals a secret. `where` names the place it belongs (organization, kind, name, …): a sealed value
    moved anywhere else must not open. An edition may supply one that keeps its key in a key service."""

    def seal(self, value: str, *where: str) -> str: ...

    def open(self, sealed: str, *where: str) -> str: ...


class KeySealer:
    """Seals with AES-256-GCM under a key the process is given."""

    def __init__(self, key: bytes) -> None:
        self._aead = AESGCM(key)

    def seal(self, value: str, *where: str) -> str:
        nonce = os.urandom(_NONCE)
        return base64.b64encode(nonce + self._aead.encrypt(nonce, value.encode(), "\x00".join(where).encode())).decode()

    def open(self, sealed: str, *where: str) -> str:
        try:
            raw = base64.b64decode(sealed, validate=True)
            return self._aead.decrypt(raw[:_NONCE], raw[_NONCE:], "\x00".join(where).encode()).decode()
        except (InvalidTag, ValueError):
            raise ValueError(f"the sealed value at {'/'.join(where)} does not open with this key") from None


def key_from(secret: str, purpose: str) -> bytes:
    """A sealing key made from a long random secret a process was given for something else, for one purpose."""
    return HKDF(hashes.SHA256(), 32, salt=None, info=purpose.encode()).derive(secret.encode())


class TurnSealer:
    """Seals for the runner. Whoever holds the public key seals; only whoever holds the private key opens. A
    value sealed before there was one (by the installation's key, `before`) is still opened by whoever can open.

    Each value is sealed to a key of its own: a key pair made for it, agreed with the public key, and thrown
    away. So nothing a sealing process holds, or ever held, opens what it sealed."""

    def __init__(self, public: bytes, private: bytes | None = None, before: Sealer | None = None) -> None:
        self.public = public
        self._private = X25519PrivateKey.from_private_bytes(private) if private is not None else None
        self._before = before

    @classmethod
    def new(cls) -> tuple[bytes, bytes]:
        """A new pair: the public key, and the private key."""
        private = X25519PrivateKey.generate()
        return private.public_key().public_bytes_raw(), private.private_bytes_raw()

    @property
    def opens(self) -> bool:
        return self._private is not None

    def _key(self, shared: bytes, once: bytes) -> AESGCM:
        made = HKDF(hashes.SHA256(), 32, salt=once + self.public, info=b"harnessgateway turn secret")
        return AESGCM(made.derive(shared))

    def seal(self, value: str, *where: str) -> str:
        once = X25519PrivateKey.generate()
        mine = once.public_key().public_bytes_raw()
        key = self._key(once.exchange(X25519PublicKey.from_public_bytes(self.public)), mine)
        nonce = bytes(_NONCE)                      # the key is this value's alone: it seals nothing else, ever
        return _FOR_THE_RUNNER + base64.b64encode(
            mine + key.encrypt(nonce, value.encode(), "\x00".join(where).encode())).decode()

    def open(self, sealed: str, *where: str) -> str:
        place = "/".join(where)
        if self._private is None:
            raise ValueError(f"the sealed value at {place} is opened by the runner alone")
        if not sealed.startswith(_FOR_THE_RUNNER):
            if self._before is None:
                raise ValueError(f"the sealed value at {place} was not sealed for the runner")
            return self._before.open(sealed, *where)
        try:
            raw = base64.b64decode(sealed[len(_FOR_THE_RUNNER):], validate=True)
            key = self._key(self._private.exchange(X25519PublicKey.from_public_bytes(raw[:_RAW])), raw[:_RAW])
            return key.decrypt(bytes(_NONCE), raw[_RAW:], "\x00".join(where).encode()).decode()
        except (InvalidTag, ValueError):
            raise ValueError(f"the sealed value at {place} does not open with the runner's key") from None


def for_the_runner(sealed: str) -> bool:
    """Whether a value was sealed for the runner, and not by the installation's key before there was one."""
    return sealed.startswith(_FOR_THE_RUNNER)
