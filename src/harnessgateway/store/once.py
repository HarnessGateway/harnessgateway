"""What the installation makes once and keeps: its certificate authority, the key pair a turn's secrets are sealed
with, and what the runner says of itself. Whichever process asks first makes it, and every process is given the
same one."""

import asyncio
import base64
import json
import time
from collections.abc import Callable
from typing import Any

from psycopg.types.json import Jsonb

from harnessgateway.domain.sealing import KeySealer, Sealer, TurnSealer, for_the_runner, key_from
from harnessgateway.settings import SettingsError
from harnessgateway.store.db import Database

AUTHORITY = "authority"                        # the installation's certificate authority: a turn's secret too
PUBLIC, PRIVATE = "turn-public", "turn-private"
RUNTIME = "runtime"                            # what the runner says of itself: its driver, and its isolation
_WAIT_S = 120.0                                # how long a process that only seals waits for the runner's pair


class Once:
    def __init__(self, db: Database) -> None:
        self._db = db

    async def said(self, name: str) -> Any:
        """What is kept under `name`, as it is; None when nothing is."""
        row = await self._db.one(None, "SELECT value FROM platform WHERE name = %s", [name])
        return row["value"] if row else None

    async def say(self, name: str, value: Any) -> None:
        """Keep a value under `name`, in place of what was there. It is no secret: it is kept as it is."""
        await self._db.run(None, "INSERT INTO platform (name, value) VALUES (%s, %s) ON CONFLICT (name) DO UPDATE "
                                 "SET value = EXCLUDED.value", [name, Jsonb(value)])

    async def kept(self, name: str, make: Callable[[], Any], sealer: Sealer) -> Any:
        """What is kept sealed under `name`. `make` makes it, as something JSON holds, the first time it is asked
        for. Only a process whose sealer opens is given it."""
        if await self.said(name) is None:
            sealed = sealer.seal(json.dumps(make()), "platform", name)
            await self._db.run(None, "INSERT INTO platform (name, value) VALUES (%s, %s) ON CONFLICT DO NOTHING",
                               [name, Jsonb(sealed)])
        return json.loads(sealer.open(await self.said(name), "platform", name))

    async def resealed(self, name: str, sealer: TurnSealer) -> bool:
        """Seal again, for the runner, what is kept sealed under `name` by the installation's own key, as it was
        before 3.0. Whether anything was. From then on only the runner opens it."""
        kept = await self.said(name)
        if kept is None or for_the_runner(kept):
            return False
        await self.say(name, sealer.seal(sealer.open(kept, "platform", name), "platform", name))
        return True

    async def turn_sealer(self, own: Sealer, proxy_key: str | None) -> TurnSealer:
        """The sealer of a turn's secrets, for this process. The runner, which holds the proxy's key, makes the
        pair the first time and opens with it: the private key is kept sealed twice, by a key made from the
        proxy's key (which the API is never given) and then by the installation's own sealer (its key, or an
        edition's key service), so it takes both to open it. Any other process is given the public key, and seals
        only: it waits for the runner to have made the pair."""
        if proxy_key is None:
            deadline = time.monotonic() + _WAIT_S
            while (public := await self.said(PUBLIC)) is None:
                if time.monotonic() > deadline:
                    raise SettingsError("no runner has started on this database yet: start `harnessgateway runner` "
                                        "first, with HG_PROXY_KEY. It makes the key every secret is sealed with")
                await asyncio.sleep(0.5)
            return TurnSealer(base64.b64decode(public))
        wrap = KeySealer(key_from(proxy_key, "harnessgateway turn key"))
        if await self.said(PRIVATE) is None:
            public, private = TurnSealer.new()
            sealed = own.seal(wrap.seal(base64.b64encode(private).decode(), "platform", PRIVATE), "platform", PRIVATE)
            async with self._db.tx() as conn:      # both or neither: a pair is never half kept
                for name, value in ((PRIVATE, sealed), (PUBLIC, base64.b64encode(public).decode())):
                    await conn.execute("INSERT INTO platform (name, value) VALUES (%s, %s) ON CONFLICT DO NOTHING",
                                       [name, Jsonb(value)])
        try:
            private = base64.b64decode(wrap.open(own.open(await self.said(PRIVATE), "platform", PRIVATE),
                                                 "platform", PRIVATE))
        except ValueError:
            raise SettingsError("the key a turn's secrets are opened with does not open: HG_PROXY_KEY or the sealing "
                                "key is not the one this installation's secrets were sealed under") from None
        return TurnSealer(base64.b64decode(await self.said(PUBLIC)), private, before=own)
