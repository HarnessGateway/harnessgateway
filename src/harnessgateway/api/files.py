"""The OpenAI Files API: an uploaded file is what a request's input may name. A file is its uploader's, and anyone
else does a thing to it only as they may to everyone's."""

from collections.abc import AsyncGenerator, AsyncIterator
from typing import Any

from starlette.datastructures import FormData, UploadFile
from starlette.formparsers import MultiPartException, MultiPartParser
from starlette.requests import Request
from starlette.responses import StreamingResponse
from starlette.routing import Route

from harnessgateway.api.http import Api, limit_of, listing, may, permit
from harnessgateway.domain.permission import On, everyones
from harnessgateway.domain.principal import Principal
from harnessgateway.errors import Invalid, TooLarge
from harnessgateway.store.files import FILE_MAX, File

PURPOSES = ("assistants", "batch", "fine-tune", "vision", "user_data", "evals")      # the ones that API names
_PIECE = 1024 * 1024
_FORM = 1024 * 1024                            # what a form adds around the file it carries: its fields, its boundaries


async def form_of(request: Request) -> FormData:
    """An upload's form, read no further than the largest file there may be: what arrives past that is refused as
    it arrives, where it would otherwise all be taken in, and kept, before anything looked at its size."""
    most, declared = FILE_MAX + _FORM, request.headers.get("content-length", "")
    too_large = TooLarge(f"a file is at most {FILE_MAX >> 20} MiB")
    if declared.isdigit() and int(declared) > most:
        raise too_large
    if not request.headers.get("content-type", "").startswith("multipart/form-data"):
        raise Invalid("upload the file as multipart/form-data, in the form field `file`", param="file")

    async def within() -> AsyncGenerator[bytes, None]:
        taken = 0
        async for piece in request.stream():
            taken += len(piece)
            if taken > most:
                raise too_large
            yield piece
    try:
        return await MultiPartParser(request.headers, within(), max_files=1, max_fields=8).parse()
    except MultiPartException as wrong:
        raise Invalid(f"the upload is not a form this API reads: {wrong.message}", param="file") from None


def routes(api: Api) -> list[Route]:
    platform = api.platform
    files = platform.files

    async def reached(request: Request, who: Principal, action: str = "files.read") -> File:
        """The file a request names, once it is shown to be the caller's to read, or to delete."""
        file = await files.get(who.org_id, request.path_params["id"])
        await permit(platform, who, action, On("files", file.id, file.owner))
        return file

    async def upload(request: Request, who: Principal) -> Any:
        form = await form_of(request)
        file, purpose = form.get("file"), form.get("purpose")
        if not isinstance(file, UploadFile):
            raise Invalid("upload the file as the form field `file`", param="file")
        if purpose not in PURPOSES:
            raise Invalid(f"purpose is one of {', '.join(PURPOSES)}", param="purpose")

        async def parts() -> AsyncIterator[bytes]:
            while piece := await file.read(_PIECE):
                yield piece
        kept = await files.create(who.org_id, filename=file.filename or "", purpose=str(purpose), parts=parts(),
                                  by=who.subject)
        return kept.shown()

    async def page(request: Request, who: Principal) -> Any:
        """The caller's own files; everyone's, for a caller who may read those."""
        limit = limit_of(request)
        mine = None if await may(platform, who, everyones("files.read")) else who.subject
        found = await files.page(who.org_id, owner=mine, after=request.query_params.get("after"), limit=limit + 1)
        return listing([file.shown() for file in found[:limit]], has_more=len(found) > limit)

    async def one(request: Request, who: Principal) -> Any:
        return (await reached(request, who)).shown()

    async def content(request: Request, who: Principal) -> Any:
        file = await reached(request, who)
        return StreamingResponse(files.content(who.org_id, file.id), media_type="application/octet-stream",
                                 headers={"Content-Length": str(file.bytes)})

    async def delete(request: Request, who: Principal) -> Any:
        file = await reached(request, who, "files.delete")
        await files.delete(who.org_id, file.id, by=who.subject)
        return {"id": file.id, "object": "file", "deleted": True}

    return [
        api.route("/v1/files", "POST", "files.write", upload),
        api.route("/v1/files", "GET", "files.read", page),
        api.route("/v1/files/{id}", "GET", "files.read", one),
        api.route("/v1/files/{id}", "DELETE", "files.delete", delete),
        api.route("/v1/files/{id}/content", "GET", "files.read", content),
    ]
