"""What belongs to the organization as a whole: what it used, and its API keys."""

from datetime import date
from typing import Any

from starlette.requests import Request
from starlette.routing import Route

from harnessgateway.api.http import Api, listing, make_key, may, parse_object, permit, read_body
from harnessgateway.domain.permission import On, everyones
from harnessgateway.domain.principal import Principal
from harnessgateway.errors import Invalid
from harnessgateway.store.usage import KEPT


def routes(api: Api) -> list[Route]:
    platform = api.platform
    keys = platform.keys

    def day(request: Request, name: str) -> date | None:
        text = request.query_params.get(name)
        try:
            return date.fromisoformat(text) if text else None
        except ValueError:
            raise Invalid(f"{name} is a day such as 2026-11-01", param=name) from None

    async def usage(request: Request, who: Principal) -> Any:
        """What was used: in the organization's lifetime, or from the day `start` up to, not including, `end`. A
        caller who reaches only their own is shown the work of their own sandboxes; what is kept is the
        organization's, and is shown to whoever reaches everyone's."""
        start, end = day(request, "start"), day(request, "end")
        everyone = await may(platform, who, everyones("usage.read"))
        used = await platform.usage.total(who.org_id, start=start, end=end, subject=None if everyone else who.subject)
        if not everyone:                           # nobody's in particular: not theirs to be shown
            used = {**used, **dict.fromkeys(KEPT)}
        return {"object": "usage", "scope": "all" if everyone else "own", "start": start and start.isoformat(),
                "end": end and end.isoformat(), **used}

    async def key_create(request: Request, who: Principal) -> Any:
        """A key that acts as the caller."""
        return await make_key(api, who, parse_object(await read_body(request)), subject=who.subject)

    async def key_list(request: Request, who: Principal) -> Any:
        """The caller's own keys; everyone's, for a caller who may read those."""
        mine = None if await may(platform, who, everyones("keys.read")) else who.subject
        return listing([key.shown() for key in await keys.all(who.org_id, subject=mine)])

    async def key_revoke(request: Request, who: Principal) -> Any:
        key = await keys.get(who.org_id, request.path_params["id"])
        await permit(platform, who, "keys.delete", On("keys", key.id, key.subject))
        await keys.revoke(who.org_id, key.id, by=who.subject)
        return {"id": key.id, "object": "key", "revoked": True}

    return [
        api.route("/v1/usage", "GET", "usage.read", usage),
        api.route("/v1/keys", "POST", "keys.write", key_create),
        api.route("/v1/keys", "GET", "keys.read", key_list),
        api.route("/v1/keys/{id}", "DELETE", "keys.delete", key_revoke),
    ]
