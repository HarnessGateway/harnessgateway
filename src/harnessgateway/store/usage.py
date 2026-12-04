"""Usage: what the platform's own work costs to run, kept raw and never priced. Work is what sandboxes did:
processors and memory reserved and used, for how long, and bytes in and out. Storage is what an organization keeps,
by kind, times how long. An edition that bills, or shows an organization its own use, reads the same rows.
"""

from datetime import date
from typing import Any

from harnessgateway.driver.base import Measured
from harnessgateway.ids import PREFIXES
from harnessgateway.store.db import Database

TURN, INSTALL, NETWORK = "turn", "install", "network"
KINDS = ("state", "file", "package", "record")             # what is kept, by kind
# The fields of a total that say what is kept: the organization's, and nobody's in particular.
KEPT = (*(f"{kind}_byte_seconds" for kind in KINDS), *(f"{kind}_bytes" for kind in KINDS), "storage_byte_seconds",
        "storage_bytes")
_MIB = 1024 * 1024
_PERIOD = "(%s::date IS NULL OR day >= %s) AND (%s::date IS NULL OR day < %s)"      # from a day, up to another
_TODAY = "(now() AT TIME ZONE 'UTC')::date"
# What an organization keeps now, by kind. A session's state is the chunks its snapshots are made of; a package is
# its archive and what each install of it laid down; a record is what a turn's request, output, events, and log hold.
_KEPT = {"state": "SELECT sum(bytes) FROM chunks WHERE org_id = o.id",
         "file": "SELECT sum(bytes) FROM files WHERE org_id = o.id",
         "package": "SELECT (SELECT COALESCE(sum(bytes), 0) FROM packages WHERE org_id = o.id) + "
                    "(SELECT COALESCE(sum(bytes), 0) FROM installs WHERE org_id = o.id)",
         "record": "SELECT sum(bytes) FROM turns WHERE org_id = o.id"}
_NOW = ", ".join(f"COALESCE(({query}), 0)::bigint AS {kind}_bytes" for kind, query in _KEPT.items())
_WORK = ("count(*) FILTER (WHERE runs > 0) AS sandboxes, COALESCE(sum(seconds), 0)::float AS sandbox_seconds, "
         "COALESCE(sum(cpus * seconds), 0)::float AS cpu_reserved_seconds, "
         f"COALESCE(sum(memory_mb::float * {_MIB} * seconds), 0)::float AS memory_reserved_byte_seconds, "
         "COALESCE(sum(cpu_seconds), 0)::float AS cpu_seconds, "
         "COALESCE(sum(memory_byte_seconds), 0)::float AS memory_byte_seconds, "
         "COALESCE(sum(network_in_bytes), 0)::bigint AS network_in_bytes, "
         "COALESCE(sum(network_out_bytes), 0)::bigint AS network_out_bytes")


class Usage:
    def __init__(self, db: Database) -> None:
        self._db = db

    async def ran(self, org_id: str, sandbox_id: str, *, kind: str, by: str, key: str | None, environment: str,
                  cpus: float, memory_mb: int, seconds: float, measured: Measured) -> None:
        """Count one sandbox that ran, under the id of the turn or the install it ran for. A turn runs once: one
        that was counted is left as it was. An install that is tried again is a sandbox each time, and adds."""
        assert kind in (TURN, INSTALL) and min(cpus, memory_mb, seconds, measured.cpu_seconds,
                                               measured.memory_byte_seconds) >= 0, "nothing counted is negative"
        await self._db.run(org_id, (
            "INSERT INTO work (id, org_id, kind, day, subject, key_id, environment, runs, cpus, memory_mb, seconds, "
            f"cpu_seconds, memory_byte_seconds) VALUES (%s, %s, %s, {_TODAY}, %s, %s, %s, 1, %s, %s, %s, %s, %s) "
            "ON CONFLICT (id) DO UPDATE SET runs = work.runs + 1, subject = EXCLUDED.subject, "
            "key_id = EXCLUDED.key_id, "
            "environment = EXCLUDED.environment, cpus = EXCLUDED.cpus, memory_mb = EXCLUDED.memory_mb, "
            "seconds = work.seconds + EXCLUDED.seconds, cpu_seconds = work.cpu_seconds + EXCLUDED.cpu_seconds, "
            "memory_byte_seconds = work.memory_byte_seconds + EXCLUDED.memory_byte_seconds "
            f"WHERE work.runs = 0 OR work.kind = '{INSTALL}'"),
            [sandbox_id, org_id, kind, by, key or "", environment, cpus, memory_mb, seconds, measured.cpu_seconds,
             measured.memory_byte_seconds])

    async def passed(self, org_id: str, sandbox_id: str | None, *, by: str, key: str | None, sent: int,
                     received: int) -> None:
        """Count bytes that passed through the egress proxy: on the sandbox that sent them, whether or not it has
        ended yet; or, with no sandbox, on the organization's row of the day for bytes nobody can be told for."""
        assert min(sent, received) >= 0, "nothing counted is negative"
        if sandbox_id is None:
            row, kind = f"net_{org_id}_{date.today().isoformat()}", NETWORK
        else:
            row, kind = sandbox_id, TURN if sandbox_id.startswith(PREFIXES["response"] + "_") else INSTALL
        await self._db.run(org_id, (
            "INSERT INTO work (id, org_id, kind, day, subject, key_id, network_out_bytes, network_in_bytes) "
            f"VALUES (%s, %s, %s, {_TODAY}, %s, %s, %s, %s) ON CONFLICT (id) DO UPDATE SET "
            "network_out_bytes = work.network_out_bytes + EXCLUDED.network_out_bytes, "
            "network_in_bytes = work.network_in_bytes + EXCLUDED.network_in_bytes"),
            [row, org_id, kind, by, key or "", sent, received])

    async def stored(self, elapsed_s: float) -> None:
        """Add what every organization keeps now, by kind, held for the time since this was last done."""
        assert elapsed_s >= 0, "nothing counted is negative"
        columns = ", ".join(f"{kind}_byte_seconds" for kind in KINDS)
        held = ", ".join(f"COALESCE(({_KEPT[kind]}), 0) * %s" for kind in KINDS)
        adds = ", ".join(f"{kind}_byte_seconds = storage.{kind}_byte_seconds + EXCLUDED.{kind}_byte_seconds"
                         for kind in KINDS)
        await self._db.run(None, f"INSERT INTO storage (org_id, day, {columns}) SELECT o.id, {_TODAY}, {held} FROM "
                                 f"orgs o ON CONFLICT (org_id, day) DO UPDATE SET {adds}", [elapsed_s] * len(KINDS))

    async def work(self, org_id: str, *, start: date | None = None, end: date | None = None, after: str | None = None,
                   limit: int = 1000) -> list[dict[str, Any]]:
        """The organization's work rows as they are, by id: those after `after`, at most `limit`, from `start` up
        to, not including, `end`. It is how whoever bills from usage reads all of it, a page at a time."""
        rows = await self._db.all(org_id, (
            "SELECT id, kind, day, subject, key_id, environment, runs, cpus, memory_mb, seconds, cpu_seconds, "
            f"memory_byte_seconds, network_in_bytes, network_out_bytes FROM work WHERE org_id = %s AND {_PERIOD} "
            "AND (%s::text IS NULL OR id > %s) ORDER BY id LIMIT %s"),
            [org_id, start, start, end, end, after, after, limit])
        return [{**row, "day": row["day"].isoformat()} for row in rows]

    async def kept(self, org_id: str, *, start: date | None = None, end: date | None = None) -> list[dict[str, Any]]:
        """What the organization kept, a row a day, by kind, times how long: oldest first."""
        columns = ", ".join(f"{kind}_byte_seconds" for kind in KINDS)
        rows = await self._db.all(org_id, f"SELECT day, {columns} FROM storage WHERE org_id = %s AND {_PERIOD} "
                                          "ORDER BY day", [org_id, start, start, end, end])
        return [{**row, "day": row["day"].isoformat()} for row in rows]

    async def total(self, org_id: str, *, start: date | None = None, end: date | None = None,
                    subject: str | None = None) -> dict[str, Any]:
        """What the organization's sandboxes did from `start` up to, not including, `end` (its lifetime when
        neither is given), what it kept over that time, by kind, and what it keeps now. With `subject`, the work is
        that identity's alone; what is kept is always the organization's."""
        period = _PERIOD
        work = await self._db.one(org_id, f"SELECT {_WORK} FROM work WHERE org_id = %s AND {period} AND "
                                          "(%s::text IS NULL OR subject = %s)",
                                  [org_id, start, start, end, end, subject, subject])
        sums = ", ".join(f"COALESCE(sum({kind}_byte_seconds), 0)::float AS {kind}_byte_seconds" for kind in KINDS)
        kept = await self._db.one(org_id, f"SELECT {sums} FROM storage WHERE org_id = %s AND {period}",
                                  [org_id, start, start, end, end])
        now = await self._db.one(org_id, f"SELECT {_NOW} FROM orgs o WHERE o.id = %s", [org_id])
        assert work is not None and kept is not None
        held = now or {f"{kind}_bytes": 0 for kind in KINDS}
        return {**work, **kept, **held, "storage_byte_seconds": sum(kept.values()), "storage_bytes": sum(held.values())}
