"""Identities as rules of values: what a name and a password must be, what kind an id says it is, and that a
password is kept only as a hash that it alone matches."""

import pytest

from harnessgateway.domain import identity, password
from harnessgateway.errors import Invalid


def test_a_name_is_text_someone_can_type_and_be_told_apart_by():
    for good in ("ada", "Ada Lovelace", "ada@example.com", "a", "x" * 200):
        assert identity.check_name(good) == good
    assert identity.check_name("  ada  ") == "ada"                 # as it is typed, without what surrounds it
    for bad in ("", "   ", "x" * 201, "a\nb", "a\x00b", None, 7, ["ada"]):
        with pytest.raises(Invalid) as refused:
            identity.check_name(bad)
        assert refused.value.param == "name"


def test_a_password_is_long_enough_to_be_worth_guessing_at_and_is_never_trimmed():
    assert identity.check_password(" eight chars and spaces ") == " eight chars and spaces "
    for bad in ("", "seven77", "x" * 201, None, 12345678):
        with pytest.raises(Invalid) as refused:
            identity.check_password(bad)
        assert refused.value.param == "password"


def test_an_email_is_optional_and_when_given_it_is_one():
    assert identity.check_email(None) is None
    assert identity.check_email("Ada@Example.com") == "Ada@Example.com"
    for bad in ("", "ada", "@example.com", "ada@", "a b@example.com", "x" * 321, 7):
        with pytest.raises(Invalid) as refused:
            identity.check_email(bad)
        assert refused.value.param == "email"


def test_an_id_says_which_kind_of_identity_it_is():
    user, account = identity.new_id(identity.USER), identity.new_id(identity.SERVICE_ACCOUNT)
    assert user.startswith("user_") and account.startswith("svc_") and user != identity.new_id(identity.USER)
    assert (identity.kind_of(user), identity.kind_of(account)) == (identity.USER, identity.SERVICE_ACCOUNT)
    for other in ("owner", "host", "platform", "key_01", "", "user"):
        assert identity.kind_of(other) is None
    with pytest.raises(AssertionError):
        identity.new_id("robot")


def test_a_password_is_kept_as_a_hash_that_only_it_matches():
    kept = password.hashed("correct horse battery")
    assert "correct horse" not in kept and kept != password.hashed("correct horse battery")      # salted: never twice the same
    assert password.matches(kept, "correct horse battery")
    assert not password.matches(kept, "correct horse batterY")
    for broken in ("", "not a hash", None):                    # what is no hash matches nothing, and raises nothing
        assert not password.matches(broken, "correct horse battery")
