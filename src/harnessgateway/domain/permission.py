"""Permissions. Every route names what it does as an action: `noun.verb`, where the verb is `use`, `read`, `write`,
or `delete` (`responses.write`, `providers.use`, `keys.delete`). To use a provider, an environment, or a harness is
to name it in a model line and see that it is there; to read one is to open what it holds. What a caller makes is
theirs (a session, a key, an uploaded file), and reaching someone else's is the same action with the scope `:all`
(`sessions.read:all`).

A pattern is an action in which the noun or the verb may be `*`. An API key's scopes are patterns, and so is what
an edition's role allows: this is the one rule of what a pattern allows, and of what is no wider than something
else. A pattern without `:all` never allows an action with it: `*.*` is everything of one's own, and `*.*:all` is
everything. There is no pattern that denies."""

import re
from collections.abc import Collection, Sequence
from dataclasses import dataclass

from harnessgateway.errors import Invalid

ANYONE = "me.read"                             # what every caller may do, whatever limits them: ask what they may do
VERBS = ("use", "read", "write", "delete")
PATTERNS_MAX = 200
_ALL = ":all"                                  # the scope of what is everyone's, and not only the caller's own
_NOUN, _VERB = r"[a-z][a-z0-9_]*", "|".join(VERBS)
_ACTION = re.compile(rf"{_NOUN}\.(?:{_VERB})(?:{_ALL})?")
_PATTERN = re.compile(rf"(?:\*|{_NOUN})\.(?:\*|{_VERB})(?:{_ALL})?")


@dataclass(frozen=True)
class On:
    """What an action is done to: the kind of thing, which one, and whose it is. Every check is made of an action
    on one of these, so whoever decides (a key's scopes, an edition's roles, an edition's own grouping of what an
    organization has) is told exactly what is asked about."""

    kind: str                                  # what kind of thing: environments, sessions, files, keys, …
    name: str = ""                             # its name, or its id; empty: the kind as a whole (a list, a new one)
    owner: str | None = None                   # who made it, for what is someone's; None: it is the organization's


def is_action(value: object) -> bool:
    """Whether this is something a route may name: a noun, one of the verbs, and at most the scope."""
    return isinstance(value, str) and _ACTION.fullmatch(value) is not None


def everyones(action: str) -> str:
    """The action of doing this to what is someone else's."""
    assert is_action(action) and not action.endswith(_ALL), f"{action!r} is an action on one's own"
    return action + _ALL


def checked(patterns: object, what: str) -> tuple[str, ...]:
    """Patterns, each once, if that is what `patterns` is; or a refusal that names the first that is not one.
    `what` is the field they were sent as."""
    if not isinstance(patterns, list) or len(patterns) > PATTERNS_MAX:
        raise Invalid(f"{what} is a list of at most {PATTERNS_MAX} patterns, each noun.verb with * for either part",
                      param=what)
    for pattern in patterns:
        if not isinstance(pattern, str) or not _PATTERN.fullmatch(pattern):
            raise Invalid(f"{pattern!r} is not a pattern: noun.verb, where the verb is {', '.join(VERBS)}, or * for "
                          f"either part, as in providers.* or *.read; with {_ALL} for what is everyone's, as in "
                          f"sessions.read{_ALL}", param=what)
    return tuple(dict.fromkeys(patterns))


def known(patterns: Sequence[str], actions: Collection[str], what: str) -> None:
    """Refuse a pattern that matches none of the actions there are: what could never allow anything is a mistake
    (a misspelt noun), and is said, not kept."""
    for pattern in patterns:
        if not any(_covers(pattern, action) for action in actions):
            raise Invalid(f"{pattern!r} matches no action of this installation: GET /v1/permissions lists them",
                          param=what)


def _covers(pattern: str, other: str) -> bool:
    """Whether everything `other` matches, `pattern` matches too. `other` is an action, or a pattern."""
    (named, _, scope), (other_named, _, other_scope) = pattern.partition(":"), other.partition(":")
    (noun, verb), (other_noun, other_verb) = named.split("."), other_named.split(".")
    return noun in ("*", other_noun) and verb in ("*", other_verb) and (bool(scope) or not other_scope)


def allows(patterns: Sequence[str], action: str) -> bool:
    """Whether one of these patterns matches an action."""
    return any(_covers(pattern, action) for pattern in patterns)


def within(patterns: Sequence[str], mine: Sequence[str]) -> bool:
    """Whether `patterns` allow nothing that `mine` do not: what someone who holds `mine` may give."""
    return all(any(_covers(held, pattern) for held in mine) for pattern in patterns)
