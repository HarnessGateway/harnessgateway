"""The Docker driver: sandboxes are containers on this host, started with the docker CLI, and their folders are
sub-folders of one data volume, which no sandbox is ever given whole.

Every hardening flag is on every sandbox's command line, and none of them is optional. A sandbox that has a
network has one of its own: an internal network made for it, whose only other member is the egress proxy. Two
sandboxes are never on one network, so neither can reach the other, whatever either listens on.
"""

import asyncio
import hashlib
import ipaddress
import json
import time
from asyncio.subprocess import PIPE, STDOUT
from collections.abc import AsyncIterator, Collection, Mapping
from datetime import UTC, datetime
from pathlib import Path

from harnessgateway.domain.contract import PROXY_HOST, SANDBOX_UID
from harnessgateway.domain.events import LINE_MAX
from harnessgateway.domain.sandbox import SandboxPlan
from harnessgateway.domain.snapshot import Manifest
from harnessgateway.driver.base import ChunkStore, DriverError, Held, OnLine, SandboxExit
from harnessgateway.driver.folders import LocalFolders
from harnessgateway.driver.meter import Meter

FOLDERS = "folders"                            # where on the data volume sandboxes' folders are kept
_NEVER_STARTED = "0001-01-01T00:00:00Z"        # what Docker reports as the start of a container that never ran
_PROXY_S = 5.0                                 # how long the proxy's container is believed: a restarted one moved
_OWN_PREFIX = 29                               # a sandbox's own network: its gateway, the proxy, itself, and room
_TRIES = 256                                   # how many of those are tried before saying there is no room
_LEFT_AFTER_S = 600                            # how old a network with no sandbox is before a dead runner left it


def own_subnets(pool: str, name: str) -> list[str]:
    """The networks a sandbox of this name may be given, of those the pool is cut into, in the order they are
    tried: from a place its name decides, so that two sandboxes seldom ask for the same one."""
    cut = list(ipaddress.ip_network(pool).subnets(new_prefix=_OWN_PREFIX))
    first = int(hashlib.sha256(name.encode()).hexdigest(), 16) % len(cut)
    return [str(cut[(first + step) % len(cut)]) for step in range(min(_TRIES, len(cut)))]


def own_network(network: str, subnet: str, namespace: str) -> tuple[str, ...]:
    """What makes a sandbox's own network. It is internal: nothing on it is routed anywhere. And its bridge is given
    no address on the host: a sandbox has no way to the host it runs on, and the host's own addresses do not
    change each time a sandbox starts or ends, which a browser on that host takes for its network changing."""
    return ("network", "create", "--internal", "--subnet", subnet,
            "--opt", "com.docker.network.bridge.inhibit_ipv4=true",
            "--label", f"hg.namespace={namespace}", "--label", "hg.sandbox=1", network)


def command(plan: SandboxPlan, *, name: str, volume: str, network: str, runtime: str | None = None,
            proxy_address: str | None = None) -> list[str]:
    """The command that runs a sandbox. `--quiet` so that what it prints is the container's output and nothing
    else. The sandbox is told the proxy's address: under gVisor it has a network stack of its own, which
    Docker's name service does not reach."""
    mounts = [part for mount in plan.mounts for part in (
        "--mount", f"type=volume,source={volume},target={mount.path},volume-subpath={FOLDERS}/{mount.folder},"
                   f"volume-nocopy{',readonly' if mount.read_only else ''}")]
    # /tmp here is the sandbox's own: in memory and counted against its limit, unless the plan mounts a folder there.
    tmp = ["--tmpfs", f"/tmp:rw,exec,size={plan.tmp_mb}m"] if plan.tmp_mb is not None else []  # noqa: S108
    return [
        "docker", "run", "--quiet", "--name", name,
        "--init", "--env", "TINI_KILL_PROCESS_GROUP=1",     # a stop reaches everything the sandbox's program started
        "--network", network if plan.networked else "none",
        *(["--add-host", f"{PROXY_HOST}:{proxy_address}"] if plan.networked and proxy_address else []),
        *(["--runtime", runtime] if runtime else []),
        "--cpus", f"{plan.cpus:g}", "--memory", f"{plan.memory_mb}m", "--memory-swap", f"{plan.memory_mb}m",
        "--pids-limit", str(plan.pids),
        "--read-only", *tmp,
        "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
        "--user", f"{SANDBOX_UID}:{SANDBOX_UID}",
        "--workdir", plan.workdir, *mounts,
        *(part for key, value in plan.env.items() for part in ("--env", f"{key}={value}")),
        "--entrypoint", plan.command, plan.image, *plan.args,    # whatever entry point the image names never runs
    ]


class Lines:
    """Bytes in, whole lines out. A line past the limit is cut one character over it: it is then refused as too
    long, which says what happened, where a line silently cut to fit would not."""

    def __init__(self, limit: int = LINE_MAX) -> None:
        self._limit = limit
        self._held = bytearray()
        self._over = False

    def _line(self, raw: bytes) -> str:
        return raw[: self._limit + 1].decode("utf-8", errors="replace")

    def feed(self, data: bytes) -> list[str]:
        lines = []
        for piece in data.splitlines(keepends=True):
            if not self._over:
                self._held += piece[: self._limit + 1 - len(self._held)]
            if piece.endswith(b"\n"):
                lines.append(self._line(bytes(self._held).rstrip(b"\r\n")))
                self._held.clear()
                self._over = False
            else:
                self._over = len(self._held) > self._limit
        return lines

    def rest(self) -> list[str]:
        held, self._held = bytes(self._held), bytearray()
        return [self._line(held)] if held else []


async def _pump(stream: asyncio.StreamReader, on_line: OnLine) -> None:
    lines = Lines()
    while data := await stream.read(65536):
        for line in lines.feed(data):
            await on_line(line)
    for line in lines.rest():
        await on_line(line)


class DockerDriver:
    name = "docker"

    def __init__(self, *, namespace: str, data: Path, runtime: str = "runsc", subnet: str = "198.18.0.0/16") -> None:
        self._namespace = namespace                # names every container and network it makes
        self._volume = f"{namespace}-data"         # the data volume, as Docker knows it
        self._network = f"{namespace}-sandbox"     # where the egress proxy is found: no sandbox is ever on it
        self._subnet = subnet                      # what each sandbox's own network is cut from
        self._folders = LocalFolders(data / FOLDERS)
        self._runtime_setting = runtime
        self._runtime: str | None = None
        self._runtime_known = False
        self._proxy: tuple[float, str | None] = (0.0, None)      # until when it is believed, and the proxy's container
        self._tidied = False
        self._dropping: set[asyncio.Task[None]] = set()          # networks being removed behind sandboxes that ended

    async def _docker(self, *args: str) -> tuple[int, str]:
        process = await asyncio.create_subprocess_exec("docker", *args, stdout=PIPE, stderr=STDOUT)
        output, _ = await process.communicate()
        return process.returncode or 0, output.decode("utf-8", errors="replace").strip()

    async def _checked(self, *args: str) -> str:
        code, output = await self._docker(*args)
        if code != 0:
            raise DriverError(f"docker {args[0]} failed: {output[-500:]}")
        return output

    async def _isolating_runtime(self) -> str | None:
        """The runtime to name on a sandbox's command line: gVisor, which the daemon must have; None for the
        daemon's default, when the installation says its sandboxes share the host's kernel. Which it is is never
        guessed: a host without gVisor runs no sandbox until someone says that is meant."""
        if not self._runtime_known:
            if self._runtime_setting == "runsc":
                if "runsc" not in json.loads(await self._checked("info", "--format", "{{json .Runtimes}}")):
                    raise DriverError(
                        "this Docker daemon has no runsc runtime (gVisor), which is what isolates a sandbox from this "
                        "host's kernel. Install it (https://gvisor.dev/docs/user_guide/install/), or set "
                        "HG_RUNTIME=runc to run sandboxes on this host's kernel: for development and trusted code only")
                self._runtime = "runsc"
            self._runtime_known = True
        return self._runtime

    async def isolation(self) -> str:
        return "gvisor" if await self._isolating_runtime() == "runsc" else "none"

    async def image_id(self, ref: str) -> str:
        code, output = await self._docker("image", "inspect", "--format", "{{.Id}}", "--", ref)    # a reference, and
        if code != 0:                                                                              # never an option
            await self._checked("pull", "--quiet", "--", ref)
            output = await self._checked("image", "inspect", "--format", "{{.Id}}", "--", ref)
        return output

    async def _proxy_container(self) -> str:
        """The container that answers to the proxy's name. Without it no sandbox is given a network."""
        if self._proxy[0] <= time.monotonic():
            found = None
            code, attached = await self._docker("network", "inspect", "--format", "{{json .Containers}}", self._network)
            for container in (json.loads(attached) if code == 0 else {}):
                _, networks = await self._docker("inspect", "--format", "{{json .NetworkSettings.Networks}}", container)
                try:
                    here = json.loads(networks).get(self._network) or {}
                except (ValueError, AttributeError):
                    continue                                     # it went away meanwhile
                if PROXY_HOST in (here.get("Aliases") or []) or PROXY_HOST in (here.get("DNSNames") or []):
                    found = container
            self._proxy = (time.monotonic() + _PROXY_S, found)
        if self._proxy[1] is None:
            raise DriverError("the egress proxy is not running: a sandbox is given no network without it")
        return self._proxy[1]

    def _own(self, name: str) -> str:
        return f"{self._namespace}-net-{name}"

    async def _own_network(self, name: str) -> tuple[str, str]:
        """A network of this sandbox's own, with the proxy on it: its name, and the proxy's address there. It is
        internal (no way out but the proxy), and it is cut from the pool at the first place that is free."""
        proxy, network = await self._proxy_container(), self._own(name)
        for subnet in own_subnets(self._subnet, name):
            make = own_network(network, subnet, self._namespace)
            code, said = await self._docker(*make)
            if code != 0 and "already exists" in said.lower():   # what an earlier sandbox of this name left
                await self._drop_network(network)
                code, said = await self._docker(*make)
            if code == 0:
                address = str(ipaddress.ip_network(subnet)[2])   # the first is a gateway's by custom: its next
                await self._checked("network", "connect", "--ip", address, "--alias", PROXY_HOST, network, proxy)
                return network, address
            if "overlap" not in said.lower():
                raise DriverError(f"docker network create failed: {said[-500:]}")
        raise DriverError(f"HG_SANDBOX_SUBNET ({self._subnet}) has no room for another sandbox's network")

    async def _drop_network(self, network: str) -> None:
        """Remove a sandbox's network, and the proxy's place on it. One that is not there is not an error."""
        with_proxy = self._proxy[1]
        if with_proxy is not None:
            await self._docker("network", "disconnect", "--force", network, with_proxy)
        await self._docker("network", "rm", network)

    async def _tidy(self) -> None:
        """Remove the networks a runner that died left: those of this installation that are old and have no
        sandbox. Done once, before this process's first sandbox."""
        if self._tidied:
            return
        self._tidied = True
        _, listed = await self._docker("network", "ls", "--filter", f"label=hg.namespace={self._namespace}",
                                       "--filter", "label=hg.sandbox", "--format", "{{.Name}}")
        for network in listed.split():
            sandbox = self._container(network.removeprefix(self._own("")))
            code, made = await self._docker("network", "inspect", "--format", "{{.Created}}", network)
            running, _ = await self._docker("inspect", "--format", "{{.Id}}", sandbox)
            try:
                age = (datetime.now(UTC) - datetime.fromisoformat(made.split()[0])).total_seconds() if code == 0 else 0
            except (ValueError, IndexError):
                age = 0
            if running != 0 and age > _LEFT_AFTER_S:
                await self._drop_network(network)

    # folders: the work is LocalFolders'

    async def fill(self, folder: str, files: Mapping[str, bytes], *, executable: Collection[str] = (),
                   streams: Mapping[str, AsyncIterator[bytes]] | None = None) -> None:
        await self._folders.fill(folder, files, executable=executable, streams=streams)

    async def restore(self, folders: Mapping[str, str], manifest: Manifest, chunks: ChunkStore) -> None:
        await self._folders.restore(folders, manifest, chunks)

    async def save(self, folders: Mapping[str, str], parent: Manifest, leave_out: frozenset[str],
                   chunks: ChunkStore) -> Manifest:
        return await self._folders.save(folders, parent, leave_out, chunks)

    async def measure(self, folders: Mapping[str, str]) -> Held:
        return await self._folders.measure(folders)

    async def remove(self, folder: str) -> None:
        await self._folders.remove(folder)

    # sandboxes

    def _container(self, name: str) -> str:
        return f"{self._namespace}-{name}"

    async def run(self, plan: SandboxPlan, on_stdout: OnLine, on_stderr: OnLine) -> SandboxExit:
        name, network, proxy_address = self._container(plan.name), "none", None
        if plan.networked:
            await self._tidy()
            network, proxy_address = await self._own_network(plan.name)
        argv = command(plan, name=name, volume=self._volume, network=network, runtime=await self._isolating_runtime(),
                       proxy_address=proxy_address)
        process = await asyncio.create_subprocess_exec(*argv, stdout=PIPE, stderr=PIPE)
        assert process.stdout is not None and process.stderr is not None
        said: list[str] = []                       # the end of its standard error: when the sandbox never ran, it

        async def keep_and_pass(line: str) -> None:               # is the docker client saying why
            said.append(line)
            del said[:-20]
            await on_stderr(line)

        try:
            async with Meter(name) as meter:
                await asyncio.gather(_pump(process.stdout, on_stdout), _pump(process.stderr, keep_and_pass))
                await process.wait()
            code, state = await self._docker(
                "inspect", "--format", "{{.State.StartedAt}} {{.State.OOMKilled}} {{.State.ExitCode}}", name)
            if code != 0 or state.startswith(_NEVER_STARTED):
                return SandboxExit(started=False, error="\n".join(said)[-2000:] or state)
            _, oom, exit_code = state.split()
            return SandboxExit(started=True, exit_code=int(exit_code), out_of_memory=oom == "true",
                               measured=meter.measured)
        finally:
            if process.returncode is None:
                process.kill()
            await self._docker("rm", "--force", "--volumes", name)
            if plan.networked:                     # its network goes behind it: nothing waits for that but the next
                dropping = asyncio.create_task(self._drop_network(network))       # sandbox of the same name
                self._dropping.add(dropping)
                dropping.add_done_callback(self._dropping.discard)

    async def stop(self, name: str, grace_s: int) -> None:
        await self._docker("stop", "--time", str(grace_s), self._container(name))

    async def discard(self, name: str) -> None:
        await self._docker("rm", "--force", "--volumes", self._container(name))
        await self._drop_network(self._own(name))
