"""Identities: who or what acts. A user is a human, who signs in and holds a login. A service account is not, and
acts only through API keys. Each has a role, and an API key belongs to exactly one identity of either kind. The core
has one user, its admin; an edition has more of both kinds."""

import re

from harnessgateway.errors import Invalid
from harnessgateway.ids import ulid

USER, SERVICE_ACCOUNT = "user", "service_account"
KINDS = (USER, SERVICE_ACCOUNT)
PREFIXES = {USER: "user_", SERVICE_ACCOUNT: "svc_"}        # how an identity's id begins: it says which kind it is
ADMIN = "admin"                                # the role that may do everything, to everyone's: never changed
LOGIN = "hgu_"                                 # how a login's token begins: an API key begins hg_
NAME_MAX, PASSWORD_MIN, PASSWORD_MAX, EMAIL_MAX = 200, 8, 200, 320
FAILURES_MAX = 10                              # wrong passwords in a row before none is tried for a while
LOCKED_S = 300                                 # and for how long
LOGIN_LASTS_S = 12 * 3600                      # how long a login lasts
_EMAIL = re.compile(r"[^@\s]+@[^@\s]+")


def new_id(kind: str) -> str:
    assert kind in PREFIXES, f"an identity is one of {', '.join(KINDS)}: {kind!r}"
    return PREFIXES[kind] + ulid()


def kind_of(identity_id: str) -> str | None:
    """The kind of identity an id names; None for what is no identity (`host`, `platform`, an edition's own)."""
    return next((kind for kind, prefix in PREFIXES.items() if identity_id.startswith(prefix)), None)


def check_name(value: object) -> str:
    """A name, as it was typed without what surrounds it: what a user signs in with, or what an account is called."""
    name = value.strip() if isinstance(value, str) else ""
    if not 0 < len(name) <= NAME_MAX or not name.isprintable():
        raise Invalid(f"name is 1 to {NAME_MAX} characters, on one line", param="name")
    return name


def check_password(value: object) -> str:
    """A password, exactly as it was typed."""
    if not isinstance(value, str) or not PASSWORD_MIN <= len(value) <= PASSWORD_MAX:
        raise Invalid(f"password is {PASSWORD_MIN} to {PASSWORD_MAX} characters", param="password")
    return value


def check_email(value: object) -> str | None:
    """An email address, or nothing: an identity need not have one."""
    if value is None:
        return None
    if not isinstance(value, str) or len(value) > EMAIL_MAX or not _EMAIL.fullmatch(value):
        raise Invalid(f"{value!r} is not an email address", param="email")
    return value
