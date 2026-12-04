"""The platform's two processes, and the one thing done on the host: a lost password is reset.

`harnessgateway api` takes callers' requests. It holds no socket that starts a sandbox, no folder a sandbox is
given, and no key that opens a turn's secret: it reads and writes the database and the blob store, and seals.
`harnessgateway runner` faces nothing outside: it runs turns, in sandboxes it alone can start, with secrets it
alone can open, and answers the egress proxy. What one must not hold, the other does."""

import asyncio
import contextlib
import logging
import secrets
import signal
from collections.abc import AsyncIterator, Iterator
from typing import TextIO

import uvicorn
from starlette.applications import Starlette

from harnessgateway import __version__, defaults
from harnessgateway.api.app import internal_app, public_app
from harnessgateway.domain import contract
from harnessgateway.domain.change import HOST, PLATFORM
from harnessgateway.domain.sandbox import GIVEN_FOLDER
from harnessgateway.driver.base import Driver
from harnessgateway.errors import Invalid
from harnessgateway.extensions import Extensions
from harnessgateway.ids import DEFAULT_ORG
from harnessgateway.platform import Platform
from harnessgateway.proxy.authority import trust_bundle
from harnessgateway.runner.housekeeping import housekeeping
from harnessgateway.runner.runner import Runner
from harnessgateway.settings import Settings, SettingsError
from harnessgateway.store.db import CORE, SCHEMA, Database
from harnessgateway.store.once import RUNTIME, Once

log = logging.getLogger(__name__)
INCOMING = "blobs/.incoming"                   # on the data volume: where the API takes an upload in


def given(certificate: str) -> dict[str, bytes]:
    """What every sandbox is given, read-only, by its path under the folder: the certificates it trusts."""
    return {contract.CA_BUNDLE[len(contract.GIVEN) + 1:]: trust_bundle(certificate).encode()}


class Broken(Exception):
    """A part of the platform that must keep running has ended. The process ends with it, to be started again."""


async def prepared(settings: Settings, db: Database, *, driver: Driver | None = None) -> Platform:
    """The platform on an open database, ready to work: its extensions loaded, every layer's schema up to date,
    its organization there, and each extension started. A process that was given the proxy's key opens a turn's
    secrets, and makes the key they are sealed with the first time; any other seals them, and opens none.
    `driver` stands in for the one the settings name."""
    extensions = Extensions.load(settings.extensions)
    await db.migrate([(CORE, SCHEMA), *extensions.migrations()])
    own = Platform.own_sealer(settings, extensions)
    platform = Platform.of(settings, db, extensions, sealer=own, driver=driver,
                           turn_sealer=await Once(db).turn_sealer(own, settings.proxy_key))
    await platform.orgs.ensure(DEFAULT_ORG, "Organization")
    await extensions.start(platform)
    return platform


@contextlib.asynccontextmanager
async def opened(settings: Settings) -> AsyncIterator[Platform]:
    """The platform, ready to work, for as long as the block lasts."""
    db = Database(settings.database_url)
    await db.open()
    try:
        yield await prepared(settings, db)
    finally:
        await db.close()


async def new_password(platform: Platform, name: str, given: TextIO) -> str:
    """Give a user a new password, on the host: the way back in when a password is lost. It is the line `given`
    holds, or one made here when that is empty. Every login of theirs ends. It is run by someone who could read
    the database anyway."""
    found = await platform.identities.named(name)
    if found is None:
        raise Invalid(f"there is no user named {name!r}", param="name")
    password = given.readline().rstrip("\n") or secrets.token_urlsafe(18)
    async with platform.db.tx(found.org_id) as conn:
        await platform.identities.set_password(conn, found.org_id, found.id, password, by=HOST)
    return password


class _Server(uvicorn.Server):
    """A server that leaves signals to the process, which stops it."""

    @contextlib.contextmanager
    def capture_signals(self) -> Iterator[None]:
        yield


def _server(app: Starlette, port: int) -> _Server:
    return _Server(uvicorn.Config(app, host="0.0.0.0", port=port, log_config=None, access_log=False))  # noqa: S104


def _told_to_stop() -> asyncio.Event:
    stop = asyncio.Event()
    for name in (signal.SIGTERM, signal.SIGINT):
        asyncio.get_running_loop().add_signal_handler(name, stop.set)
    return stop


async def api(settings: Settings) -> None:
    """Serve the public API, and the console beside it, until told to stop."""
    async with opened(settings) as platform:
        if platform.turn_sealer.opens:
            log.warning("THIS PROCESS HOLDS HG_PROXY_KEY, AND SO CAN OPEN EVERY SECRET: the API is given no proxy key. "
                        "Leave HG_PROXY_KEY out of its environment")
        log.info("HarnessGateway %s: the API, on port %d", __version__, settings.port)
        server, stop = _server(public_app(platform), settings.port), _told_to_stop()
        serving = asyncio.create_task(server.serve())
        await asyncio.wait({asyncio.create_task(stop.wait()), serving}, return_when=asyncio.FIRST_COMPLETED)
        server.should_exit = True
        await asyncio.gather(serving, return_exceptions=True)


async def starting(platform: Platform) -> None:
    """What the runner does before it runs anything: it says what runs its sandboxes, makes the place an upload
    arrives, gives every sandbox the certificates it trusts, and puts the packages that ship at this version's."""
    isolation = await platform.driver.isolation()
    log.info("HarnessGateway %s: the runner, driver %s, isolation %s", __version__, platform.driver.name, isolation)
    if isolation == "none":
        log.warning("ISOLATION IS NONE: sandboxes share this host's kernel. This is for development and for "
                    "trusted code only. Install gVisor (runsc) to isolate them.")
    await platform.once.say(RUNTIME, {"driver": platform.driver.name, "isolation": isolation})
    await asyncio.to_thread((platform.settings.data / INCOMING).mkdir, parents=True, exist_ok=True)
    certificate, _ = await platform.authority()
    await platform.driver.fill(GIVEN_FOLDER, given(certificate))
    for org_id in await platform.orgs.all():       # the packages that ship follow the platform: each is this version's,
        await defaults.packages(platform, org_id, by=PLATFORM)
        await defaults.given(platform, org_id, by=PLATFORM)        # and a new organization is given what one has


async def runner(settings: Settings) -> None:
    """Run turns, housekeeping, and the internal API the egress proxy calls, until told to stop. If the runner or
    housekeeping ends by itself (the database went away, say), everything is stopped and `Broken` is raised."""
    if settings.proxy_key is None:
        raise SettingsError("HG_PROXY_KEY is required: the runner answers the egress proxy with it, and opens a turn's "
                            "secrets with it")
    async with opened(settings) as platform:
        await starting(platform)
        server, stop = _server(internal_app(platform), settings.internal_port), _told_to_stop()
        serving = asyncio.create_task(server.serve())
        working = {"the runner": asyncio.create_task(Runner(platform).run()),
                   "housekeeping": asyncio.create_task(housekeeping(platform))}
        told = asyncio.create_task(stop.wait())
        await asyncio.wait({told, *working.values()}, return_when=asyncio.FIRST_COMPLETED)
        told.cancel()
        broken = [f"{name} ended: {task.exception()!r}" for name, task in working.items()
                  if task.done() and not task.cancelled()]
        log.info("stopping: running turns are stopped, saved and ended")
        for task in working.values():
            task.cancel()
        await asyncio.gather(*working.values(), return_exceptions=True)
        server.should_exit = True
        await asyncio.gather(serving, return_exceptions=True)
    if broken:
        raise Broken("; ".join(broken))
