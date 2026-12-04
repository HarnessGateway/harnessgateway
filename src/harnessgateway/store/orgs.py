"""Organizations. A community installation has one, made when it starts; the core has no route that makes another.
An edition with many makes each here, so that an organization is one thing whichever layer made it."""
from dataclasses import dataclass
from datetime import datetime

from psycopg import errors

from harnessgateway.errors import Conflict, Invalid
from harnessgateway.store.db import Connection, Database

NAME_MAX = 200
_COLUMNS = "id, name, created_at"


@dataclass(frozen=True)
class Org:
    id: str
    name: str
    created_at: datetime


def check_name(value: object) -> str:
    """An organization's name, as it was typed without what surrounds it."""
    name = value.strip() if isinstance(value, str) else ""
    if not 0 < len(name) <= NAME_MAX or not name.isprintable():
        raise Invalid(f"name is 1 to {NAME_MAX} characters, on one line", param="name")
    return name


class Orgs:
    def __init__(self, db: Database) -> None:
        self._db = db

    async def all(self) -> list[str]:
        """Every organization's id."""
        return [row["id"] for row in await self._db.all(None, "SELECT id FROM orgs ORDER BY id")]

    async def every(self) -> list[Org]:
        """Every organization, oldest first."""
        return [Org(**row) for row in await self._db.all(None, f"SELECT {_COLUMNS} FROM orgs ORDER BY created_at, id")]

    async def get(self, org_id: str) -> Org | None:
        row = await self._db.one(org_id, f"SELECT {_COLUMNS} FROM orgs WHERE id = %s", [org_id])
        return Org(**row) if row else None

    async def ensure(self, org_id: str, name: str) -> None:
        """Make an organization, unless one of that id is there: it is then left as it is."""
        await self._db.run(None, "INSERT INTO orgs (id, name) VALUES (%s, %s) ON CONFLICT DO NOTHING",
                           [org_id, check_name(name)])

    async def create(self, conn: Connection, org_id: str, name: object) -> None:
        """Make an organization in the caller's transaction: it is there with whatever else that transaction
        makes (its first user, say), or not at all. One of that id is refused."""
        try:
            async with conn.transaction():
                await conn.execute("INSERT INTO orgs (id, name) VALUES (%s, %s)", [org_id, check_name(name)])
        except errors.UniqueViolation:
            raise Conflict(f"there is already an organization {org_id}") from None

    async def rename(self, conn: Connection, org_id: str, name: object) -> None:
        await conn.execute("UPDATE orgs SET name = %s WHERE id = %s", [check_name(name), org_id])
