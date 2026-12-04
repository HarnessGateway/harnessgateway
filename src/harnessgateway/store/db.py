"""PostgreSQL: the connection pool, the schema, transactions, and hearing what other processes announce."""

import asyncio
import contextlib
import logging
from collections import deque
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import psycopg
from psycopg import AsyncConnection, sql
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool

from harnessgateway.domain.change import Change

log = logging.getLogger(__name__)
SCHEMA = Path(__file__).parent / "schema"
_ASKED_EVERY_S = 0.2                           # how often the one hearing connection turns to a channel newly asked for
_AGAIN_AFTER_S = 1.0                           # how long it waits before it connects again, when its connection is lost
_HEARD_WITHIN_S = 5.0                          # how long a new listener waits to be heard for before it goes on unheard
CORE = "core"                                  # who owns the schema files of this package
_MIGRATING = 0x6867_6D69_6772                  # an advisory lock: one process changes the schema at a time

Connection = AsyncConnection[dict[str, Any]]
Tell = Callable[[Connection, Change], Awaitable[None]]         # how a store tells of a change, in its transaction


class NewerDatabase(Exception):
    """The database's schema was changed by a later version of the program than this one. Nothing is started."""


async def announce(conn: Connection, channel: str, text: str = "") -> None:
    """Tell every listener on a channel, when this connection's transaction commits."""
    await conn.execute("SELECT pg_notify(%s, %s)", [channel, text])


class Listener:
    """What one listener of a channel has still to hear. Two announcements that say the same, one after the other,
    are heard once: each says only that there is something to look at."""

    def __init__(self, only: str | None) -> None:
        self.only = only                           # the one text it is told of; None: everything said on its channel
        self._heard: deque[str] = deque()
        self._some = asyncio.Event()

    def tell(self, text: str) -> None:
        if not self._heard or self._heard[-1] != text:
            self._heard.append(text)
        self._some.set()

    async def next(self, timeout_s: float) -> str | None:
        """The next announcement's text; or None when none comes in time."""
        if not self._heard:
            self._some.clear()
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self._some.wait(), timeout_s)
        return self._heard.popleft() if self._heard else None


class Hearing:
    """Everything this process hears, on one connection, however many listen: a caller following a response costs
    the database nothing but a place in a list here. When the connection is lost it is made again, and every
    listener is told to look: what was announced meanwhile was not heard."""

    def __init__(self, url: str) -> None:
        self._url = url
        self._listeners: dict[str, set[Listener]] = {}
        self._heard_on: set[str] = set()           # the channels the connection listens to now
        self._task: asyncio.Task[None] | None = None

    async def add(self, channel: str, listener: Listener) -> None:
        """Have a listener hear a channel, from when this returns: nothing announced after it is missed. While
        the database cannot be reached it returns all the same, a little later: a listener that hears nothing
        looks for itself from time to time."""
        self._listeners.setdefault(channel, set()).add(listener)
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._hear())
        for _ in range(int(_HEARD_WITHIN_S / _ASKED_EVERY_S * 4)):
            if channel in self._heard_on:
                return
            await asyncio.sleep(_ASKED_EVERY_S / 4)

    def remove(self, channel: str, listener: Listener) -> None:
        self._listeners[channel].discard(listener)

    async def close(self) -> None:
        if self._task is not None:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)

    async def _hear(self) -> None:
        while True:
            self._heard_on = set()
            try:
                conn = await AsyncConnection.connect(self._url, autocommit=True)
                try:
                    while True:
                        for channel in set(self._listeners) - self._heard_on:
                            await conn.execute(sql.SQL("LISTEN {}").format(sql.Identifier(channel)))
                            self._heard_on.add(channel)
                            for listener in self._listeners[channel]:      # it may have been said while nobody heard
                                listener.tell("")
                        async for said in conn.notifies(timeout=_ASKED_EVERY_S):
                            for listener in self._listeners.get(said.channel, ()):
                                if listener.only is None or listener.only == said.payload:
                                    listener.tell(said.payload)
                finally:
                    await conn.close()
            except (psycopg.Error, OSError) as lost:
                log.warning("the connection that hears announcements was lost, and is made again: %r", lost)
                await asyncio.sleep(_AGAIN_AFTER_S)


class Database:
    def __init__(self, url: str, *, max_size: int = 20) -> None:
        self._url = url
        self._pool: AsyncConnectionPool[Connection] = AsyncConnectionPool(
            url, min_size=1, max_size=max_size, open=False, kwargs={"row_factory": dict_row})
        self._hearing = Hearing(url)
        # The role a transaction on one organization's rows runs as; None: the role the platform connects as. An
        # edition with many organizations names one here when it starts, and writes its row-level policies for it.
        self.tenant_role: str | None = None

    async def open(self) -> None:
        await self._pool.open(wait=True)

    async def close(self) -> None:
        await self._hearing.close()
        await self._pool.close()

    @asynccontextmanager
    async def tx(self, org_id: str | None = None) -> AsyncIterator[Connection]:
        """A transaction. When it is on one organization's rows it carries that organization's id as the setting
        `hg.org_id`: the core's own queries name the organization in every WHERE, and an edition with many
        organizations adds row-level policies on this setting as a second wall. Its policies are written for a
        role of its own (`tenant_role`), which such a transaction runs as; the platform's own work, on nobody's
        rows in particular, runs as the role it connects as."""
        async with self._pool.connection() as conn, conn.transaction():
            if org_id is not None:
                await conn.execute("SELECT set_config('hg.org_id', %s, true)", [org_id])
                if self.tenant_role is not None:
                    await conn.execute(sql.SQL("SET LOCAL ROLE {}").format(sql.Identifier(self.tenant_role)))
            yield conn

    async def one(self, org_id: str | None, query: str, params: Sequence[Any] = ()) -> dict[str, Any] | None:
        async with self.tx(org_id) as conn:
            return await (await conn.execute(query, params)).fetchone()

    async def all(self, org_id: str | None, query: str, params: Sequence[Any] = ()) -> list[dict[str, Any]]:
        async with self.tx(org_id) as conn:
            return await (await conn.execute(query, params)).fetchall()

    async def run(self, org_id: str | None, query: str, params: Sequence[Any] = ()) -> int:
        """Run one statement. How many rows it changed."""
        async with self.tx(org_id) as conn:
            return (await conn.execute(query, params)).rowcount

    @asynccontextmanager
    async def listen(self, channel: str, only: str | None = None) -> AsyncIterator[Listener]:
        """Hear a channel for as long as the block lasts: everything said on it, or with `only` the announcements
        whose text is that. Every listener of this process shares one connection."""
        listener = Listener(only)
        await self._hearing.add(channel, listener)
        try:
            yield listener
        finally:
            self._hearing.remove(channel, listener)

    async def migrate(self, folders: Sequence[tuple[str, Path]] = ((CORE, SCHEMA),)) -> list[str]:
        """Apply every schema file not yet applied: each owner's folder in the order given, its files by name. All
        or nothing. Each file is recorded with its owner, so two owners may each have a file of one name. A
        released file is never edited within a major version: its installations are updated in place, so a change
        is a new file. A major version is installed fresh, and begins again with one.

        NewerDatabase when the record names a file of one of these owners that its folder does not hold: a later
        version changed the schema, and this one must not run on it. An owner that is not among these is left
        alone: its tables stay as they were."""
        files = [(owner, path) for owner, folder in folders for path in sorted(folder.glob("*.sql"))]
        assert len({owner for owner, _ in folders}) == len(folders), "each owner has one folder of schema files"
        applied = []
        async with self.tx() as conn:
            await conn.execute("SELECT pg_advisory_xact_lock(%s)", [_MIGRATING])
            await conn.execute("CREATE TABLE IF NOT EXISTS migrations (owner text NOT NULL, name text NOT NULL, "
                               "applied_at timestamptz NOT NULL DEFAULT now(), PRIMARY KEY (owner, name))")
            rows = await (await conn.execute("SELECT owner, name FROM migrations")).fetchall()
            done = {(row["owner"], row["name"]) for row in rows}
            unknown = sorted(f"{owner}/{name}" for owner, name in done - {(owner, path.name) for owner, path in files}
                             if owner in dict(folders))
            if unknown:
                raise NewerDatabase(f"the database was changed by a later version than this one (it has "
                                    f"{', '.join(unknown)}): run that version, or a later one")
            for owner, path in files:
                if (owner, path.name) not in done:
                    await conn.execute(path.read_text().encode())
                    await conn.execute("INSERT INTO migrations (owner, name) VALUES (%s, %s)", [owner, path.name])
                    applied.append(f"{owner}/{path.name}")
        return applied
