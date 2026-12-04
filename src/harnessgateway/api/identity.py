"""Signing in, and who is calling. A new installation is set up once: its first user chooses a name and a password.
A user signs in with those and holds a login, which is sent as an API key is; a program holds an API key. Setting up
and signing in take no credential: they are where one is given."""

from typing import Any

from starlette.requests import Request
from starlette.routing import BaseRoute, Route

from harnessgateway import __version__
from harnessgateway.api.http import Api, answered, may, parse_object, read_body
from harnessgateway.domain import contract, identity, schema
from harnessgateway.domain.permission import ANYONE
from harnessgateway.domain.principal import Principal
from harnessgateway.errors import Conflict, Forbidden, Invalid
from harnessgateway.ids import DEFAULT_ORG
from harnessgateway.store.identities import Identity
from harnessgateway.store.once import RUNTIME

_SMALL = 64 * 1024                             # a name and a password: nothing here is large


def login_of(token: str, ends: Any, who: Identity) -> dict[str, Any]:
    """A login as it is answered, the one time its token is shown."""
    return {"object": "login", "token": token, "expires_at": int(ends.timestamp()), "identity": who.shown()}


def _only(sent: dict[str, Any], *fields: str) -> None:
    """Refuse a field that is not one of these, by name."""
    if unknown := sorted(set(sent) - set(fields)):
        raise Invalid(f"{unknown[0]} is not sent here: send {', '.join(fields)}", param=unknown[0])


def routes(api: Api) -> list[BaseRoute]:
    platform = api.platform
    identities, logins = platform.identities, platform.logins

    def token_of(request: Request) -> str:
        return request.headers.get("authorization", "").partition(" ")[2].strip()

    async def setup_state(_: Request) -> Any:
        """Whether the installation still has to be set up: it has no user yet."""
        return {"object": "setup", "needed": not await identities.any(DEFAULT_ORG)}

    async def setup(request: Request) -> Any:
        """Make the installation's first user, who is its admin, and sign them in. Once: after that, people are
        made by whoever may make them."""
        sent = parse_object(await read_body(request, _SMALL))
        _only(sent, "name", "password")
        name, password = identity.check_name(sent.get("name")), identity.check_password(sent.get("password"))
        async with platform.db.tx(DEFAULT_ORG) as conn:
            await conn.execute("SELECT id FROM orgs WHERE id = %s FOR UPDATE", [DEFAULT_ORG])      # one at a time
            taken = await (await conn.execute("SELECT 1 FROM identities WHERE org_id = %s AND kind = %s LIMIT 1",
                                              [DEFAULT_ORG, identity.USER])).fetchone()
            if taken is not None:
                raise Conflict("this installation is already set up: sign in")
            made = await identities.create(conn, DEFAULT_ORG, kind=identity.USER, name=name, role=identity.ADMIN,
                                           by="setup", password=password)
            token, ends = await logins.begin(conn, DEFAULT_ORG, made.id)
        return login_of(token, ends, made)

    async def sign_in(request: Request) -> Any:
        sent = parse_object(await read_body(request, _SMALL))
        _only(sent, "name", "password")
        who = await identities.signed_in(sent.get("name"), sent.get("password"))
        async with platform.db.tx(who.org_id) as conn:
            token, ends = await logins.begin(conn, who.org_id, who.id)
        return login_of(token, ends, who)

    async def sign_out(request: Request, who: Principal) -> Any:
        async with platform.db.tx(who.org_id) as conn:
            if who.key is not None or not await logins.end(conn, token_of(request)):
                raise Invalid("the caller has no login to end: an API key is revoked, not signed out")
        return {"object": "login", "ended": True}

    async def change_password(request: Request, who: Principal) -> Any:
        """A user changes their own password, signed in, by giving the one they have. Their other logins end."""
        sent = parse_object(await read_body(request, _SMALL))
        _only(sent, "current", "password")
        token = token_of(request)
        if who.key is not None or not token.startswith(identity.LOGIN):
            raise Forbidden("a password is changed by its user, signed in: an API key changes none")
        new = identity.check_password(sent.get("password"))
        async with platform.db.tx(who.org_id) as conn:
            mine = await identities.get(conn, who.org_id, who.subject)
        try:
            await identities.signed_in(mine.name, sent.get("current"))
        except Forbidden:
            raise
        except Exception as wrong:                 # the wrong one, or too many of them
            raise Forbidden(str(wrong), param="current") from None
        async with platform.db.tx(who.org_id) as conn:
            await identities.set_password(conn, who.org_id, who.subject, new, by=who.subject, keep=token)
        return {"object": "identity", "id": who.subject, "password_changed": True}

    async def me(request: Request, who: Principal) -> Any:
        """Who is calling, what they may do of every action this installation's routes name, and what the
        installation is: what a client draws itself from."""
        async with platform.db.tx(who.org_id) as conn:
            row = await (await conn.execute("SELECT 1 FROM identities WHERE org_id = %s AND id = %s",
                                            [who.org_id, who.subject])).fetchone()
            mine = await identities.get(conn, who.org_id, who.subject) if row else None
        runs = await platform.once.said(RUNTIME) or {"driver": platform.settings.driver, "isolation": "unknown"}
        return {"object": "me", "organization": who.org_id, "subject": who.subject, "key": who.key,
                "identity": mine.shown() if mine else None, "role": mine.role if mine else None,
                "allows": [action for action in sorted(api.actions) if await may(platform, who, action)],
                "version": __version__, "contract": contract.VERSION, "sdk": schema.SDK, **runs,
                "extensions": platform.extensions.described()}

    return [
        Route("/v1/setup", answered(setup_state), methods=["GET"]),
        Route("/v1/setup", answered(setup), methods=["POST"]),
        Route("/v1/login", answered(sign_in), methods=["POST"]),
        api.route("/v1/login", "DELETE", ANYONE, sign_out),
        api.route("/v1/me", "GET", ANYONE, me),
        api.route("/v1/me/password", "PUT", ANYONE, change_password),
    ]
