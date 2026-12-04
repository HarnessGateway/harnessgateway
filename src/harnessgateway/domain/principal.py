"""Who is calling. Every authenticated request resolves to one, however an edition authenticates it."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Principal:
    org_id: str                                # whose data the request may touch
    subject: str                               # who, within it: an identity's id
    key: str | None = None                     # the API key they came with, when they came with one
    scopes: tuple[str, ...] = ()               # what that key is limited to, as patterns; empty: it is not limited
    role: str = ""                             # their role, when the core signed them in (a login, or an API key);
                                               # empty: an edition did, and what they may do is that edition's to say
