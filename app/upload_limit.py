"""Size caps for multipart uploads, enforced while the request body streams in.

A Content-Length over the cap is refused with 413 before any of the body is read; a body without
one (chunked) is counted as it arrives and refused with 413 as soon as it passes the cap, so an
oversized upload is never read whole. The endpoints also check the file part itself.
"""

from __future__ import annotations

from fastapi import HTTPException
from fastapi.responses import JSONResponse

MAX_UPLOAD_BYTES = 2 * 1024 * 1024  # 2 MB per image: far above any email signature logo
MAX_CSV_UPLOAD_BYTES = 5 * 1024 * 1024  # 5 MB CSV import
MULTIPART_OVERHEAD = 64 * 1024  # part headers, filename and extra form fields
TOO_LARGE = "Image is larger than 2 MB"
TOO_LARGE_CSV = "CSV is larger than 5 MB"

# path -> (byte limit including multipart overhead, 413 detail)
LIMITED_PATHS: dict[str, tuple[int, str]] = {
    "/api/assets": (MAX_UPLOAD_BYTES + MULTIPART_OVERHEAD, TOO_LARGE),
    "/api/employees/import": (MAX_CSV_UPLOAD_BYTES + MULTIPART_OVERHEAD, TOO_LARGE_CSV),
}


class UploadLimitMiddleware:
    def __init__(self, app, limit: int | None = None) -> None:
        self.app = app
        # Legacy single-limit constructor arg (tests): applied to every LIMITED_PATHS entry.
        self._override_limit = limit

    def _limit_for(self, path: str) -> tuple[int, str] | None:
        entry = LIMITED_PATHS.get(path)
        if entry is None:
            return None
        if self._override_limit is not None:
            return self._override_limit, entry[1]
        return entry

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] != "http" or scope["method"] != "POST":
            await self.app(scope, receive, send)
            return
        capped = self._limit_for(scope["path"])
        if capped is None:
            await self.app(scope, receive, send)
            return
        limit, detail = capped
        for name, value in scope.get("headers", []):
            if name == b"content-length":
                try:
                    declared = int(value)
                except ValueError:
                    declared = None
                if declared is not None and declared > limit:
                    await JSONResponse({"detail": detail}, status_code=413)(scope, receive, send)
                    return
        seen = 0

        async def limited_receive():
            nonlocal seen
            message = await receive()
            if message["type"] == "http.request":
                seen += len(message.get("body", b""))
                if seen > limit:
                    # raised inside FastAPI's body parsing, which re-raises HTTPException as is
                    raise HTTPException(413, detail)
            return message

        await self.app(scope, limited_receive, send)
