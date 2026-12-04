"""Identities and the logins users hold. An identity is a row with a kind, a name, and a role; a user's password is
kept as its hash, and a login as the hash of its token. Every change is told inside its transaction."""

import asyncio
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from psycopg import errors

from harnessgateway.domain import identity
from harnessgateway.domain import password as passwords
from harnessgateway.domain.change import Change
from harnessgateway.domain.principal import Principal
from harnessgateway.errors import Conflict, NotFound, Throttled, Unauthorized
from harnessgateway.ids import fingerprint
from harnessgateway.store.db import Connection, Database, Tell

NO_MATCH = "that name and password do not match"          # said of a wrong name and of a wrong password alike
_COLUMNS = "id, org_id, kind, name, email, role, password IS NOT NULL AS has_password, active, created_by, created_at"
_CHANGEABLE = ("name", "email", "role", "active")


@dataclass(frozen=True)
class Identity:
    id: str
    org_id: str
    kind: str                                  # user | service_account
    name: str                                  # what a user signs in with; what a service account is called
    email: str | None
    role: str
    has_password: bool
    active: bool
    created_by: str
    created_at: datetime

    def shown(self) -> dict[str, Any]:
        """The identity as the API shows it. Never its password, nor its hash."""
        return {"id": self.id, "object": "identity", "kind": self.kind, "name": self.name, "email": self.email,
                "role": self.role, "active": self.active, "has_password": self.has_password,
                "created_by": self.created_by, "created_at": self.created_at.isoformat()}


class Identities:
    def __init__(self, db: Database, tell: Tell) -> None:
        self._db = db
        self._tell = tell
        self._nobody: str | None = None            # a hash no password matches: what a wrong name is tried against

    async def any(self, org_id: str) -> bool:
        """Whether the organization has a user yet: one that has none is not set up."""
        return await self._db.one(org_id, "SELECT 1 FROM identities WHERE org_id = %s AND kind = %s LIMIT 1",
                                  [org_id, identity.USER]) is not None

    async def create(self, conn: Connection, org_id: str, *, kind: str, name: object, role: str, by: str,
                     email: object = None, password: object = None) -> Identity:
        """Make an identity. A name the organization has, however it is written, is refused. Only a user has a
        password."""
        assert kind in identity.KINDS and (password is None or kind == identity.USER), "only a user signs in"
        checked, address = identity.check_name(name), identity.check_email(email)
        kept = await asyncio.to_thread(passwords.hashed, identity.check_password(password)) if password is not None \
            else None
        try:
            async with conn.transaction():
                row = await (await conn.execute(
                    "INSERT INTO identities (id, org_id, kind, name, email, role, password, created_by) "
                    f"VALUES (%s, %s, %s, %s, %s, %s, %s, %s) RETURNING {_COLUMNS}",
                    [identity.new_id(kind), org_id, kind, checked, address, role, kept, by])).fetchone()
        except errors.UniqueViolation:
            raise Conflict(f"there is already an identity named {checked!r}", param="name") from None
        assert row is not None
        made = Identity(**row)
        await self._tell(conn, Change("identities.created", org_id, by, made.id,
                                      {"kind": kind, "name": made.name, "role": role}))
        return made

    async def get(self, conn: Connection, org_id: str, identity_id: str) -> Identity:
        row = await (await conn.execute(f"SELECT {_COLUMNS} FROM identities WHERE org_id = %s AND id = %s",
                                        [org_id, identity_id])).fetchone()
        if row is None:
            raise NotFound(f"there is no identity {identity_id}")
        return Identity(**row)

    async def find(self, conn: Connection, org_id: str, name: str) -> Identity | None:
        """The organization's identity of this name, however it is written; None when there is none."""
        row = await (await conn.execute(
            f"SELECT {_COLUMNS} FROM identities WHERE org_id = %s AND lower(name) = lower(%s)",
            [org_id, name])).fetchone()
        return Identity(**row) if row else None

    async def with_email(self, conn: Connection, org_id: str, email: str) -> Identity | None:
        """The organization's identity with this email address, however it is written: the oldest, when several
        have it. It is how an edition ties someone its identity provider names to who they are here."""
        row = await (await conn.execute(
            f"SELECT {_COLUMNS} FROM identities WHERE org_id = %s AND lower(email) = lower(%s) ORDER BY id LIMIT 1",
            [org_id, email])).fetchone()
        return Identity(**row) if row else None

    async def all(self, conn: Connection, org_id: str, *, kind: str | None = None) -> list[Identity]:
        """The organization's identities, oldest first; with `kind`, those of that kind."""
        rows = await (await conn.execute(
            f"SELECT {_COLUMNS} FROM identities WHERE org_id = %s AND (%s::text IS NULL OR kind = %s) ORDER BY id",
            [org_id, kind, kind])).fetchall()
        return [Identity(**row) for row in rows]

    async def change(self, conn: Connection, org_id: str, identity_id: str, *, by: str, **fields: Any) -> Identity:
        """Change an identity's name, email, role, or whether it is active. One made inactive loses its logins at
        once, and its keys are refused for as long as it stays so."""
        assert set(fields) <= set(_CHANGEABLE), sorted(set(fields) - set(_CHANGEABLE))
        if "name" in fields:
            fields["name"] = identity.check_name(fields["name"])
        if "email" in fields:
            fields["email"] = identity.check_email(fields["email"])
        if fields:
            await self._one_at_a_time(conn, org_id)
            before = await self.get(conn, org_id, identity_id)
            try:
                async with conn.transaction():
                    await conn.execute(
                        f"UPDATE identities SET {', '.join(f'{name} = %s' for name in fields)} WHERE org_id = %s "
                        "AND id = %s", [*fields.values(), org_id, identity_id])
            except errors.UniqueViolation:
                raise Conflict(f"there is already an identity named {fields['name']!r}", param="name") from None
            await self._keeps_an_admin(conn, before)
            if fields.get("active") is False:
                await conn.execute("DELETE FROM logins WHERE identity = %s", [identity_id])
            await self._tell(conn, Change("identities.changed", org_id, by, identity_id, dict(fields)))
        return await self.get(conn, org_id, identity_id)

    async def set_password(self, conn: Connection, org_id: str, identity_id: str, password: object, *, by: str,
                           keep: str | None = None) -> None:
        """Give a user a new password. Every login of theirs ends, but the one whose token is `keep`."""
        found = await self.get(conn, org_id, identity_id)
        assert found.kind == identity.USER, "only a user signs in"
        kept = await asyncio.to_thread(passwords.hashed, identity.check_password(password))
        await conn.execute("UPDATE identities SET password = %s, failures = 0, locked_until = NULL WHERE id = %s",
                           [kept, identity_id])
        await conn.execute("DELETE FROM logins WHERE identity = %s AND token_hash <> %s",
                           [identity_id, fingerprint(keep) if keep else ""])
        await self._tell(conn, Change("identities.password_changed", org_id, by, identity_id))

    async def remove(self, conn: Connection, org_id: str, identity_id: str, *, by: str) -> None:
        """Remove an identity, and its logins with it. Its keys are the caller's to revoke in the same transaction
        (`Platform.remove_identity` does both)."""
        await self._one_at_a_time(conn, org_id)
        before = await self.get(conn, org_id, identity_id)
        await conn.execute("DELETE FROM identities WHERE org_id = %s AND id = %s", [org_id, identity_id])
        await self._keeps_an_admin(conn, before)
        await self._tell(conn, Change("identities.deleted", org_id, by, identity_id))

    @staticmethod
    async def _one_at_a_time(conn: Connection, org_id: str) -> None:
        """Hold the organization for the rest of the transaction: two changes of who its admins are, made at once,
        are made one after the other, so neither is checked against what the other is about to undo."""
        await conn.execute("SELECT id FROM orgs WHERE id = %s FOR UPDATE", [org_id])

    @staticmethod
    async def _keeps_an_admin(conn: Connection, before: Identity) -> None:
        """Refuse a change to an admin that leaves their organization with no user who is an active admin: the one
        who can undo everything else is never the one removed. A service account signs in nowhere, and is no way
        back in. `before` is the identity as it was. Raising undoes the change, with its transaction."""
        if not (before.kind == identity.USER and before.role == identity.ADMIN and before.active):
            return
        left = await (await conn.execute(
            "SELECT 1 FROM identities WHERE org_id = %s AND kind = %s AND role = %s AND active LIMIT 1",
            [before.org_id, identity.USER, identity.ADMIN])).fetchone()
        if left is None:
            raise Conflict("an organization keeps an admin: this is its last active one. Make someone else an admin "
                           "first")

    async def named(self, name: str) -> Identity | None:
        """The one active user of this name in the installation; None when there is none, or more than one."""
        rows = await self._db.all(None, f"SELECT {_COLUMNS} FROM identities WHERE lower(name) = lower(%s) AND "
                                        "kind = %s AND active LIMIT 2", [name, identity.USER])
        return Identity(**rows[0]) if len(rows) == 1 else None

    async def signed_in(self, name: object, password: object) -> Identity:
        """The user this name and password are, or a refusal that says the same of a wrong name as of a wrong
        password. After too many wrong passwords in a row, none is tried for a while: not the right one either."""
        found = await self.named(name) if isinstance(name, str) and name else None
        given = password if isinstance(password, str) else ""
        if found is None:                          # as long as a real try takes, so the time says nothing either
            self._nobody = self._nobody or await asyncio.to_thread(passwords.hashed, secrets.token_urlsafe(16))
            await asyncio.to_thread(passwords.matches, self._nobody, given)
            raise Unauthorized(NO_MATCH)
        async with self._db.tx(found.org_id) as conn:                  # the count is kept, whatever is said after
            row = await (await conn.execute(
                "SELECT password, COALESCE(locked_until > now(), false) AS locked FROM identities WHERE id = %s "
                "FOR UPDATE", [found.id])).fetchone()
            assert row is not None
            right = not row["locked"] and await asyncio.to_thread(passwords.matches, row["password"], given)
            if right:
                await conn.execute("UPDATE identities SET failures = 0, locked_until = NULL WHERE id = %s", [found.id])
            elif not row["locked"]:
                await conn.execute(
                    "UPDATE identities SET failures = CASE WHEN failures + 1 >= %s THEN 0 ELSE failures + 1 END, "
                    "locked_until = CASE WHEN failures + 1 >= %s THEN now() + make_interval(secs => %s) END "
                    "WHERE id = %s", [identity.FAILURES_MAX, identity.FAILURES_MAX, identity.LOCKED_S, found.id])
        if row["locked"]:
            raise Throttled("too many wrong passwords for this name: try again in a few minutes")
        if not right:
            raise Unauthorized(NO_MATCH)
        return found


class Logins:
    def __init__(self, db: Database, tell: Tell) -> None:
        self._db = db
        self._tell = tell

    async def begin(self, conn: Connection, org_id: str, identity_id: str) -> tuple[str, datetime]:
        """Begin a login for a user, however they proved who they are: a password, or an edition's own way. Its
        token, which is never available again, and when it ends. It is told as a change: who signed in, and never
        with what."""
        token = identity.LOGIN + secrets.token_urlsafe(32)
        ends = datetime.now(UTC) + timedelta(seconds=identity.LOGIN_LASTS_S)
        await conn.execute("INSERT INTO logins (token_hash, org_id, identity, expires_at) VALUES (%s, %s, %s, %s)",
                           [fingerprint(token), org_id, identity_id, ends])
        await self._tell(conn, Change("identities.signed_in", org_id, identity_id, identity_id))
        return token, ends

    async def who(self, token: str) -> Principal | None:
        """Whose login this token is: when it is known, has not ended, and its user is active. Otherwise None."""
        if not token.startswith(identity.LOGIN):
            return None
        row = await self._db.one(None, "SELECT l.org_id, l.identity, i.role FROM logins l JOIN identities i ON "
                                       "i.id = l.identity WHERE l.token_hash = %s AND l.expires_at > now() "
                                       "AND i.active",
                                 [fingerprint(token)])
        return Principal(row["org_id"], row["identity"], role=row["role"]) if row else None

    async def end(self, conn: Connection, token: str) -> bool:
        """End a login. Whether there was one."""
        ended = await (await conn.execute("DELETE FROM logins WHERE token_hash = %s RETURNING org_id, identity",
                                          [fingerprint(token)])).fetchone()
        if ended is not None:
            await self._tell(conn, Change("identities.signed_out", ended["org_id"], ended["identity"],
                                          ended["identity"]))
        return ended is not None

    async def expire(self) -> None:
        """Forget the logins that have ended."""
        await self._db.run(None, "DELETE FROM logins WHERE expires_at <= now()")
