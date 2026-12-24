"""Size cap for image uploads (POST /api/assets), enforced while the request body streams in.

A Content-Length over the cap is refused with 413 before any of the body is read; a body without
one (chunked) is counted as it arrives and refused with 413 as soon as it passes the cap, so an
oversized upload is never read whole. The endpoint also checks the file part itself.
"""

from __future__ import annotations

from fastapi import HTTPException
from fastapi.responses import JSONResponse

MAX_UPLOAD_BYTES = 2 * 1024 * 1024  # 2 MB per image: far above any email signature logo
MULTIPART_OVERHEAD = 64 * 1024  # part headers, filename and the set_as_logo field
TOO_LARGE = "Image is larger than 2 MB"
LIMITED_PATHS = frozenset({"/api/assets"})


class UploadLimitMiddleware:
    def __init__(self, app, limit: int = MAX_UPLOAD_BYTES + MULTIPART_OVERHEAD) -> None:
        self.app = app
        self.limit = limit

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] != "http" or scope["method"] != "POST" or scope["path"] not in LIMITED_PATHS:
            await self.app(scope, receive, send)
            return
        for name, value in scope.get("headers", []):
            if name == b"content-length":
                try:
                    declared = int(value)
                except ValueError:
                    declared = None
                if declared is not None and declared > self.limit:
                    await JSONResponse({"detail": TOO_LARGE}, status_code=413)(scope, receive, send)
                    return
        seen = 0

        async def limited_receive():
            nonlocal seen
            message = await receive()
            if message["type"] == "http.request":
                seen += len(message.get("body", b""))
                if seen > self.limit:
                    # raised inside FastAPI's body parsing, which re-raises HTTPException as is
                    raise HTTPException(413, TOO_LARGE)
            return message

        await self.app(scope, limited_receive, send)
