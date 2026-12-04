"""Folders on a local disk: how the Docker driver keeps what its sandboxes are given, and moves a session's files
in and out of them.

The platform does this work itself, as root on its data volume. What an agent wrote is never trusted: links are
recorded and never followed, a folder is never reached through one, and a file is read only once its sandbox has
ended.
"""

import asyncio
import hashlib
import os
import shutil
import stat
from collections.abc import AsyncIterator, Collection, Iterator, Mapping
from pathlib import Path

from harnessgateway.domain.contract import SANDBOX_UID
from harnessgateway.domain.snapshot import CHUNK, Entry, Manifest
from harnessgateway.driver.base import ChunkStore, Held

Found = tuple[str, Path, str, os.stat_result]   # a manifest's path, its folder, where it is under that, and its status


def _give(path: Path) -> None:
    """Hand a path to the sandbox's user. Only root can, which the platform is on its own volume."""
    if os.geteuid() == 0:
        os.lchown(path, SANDBOX_UID, SANDBOX_UID)


def _fresh(folder: Path) -> Path:
    """The folder, empty and the sandbox user's."""
    shutil.rmtree(folder, ignore_errors=True)
    folder.mkdir(parents=True)
    _give(folder)
    return folder


def _inside(folder: Path, relative: str, flags: int) -> int:
    """Open what is at a path under a folder, one part at a time and never through a link. A part that is a link
    is refused, whenever it became one: a sandbox that swaps a folder for a link while its folders are looked at
    gets nothing outside them opened, listed, or measured. The caller closes what this returns."""
    held = os.open(folder, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        parts = [part for part in relative.split("/") if part]
        for number, part in enumerate(parts):
            how = flags if number == len(parts) - 1 else os.O_RDONLY | os.O_DIRECTORY
            deeper = os.open(part, how | os.O_NOFOLLOW, dir_fd=held)
            os.close(held)
            held = deeper
        return held
    except BaseException:
        os.close(held)
        raise


def _walk(root: str, folder: Path, leave_out: frozenset[str] = frozenset()) -> Iterator[Found]:
    """Everything under a folder. A link is reported and never followed, and a folder is opened as `_inside`
    opens one. A path in `leave_out` is passed over with all it holds. The tree may be changing while it is
    walked: what vanishes, or is no longer a folder, is left out."""
    pending = [""]                                 # a stack, not recursion: a tree may be deeper than Python allows
    while pending:
        inside = pending.pop()
        try:
            listing = _inside(folder, inside, os.O_RDONLY | os.O_DIRECTORY)
        except OSError:
            continue
        try:
            with os.scandir(listing) as entries:
                for entry in entries:
                    relative = f"{inside}/{entry.name}" if inside else entry.name
                    path = f"{root}/{relative}"
                    if path in leave_out:
                        continue
                    try:
                        status = entry.stat(follow_symlinks=False)
                    except OSError:
                        continue
                    yield path, folder, relative, status
                    if stat.S_ISDIR(status.st_mode):
                        pending.append(relative)
        finally:
            os.close(listing)


def _hashes(folder: Path, relative: str) -> list[str]:
    """The hash of each chunk of a file, in order."""
    with open(_inside(folder, relative, os.O_RDONLY), "rb") as file:
        return [hashlib.sha256(data).hexdigest() for data in iter(lambda: file.read(CHUNK), b"")]


def _chunk(folder: Path, relative: str, index: int) -> bytes:
    with open(_inside(folder, relative, os.O_RDONLY), "rb") as file:
        file.seek(index * CHUNK)
        return file.read(CHUNK)


def _target(folder: Path, relative: str) -> str:
    """Where a link points, read from the folder that holds it."""
    parent, _, name = relative.rpartition("/")
    holding = _inside(folder, parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        return os.readlink(name, dir_fd=holding)
    finally:
        os.close(holding)


class LocalFolders:
    def __init__(self, root: Path) -> None:
        self._root = root

    def path(self, folder: str) -> Path:
        return self._root / folder

    async def fill(self, folder: str, files: Mapping[str, bytes], *, executable: Collection[str] = (),
                   streams: Mapping[str, AsyncIterator[bytes]] | None = None) -> None:
        target = _fresh(self.path(folder))
        for name in (*files, *(streams or {})):
            location = target / name
            for parent in reversed(location.relative_to(target).parents[:-1]):
                (target / parent).mkdir(exist_ok=True)
                _give(target / parent)
            if name in files:
                location.write_bytes(files[name])
            else:
                with location.open("wb") as out:
                    async for piece in (streams or {})[name]:
                        await asyncio.to_thread(out.write, piece)
            location.chmod(0o755 if name in executable else 0o644)
            _give(location)

    async def restore(self, folders: Mapping[str, str], manifest: Manifest, chunks: ChunkStore) -> None:
        roots = {root: _fresh(self.path(folder)) for root, folder in folders.items()}
        directories = []
        for path in sorted(manifest.entries):                    # a directory sorts before what it holds
            entry = manifest.entries[path]
            root, _, rest = path.partition("/")
            location = roots[root] / rest
            if entry.kind == "d":
                location.mkdir(mode=0o700)
                directories.append((location, entry.mode))
            elif entry.kind == "l":
                os.symlink(entry.target, location)
            else:
                with location.open("xb") as out:
                    for digest in entry.hashes:
                        await asyncio.to_thread(out.write, await chunks.get(digest))
                os.chmod(location, entry.mode)
                os.utime(location, ns=(entry.mtime, entry.mtime))
            _give(location)
        for location, mode in reversed(directories):             # last, so a read-only directory can be filled first
            os.chmod(location, mode)

    def _found(self, folders: Mapping[str, str], leave_out: frozenset[str] = frozenset()) -> list[Found]:
        return [found for root, folder in folders.items() for found in _walk(root, self.path(folder), leave_out)]

    async def save(self, folders: Mapping[str, str], parent: Manifest, leave_out: frozenset[str],
                   chunks: ChunkStore) -> Manifest:
        entries: list[Entry] = []
        read_from: dict[str, tuple[Path, str, int]] = {}       # where one copy of each chunk a changed file holds is
        for path, folder, relative, status in await asyncio.to_thread(self._found, folders, leave_out):
            mode = stat.S_IMODE(status.st_mode)
            if stat.S_ISDIR(status.st_mode):
                entries.append(Entry(path, "d", mode=mode))
            elif stat.S_ISLNK(status.st_mode):
                entries.append(Entry(path, "l", target=_target(folder, relative)))
            elif stat.S_ISREG(status.st_mode):     # anything else (a socket, a pipe, a device) is not a file to keep
                before = parent.entries.get(path)
                if before and before.unchanged(size=status.st_size, mtime=status.st_mtime_ns, mode=mode):
                    entries.append(before)
                    continue
                hashes = await asyncio.to_thread(_hashes, folder, relative)
                for index, digest in enumerate(hashes):
                    read_from.setdefault(digest, (folder, relative, index))
                entries.append(Entry(path, "f", mode=mode, size=status.st_size, mtime=status.st_mtime_ns,
                                     hashes=tuple(hashes)))
        for digest in await chunks.missing(list(read_from)):
            await chunks.put(digest, await asyncio.to_thread(_chunk, *read_from[digest]))
        return Manifest(entries)

    async def measure(self, folders: Mapping[str, str]) -> Held:
        found = await asyncio.to_thread(self._found, folders)
        return Held(sum(status.st_size for *_, status in found if stat.S_ISREG(status.st_mode)), len(found))

    async def remove(self, folder: str) -> None:
        await asyncio.to_thread(shutil.rmtree, self.path(folder), True)
