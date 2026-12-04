"""Usage: what the platform's own work costs to run, captured raw and never priced. Work is one row for each sandbox
that ran (a turn's, or an install's): what it reserved, for how long, what it used, and the bytes it sent and
received. Storage is what an organization keeps, by kind, times how long. Nothing is counted twice, and nothing is
ever negative."""

import os
from datetime import UTC, datetime
from pathlib import Path

import psycopg
import pytest

from harnessgateway.api.responses import accept
from harnessgateway.domain.principal import Principal
from harnessgateway.driver.base import Measured, SandboxExit
from harnessgateway.platform import Platform
from harnessgateway.runner.housekeeping import housekeep
from harnessgateway.store.db import Database
from harnessgateway.testing import package, platform_on, public, run_next, settings_for
from tests.integration.conftest import BY, LINE, ORG, SAMPLE, person, ready

MIB = 1024 * 1024
KINDS = ("state", "file", "package", "record")


async def ran(platform: Platform, who: Principal, **request) -> str:
    turn = await accept(platform, who, {"model": LINE, "input": "hi", **request})
    assert await run_next(platform) is not None
    return turn.id


async def test_each_sandbox_that_ran_is_one_row_of_what_it_reserved_and_what_it_used(platform: Platform):
    await ready(platform, cpus=1, memory_mb=512)
    platform.driver.exit = SandboxExit(True, 0, measured=Measured(2.0, 4e9))
    platform.driver.install_exit = SandboxExit(True, 0, measured=Measured(1.0, 1e9))
    key, _ = await platform.keys.create(ORG, "an application", by=BY, subject=BY)
    turn = await ran(platform, Principal(ORG, BY, key.id))
    rows = {row["kind"]: row for row in await platform.db.all(None, "SELECT * FROM work")}
    assert set(rows) == {"turn", "install"}                                   # the turn's sandbox, and the install's
    work = rows["turn"]
    assert (work["id"], work["org_id"], work["subject"], work["key_id"], work["environment"]) == (turn, ORG, BY, key.id, "default")
    assert (work["cpus"], work["memory_mb"], work["cpu_seconds"], work["memory_byte_seconds"], work["runs"]) == (1, 512, 2.0, 4e9, 1)
    assert work["seconds"] >= 0 and work["day"] == datetime.now(UTC).date()
    assert (rows["install"]["subject"], rows["install"]["key_id"], rows["install"]["cpu_seconds"]) == (BY, key.id, 1.0)      # whose turn asked first
    used = await platform.usage.total(ORG)
    seconds = [row["seconds"] for row in rows.values()]
    assert (used["cpu_seconds"], used["memory_byte_seconds"]) == (3.0, 5e9)   # what was used,
    assert used["sandbox_seconds"] == pytest.approx(sum(seconds))             # for how long,
    assert used["cpu_reserved_seconds"] == pytest.approx(sum(seconds))        # and what was held all that time: 1 CPU,
    assert used["memory_reserved_byte_seconds"] == pytest.approx(sum(seconds) * 512 * MIB)      # and 512 MiB
    assert used["sandboxes"] == 2 and (await platform.usage.total(ORG, subject="someone-else"))["sandboxes"] == 0


async def test_a_turn_is_never_counted_twice_and_an_install_that_is_tried_again_is(platform: Platform):
    await ready(platform)
    platform.driver.exit = SandboxExit(True, 0, measured=Measured(2.0, 4e9))
    turn = await ran(platform, Principal(ORG, BY))
    again = {"kind": "turn", "by": BY, "key": None, "environment": "default", "cpus": 8, "memory_mb": 8192, "seconds": 99.0}
    await platform.usage.ran(ORG, turn, measured=Measured(50.0, 5e10), **again)
    kept = await platform.db.one(None, "SELECT cpus, cpu_seconds, runs FROM work WHERE id = %s", [turn])
    assert kept == {"cpus": 2, "cpu_seconds": 2.0, "runs": 1}                 # as it was: a turn runs once
    install = (await platform.db.one(None, "SELECT id FROM work WHERE kind = 'install'"))["id"]
    await platform.usage.ran(ORG, install, measured=Measured(1.5, 1e9), **{**again, "kind": "install", "seconds": 3.0})
    twice = await platform.db.one(None, "SELECT cpu_seconds, runs FROM work WHERE id = %s", [install])
    assert twice == {"cpu_seconds": 1.5, "runs": 2}                           # each attempt was a sandbox that ran


async def test_nothing_that_is_counted_is_ever_negative(platform: Platform):
    good = {"kind": "turn", "by": BY, "key": None, "environment": "default", "cpus": 1, "memory_mb": 512}
    for wrong in ({"seconds": -1.0, "measured": Measured(0, 0)}, {"seconds": 1.0, "measured": Measured(-1.0, 0)},
                  {"seconds": 1.0, "measured": Measured(0, -1.0)}):
        with pytest.raises(AssertionError):
            await platform.usage.ran(ORG, "resp_never", **good, **wrong)
    for sent, received in ((-1, 0), (0, -1)):
        with pytest.raises(AssertionError):
            await platform.usage.passed(ORG, "resp_never", by=BY, key=None, sent=sent, received=received)
    with pytest.raises(AssertionError):
        await platform.usage.stored(-1.0)
    assert await platform.db.all(None, "SELECT id FROM work") == []
    with pytest.raises(psycopg.errors.CheckViolation):                        # and the database itself refuses one
        await platform.db.run(None, "INSERT INTO work (id, org_id, kind, day, seconds) VALUES ('x', %s, 'turn', now(), -1)", [ORG])
    with pytest.raises(psycopg.errors.CheckViolation):
        await platform.db.run(None, "INSERT INTO storage (org_id, day, file_byte_seconds) VALUES (%s, now(), -1)", [ORG])


async def test_bytes_through_the_proxy_land_on_the_sandbox_that_sent_them_whenever_they_are_told(platform: Platform):
    await ready(platform)
    await platform.usage.passed(ORG, "resp_early", by=BY, key="key_1", sent=10, received=20)       # told before its sandbox ended
    early = await platform.db.one(None, "SELECT kind, subject, key_id, runs, network_out_bytes, network_in_bytes FROM work")
    assert early == {"kind": "turn", "subject": BY, "key_id": "key_1", "runs": 0, "network_out_bytes": 10, "network_in_bytes": 20}
    await platform.usage.ran(ORG, "resp_early", kind="turn", by=BY, key="key_1", environment="default", cpus=2,
                             memory_mb=1024, seconds=4.0, measured=Measured(1.0, 1e9))
    await platform.usage.passed(ORG, "resp_early", by=BY, key="key_1", sent=1, received=2)         # and after
    row = await platform.db.one(None, "SELECT runs, seconds, network_out_bytes, network_in_bytes FROM work")
    assert row == {"runs": 1, "seconds": 4.0, "network_out_bytes": 11, "network_in_bytes": 22}
    await platform.usage.passed(ORG, "inst_some", by=BY, key=None, sent=100, received=200)         # an install's
    await platform.usage.passed(ORG, None, by="", key=None, sent=5, received=7)                    # and what the proxy could
    await platform.usage.passed(ORG, None, by="", key=None, sent=5, received=7)                    # no longer tell one by one
    kinds = {row["kind"]: row["network_out_bytes"] for row in await platform.db.all(None, "SELECT kind, network_out_bytes FROM work")}
    assert kinds == {"turn": 11, "install": 100, "network": 10}
    used = await platform.usage.total(ORG)
    assert (used["network_out_bytes"], used["network_in_bytes"]) == (121, 236)
    mine = await platform.usage.total(ORG, subject=BY)                                             # nobody's bytes are nobody's
    assert (mine["network_out_bytes"], mine["network_in_bytes"]) == (111, 222)


async def test_storage_is_what_is_kept_by_kind_times_how_long(platform: Platform):
    await ready(platform)
    platform.driver.writes = {"big.bin": b"x" * 1000}
    turn = await ran(platform, Principal(ORG, BY))
    _, key = await platform.keys.create(ORG, "tests", by=BY, subject=BY)
    async with public(platform, key) as http:
        uploaded = (await http.post("/v1/files", files={"file": ("notes.txt", b"words")}, data={"purpose": "user_data"})).json()
        await housekeep(platform, elapsed_s=10)
        used = (await http.get("/v1/usage")).json()
        now = {kind: used[f"{kind}_bytes"] for kind in KINDS}
        archive = (await platform.db.one(None, "SELECT bytes FROM packages"))["bytes"]
        assert now["file"] == 5 and now["state"] >= 1000 and now["package"] == archive + 20 and now["record"] > 0
        assert all(used[f"{kind}_byte_seconds"] == now[kind] * 10 for kind in KINDS)       # each kind, for ten seconds
        assert used["storage_bytes"] == sum(now.values()) and used["storage_byte_seconds"] == used["storage_bytes"] * 10
        assert (await http.delete(f"/v1/files/{uploaded['id']}")).status_code == 200
        assert (await http.delete(f"/v1/responses/{turn}")).status_code == 200
        after = (await http.get("/v1/usage")).json()
        assert after["file_bytes"] == 0 and after["record_bytes"] == 0                     # what is deleted is no longer kept,
        assert after["storage_byte_seconds"] == used["storage_byte_seconds"]               # and what was kept stays counted
        await housekeep(platform, elapsed_s=5)                                              # the same day: added to its row
        later = (await http.get("/v1/usage")).json()
        assert later["state_byte_seconds"] == now["state"] * 15 and later["file_byte_seconds"] == now["file"] * 10
        assert len(await platform.db.all(None, "SELECT day FROM storage")) == 1


async def test_usage_is_read_by_period_and_one_who_reaches_only_their_own_is_shown_only_their_own(db: Database, tmp_path: Path):
    platform = await platform_on(db, settings_for(os.environ["HG_TEST_DATABASE_URL"], tmp_path, HG_EXTENSIONS=SAMPLE))
    await platform.resources.add_package(ORG, "echo", package(), by=BY)
    await platform.resources.apply(ORG, "environments", "default", {"image": "node:22", "harnesses": ["echo"]}, by=BY)
    platform.driver.exit = SandboxExit(True, 0, measured=Measured(2.0, 4e9))
    async with person(platform, "member-a") as a, person(platform, "member-b") as b, person(platform, "lead") as lead:
        for who in (a, a, b):
            assert (await who.post("/v1/responses", json={"model": LINE, "input": "x", "background": True})).status_code == 200
            assert await run_next(platform) is not None
        await housekeep(platform, elapsed_s=10)
        hers, his, everyones = [(await who.get("/v1/usage")).json() for who in (a, b, lead)]
        assert (hers["scope"], hers["cpu_seconds"], hers["sandboxes"]) == ("own", 4.0, 3)          # her two turns, and the install the first asked for,
        assert (his["scope"], his["cpu_seconds"], his["sandboxes"]) == ("own", 2.0, 1)             # and his one
        assert (everyones["scope"], everyones["cpu_seconds"], everyones["sandboxes"]) == ("all", 6.0, 4)
        assert hers["storage_bytes"] is None and hers["storage_byte_seconds"] is None              # what is kept is the organization's
        assert everyones["storage_bytes"] > 0 and everyones["object"] == "usage"
        assert (everyones["start"], everyones["end"]) == (None, None)
        today = datetime.now(UTC).date().isoformat()
        assert (await lead.get(f"/v1/usage?start={today}")).json()["cpu_seconds"] == 6.0
        assert (await lead.get(f"/v1/usage?end={today}")).json()["cpu_seconds"] == 0            # up to, not including
        future = (await lead.get("/v1/usage?start=2999-01-01")).json()
        assert (future["cpu_seconds"], future["storage_byte_seconds"], future["start"]) == (0, 0, "2999-01-01")
        assert (await lead.get("/v1/usage?start=soon")).json()["error"]["param"] == "start"


async def test_the_rows_themselves_are_read_in_order_a_page_at_a_time_for_whoever_bills_from_them(platform: Platform):
    """Usage is captured raw so that what it costs can be decided later: an edition reads the rows as they are."""
    await ready(platform)
    platform.driver.exit = SandboxExit(True, 0, measured=Measured(2.0, 4e9))
    first, second = await ran(platform, Principal(ORG, BY)), await ran(platform, Principal(ORG, BY))
    await housekeep(platform, elapsed_s=10)
    rows = await platform.usage.work(ORG, limit=2)
    assert len(rows) == 2 and [row["id"] for row in rows] == sorted(row["id"] for row in rows)
    rest = await platform.usage.work(ORG, after=rows[-1]["id"], limit=100)
    every = [*rows, *rest]
    assert {row["id"] for row in every} >= {first, second} and len(every) == 3      # the two turns, and the install
    turn = next(row for row in every if row["id"] == first)
    assert (turn["kind"], turn["subject"], turn["cpus"], turn["cpu_seconds"], turn["day"]) == ("turn", BY, 2, 2.0, datetime.now(UTC).date().isoformat())
    assert await platform.usage.work(ORG, start=datetime(2999, 1, 1).date()) == [] and await platform.usage.work("org_other") == []
    kept = await platform.usage.kept(ORG)
    assert len(kept) == 1 and kept[0]["day"] == datetime.now(UTC).date().isoformat() and kept[0]["package_byte_seconds"] > 0
    assert set(kept[0]) == {"day", *(f"{kind}_byte_seconds" for kind in KINDS)} and await platform.usage.kept("org_other") == []
