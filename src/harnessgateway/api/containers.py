"""The OpenAI Containers API: a session's work, as its latest saved turn left it. It is how what an agent made is
listed, fetched, and removed with its session, by any client that already speaks that API. A container is made by
a response and written by its turns, so the routes of that API that make one, or change its files, say so."""

import hashlib
from collections import OrderedDict
from typing import Any

from starlette.requests import Request
from starlette.responses import StreamingResponse
from starlette.routing import Route

from harnessgateway.api.http import Api, limit_of, listing, may, page_of, reaches
from harnessgateway.domain.permission import everyones
from harnessgateway.domain.principal import Principal
from harnessgateway.domain.snapshot import Entry
from harnessgateway.errors import NotFound
from harnessgateway.ids import container_of, is_id, session_of
from harnessgateway.platform import Platform
from harnessgateway.store.sessions import Session

_WORK = "work/"                                # a container shows the work folder; the mind is the agent's own
_KEPT = 16
_MADE_BY_TURNS = ("is not supported: a container is a session's work, made by a response and written by its turns. "
                  "Give an agent a file by uploading it (POST /v1/files) and naming it in a request's input")


def _hidden(path: str) -> bool:
    """Whether a path is in a hidden folder, or is a hidden file: where tools keep their caches and their installs."""
    return any(part.startswith(".") for part in path.split("/"))


class Work:
    """A session's work, as its latest saved turn left it: its files by path, with what is hidden last. A tool's
    cache may be ten thousand files, and what an agent made must not be listed after it. A snapshot never changes
    and a client asks for many files of one, so the last few that were read are kept."""

    def __init__(self, platform: Platform) -> None:
        self._platform = platform
        self._read: OrderedDict[str, dict[str, Entry]] = OrderedDict()

    async def files(self, org_id: str, session_id: str) -> dict[str, Entry]:
        saved = await self._platform.sessions.saved(org_id, session_id)
        if saved is None:
            return {}
        if saved not in self._read:
            found = (await self._platform.snapshots.manifest(org_id, saved)).files(_WORK)
            self._read[saved] = dict(sorted(found.items(), key=lambda held: (_hidden(held[0]), held[0])))
            while len(self._read) > _KEPT:
                self._read.popitem(last=False)
        self._read.move_to_end(saved)
        return self._read[saved]


def routes(api: Api) -> list[Route]:
    sessions, snapshots, made = api.platform.sessions, api.platform.snapshots, Work(api.platform)

    def file_id(path: str) -> str:
        """A file's id in a container: made from its path, so it is the same for as long as the path is there."""
        return f"cfile_{hashlib.sha256(path.encode()).hexdigest()[:32]}"

    async def session(who: Principal, container: str, action: str = "containers.read") -> Session:
        """The session whose work a container is, once that work is the caller's to read, or to delete."""
        try:
            if not is_id(container, "container"):
                raise NotFound(container)
            found = await sessions.get(who.org_id, session_of(container))
        except NotFound:
            raise NotFound(f"there is no container {container}") from None
        await reaches(api.platform, who, found.id, action, kind="containers", name=container)
        return found

    async def work(who: Principal, container: str) -> dict[str, Entry]:
        return await made.files(who.org_id, (await session(who, container)).id)

    def held(found: Session) -> dict[str, Any]:
        return {"id": container_of(found.id), "object": "container", "name": found.id, "status": "running",
                "created_at": int(found.created_at.timestamp()),
                "last_active_at": int(found.last_active_at.timestamp())}

    def shown(container: str, path: str, entry: Entry) -> dict[str, Any]:
        return {"id": file_id(path), "object": "container.file", "container_id": container,
                "created_at": entry.mtime // 1_000_000_000, "bytes": entry.size, "path": f"/work/{path}",
                "source": "assistant"}

    async def find(request: Request, who: Principal) -> tuple[str, Entry]:
        container, wanted = request.path_params["id"], request.path_params["file"]
        for path, entry in (await work(who, container)).items():
            if file_id(path) == wanted:
                return path, entry
        raise NotFound(f"container {container} has no file {wanted}")

    async def page(request: Request, who: Principal) -> Any:
        """The work of every session the caller may read, most recently active first."""
        limit, after = limit_of(request), request.query_params.get("after")
        mine = None if await may(api.platform, who, everyones("containers.read")) else who.subject
        found = await sessions.page(who.org_id, owner=mine, after=session_of(after) if after else None, limit=limit + 1)
        return listing([held(each) for each in found[:limit]], has_more=len(found) > limit)

    async def one(request: Request, who: Principal) -> Any:
        return held(await session(who, request.path_params["id"]))

    async def delete(request: Request, who: Principal) -> Any:
        """A container goes with its session, and is all of it: its turns, its snapshots, and its folders."""
        found = await session(who, request.path_params["id"], "containers.delete")
        await api.platform.remove_session(who.org_id, found.id, by=who.subject)
        return {"id": container_of(found.id), "object": "container.deleted", "deleted": True}

    async def files(request: Request, who: Principal) -> Any:
        container = request.path_params["id"]
        found = await work(who, container)
        return page_of([shown(container, path, entry) for path, entry in found.items()], request)

    async def file(request: Request, who: Principal) -> Any:
        path, entry = await find(request, who)
        return shown(request.path_params["id"], path, entry)

    async def content(request: Request, who: Principal) -> Any:
        _, entry = await find(request, who)
        return StreamingResponse(snapshots.content(who.org_id, entry), media_type="application/octet-stream",
                                 headers={"Content-Length": str(entry.size)})

    return [
        api.route("/v1/containers", "GET", "containers.read", page),
        api.refuses("/v1/containers", "POST", f"making a container {_MADE_BY_TURNS}"),
        api.route("/v1/containers/{id}", "GET", "containers.read", one),
        api.route("/v1/containers/{id}", "DELETE", "containers.delete", delete),
        api.route("/v1/containers/{id}/files", "GET", "containers.read", files),
        api.refuses("/v1/containers/{id}/files", "POST", f"adding a file to a container {_MADE_BY_TURNS}"),
        api.route("/v1/containers/{id}/files/{file}", "GET", "containers.read", file),
        api.refuses("/v1/containers/{id}/files/{file}", "DELETE", f"deleting a container's file {_MADE_BY_TURNS}"),
        api.route("/v1/containers/{id}/files/{file}/content", "GET", "containers.read", content),
    ]
