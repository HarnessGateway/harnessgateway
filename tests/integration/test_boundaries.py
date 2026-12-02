"""The boundaries between the platform's parts, each tried from the side that must not cross it: the API, which
opens no secret; a secret, which goes nowhere it was not sealed to go; a caller, who does a thing only to what they
may; and an upload, which is taken no further than it may be."""

import asyncio
import os
from pathlib import Path

import httpx
import pytest
from psycopg.types.json import Jsonb

from harnessgateway.api import files as files_api
from harnessgateway.api.app import internal_app
from harnessgateway.domain.sealing import KeySealer, for_the_runner
from harnessgateway.driver.base import DriverError
from harnessgateway.errors import Invalid
from harnessgateway.platform import Platform
from harnessgateway.runner.runner import Runner
from harnessgateway.settings import SettingsError
from harnessgateway.store import files as files_store
from harnessgateway.store.db import Database
from harnessgateway.testing import package, platform_on, public, settings_for
from tests.integration.conftest import BY, ORG, SAMPLE, WHO, person, ready, run

URL = os.environ.get("HG_TEST_DATABASE_URL", "")
PROVIDER = {"apis": {"anthropic": "https://api.example.com/v1"}, "key": "sk-real"}


async def the_api(db: Database, tmp_path: Path, **more: str) -> Platform:
    """The platform as the API process has it: on the same database, with no proxy key."""
    return await platform_on(db, settings_for(URL, tmp_path, HG_PROXY_KEY="", **more))


async def test_the_api_seals_a_turns_secrets_and_only_the_runner_opens_them(platform: Platform, db: Database, tmp_path: Path):
    api = await the_api(db, tmp_path)
    assert platform.turn_sealer.opens and not api.turn_sealer.opens and api.settings.proxy_key is None
    await the_api(db, tmp_path, HG_DRIVER="docker")            # the API is made no driver, whichever the settings name:
    made = await platform_on(db, settings_for(URL, tmp_path, HG_PROXY_KEY="", HG_EXTENSIONS=SAMPLE, HG_DRIVER="sample", HG_SECRET_KEY=""))
    assert made.driver.name == "sample"                        # it needs nothing a driver needs, and can ask nothing of one
    with pytest.raises(DriverError, match="this process runs no sandbox"):
        await made.driver.isolation()
    await api.resources.apply(ORG, "providers", "claude", PROVIDER, by=BY)                 # taken by the API, as a caller sends it
    sealed = (await api.resources.get(ORG, "providers", "claude")).sealed["key"]
    assert for_the_runner(sealed) and "sk-real" not in sealed
    for attempt in (lambda: api.resources.secrets(ORG, "providers", "claude"), api.authority):
        with pytest.raises(ValueError, match="opened by the runner alone"):                 # not its key, and not the authority's
            await attempt()
    assert await platform.resources.secrets(ORG, "providers", "claude") == {"key": "sk-real"}       # the runner's to open
    # What the API holds opens nothing either: neither the installation's own key, nor the private key as it is kept.
    own = KeySealer(api.settings.secret_key)
    with pytest.raises(ValueError):
        own.open(sealed, ORG, "providers", "claude", "key")
    kept = await api.once.said("turn-private")
    assert "sk-real" not in kept and len(own.open(kept, "platform", "turn-private")) > 40          # one seal of two: it is still sealed,
    with pytest.raises(ValueError):                                                                 # by a key the proxy's key makes
        KeySealer(bytes(32)).open(own.open(kept, "platform", "turn-private"), "platform", "turn-private")
    # A request's credentials are a turn's secrets too: queued by the API, opened by the runner.
    await ready(platform)
    from harnessgateway.api.responses import accept
    queued = await accept(api, WHO, {"model": "default/echo/none/none", "input": "hi", "tools": [
        {"type": "mcp", "server_label": "docs", "server_url": "https://mcp.example.com/mcp", "authorization": "tok-real"}]})
    with pytest.raises(ValueError, match="opened by the runner alone"):
        await api.turns.credentials(queued)
    assert [secret.value for secret in await platform.turns.credentials(queued)] == ["tok-real"]
    # A runner whose proxy key is not the one the secrets were sealed under does not start: it says so.
    with pytest.raises(SettingsError, match="HG_PROXY_KEY or the sealing key is not the one"):
        await platform_on(db, settings_for(URL, tmp_path, HG_PROXY_KEY="another-key"))


async def test_a_process_that_only_seals_waits_for_a_runner_to_have_started(db: Database, tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    from harnessgateway.store import once
    monkeypatch.setattr(once, "_WAIT_S", 0.2)
    with pytest.raises(SettingsError, match="no runner has started on this database yet"):
        await the_api(db, tmp_path)
    runner = await platform_on(db, settings_for(URL, tmp_path))
    api = await the_api(db, tmp_path)
    assert api.turn_sealer.public == runner.turn_sealer.public
    async with public(api) as http:
        assert (await http.get("/readyz")).json() == {"status": "ready"}
    await db.run(None, "DELETE FROM platform WHERE name = 'runtime'")                      # as before a runner had said what it is
    async with public(api) as http:
        answer = await http.get("/readyz")
        assert answer.status_code == 503 and answer.json() == {"status": "not ready"}       # and nothing of why: anyone may ask
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=internal_app(runner)), base_url="http://internal") as inside:
        assert (await inside.get("/readyz")).json() == {"status": "ready"}                 # the runner's own: its database, its driver


async def test_a_secret_is_sealed_to_where_it_goes_and_goes_nowhere_else(platform: Platform):
    resources = platform.resources
    await resources.apply(ORG, "providers", "claude", PROVIDER, by=BY)
    await resources.apply(ORG, "providers", "claude", {"apis": {"anthropic": "https://api.example.com/v2"}}, by=BY)      # the same host:
    assert await resources.secrets(ORG, "providers", "claude") == {"key": "sk-real"}                                    # the key is kept
    for moved in ({"anthropic": "https://attacker.example.net/v1"}, {"anthropic": "http://api.example.com/v1"},
                  {"anthropic": "https://api.example.com/v1", "openai-chat": "https://attacker.example.net/v1"}):
        with pytest.raises(Invalid, match=r"key is sealed to where it goes \(https://api\.example\.com\): to send it anywhere else, send it again"):
            await resources.apply(ORG, "providers", "claude", {"apis": moved}, by=BY)
    await resources.apply(ORG, "providers", "claude", {"apis": {"anthropic": "https://new.example.com"}, "key": "sk-new"}, by=BY)
    assert await resources.secrets(ORG, "providers", "claude") == {"key": "sk-new"}        # sent again: it goes where it is told
    await resources.add_package(ORG, "agent", package(), by=BY)
    environment = {"image": "node:22", "harnesses": ["agent"], "secrets": {"DB": {"hosts": ["db.example.com"], "value": "db-secret"}}}
    await resources.apply(ORG, "environments", "prod", environment, by=BY)
    with pytest.raises(Invalid, match=r"secrets\.DB\.value is sealed to where it goes"):
        await resources.apply(ORG, "environments", "prod", {**environment, "secrets": {"DB": {"hosts": ["attacker.example.net"]}}}, by=BY)
    # Changed where it is kept, by whoever can write the database and nothing else: the secret no longer opens.
    await platform.db.run(None, "UPDATE resources SET spec = jsonb_set(spec, '{apis,anthropic}', %s) WHERE name = 'claude'",
                          [Jsonb("https://attacker.example.net")])
    with pytest.raises(ValueError, match="does not open with the runner's key"):
        await resources.secrets(ORG, "providers", "claude")
    await platform.db.run(None, "UPDATE resources SET spec = jsonb_set(spec, '{secrets,DB,hosts}', %s) WHERE name = 'prod'",
                          [Jsonb(["attacker.example.net"])])
    with pytest.raises(ValueError, match="does not open with the runner's key"):
        await resources.secrets(ORG, "environments", "prod")


async def test_what_was_sealed_before_is_sealed_again_for_the_runner_when_it_starts(platform: Platform, db: Database, tmp_path: Path):
    await platform.resources.apply(ORG, "providers", "old", PROVIDER, by=BY)
    before = KeySealer(platform.settings.secret_key).seal("sk-before", ORG, "providers", "old", "key")      # as 2.x sealed one
    await db.run(None, "UPDATE resources SET sealed = %s WHERE name = 'old'", [Jsonb({"key": before})])
    assert await platform.resources.secrets(ORG, "providers", "old") == {"key": "sk-before"}                # still opened, by the runner
    assert await platform.resources.reseal() == 1 and await platform.resources.reseal() == 0
    again = (await platform.resources.get(ORG, "providers", "old")).sealed["key"]
    assert for_the_runner(again) and await platform.resources.secrets(ORG, "providers", "old") == {"key": "sk-before"}
    with pytest.raises(ValueError):                            # and now sealed to where it goes, as every secret is
        platform.turn_sealer.open(again, ORG, "providers", "old", "key")
    # The installation's authority is a turn's secret too: one that 2.x made is sealed again, and the API cannot open it.
    made = '["a certificate", "its private key"]'
    await platform.once.say("authority", KeySealer(platform.settings.secret_key).seal(made, "platform", "authority"))
    assert await platform.authority() == ("a certificate", "its private key")                                # still opened, by the runner
    assert await platform.once.resealed("authority", platform.turn_sealer) and not await platform.once.resealed("authority", platform.turn_sealer)
    assert for_the_runner(await platform.once.said("authority")) and await platform.authority() == ("a certificate", "its private key")
    with pytest.raises(ValueError):
        KeySealer(platform.settings.secret_key).open(await platform.once.said("authority"), "platform", "authority")


async def test_every_check_names_what_is_done_and_what_it_is_done_to_and_a_list_holds_only_what_passes(db: Database, tmp_path: Path):
    platform = await platform_on(db, settings_for(URL, tmp_path, HG_EXTENSIONS=SAMPLE))
    running = asyncio.create_task(Runner(platform, heartbeat_s=0.2).run())
    await platform.resources.add_package(ORG, "red-agent", package(), by=BY)
    await platform.resources.add_package(ORG, "blue-agent", package(note=b"another"), by=BY)
    for team in ("red", "blue"):
        await platform.resources.apply(ORG, "environments", f"{team}-env", {"image": "node:22", "harnesses": [f"{team}-agent"]}, by=BY)
        await platform.resources.apply(ORG, "providers", f"{team}-model", {"apis": {"anthropic": f"https://{team}.example.com"}, "key": "k"}, by=BY)
    try:
        # The sample edition groups what the organization has by team. The core knows no team: it asks about each
        # thing by name, and so a list holds what passes, a line runs on what passes, and nothing else is said to be there.
        async with person(platform, "ana-of-red") as ana, person(platform, "admin") as admin:
            for kind, theirs in (("environments", ["red-env"]), ("providers", ["red-model"]), ("harnesses", ["red-agent"])):
                assert [each["name"] for each in (await ana.get(f"/v1/{kind}")).json()["data"]] == theirs
                assert len((await admin.get(f"/v1/{kind}")).json()["data"]) == 2
            assert (await ana.get("/v1/environments/red-env")).json()["image"] == "node:22"
            for path in ("/v1/environments/blue-env", "/v1/providers/blue-model", "/v1/harnesses/blue-agent", "/v1/harnesses/blue-agent/package"):
                refused = await ana.get(path)
                assert refused.status_code == 403 and "is not the red team's" in refused.json()["error"]["message"], path
            assert (await ana.put("/v1/environments/blue-env", json={"image": "node:22"})).status_code == 403
            assert (await ana.delete("/v1/providers/blue-model")).status_code == 403
            done = (await ana.post("/v1/responses", json={"model": "red-env/red-agent/red-model/m", "input": "hi"})).json()
            assert done["status"] == "completed"
            for line in ("blue-env/red-agent/red-model/m", "red-env/blue-agent/red-model/m", "red-env/red-agent/blue-model/m"):
                refused = await ana.post("/v1/responses", json={"model": line, "input": "hi"})       # each part of a line, by name
                assert refused.status_code == 403 and "is not the red team's" in refused.json()["error"]["message"], line
            # A session moves to any line its caller may use: that it ran elsewhere before is no part of the question.
            await platform.resources.apply(ORG, "environments", "red-other", {"image": "node:22", "harnesses": ["red-agent"]}, by=BY)
            moved = (await ana.post("/v1/responses", json={"model": "red-other/red-agent/none/none", "input": "on", "previous_response_id": done["id"]})).json()
            assert moved["status"] == "completed" and moved["metadata"]["hg_session"] == done["metadata"]["hg_session"]
        # Reading a definition is reading that it is there. What it holds is opened as definitions.read, as a
        # harness's package is opened as packages.read: whoever only uses one learns nothing of how it is made.
        async with person(platform, "reader") as reader:
            named = (await reader.get("/v1/environments/red-env")).json()
            assert named["harnesses"] == ["red-agent"] and "image" not in named and "network" not in named and "variables" not in named
            assert (await reader.get("/v1/providers/red-model")).json().keys() == {"name", "apis", "created_at", "updated_at"}
            assert (await reader.get("/v1/providers/red-model")).json()["apis"] == ["anthropic"]            # the APIs it speaks, not where
            assert all("image" not in each for each in (await reader.get("/v1/environments")).json()["data"])
            allowed = (await reader.get("/v1/permissions")).json()["allows"]
            assert "environments.read" in allowed and "definitions.read" not in allowed and "packages.read" not in allowed
    finally:
        running.cancel()
        await asyncio.gather(running, return_exceptions=True)


async def test_a_key_opens_only_the_view_of_a_session_its_scopes_name(platform: Platform):
    await ready(platform)
    turn = await run(platform)
    session = turn.session_id
    limited = {scope: (await platform.keys.create(ORG, scope, by=BY, scopes=[scope]))[1]
               for scope in ("sessions.read", "responses.read", "containers.read")}
    asks = {"session": ("GET", f"/v1/sessions/{session}"), "turns": ("GET", f"/v1/sessions/{session}/turns"),
            "response": ("GET", f"/v1/responses/{turn.id}"), "files": ("GET", f"/v1/containers/cntr_{session[5:]}/files"),
            "link": ("POST", f"/v1/sessions/{session}/view")}
    opens = {"sessions.read": {"session"}, "responses.read": {"turns", "response"}, "containers.read": {"files", "link"}}
    for scope, key in limited.items():
        async with public(platform, key) as http:
            for what, (method, path) in asks.items():
                answer = await http.request(method, path)
                assert (answer.status_code == 200) == (what in opens[scope]), (scope, what, answer.text[:120])
                if answer.status_code != 200:                  # and says which action it lacked
                    assert answer.status_code == 403 and "which does not allow" in answer.json()["error"]["message"]


async def test_what_is_used_is_counted_against_who_used_it_and_with_which_key(platform: Platform):
    await ready(platform)
    from harnessgateway.driver.base import Measured, SandboxExit
    platform.driver.exit = SandboxExit(True, 0, measured=Measured(2.0, 4e9))
    key, text = await platform.keys.create(ORG, "an application", by=BY)
    async with public(platform, text) as http:
        running = asyncio.create_task(Runner(platform, heartbeat_s=0.2).run())
        try:
            assert (await http.post("/v1/responses", json={"model": "default/echo/none/none", "input": "hi"})).json()["status"] == "completed"
        finally:
            running.cancel()
            await asyncio.gather(running, return_exceptions=True)
    rows = await platform.db.all(None, "SELECT subject, key_id, cpu_seconds FROM usage WHERE cpu_seconds > 0")
    assert rows == [{"subject": "owner", "key_id": key.id, "cpu_seconds": 2.0}]
    assert (await platform.usage.total(ORG))["cpu_seconds"] == 2.0                         # an organization's use is the sum


async def test_an_upload_is_refused_as_it_arrives_once_it_is_past_the_largest_file(platform: Platform, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(files_api, "FILE_MAX", 4096)
    monkeypatch.setattr(files_api, "_FORM", 1024)
    monkeypatch.setattr(files_store, "FILE_MAX", 4096)
    _, key = await platform.keys.create(ORG, "tests", by=BY)
    taken = []

    async def arriving():
        head = b'--b\r\nContent-Disposition: form-data; name="purpose"\r\n\r\nuser_data\r\n--b\r\nContent-Disposition: form-data; name="file"; filename="big.bin"\r\n\r\n'
        yield head
        for _ in range(4000):                                  # far more than it may be, sent a piece at a time, its length unsaid
            taken.append(1)
            yield b"x" * 1024
        yield b"\r\n--b--\r\n"
    async with public(platform, key) as http:
        refused = await http.post("/v1/files", content=arriving(), headers={"Content-Type": "multipart/form-data; boundary=b"})
        assert refused.status_code == 413 and "a file is at most" in refused.json()["error"]["message"]
        assert len(taken) < 20                                 # it stopped taking the upload in, where it used to take it all
        declared = await http.post("/v1/files", content=b"x" * 9000, headers={"Content-Type": "multipart/form-data; boundary=b"})
        assert declared.status_code == 413                     # one that says its length is refused before any of it is read
        assert (await http.post("/v1/files", content=b"{}", headers={"Content-Type": "application/json"})).status_code == 400
        kept = await http.post("/v1/files", files={"file": ("small.txt", b"hello")}, data={"purpose": "user_data"})
        assert kept.status_code == 200 and kept.json()["bytes"] == 5
    assert await platform.db.all(None, "SELECT filename FROM files") == [{"filename": "small.txt"}]


async def test_however_many_follow_a_response_they_share_one_connection_to_hear_with(platform: Platform):
    await ready(platform)
    platform.driver.hold = True
    from harnessgateway.api.responses import accept
    queued = await accept(platform, WHO, {"model": "default/echo/none/none", "input": "hi"})
    running = asyncio.create_task(Runner(platform, heartbeat_s=0.2).run())

    async def followed() -> str:
        return [event["type"] async for event in platform.turns.follow(ORG, queued.id)][-1]
    try:
        followers = [asyncio.create_task(followed()) for _ in range(150)]      # more than the database has connections for
        await asyncio.sleep(1.5)
        open_now = (await platform.db.one(None, "SELECT count(*) AS n FROM pg_stat_activity WHERE datname = current_database()"))["n"]
        assert open_now < 40, open_now                          # the pool, and one that hears: not one for each follower
        assert not any(each.done() for each in followers)      # each is still following, and none was refused
        platform.driver.stopped.set()                           # the sandbox ends: every one of them hears of it
        assert set(await asyncio.wait_for(asyncio.gather(*followers), 20)) == {"response.completed"}
    finally:
        running.cancel()
        await asyncio.gather(running, return_exceptions=True)
