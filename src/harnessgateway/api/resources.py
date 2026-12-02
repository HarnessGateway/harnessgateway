"""Providers, environments, and harnesses: one shape with one set of verbs. PUT makes or replaces. Each is asked
about by its own name. Reading one is reading that it is there, which is all a model line needs: what a provider
or an environment holds (its addresses, its network, its variables, its scripts) is opened as `definitions.read`,
as a harness's package is opened as `packages.read`."""

from functools import partial
from typing import Any

from starlette.requests import Request
from starlette.responses import Response
from starlette.routing import Route

from harnessgateway import defaults
from harnessgateway.api.http import DEFINITION_READ, Api, may, page_of, parse_object, permit, reaches, read_body
from harnessgateway.domain.package import PACKED_MAX, UNPACKED_MAX, PackageFile, is_stray, write_archive
from harnessgateway.domain.permission import On
from harnessgateway.domain.principal import Principal
from harnessgateway.domain.resources import KINDS
from harnessgateway.errors import Invalid, TooLarge
from harnessgateway.ids import is_id

_GZIP = b"\x1f\x8b"                            # how a package archive begins, and a JSON document never does


def routes(api: Api) -> list[Route]:
    platform = api.platform
    resources, sessions, snapshots = platform.resources, platform.sessions, platform.snapshots
    ships = frozenset(defaults.names())

    def not_the_platforms(kind: str, name: str) -> None:
        """A package that ships is the platform's: it follows the platform, and is not changed in place."""
        if kind == "harnesses" and name in ships:
            raise Invalid(f"{name} ships with the platform and follows it: to change it, export it and add it under "
                          "another name", param="name")

    async def seen(kind: str, who: Principal, resource: Any) -> dict[str, Any]:
        """A definition as this caller may see it: in full when they may open it, and otherwise as it is named."""
        opens = kind == "harnesses" or await may(platform, who, DEFINITION_READ, On(kind, resource.name))
        return resource.shown() if opens else resource.named()                     # type: ignore[no-any-return]

    async def listed(kind: str, request: Request, who: Principal) -> Any:
        """Those of the kind the caller may read, each asked about by name."""
        found = [resource for resource in await resources.all(who.org_id, kind)
                 if await may(platform, who, f"{kind}.read", On(kind, resource.name))]
        return page_of([await seen(kind, who, resource) for resource in found], request, key="name")

    async def one(kind: str, request: Request, who: Principal) -> Any:
        name = request.path_params["name"]
        await permit(platform, who, f"{kind}.read", On(kind, name))
        return await seen(kind, who, await resources.get(who.org_id, kind, name))

    async def package_from(who: Principal, session_id: object, path: object) -> bytes:
        """A package taken from a folder of a session's work, as it was last saved: how a package an agent wrote
        becomes a harness."""
        if not isinstance(path, str) or not path.strip("/"):
            raise Invalid("path is the package's folder in the session's work", param="path")
        if not is_id(session_id, "session"):
            raise Invalid(f"session names no session: {session_id!r}", param="session")
        org_id = who.org_id
        await reaches(platform, who, str(session_id), "containers.read", kind="containers")      # its files are read
        saved = await sessions.saved(org_id, (await sessions.get(org_id, str(session_id))).id)
        found = (await snapshots.manifest(org_id, saved)).files(f"work/{path.strip('/')}/")
        entries = {name: entry for name, entry in found.items() if not is_stray(name)}
        if not entries:
            raise Invalid(f"the session's saved work has no folder {path.strip('/')!r}", param="path")
        if sum(entry.size for entry in entries.values()) > UNPACKED_MAX:
            raise TooLarge("the folder is too large to be a package")
        return write_archive([
            PackageFile(name, b"".join([piece async for piece in snapshots.content(org_id, entry)]),
                        bool(entry.mode & 0o100)) for name, entry in entries.items()])

    async def apply(kind: str, request: Request, who: Principal) -> Any:
        """Make or replace a definition. A harness is made from its package, and is nothing else: an archive
        sent as the body, or a folder of a session's work (`{"session", "path"}`)."""
        name = request.path_params["name"]
        await permit(platform, who, f"{kind}.write", On(kind, name))
        not_the_platforms(kind, name)
        body = await read_body(request, PACKED_MAX)
        if kind == "harnesses" and body[:2] == _GZIP:
            made = await resources.add_package(who.org_id, name, body, by=who.subject)
        else:
            sent = parse_object(body)
            if kind == "harnesses" and "session" in sent:
                archive = await package_from(who, sent["session"], sent.get("path"))
                made = await resources.add_package(who.org_id, name, archive, by=who.subject)
            else:
                made = await resources.apply(who.org_id, kind, name, sent, by=who.subject)
        return made.shown()

    async def package(request: Request, who: Principal) -> Any:
        """A harness's package, as the archive PUT takes: so a harness can be kept, moved and changed. It is asked
        for as reading packages, not harnesses: whoever only names a harness in a request reads that it is there,
        and takes nothing of how it is built."""
        await permit(platform, who, "packages.read", On("harnesses", request.path_params["name"]))
        found = await resources.get(who.org_id, "harnesses", request.path_params["name"])
        filename = f"{found.name}.tar.gz"
        return Response(await resources.package(who.org_id, found.spec["digest"]), media_type="application/gzip",
                        headers={"Content-Disposition": f'attachment; filename="{filename}"'})

    async def delete(kind: str, request: Request, who: Principal) -> Any:
        name = request.path_params["name"]
        await permit(platform, who, f"{kind}.delete", On(kind, name))
        not_the_platforms(kind, name)
        await resources.delete(who.org_id, kind, name, by=who.subject)
        return {"name": name, "deleted": True}

    return [
        api.route("/v1/harnesses/{name}/package", "GET", "packages.read", package),
        *(route for kind in KINDS for route in (              # the same four verbs for each of the three kinds
            api.route(f"/v1/{kind}", "GET", f"{kind}.read", partial(listed, kind)),
            api.route(f"/v1/{kind}/{{name}}", "GET", f"{kind}.read", partial(one, kind)),
            api.route(f"/v1/{kind}/{{name}}", "PUT", f"{kind}.write", partial(apply, kind)),
            api.route(f"/v1/{kind}/{{name}}", "DELETE", f"{kind}.delete", partial(delete, kind)))),
    ]
