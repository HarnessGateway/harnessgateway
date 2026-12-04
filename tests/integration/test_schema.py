"""The schema: files applied once, each recorded with its owner, and a database newer than the code refused."""

from pathlib import Path

import pytest

from harnessgateway.store.db import CORE, SCHEMA, Database, NewerDatabase

HERE = Path(__file__).parent
SAMPLE, SECOND = ("sample", HERE / "edition_schema"), ("second", HERE / "second_schema")


async def owned(db: Database) -> list[tuple[str, str]]:
    return [(row["owner"], row["name"]) for row in await db.all(None, "SELECT owner, name FROM migrations ORDER BY owner, name")]


async def test_each_file_is_applied_once_and_two_owners_may_each_have_a_file_of_one_name(db: Database):
    assert await db.migrate([(CORE, SCHEMA), SAMPLE, SECOND]) == [
        "core/0001_core.sql", "sample/0001_edition.sql", "second/0001_edition.sql"]
    assert await db.migrate([(CORE, SCHEMA), SAMPLE, SECOND]) == []                       # again: nothing to do
    assert await owned(db) == [("core", "0001_core.sql"), ("sample", "0001_edition.sql"), ("second", "0001_edition.sql")]
    assert await db.all(None, "SELECT count(*) AS rows FROM sample_audit") == [{"rows": 0}]
    assert await db.all(None, "SELECT count(*) AS rows FROM second_notes") == [{"rows": 0}]


async def test_a_file_that_fails_leaves_nothing_of_its_run_behind(db: Database, tmp_path: Path):
    (tmp_path / "0001_good.sql").write_text("CREATE TABLE made_first (id int);")
    (tmp_path / "0002_bad.sql").write_text("CREATE TABLE made_second (id int); SELECT no_such_function();")
    with pytest.raises(Exception, match="no_such_function"):
        await db.migrate([(CORE, SCHEMA), ("broken", tmp_path)])
    assert await db.all(None, "SELECT to_regclass('made_first') AS first, to_regclass('orgs') AS core") == [{"first": None, "core": None}]


async def test_a_database_a_later_version_changed_is_refused_and_an_owner_that_is_not_loaded_is_left_alone(db: Database, tmp_path: Path):
    later = tmp_path / "later"
    later.mkdir()
    for file in SCHEMA.glob("*.sql"):
        (later / file.name).write_text(file.read_text())
    (later / "0009_later.sql").write_text("CREATE TABLE made_later (id int);")
    await db.migrate([(CORE, later), SAMPLE])                                            # a later version of the core ran here
    with pytest.raises(NewerDatabase, match=r"changed by a later version than this one \(it has core/0009_later.sql\)"):
        await db.migrate([(CORE, SCHEMA), SAMPLE])                                       # this version must not
    with pytest.raises(NewerDatabase):
        await db.migrate([(CORE, SCHEMA)])
    assert await db.migrate([(CORE, later)]) == []                                       # the edition is gone, and its tables stay:
    assert ("sample", "0001_edition.sql") in await owned(db)                             # going back to the core is allowed
    assert await db.all(None, "SELECT count(*) AS rows FROM sample_audit") == [{"rows": 0}]


async def test_a_transaction_on_one_organizations_rows_runs_as_the_role_an_edition_names(db: Database):
    """An edition with many organizations adds row-level policies as a second wall. They hold only for a role they
    are written for, so a transaction on one organization's rows is run as the role the edition names, and the
    platform's own work, which is on nobody's rows in particular, is not."""
    await db.run(None, """DO $$ BEGIN CREATE ROLE hg_test_tenant NOLOGIN; EXCEPTION WHEN duplicate_object THEN NULL; END $$;
        CREATE TABLE things (org_id text NOT NULL, said text NOT NULL);
        GRANT USAGE ON SCHEMA public TO hg_test_tenant;
        GRANT ALL ON things TO hg_test_tenant;
        ALTER TABLE things ENABLE ROW LEVEL SECURITY;
        CREATE POLICY own ON things TO hg_test_tenant USING (org_id = current_setting('hg.org_id', true));
        INSERT INTO things VALUES ('org_a', 'a''s'), ('org_b', 'b''s');""")
    assert len(await db.all("org_a", "SELECT said FROM things")) == 2      # no role is named: the core's own WHERE is the wall
    db.tenant_role = "hg_test_tenant"
    assert await db.all("org_a", "SELECT said FROM things") == [{"said": "a's"}]
    assert await db.all("org_b", "SELECT said FROM things WHERE org_id = 'org_a'") == []      # a query that forgot whose
    assert len(await db.all(None, "SELECT said FROM things")) == 2         # the platform's own work sees every row
    with pytest.raises(Exception, match="row-level security"):
        await db.run("org_a", "INSERT INTO things VALUES ('org_b', 'planted')")
    async with db.tx("org_a") as conn:                                     # and the role ends with its transaction
        await conn.execute("SELECT 1")
    assert len(await db.all(None, "SELECT said FROM things")) == 2
