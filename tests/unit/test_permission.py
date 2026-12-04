"""Permissions: what an action is, what a pattern allows, and what is no wider than something else. Rules of values
alone."""

import pytest

from harnessgateway.domain.permission import ANYONE, VERBS, allows, checked, everyones, is_action, known, within
from harnessgateway.errors import Invalid

OWN, EVERYTHING = ("*.*",), ("*.*:all",)


def test_an_action_is_a_noun_and_one_of_three_verbs_and_everyones_is_the_same_action_with_a_scope():
    assert VERBS == ("use", "read", "write", "delete") and ANYONE == "me.read"     # what nobody is ever limited away from
    assert everyones("sessions.read") == "sessions.read:all"
    for action in ("providers.read", "service_accounts.write", "keys.delete", "sessions.delete:all"):
        assert is_action(action), action
    for wrong in ("providers", "providers.list", "providers.*", "*.read", "Providers.read", "providers.read:mine",
                  "providers.read:", "sessions.read_all", "providers.read.more", "", 5):
        assert not is_action(wrong), wrong


@pytest.mark.parametrize(("patterns", "action", "may"), [
    (EVERYTHING, "providers.write", True), (EVERYTHING, "sessions.read:all", True),
    (OWN, "providers.delete", True), (OWN, "sessions.read", True),
    (OWN, "sessions.read:all", False),                              # everything of one's own is not everyone's
    (("*.read",), "providers.read", True), (("*.read",), "providers.write", False),
    (("*.read",), "sessions.read:all", False),                      # reading everything is not reading everyone's
    (("*.read:all",), "sessions.read:all", True), (("*.read:all",), "sessions.read", True),
    (("*.read:all",), "sessions.delete:all", False),
    (("sessions.*",), "sessions.delete", True), (("sessions.*",), "sessions.delete:all", False),
    (("sessions.*:all",), "sessions.delete:all", True), (("sessions.*:all",), "keys.delete:all", False),
    (("providers.*",), "providers.write", True), (("providers.*",), "environments.read", False),
    (("providers.write",), "providers.delete", False),              # writing is not deleting
    (("responses.read", "keys.write"), "keys.write", True), (("responses.read", "keys.write"), "keys.read", False),
    ((), "providers.read", False), (("provider.*",), "providers.read", False),
])
def test_an_action_is_allowed_when_one_pattern_matches_it(patterns, action: str, may: bool):
    assert allows(patterns, action) is may


def test_what_is_within_allows_nothing_the_other_does_not():
    assert within(("providers.read",), ("*.read",)) and within(("*.read",), ("*.read",)) and within(("providers.*", "keys.read"), OWN)
    assert within(OWN, EVERYTHING) and within(("sessions.read:all", "*.delete"), EVERYTHING) and within(("sessions.read",), ("sessions.read:all",))
    assert within((), ("providers.read",))                              # nothing is within anything
    for patterns, mine in ((("*.read",), ("providers.read",)), (("providers.*",), ("providers.read",)), (OWN, ("*.read",)),
                           (("providers.read", "keys.write"), ("*.read",)), (("*.write",), ("providers.*",)),
                           (EVERYTHING, OWN), (("sessions.read:all",), ("sessions.*",)), (("*.read:all",), ("*.read",))):
        assert not within(patterns, mine), (patterns, mine)


def test_patterns_are_checked_when_they_are_written_and_the_refusal_names_what_they_were_for():
    assert checked(["providers.*", "*.read", "providers.*", "sessions.read:all"], "scopes") == ("providers.*", "*.read", "sessions.read:all")
    for wrong in ("providers.*", ["providers"], ["*"], ["Providers.read"], ["providers.read.more"], [5], ["providers. read"],
                  ["providers.list"], ["sessions.read_all"], ["sessions.read:mine"], ["*.*:*"], ["a.read"] * 201):
        with pytest.raises(Invalid) as refusal:
            checked(wrong, "scopes")
        assert refusal.value.param == "scopes"


def test_a_pattern_that_matches_no_action_there_is_is_refused_by_name():
    actions = {"providers.read", "providers.write", "sessions.read", "sessions.read:all", ANYONE}
    known(("providers.*", "*.read", "sessions.read:all", "*.*:all", "me.read"), actions, "scopes")     # each matches something
    known(("providers.read:all",), actions, "scopes")                  # everyone's includes one's own
    for nothing in ("provders.read", "providers.delete", "*.delete", "sessions.write:all"):
        with pytest.raises(Invalid) as refusal:
            known(("providers.read", nothing), actions, "scopes")
        assert refusal.value.param == "scopes" and repr(nothing) in refusal.value.message, nothing


def test_using_a_resource_is_its_own_verb_and_reading_one_never_includes_it():
    """Whoever may use an environment names it in a model line and sees its name; opening what it holds is reading
    it. Neither is the other: a pattern says which, and `*` for the verb says both."""
    assert is_action("environments.use") and is_action("providers.use") and is_action("harnesses.use")
    assert allows(["environments.use"], "environments.use") and not allows(["environments.use"], "environments.read")
    assert not allows(["environments.read"], "environments.use") and not allows(["*.read"], "providers.use")
    assert allows(["environments.*"], "environments.use") and allows(["*.use"], "harnesses.use")
    assert within(["providers.use"], ["providers.*"]) and not within(["providers.read"], ["providers.use"])
    assert checked(["providers.use", "*.use"], "scopes") == ("providers.use", "*.use")
