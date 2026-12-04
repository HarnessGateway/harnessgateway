"""A running platform: its settings, its stores, its driver and its extensions, made once and passed to whatever
needs them, and the few things that need more than one of them."""

from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

from harnessgateway.domain.sealing import KeySealer, Sealer, TurnSealer
from harnessgateway.driver.base import Driver, DriverError
from harnessgateway.driver.docker import DockerDriver
from harnessgateway.errors import Refused
from harnessgateway.extensions import Extensions
from harnessgateway.proxy.authority import new_authority
from harnessgateway.settings import NO_SEALING_KEY, Settings, SettingsError
from harnessgateway.store.blobs import BlobStore, DirectoryBlobs
from harnessgateway.store.db import Connection, Database
from harnessgateway.store.files import Files
from harnessgateway.store.grants import Grants
from harnessgateway.store.identities import Identities, Logins
from harnessgateway.store.keys import Keys
from harnessgateway.store.once import AUTHORITY, Once
from harnessgateway.store.orgs import Orgs
from harnessgateway.store.resources import Resources
from harnessgateway.store.rounds import Rounds
from harnessgateway.store.sessions import Sessions
from harnessgateway.store.snapshots import Snapshots
from harnessgateway.store.turns import Turns
from harnessgateway.store.usage import Usage
from harnessgateway.store.views import Views


class NoDriver:
    """What stands where a driver would in a process that runs no sandbox (the API): it has the name the settings
    give, for whoever asks what the installation runs on, and nothing else. Whatever is asked of it is refused:
    such a process is given nothing a driver works with, and none is made for it."""

    def __init__(self, name: str) -> None:
        self.name = name

    def __getattr__(self, asked: str) -> Any:
        raise DriverError(f"this process runs no sandbox, and has no driver to {asked} with: the runner does")


@dataclass(frozen=True)
class Platform:
    settings: Settings
    extensions: Extensions
    db: Database
    driver: Driver
    sealer: Sealer                             # the installation's own: an edition's secrets, which it also opens
    turn_sealer: TurnSealer                    # a turn's secrets: any process seals one, and the runner alone opens it
    blobs: BlobStore
    orgs: Orgs
    identities: Identities
    logins: Logins
    keys: Keys
    resources: Resources
    turns: Turns
    sessions: Sessions
    snapshots: Snapshots
    files: Files
    usage: Usage
    grants: Grants
    once: Once
    rounds: Rounds
    views: Views

    @staticmethod
    def own_sealer(settings: Settings, extensions: Extensions) -> Sealer:
        """The installation's own sealer: an extension's (a key service), or the key the process was given."""
        sealer = extensions.sealer(settings)
        if sealer is None:
            if settings.secret_key is None:
                raise SettingsError(NO_SEALING_KEY)
            sealer = KeySealer(settings.secret_key)
        return sealer

    @classmethod
    def of(cls, settings: Settings, db: Database, extensions: Extensions, *, sealer: Sealer, turn_sealer: TurnSealer,
           driver: Driver | None = None) -> "Platform":
        """The platform these settings describe, with each part an extension supplies in place of the core's."""
        scheme, separator, _ = settings.blobs.partition("://")
        stores = extensions.blob_stores()
        if separator and scheme not in stores:
            raise SettingsError(f"HG_BLOBS names a {scheme}:// store, and no extension provides one")
        blobs: BlobStore = stores[scheme](settings.blobs) if separator else DirectoryBlobs(Path(settings.blobs))
        drivers = extensions.drivers(
            {"docker": lambda s: DockerDriver(namespace=s.namespace, data=s.data, runtime=s.runtime,
                                              subnet=s.sandbox_subnet)})
        if driver is None:
            if settings.driver not in drivers:
                raise SettingsError(f"HG_DRIVER is one of {', '.join(sorted(drivers))}: {settings.driver!r}")
            # Only a process that opens a turn's secrets runs sandboxes: any other is made no driver, so it needs
            # nothing a driver needs (a socket, a cluster's credentials).
            runs = turn_sealer.opens
            driver = drivers[settings.driver](settings) if runs else cast(Driver, NoDriver(settings.driver))
        tell = extensions.on_change
        return cls(settings, extensions, db, driver, sealer, turn_sealer, blobs, Orgs(db), Identities(db, tell),
                   Logins(db, tell), Keys(db, tell),
                   Resources(db, blobs, turn_sealer, tell), Turns(db, turn_sealer, tell), Sessions(db, tell),
                   Snapshots(db, blobs), Files(db, blobs, tell), Usage(db), Grants(db, turn_sealer), Once(db),
                   Rounds(db), Views(db))

    async def authority(self) -> tuple[str, str]:
        """The installation's certificate authority: its certificate and its private key, as PEM. It is one of a
        turn's secrets: the runner alone is given it."""
        certificate, key = await self.once.kept(AUTHORITY, lambda: list(new_authority()), self.turn_sealer)
        return certificate, key

    async def announce(self, name: str, org_id: str, **about: Any) -> None:
        """Tell the extensions what happened by itself. It cannot be refused, and fails nothing."""
        await self.extensions.on_event(name, {"org_id": org_id, "at": datetime.now(UTC).isoformat(), **about})

    async def remove_identity(self, conn: Connection, org_id: str, identity_id: str, *, by: str) -> None:
        """Remove an identity, end its logins, and revoke its keys, in the caller's transaction: all, or none."""
        await self.identities.remove(conn, org_id, identity_id, by=by)
        await self.keys.revoke_of(conn, org_id, identity_id, by=by)

    async def remove_session(self, org_id: str, session_id: str, *, by: str | None) -> None:
        """Delete a session: its turns and its snapshots, here; its folders, by the runner, which is told with the
        session's deletion. `by` is who deletes it; None when nobody does (the session of a turn that was not to
        be stored)."""
        await self.snapshots.release(org_id, await self.sessions.remove(org_id, session_id, by=by))

    async def forget(self, org_id: str, turn_id: str) -> None:
        """Delete a turn that was not to be stored, and its session with it when nothing else is left in it. One
        that is still running (its caller went away) is left for housekeeping to find later. It is no change of
        anyone's: nothing is told of it."""
        try:
            await self.turns.delete(org_id, turn_id, by=None)
            if (session_id := await self.sessions.emptied_by(org_id, turn_id)) is not None:
                await self.remove_session(org_id, session_id, by=None)
        except Refused:
            pass
