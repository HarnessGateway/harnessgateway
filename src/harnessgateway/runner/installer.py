"""Installing a harness package for an environment's image: once for each package and image, whichever environment
or turn asks first, in whichever process."""

import time

from harnessgateway.domain.contract import INSTALL_TIMEOUT_S
from harnessgateway.domain.egress import Policy
from harnessgateway.domain.package import read_archive
from harnessgateway.domain.resolve import Resolved
from harnessgateway.domain.sandbox import install_folder, install_plan, install_policy, install_scratch
from harnessgateway.driver.base import DriverError
from harnessgateway.errors import Refused
from harnessgateway.ids import new_token
from harnessgateway.platform import Platform
from harnessgateway.runner.guard import Record, Stop, guarded
from harnessgateway.store.usage import INSTALL


class InstallFailed(Exception):
    """The package could not be installed for the image. The message is the install's log, which says why."""


class Installer:
    def __init__(self, platform: Platform) -> None:
        self._platform = platform

    async def ensure(self, org_id: str, resolved: Resolved, image_id: str, *, by: str, key: str | None) -> str:
        """The id of the ready install of this harness's package for this image, installing it first if need be.
        A failed install is recorded, and tried again when next asked for. `by` and `key` are whose turn asked
        first: what the install uses is theirs."""
        platform, failure = self._platform, ""
        async with platform.resources.installing(org_id, resolved.harness.digest, image_id) as install:
            if install.ready:
                return install.id
            try:                                   # what goes wrong is recorded here, and raised once it is kept
                log, held = await self._attempt(org_id, install.id, resolved, image_id, by, key)
            except (InstallFailed, DriverError, Refused) as error:
                failure = str(error)
                await platform.driver.remove(install_folder(org_id, install.id))
            finally:
                await platform.grants.end(install.id)
            await install.end(ready=not failure, log=failure or log, held=0 if failure else held)
        if failure:
            raise InstallFailed(failure)
        return install.id

    async def _attempt(self, org_id: str, install_id: str, resolved: Resolved, image_id: str, by: str,
                       key: str | None) -> tuple[str, int]:
        """Run the install once. Its log, and the bytes it left in the harness's folder."""
        platform, environment = self._platform, resolved.environment
        package = read_archive(await platform.resources.package(org_id, resolved.harness.digest))
        folders = {"harness": install_folder(org_id, install_id), "tmp": install_scratch(org_id, install_id)}
        await platform.driver.fill(folders["harness"], {file.path: file.content for file in package.files},
                                   executable=[file.path for file in package.files if file.executable])
        token = new_token()
        may_reach = await platform.extensions.egress(org_id, install_policy(environment))
        await platform.grants.put(Policy(org_id, install_id, resolved.line.environment, may_reach), token)
        plan = install_plan(org_id=org_id, install_id=install_id, image_id=image_id, environment=environment,
                            proxy_token=token)
        await platform.driver.fill(folders["tmp"], {})
        record, stop = Record(), Stop()

        async def keep(line: str) -> None:
            record.add(line)

        began = time.monotonic()
        try:
            result = await guarded(platform.driver, plan, folders=folders, whose="the install's folders",
                                   disk_mb=environment.disk_mb, timeout_s=INSTALL_TIMEOUT_S, stop=stop,
                                   on_stdout=keep, on_stderr=keep, note=record.add)
        finally:
            await platform.driver.remove(folders["tmp"])
        log = record.text()
        if result.started:                         # each attempt is a sandbox that ran: whose turn asked for it pays
            await platform.usage.ran(org_id, install_id, kind=INSTALL, by=by, key=key,
                                     environment=resolved.line.environment, cpus=environment.cpus,
                                     memory_mb=environment.memory_mb, seconds=time.monotonic() - began,
                                     measured=result.measured)
        if stop.reason == "timed_out":
            raise InstallFailed(f"{log}\ninstall did not finish in {INSTALL_TIMEOUT_S} seconds".strip())
        if stop.reason == "out_of_disk":
            raise InstallFailed(f"{log}\ninstall passed its environment's disk limit, and was stopped".strip())
        if not result.started:
            raise InstallFailed(f"{log}\nthe install could not be started: {result.error}".strip())
        if result.exit_code != 0:
            raise InstallFailed(f"{log}\ninstall exited with code {result.exit_code}".strip())
        return log, (await platform.driver.measure({"harness": folders["harness"]})).bytes
