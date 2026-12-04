"""What every route shares: who is calling and whether they may do this to that, reading a body no further than a
limit, pages of a list, and how a refusal reaches the caller (the OpenAI error envelope)."""

import json
import logging
from collections.abc import Awaitable, Callable
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any

from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

from harnessgateway.domain import permission
from harnessgateway.domain.events import storable
from harnessgateway.domain.identity import ADMIN, LOGIN
from harnessgateway.domain.permission import ANYONE, On, allows, everyones
from harnessgateway.domain.principal import Principal
from harnessgateway.errors import Forbidden, Invalid, NotFound, Refused, TooLarge, Unauthorized
from harnessgateway.ids import is_id
from harnessgateway.platform import Platform

log = logging.getLogger(__name__)

BODY_MAX = 32 * 1024 * 1024
SESSION_READ, SESSION_WRITE, SESSION_DELETE = "sessions.read", "sessions.write", "sessions.delete"
# What a caller makes is theirs: a session with its responses and its files, an uploaded file, a key. Doing any of
# these to one that someone else made is the same action on everyone's.
OWNED = (SESSION_READ, SESSION_WRITE, SESSION_DELETE, "responses.read", "responses.write", "responses.delete",
         "containers.read", "containers.delete", "files.read", "files.delete", "keys.read", "keys.delete", "usage.read")
# What is asked beside the action a route names: changing a session (continuing one is a response, so no route
# names it), opening a provider, an environment, or a harness (the route that lists them asks only to use them), and
# each action on what is someone else's.
OPENED = ("providers.read", "environments.read", "harnesses.read")
BESIDE = (ANYONE, SESSION_WRITE, *OPENED, *(everyones(action) for action in OWNED))
KEY_FIELDS = ("name", "expires_at", "scopes")                         # what a key is made from
Handler = Callable[[Request, Principal], Awaitable[Any]]
_calling: ContextVar[Principal | None] = ContextVar("calling", default=None)


def calling() -> Principal | None:
    """Who the request being answered came from, with the key they came with; None where no authenticated request
    is being answered (the platform's own work, a route with no credential). It is how an extension that records a
    change knows which key made it, without every change being handed one."""
    return _calling.get()


def refused(refusal: Refused) -> JSONResponse:
    return JSONResponse({"error": {"message": refusal.message, "type": refusal.type, "param": refusal.param,
                                   "code": refusal.code}}, refusal.status)


def answered(handle: Callable[[Request], Awaitable[Any]]) -> Callable[[Request], Awaitable[Response]]:
    """An endpoint that answers with what `handle` returns (as JSON, unless it is a response already), tells a
    refusal plainly, and says no more than that it failed when the fault is the platform's own."""
    async def endpoint(request: Request) -> Response:
        try:
            answer = await handle(request)
            return answer if isinstance(answer, Response) else JSONResponse(answer)
        except Refused as refusal:
            return refused(refusal)
        except Exception:
            log.exception("%s %s failed", request.method, request.url.path)
            failure = Refused("the platform failed to carry out the request")
            failure.status, failure.type = 500, "server_error"
            return refused(failure)
    return endpoint


@dataclass(frozen=True)
class Api:
    """What the public API's routes are made with. An extension's routes are made with it too, so they are
    authenticated and authorized exactly as the core's own are."""

    platform: Platform
    actions: set[str] = field(default_factory=lambda: set(BESIDE))   # every action there is: what a caller is told

    async def who(self, request: Request) -> Principal:
        """Who is calling: an extension's answer first, then whoever a login or an API key belongs to."""
        who = await self.platform.extensions.authenticate(request)
        if who is None:
            scheme, _, sent = request.headers.get("authorization", "").partition(" ")
            credential = sent.strip() if scheme.lower() == "bearer" else ""
            if credential.startswith(LOGIN):
                who = await self.platform.logins.who(credential)
            elif credential:
                who = await self.platform.keys.authenticate(credential)
        if who is None:
            raise Unauthorized("sign in, or send a valid API key: Authorization: Bearer hg_...", code="invalid_api_key")
        return who

    def route(self, path: str, method: str, action: str, handler: Handler) -> Route:
        """A route for an authenticated caller who may do `action` (`responses.write`, `providers.use`, …): what
        the route does, which is reading for a GET, deleting for a DELETE, and writing otherwise, unless it says
        why not."""
        assert permission.is_action(action), f"{method} {path}: {action!r} is not noun.verb, of the verbs there are"
        self.actions.add(action)

        async def handle(request: Request) -> Any:
            who = await self.who(request)
            held = _calling.set(who)                   # for as long as the request is answered, and no longer
            try:
                await permit(self.platform, who, action)       # of its kind as a whole: the route says of which one
                answer = await handler(request, who)
            finally:
                _calling.reset(held)
            return answer
        return Route(path, answered(handle), methods=[method])

    def refuses(self, path: str, method: str, why: str) -> Route:
        """A route of an API served here that is not itself served: it answers an authenticated caller with why,
        and what to do instead, where a route that is missing would say only that nothing is there."""
        async def refuse(request: Request, who: Principal) -> Any:
            raise Invalid(why)
        return self.route(path, method, ANYONE, refuse)


def _kind(action: str) -> On:
    """The kind an action is about, as a whole: what a check that names no one thing is made on."""
    return On(action.partition(".")[0])


async def permit(platform: Platform, who: Principal, action: str, on: On | None = None) -> None:
    """Refuse unless the caller may do `action` to `on`: the one place that is decided, and every check comes here.
    What someone else made is reached as everyone's (the action with `:all`). The key the caller came with must not
    be limited away from it, and no extension may refuse: each is told the action and exactly what it is done to.
    The core itself knows one role, admin, which may do everything: what any other role allows is an edition's to
    say, and with none loaded that says, it allows nothing. Without `on`, the kind as a whole is asked about. Asking
    what one may do is never limited."""
    on = on or _kind(action)
    if on.owner is not None and on.owner != who.subject:
        action = everyones(action)
    if action != ANYONE and who.scopes and not allows(who.scopes, action):
        raise Forbidden(f"this API key is limited to {', '.join(who.scopes)}, which does not allow {action}")
    if action != ANYONE and who.role not in ("", ADMIN) and not platform.extensions.give_roles:
        raise Forbidden(f"role {who.role} is given what it allows by an edition, and none is loaded: the core serves "
                        "its admins")
    await platform.extensions.authorize(who, action, on)


async def may(platform: Platform, who: Principal, action: str, on: On | None = None) -> bool:
    """Whether the caller may do `action` to `on`."""
    try:
        await permit(platform, who, action, on)
    except Forbidden:
        return False
    return True


async def make_key(api: Api, who: Principal, sent: dict[str, Any], *, subject: str) -> dict[str, Any]:
    """Make a key that acts as `subject` from what a caller sent, and answer it with the key itself: the only time
    that is shown. Its scopes are patterns that each match an action this installation has. A caller whose own key
    is limited makes none: a key it made could reach further, or last longer, than itself."""
    platform = api.platform
    if unknown := sorted(set(sent) - set(KEY_FIELDS)):
        raise Invalid(f"a key is made from {', '.join(KEY_FIELDS)}", param=unknown[0])
    if sent.get("scopes") is not None:
        permission.known(permission.checked(sent["scopes"], "scopes"), api.actions, "scopes")
    if who.key is not None and (await platform.keys.get(who.org_id, who.key)).limited:
        raise Forbidden("a key that is limited makes no key: make one with a key that has no scopes and no end, or "
                        "signed in")
    key, text = await platform.keys.create(who.org_id, sent.get("name"), by=who.subject, subject=subject,
                                           expires_at=sent.get("expires_at"), scopes=sent.get("scopes"))
    return {**key.shown(), "key": text}


async def reaches(platform: Platform, who: Principal, session_id: str, action: str = SESSION_READ, *,
                  kind: str = "sessions", name: str = "") -> None:
    """Refuse unless the caller may do `action` to this session, or to something of it (`kind` and `name`: one of
    its responses, its files): it is theirs, or they may do it to everyone's."""
    owner = await platform.sessions.owner(who.org_id, session_id)
    await permit(platform, who, action, On(kind, name or session_id, owner))


async def session_named(platform: Platform, who: Principal, session_id: object, action: str = SESSION_READ) -> str:
    """The id of the session a caller named, once it is one they may do `action` to; or that there is none."""
    if not is_id(session_id, "session"):
        raise NotFound(f"there is no session {session_id}")
    await reaches(platform, who, str(session_id), action)
    return str(session_id)


async def read_body(request: Request, limit: int = BODY_MAX) -> bytes:
    body = bytearray()
    async for piece in request.stream():
        body += piece
        if len(body) > limit:
            raise TooLarge(f"a request body is at most {limit >> 20} MiB")
    return bytes(body)


def parse_object(body: bytes) -> dict[str, Any]:
    """A body as a JSON object, with no NUL character in it: the database holds none."""
    try:
        parsed = json.loads(body)
    except ValueError:
        raise Invalid("the request body is not JSON") from None
    if not isinstance(parsed, dict):
        raise Invalid("the request body is a JSON object")
    if storable(parsed) != parsed:
        raise Invalid("the request body holds a NUL character (\\u0000), which cannot be kept: leave it out")
    return parsed


def limit_of(request: Request) -> int:
    text = request.query_params.get("limit", "20")
    if not text.isdigit() or not 1 <= int(text) <= 100:
        raise Invalid("limit is 1 to 100", param="limit")
    return int(text)


def listing(shown: list[dict[str, Any]], *, has_more: bool = False, key: str = "id") -> dict[str, Any]:
    """A list in the shape the OpenAI SDK pages through."""
    return {"object": "list", "data": shown, "first_id": shown[0][key] if shown else None,
            "last_id": shown[-1][key] if shown else None, "has_more": has_more}


def page_of(items: list[dict[str, Any]], request: Request, key: str = "id") -> dict[str, Any]:
    """One page of a list that is held whole: `limit` items after the one `after` names."""
    limit, after, start = limit_of(request), request.query_params.get("after"), 0
    if after is not None:
        keys = [item[key] for item in items]
        if after not in keys:
            raise Invalid(f"after names nothing in this list: {after}", param="after")
        start = keys.index(after) + 1
    return listing(items[start:start + limit], has_more=start + limit < len(items), key=key)
