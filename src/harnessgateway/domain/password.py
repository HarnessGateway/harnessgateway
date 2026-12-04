"""Passwords at rest: only an Argon2id hash is ever kept, each with a salt of its own. The hashing is the argon2-cffi
library's, with its own recommended cost: nothing here invents any."""

from argon2 import PasswordHasher
from argon2.exceptions import Argon2Error, InvalidHashError

_HASHER = PasswordHasher()


def hashed(password: str) -> str:
    """What is kept in place of a password. It takes tens of milliseconds, on purpose: call it off the event loop."""
    return _HASHER.hash(password)


def matches(kept: object, password: str) -> bool:
    """Whether a password is the one a hash was made from. What is no hash matches nothing."""
    if not isinstance(kept, str) or not kept:
        return False
    try:
        return _HASHER.verify(kept, password)
    except (Argon2Error, InvalidHashError):
        return False
