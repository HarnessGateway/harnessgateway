"""Links to a session's files that a browser opens by itself. A link is a random token, of which only a hash is
kept, with whose it is, the session it opens, the key it was made with, and until when. It opens that session for
as long as its time lasts and the key it was made with is good: a revoked key's links end with it."""

from datetime import UTC, datetime, timedelta

from harnessgateway.ids import fingerprint, new_token
from harnessgateway.store.db import Database
from harnessgateway.store.keys import LIVE


class Views:
    def __init__(self, db: Database) -> None:
        self._db = db

    async def make(self, org_id: str, session_id: str, *, by: str, key: str | None,
                   lasts_s: int) -> tuple[str, datetime]:
        """A new link to a session's files, made by `by` with the key `key`: its token, shown this once, and when
        it ends."""
        token, ends = new_token(), datetime.now(UTC) + timedelta(seconds=lasts_s)
        await self._db.run(org_id, "INSERT INTO views (token_hash, org_id, session_id, subject, key_id, expires_at) "
                                   "VALUES (%s, %s, %s, %s, %s, %s)",
                           [fingerprint(token), org_id, session_id, by, key, ends])
        return token, ends

    async def opens(self, token: str) -> tuple[str, str] | None:
        """The organization and the session a token opens now; None when it is no token, is past its time, or was
        made with a key that is no longer good."""
        row = await self._db.one(None, (
            "SELECT v.org_id, v.session_id FROM views v WHERE v.token_hash = %s AND v.expires_at > now() AND "
            f"(v.key_id IS NULL OR EXISTS (SELECT 1 FROM keys k WHERE k.id = v.key_id AND {LIVE}))"),
            [fingerprint(token)])
        return (row["org_id"], row["session_id"]) if row else None

    async def expire(self) -> None:
        """Forget the links that are past their time."""
        await self._db.run(None, "DELETE FROM views WHERE expires_at < now()")
