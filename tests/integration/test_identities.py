"""Identities and signing in. A new installation is set up once: its first user chooses a name and a password, and is
its admin. A user signs in with those and holds a login; a program holds an API key, which acts as the identity it
belongs to and stops when that identity does. A password is never kept, shown, or guessable at speed."""

import io
import os
from pathlib import Path

import pytest

from harnessgateway import serve
from harnessgateway.domain import identity
from harnessgateway.errors import Conflict
from harnessgateway.platform import Platform
from harnessgateway.store.db import Database
from harnessgateway.testing import platform_on, public, settings_for
from tests.integration.conftest import ADMIN, ORG, SAMPLE

NAME, PASSWORD = "ada", "correct horse battery"


async def set_up(platform: Platform) -> dict:
    async with public(platform) as http:
        made = await http.post("/v1/setup", json={"name": NAME, "password": PASSWORD})
    assert made.status_code == 200, made.text
    return made.json()


async def test_a_new_installation_is_set_up_once_and_its_first_user_is_its_admin(fresh: Platform):
    async with public(fresh) as http:
        assert (await http.get("/v1/setup")).json() == {"object": "setup", "needed": True}
        for wrong, param in (({"name": "", "password": PASSWORD}, "name"), ({"name": NAME, "password": "short"}, "password"),
                             ({"name": NAME}, "password"), ({"name": NAME, "password": PASSWORD, "role": "admin"}, "role")):
            refused = await http.post("/v1/setup", json=wrong)
            assert (refused.status_code, refused.json()["error"]["param"]) == (400, param), refused.text
        made = (await http.post("/v1/setup", json={"name": NAME, "password": PASSWORD})).json()
        assert made["object"] == "login" and made["token"].startswith("hgu_") and made["expires_at"] > 0
        assert (made["identity"]["kind"], made["identity"]["role"], made["identity"]["name"]) == ("user", "admin", NAME)
        assert made["identity"]["id"].startswith("user_") and made["identity"]["has_password"] is True
        assert PASSWORD not in str(made) and "argon2" not in str(made)       # neither the password nor its hash is shown
        assert (await http.get("/v1/setup")).json()["needed"] is False
        again = await http.post("/v1/setup", json={"name": "eve", "password": PASSWORD})
        assert again.status_code == 409 and "already set up" in again.json()["error"]["message"]
    kept = str(await fresh.db.all(None, "SELECT * FROM identities")) + str(await fresh.db.all(None, "SELECT * FROM logins"))
    assert PASSWORD not in kept and made["token"] not in kept              # neither is ever kept: a hash of each is


async def test_a_user_signs_in_with_their_name_and_password_and_signs_out(fresh: Platform):
    first = await set_up(fresh)
    async with public(fresh) as http:
        for name, password in ((NAME, "not the password"), ("nobody", PASSWORD), (NAME, ""), ("", "")):
            refused = await http.post("/v1/login", json={"name": name, "password": password})
            assert refused.status_code == 401 and refused.json()["error"]["message"] == "that name and password do not match"
        signed = (await http.post("/v1/login", json={"name": NAME.upper(), "password": PASSWORD})).json()      # a name, however it is typed
        assert signed["token"].startswith("hgu_") and signed["token"] != first["token"] and signed["identity"] == first["identity"]
    async with public(fresh, signed["token"]) as mine:
        me = (await mine.get("/v1/me")).json()
        assert (me["identity"]["name"], me["role"], me["key"], me["organization"]) == (NAME, "admin", None, ORG)
        assert {"responses.write", "providers.read", "keys.write", "usage.read"} <= set(me["allows"])
        assert me["version"] and me["contract"] and "isolation" in me and me["extensions"] is not None
        assert (await mine.delete("/v1/login")).json() == {"object": "login", "ended": True}
        assert (await mine.get("/v1/me")).status_code == 401                 # the login is over where it was made
    async with public(fresh, first["token"]) as other:
        assert (await other.get("/v1/me")).status_code == 200               # and another login of theirs is not


async def test_guessing_a_password_is_slowed_then_stopped_for_a_while(fresh: Platform):
    await set_up(fresh)
    async with public(fresh) as http:
        for _ in range(identity.FAILURES_MAX):
            assert (await http.post("/v1/login", json={"name": NAME, "password": "a wrong guess"})).status_code == 401
        locked = await http.post("/v1/login", json={"name": NAME, "password": PASSWORD})     # the right one too, meanwhile
        assert locked.status_code == 429 and "try again" in locked.json()["error"]["message"]
        await fresh.db.run(None, "UPDATE identities SET locked_until = now() - interval '1 second'")
        assert (await http.post("/v1/login", json={"name": NAME, "password": PASSWORD})).status_code == 200
        counted = await fresh.db.one(None, "SELECT failures, locked_until FROM identities")
        assert (counted["failures"], counted["locked_until"]) == (0, None)   # signing in starts the count again


async def test_changing_a_password_takes_the_one_before_it_and_ends_every_other_login(fresh: Platform):
    first = await set_up(fresh)
    async with public(fresh) as http:
        second = (await http.post("/v1/login", json={"name": NAME, "password": PASSWORD})).json()
    async with public(fresh, second["token"]) as mine:
        wrong = await mine.put("/v1/me/password", json={"current": "not it", "password": "a new long password"})
        assert wrong.status_code == 403 and wrong.json()["error"]["param"] == "current"
        weak = await mine.put("/v1/me/password", json={"current": PASSWORD, "password": "short"})
        assert weak.status_code == 400 and weak.json()["error"]["param"] == "password"
        assert (await mine.put("/v1/me/password", json={"current": PASSWORD, "password": "a new long password"})).status_code == 200
        assert (await mine.get("/v1/me")).status_code == 200                 # the login that changed it goes on
    async with public(fresh, first["token"]) as other:
        assert (await other.get("/v1/me")).status_code == 401
    async with public(fresh) as http:
        assert (await http.post("/v1/login", json={"name": NAME, "password": PASSWORD})).status_code == 401
        assert (await http.post("/v1/login", json={"name": NAME, "password": "a new long password"})).status_code == 200


async def test_an_api_key_acts_as_the_identity_it_belongs_to_and_stops_when_that_identity_does(fresh: Platform):
    first = await set_up(fresh)
    who = first["identity"]["id"]
    async with public(fresh, first["token"]) as mine:
        made = (await mine.post("/v1/keys", json={"name": "my program"})).json()
        assert made["key"].startswith("hg_") and made["subject"] == who and made["created_by"] == who
        refused = await mine.delete("/v1/login")
        assert refused.status_code == 200
    async with public(fresh, made["key"]) as program:
        me = (await program.get("/v1/me")).json()
        assert (me["identity"]["id"], me["key"]) == (who, made["id"])
        ended = await program.delete("/v1/login")                              # a key is revoked, not signed out
        assert ended.status_code == 400 and "revoked" in ended.json()["error"]["message"]
        changed = await program.put("/v1/me/password", json={"current": PASSWORD, "password": "a new long password"})
        assert changed.status_code == 403                                      # a program never changes a person's password
        await fresh.db.run(None, "UPDATE identities SET active = false")
        assert (await program.get("/v1/me")).status_code == 401               # the identity stopped: so did its key,
    async with public(fresh) as http:
        assert (await http.post("/v1/login", json={"name": NAME, "password": PASSWORD})).status_code == 401      # and its password


async def test_only_a_user_signs_in_and_a_service_account_never_does(platform: Platform):
    async with platform.db.tx(ORG) as conn:
        account = await platform.identities.create(conn, ORG, kind=identity.SERVICE_ACCOUNT, name="nightly job",
                                                   role="admin", by=ADMIN)
        await conn.execute("UPDATE identities SET password = %s WHERE id = %s", ["anything", account.id])
    assert account.id.startswith("svc_") and account.shown()["kind"] == "service_account"
    async with public(platform) as http:
        assert (await http.post("/v1/login", json={"name": "nightly job", "password": "anything"})).status_code == 401
    _, key = await platform.keys.create(ORG, "its key", by=ADMIN, subject=account.id)
    async with public(platform, key) as program:
        assert (await program.get("/v1/me")).json()["identity"]["id"] == account.id


async def test_identities_are_kept_whole_and_told_apart_by_name(platform: Platform):
    async with platform.db.tx(ORG) as conn:
        made = await platform.identities.create(conn, ORG, kind=identity.USER, name="Grace", role="admin", by=ADMIN,
                                                email="grace@example.com", password=PASSWORD)
        assert (made.name, made.email, made.has_password, made.active, made.created_by) == ("Grace", "grace@example.com", True, True, ADMIN)
        assert (await platform.identities.find(conn, ORG, "grace")).id == made.id
        assert (await platform.identities.with_email(conn, ORG, "GRACE@example.com")).id == made.id      # however it is written
        assert await platform.identities.with_email(conn, ORG, "nobody@example.com") is None
        assert await platform.identities.with_email(conn, "org_other", "grace@example.com") is None      # another's is its own
        assert [each.name for each in await platform.identities.all(conn, ORG, kind=identity.USER)] == ["admin", "Grace"]
    for taken in ("grace", "GRACE", "admin"):
        try:
            async with platform.db.tx(ORG) as conn:
                await platform.identities.create(conn, ORG, kind=identity.USER, name=taken, role="admin", by=ADMIN)
        except Exception as refused:
            assert getattr(refused, "status", 0) == 409 and "already" in str(refused)
        else:
            raise AssertionError(f"{taken} was made twice")
    async with platform.db.tx(ORG) as conn:
        changed = await platform.identities.change(conn, ORG, made.id, by=ADMIN, role="member", active=False)
        assert (changed.role, changed.active) == ("member", False)


async def test_removing_an_identity_revokes_its_keys_and_ends_its_logins_in_one_step(platform: Platform):
    async with platform.db.tx(ORG) as conn:
        made = await platform.identities.create(conn, ORG, kind=identity.USER, name="temp", role="admin", by=ADMIN,
                                                password=PASSWORD)
        token, _ = await platform.logins.begin(conn, ORG, made.id)
    _, key = await platform.keys.create(ORG, "temp's key", by=made.id, subject=made.id)
    async with platform.db.tx(ORG) as conn:
        await platform.remove_identity(conn, ORG, made.id, by=ADMIN)
    for credential in (token, key):
        async with public(platform, credential) as theirs:
            assert (await theirs.get("/v1/me")).status_code == 401
    keys = await platform.keys.all(ORG, subject=made.id)
    assert len(keys) == 1 and keys[0].revoked_at is not None                  # the key's row stays, to say whose it was


async def test_a_password_is_reset_on_the_host_when_it_is_lost(fresh: Platform, monkeypatch):
    first = await set_up(fresh)
    new = await serve.new_password(fresh, NAME, io.StringIO(""))              # nothing given: one is made, and returned
    assert len(new) >= 20
    async with public(fresh, first["token"]) as old:
        assert (await old.get("/v1/me")).status_code == 401                  # whoever held a login no longer does
    async with public(fresh) as http:
        assert (await http.post("/v1/login", json={"name": NAME, "password": new})).status_code == 200
    given = await serve.new_password(fresh, NAME, io.StringIO("typed on the host\n"))
    assert given == "typed on the host"
    for wrong, why in (("nobody", "there is no user named"), (NAME, "password is 8")):
        try:
            await serve.new_password(fresh, wrong, io.StringIO("short\n" if wrong == NAME else ""))
        except Exception as refused:
            assert why in str(refused)
        else:
            raise AssertionError("it was not refused")


async def test_an_organization_never_loses_its_last_admin(platform: Platform):
    """Whatever else is allowed, the one who can undo everything else is kept: demoted, made inactive, or removed,
    the last active admin is refused, and nothing of the attempt is kept."""
    for attempt in ({"role": "member"}, {"active": False}):
        with pytest.raises(Conflict, match="keeps an admin"):
            async with platform.db.tx(ORG) as conn:
                await platform.identities.change(conn, ORG, ADMIN, by=ADMIN, **attempt)
    with pytest.raises(Conflict, match="keeps an admin"):
        async with platform.db.tx(ORG) as conn:
            await platform.remove_identity(conn, ORG, ADMIN, by=ADMIN)
    async with platform.db.tx(ORG) as conn:
        kept = await platform.identities.get(conn, ORG, ADMIN)
        assert (kept.role, kept.active) == ("admin", True)
        second = await platform.identities.create(conn, ORG, kind=identity.USER, name="second", role="admin", by=ADMIN)
        account = await platform.identities.create(conn, ORG, kind=identity.SERVICE_ACCOUNT, name="robot", role="admin", by=ADMIN)
    async with platform.db.tx(ORG) as conn:                                # with another admin there, the first may go
        await platform.identities.change(conn, ORG, ADMIN, by=second.id, role="member")
    with pytest.raises(Conflict, match="keeps an admin"):                  # a service account signs in nowhere: it is
        async with platform.db.tx(ORG) as conn:                            # no way back in, and does not count
            await platform.remove_identity(conn, ORG, second.id, by=ADMIN)
    async with platform.db.tx(ORG) as conn:
        await platform.remove_identity(conn, ORG, account.id, by=second.id)


async def test_signing_in_and_out_are_told_as_changes_and_never_with_a_token(db: Database, tmp_path: Path):
    """An edition's audit log says who signed in, and when: so both are told, inside their transactions."""
    platform = await platform_on(db, settings_for(os.environ["HG_TEST_DATABASE_URL"], tmp_path, HG_EXTENSIONS=SAMPLE,
                                                  HG_BLOBS="memory://anywhere"))
    first = await set_up(platform)
    who = first["identity"]["id"]
    async with public(platform) as http:
        again = (await http.post("/v1/login", json={"name": NAME, "password": PASSWORD})).json()
        assert (await http.post("/v1/login", json={"name": NAME, "password": "wrong, and no change"})).status_code == 401
    async with public(platform, again["token"]) as mine:
        assert (await mine.delete("/v1/login")).status_code == 200
    rows = await platform.db.all(None, "SELECT name, target, by FROM sample_audit ORDER BY id")
    assert [(row["name"], row["target"], row["by"]) for row in rows] == [
        ("identities.created", who, "setup"), ("identities.signed_in", who, who), ("identities.signed_in", who, who),
        ("identities.signed_out", who, who)]
    everything = str(await platform.db.all(None, "SELECT * FROM sample_audit"))
    assert first["token"] not in everything and again["token"] not in everything and PASSWORD not in everything


async def test_the_core_serves_admins_alone_and_any_other_role_waits_for_an_edition_to_say_what_it_allows(platform: Platform):
    """An edition gives roles their meaning. Without one that does (the core by itself, or an edition that was taken
    away), an identity of any other role is refused everything: nobody is ever let do more because less is loaded."""
    if platform.extensions.give_roles:
        pytest.skip("an edition that says what each role allows is loaded: this is the core without one")
    async with platform.db.tx(ORG) as conn:
        await platform.identities.create(conn, ORG, kind=identity.USER, name="mel", role="member", by=ADMIN, password=PASSWORD)
        account = await platform.identities.create(conn, ORG, kind=identity.SERVICE_ACCOUNT, name="robot", role="developer", by=ADMIN)
    _, its_key = await platform.keys.create(ORG, "robot's", by=ADMIN, subject=account.id)
    async with public(platform) as http:
        token = (await http.post("/v1/login", json={"name": "mel", "password": PASSWORD})).json()["token"]
    for credential, role in ((token, "member"), (its_key, "developer")):
        async with public(platform, credential) as theirs:
            me = (await theirs.get("/v1/me")).json()                           # who they are is still answered,
            assert (me["role"], me["allows"]) == (role, ["me.read"])           # and that they may do nothing else
            for method, path in (("GET", "/v1/providers"), ("POST", "/v1/responses"), ("GET", "/v1/sessions"), ("POST", "/v1/keys")):
                refused = await theirs.request(method, path, json={})
                assert refused.status_code == 403, (path, refused.text)
                assert refused.json()["error"]["message"] == (f"role {role} is given what it allows by an edition, and none is "
                                                              "loaded: the core serves its admins")
    _, admins = await platform.keys.create(ORG, "the admin's", by=ADMIN, subject=ADMIN)
    async with public(platform, admins) as mine:
        assert (await mine.get("/v1/providers")).status_code == 200            # an admin is an admin, with any edition or none
