"""Sessions, as the requests and responses they are made of: everything needed to draw a session's conversation,
whichever application held it. A session is its owner's, and anyone else does a thing to it only as they may to
everyone's. Reading a session is reading that it is there and what it ran on; its turns are its responses, and are
asked for as reading those."""

from datetime import UTC, datetime
from typing import Any

from starlette.requests import Request
from starlette.routing import Route

from harnessgateway.api.http import SESSION_DELETE, SESSION_READ, Api, limit_of, listing, may, session_named
from harnessgateway.domain.line import NONE
from harnessgateway.domain.permission import everyones
from harnessgateway.domain.principal import Principal
from harnessgateway.ids import container_of
from harnessgateway.store.sessions import Session
from harnessgateway.store.turns import Turn


def _time(value: datetime | None) -> str | None:
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z") if value else None


def _session(session: Session) -> dict[str, Any]:
    ran_with = [session.environment, session.harness, session.provider or NONE, session.model or NONE]
    return {"id": session.id, "object": "session", "owner": session.owner, "title": session.title,
            "container_id": container_of(session.id),
            "head_response_id": session.head_turn_id, "forked_from_response_id": session.forked_from_turn_id,
            "turns": session.turns, "bytes": session.bytes, "status": session.status,
            "model": "/".join(ran_with) if session.environment and session.harness else None,     # type: ignore[arg-type]
            "created_at": _time(session.created_at), "last_active_at": _time(session.last_active_at)}


def _turn(turn: Turn) -> dict[str, Any]:
    """A turn as its two payloads: the request as it was sent, and the response as the Responses API returns it.
    The log is what its sandbox printed beside them, `used` what that sandbox used, and `key` the API key it was
    sent with, when it was sent with one. A deleted turn has neither payload."""
    kept = turn.deleted_at is None
    return {"id": turn.id, "object": "session.turn", "number": turn.number, "parent_id": turn.parent_id,
            "status": turn.status, "model": str(turn.line), "deleted": not kept, "request": turn.request,
            "response": turn.response() if kept else None, "log": turn.log, "used": turn.used, "key": turn.key_id,
            "created_at": _time(turn.created_at),
            "started_at": _time(turn.started_at), "completed_at": _time(turn.completed_at)}


def routes(api: Api) -> list[Route]:
    platform = api.platform
    sessions = platform.sessions

    async def page(request: Request, who: Principal) -> Any:
        limit = limit_of(request)
        mine = None if await may(platform, who, everyones(SESSION_READ)) else who.subject
        found = await sessions.page(who.org_id, owner=mine, after=request.query_params.get("after"), limit=limit + 1)
        return listing([_session(session) for session in found[:limit]], has_more=len(found) > limit)

    async def one(request: Request, who: Principal) -> Any:
        return _session(await sessions.get(who.org_id, await session_named(platform, who, request.path_params["id"])))

    async def turns(request: Request, who: Principal) -> Any:
        session_id = await session_named(platform, who, request.path_params["id"], "responses.read")
        return listing([_turn(turn) for turn in await sessions.turns(who.org_id, session_id)])

    async def delete(request: Request, who: Principal) -> Any:
        session_id = await session_named(platform, who, request.path_params["id"], SESSION_DELETE)
        await platform.remove_session(who.org_id, session_id, by=who.subject)
        return {"id": session_id, "object": "session", "deleted": True}

    return [
        api.route("/v1/sessions", "GET", SESSION_READ, page),
        api.route("/v1/sessions/{id}", "GET", SESSION_READ, one),
        api.route("/v1/sessions/{id}", "DELETE", SESSION_DELETE, delete),
        api.route("/v1/sessions/{id}/turns", "GET", "responses.read", turns),
    ]
