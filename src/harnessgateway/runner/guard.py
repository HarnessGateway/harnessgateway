"""Running one sandbox under its limits: what its folders hold measured beside it, a time limit over it, and a stop
honoured. A turn's sandbox and an install's are both run this way, so neither has a limit the other lacks."""

import asyncio
import time
from collections import deque
from collections.abc import Callable, Mapping

from harnessgateway.domain.events import storable
from harnessgateway.domain.sandbox import SandboxPlan
from harnessgateway.domain.snapshot import ENTRIES_MAX
from harnessgateway.driver.base import Driver, DriverError, OnLine, SandboxExit
from harnessgateway.store.turns import LOG_MAX

_MIB = 1024 * 1024
_STOP_AGAIN_S = 1.0
_MEASURE_EVERY_S = 0.5
# A limit was passed: what passed it is ended at once, where any other stop gives a program time to end itself.
AT_ONCE = frozenset({"out_of_disk", "too_much_output"})


class Record:
    """The end of everything said about a sandbox: what it printed to standard error, and what the platform noted.
    It holds the last of it, however much was said."""

    def __init__(self) -> None:
        self._lines: deque[str] = deque()
        self._size = 0

    def add(self, text: str) -> None:
        self._lines.append(storable(text))
        self._size += len(text) + 1
        while self._size > LOG_MAX and len(self._lines) > 1:
            self._size -= len(self._lines.popleft()) + 1

    def text(self) -> str:
        return "\n".join(self._lines)[-LOG_MAX:]


class Stop:
    """A request to stop a sandbox, and why. The first reason given is the one that counts."""

    def __init__(self) -> None:
        self.reason: str | None = None
        self.asked = asyncio.Event()

    def ask(self, reason: str) -> None:
        if self.reason is None:
            self.reason = reason
            self.asked.set()


async def guarded(driver: Driver, plan: SandboxPlan, *, folders: Mapping[str, str], whose: str, disk_mb: int,
                  timeout_s: float, stop: Stop, on_stdout: OnLine, on_stderr: OnLine,
                  note: Callable[[str], None]) -> SandboxExit:
    """Run a sandbox to its end. Beside it, `folders` are measured against `disk_mb` and against the most entries
    a snapshot holds, `timeout_s` is counted, and `stop` is honoured: whichever asks first is why it stopped
    (`stop.reason`: out_of_disk, timed_out, or whatever the caller asked with). `whose` names the folders, and
    `note` is told what a person reading the log should know. A sandbox stopped before it began is not run."""
    if stop.reason is not None:
        return SandboxExit(started=True)

    async def measure() -> None:
        while True:
            began = time.monotonic()
            held = await driver.measure(folders)
            if held.bytes > disk_mb * _MIB:
                note(f"{whose} hold {held.bytes // _MIB} MiB, over the limit of {disk_mb} MiB")
                return stop.ask("out_of_disk")
            if held.entries > ENTRIES_MAX:
                note(f"{whose} hold {held.entries} files and folders, over the limit of {ENTRIES_MAX}")
                return stop.ask("out_of_disk")
            # Often, and never so often that looking is most of the work: a large tree takes a while to walk.
            await asyncio.sleep(max(_MEASURE_EVERY_S, 4 * (time.monotonic() - began)))

    async def limit() -> None:
        await asyncio.sleep(timeout_s)
        stop.ask("timed_out")

    async def enforce() -> None:                   # keep asking until it has ended: a stop that arrives before
        await stop.asked.wait()                    # the sandbox exists must not be lost
        while not sandbox.done():
            await driver.stop(plan.name, 0 if stop.reason in AT_ONCE else plan.stop_grace_s)
            await asyncio.sleep(_STOP_AGAIN_S)

    sandbox = asyncio.create_task(driver.run(plan, on_stdout, on_stderr))
    guards = [asyncio.create_task(guard()) for guard in (measure, limit, enforce)]
    try:
        return await sandbox
    except DriverError as error:
        return SandboxExit(started=False, error=str(error))
    finally:
        for guard in guards:
            guard.cancel()
        await asyncio.gather(*guards, return_exceptions=True)
