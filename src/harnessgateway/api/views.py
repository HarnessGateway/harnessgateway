"""Links to a session's work that a browser opens by itself: how a client shows what an agent made (an image, a
video, a page that runs) without holding the files. `store/views.py` says what a link is, and `domain/view.py` how
what it opens is served."""

import time
from collections.abc import AsyncIterator
from typing import Any
from urllib.parse import quote

from starlette.requests import Request
from starlette.responses import Response, StreamingResponse
from starlette.routing import Route

from harnessgateway.api.containers import Work
from harnessgateway.api.http import Api, answered, reaches
from harnessgateway.domain import view
from harnessgateway.domain.principal import Principal
from harnessgateway.domain.snapshot import CHUNK, Entry
from harnessgateway.errors import NotFound
from harnessgateway.ids import container_of, is_id

_BELIEVED_S = 5.0                              # how long a link that opened is believed: a page asks for many files


def routes(api: Api) -> list[Route]:
    platform, work = api.platform, Work(api.platform)
    opened: dict[str, tuple[float, tuple[str, str]]] = {}      # token -> until when it is believed, and what it opens

    async def link(request: Request, who: Principal) -> Any:
        """A link to the session's work. Making one changes nothing, and opens what the caller may already read:
        so it is asked for as reading the session's files, though it is a POST. It ends with its time, or with
        the key it was made with."""
        session_id = request.path_params["id"]
        if not is_id(session_id, "session"):
            raise NotFound(f"there is no session {session_id}")
        await reaches(platform, who, session_id, "containers.read", kind="containers", name=container_of(session_id))
        token, ends = await platform.views.make(who.org_id, session_id, by=who.subject, key=who.key,
                                                lasts_s=view.LASTS_S)
        return {"object": "session.view", "url": f"/view/{token}/", "expires_at": int(ends.timestamp())}

    async def named(token: str) -> tuple[str, str] | None:
        """What a token opens now. One that just opened is believed for a moment; one that did not is asked again."""
        held = opened.get(token)
        if held and held[0] > time.monotonic():
            return held[1]
        found = await platform.views.opens(token)
        for stale in [each for each, (until, _) in opened.items() if until <= time.monotonic()]:
            del opened[stale]
        if found is not None:
            opened[token] = (time.monotonic() + _BELIEVED_S, found)
        return found

    async def span(org_id: str, entry: Entry, first: int, last: int) -> AsyncIterator[bytes]:
        """Bytes `first` to `last` of a file, reading only the chunks that hold them."""
        chunks = platform.snapshots.chunks(org_id)
        for index in range(first // CHUNK, last // CHUNK + 1):
            start = index * CHUNK
            yield (await chunks.get(entry.hashes[index]))[max(first - start, 0):last - start + 1]

    async def file(request: Request) -> Any:
        path, opens = request.path_params["path"], await named(request.path_params["token"])
        entry = (await work.files(*opens)).get(path) if opens else None
        if opens is None or entry is None:
            raise NotFound("there is nothing at this address: the link has ended, or the file is not there")
        kind = view.content_type(path)
        headers = {"Cache-Control": "no-store", "Accept-Ranges": "bytes", "X-Content-Type-Options": "nosniff",
                   "Referrer-Policy": "no-referrer",
                   "Access-Control-Allow-Origin": "*"}     # a sandboxed page has no origin, and reads its own files
        if kind != "application/pdf":              # a browser shows no PDF in a sandboxed document
            headers["Content-Security-Policy"] = view.POLICY
        if "download" in request.query_params:     # any name a file may have, as a header may carry it
            headers["Content-Disposition"] = f"attachment; filename*=UTF-8''{quote(path.rpartition('/')[2], safe='')}"
        try:
            asked = view.byte_range(request.headers.get("range"), entry.size)
        except ValueError:
            return Response(status_code=416, headers={**headers, "Content-Range": f"bytes */{entry.size}"})
        first, last = asked or (0, entry.size - 1)
        if asked:
            headers["Content-Range"] = f"bytes {first}-{last}/{entry.size}"
        headers["Content-Length"] = str(last - first + 1)
        return StreamingResponse(span(opens[0], entry, first, last), status_code=206 if asked else 200,
                                 media_type=kind, headers=headers)

    return [api.route("/v1/sessions/{id}/view", "POST", "containers.read", link),
            Route("/view/{token}/{path:path}", answered(file), methods=["GET"])]
