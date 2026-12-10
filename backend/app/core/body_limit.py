"""Reject oversized upload bodies before they are parsed.

Starlette spools a multipart body to a temporary file while parsing it, so the
size checks in the upload route only run once the whole body is on disk. This
middleware caps the request body of the upload endpoint itself: a declared
Content-Length over the cap is refused before anything is read, and a body
without one (chunked) is counted as it streams in and cut off at the cap.
"""

import json
from collections.abc import Callable

from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.core.config import settings

# Room for the multipart boundaries and part headers around the file itself.
MULTIPART_OVERHEAD = 1024 * 1024


class _BodyTooLarge(Exception):
    pass


def upload_body_limit() -> int:
    """Largest request body the upload endpoint accepts, read per request so
    a changed MAX_FILE_UPLOAD_SIZE applies at once."""
    return settings.MAX_FILE_UPLOAD_SIZE + MULTIPART_OVERHEAD


class UploadBodyLimitMiddleware:
    """Pure ASGI middleware enforcing ``limit()`` on POSTs to ``paths``."""

    def __init__(
        self, app: ASGIApp, *, paths: frozenset[str], limit: Callable[[], int]
    ) -> None:
        self.app = app
        self.paths = paths
        self.limit = limit

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if (
            scope["type"] != "http"
            or scope["method"] != "POST"
            or scope["path"] not in self.paths
        ):
            await self.app(scope, receive, send)
            return

        limit = self.limit()
        for name, value in scope["headers"]:
            if name == b"content-length":
                try:
                    declared = int(value)
                except ValueError:
                    declared = None
                if declared is not None and declared > limit:
                    await self._reject(send, limit)
                    return

        received = 0
        exceeded = False
        response_started = False

        async def limited_receive() -> Message:
            nonlocal received, exceeded
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > limit:
                    exceeded = True
                    raise _BodyTooLarge
            return message

        async def guarded_send(message: Message) -> None:
            nonlocal response_started
            # Whatever the app makes of the aborted body (FastAPI reports a
            # parse error) is replaced by the 413 below.
            if exceeded:
                return
            response_started = True
            await send(message)

        try:
            await self.app(scope, limited_receive, guarded_send)
        except Exception:
            if not exceeded:
                raise
        if exceeded and not response_started:
            await self._reject(send, limit)

    @staticmethod
    async def _reject(send: Send, limit: int) -> None:
        body = json.dumps(
            {
                "detail": "Request body too large. Uploads are limited to "
                f"{settings.MAX_FILE_UPLOAD_SIZE} bytes per file "
                f"({limit} bytes per request)"
            }
        ).encode()
        await send(
            {
                "type": "http.response.start",
                "status": 413,
                "headers": [
                    (b"content-type", b"application/json"),
                    (b"content-length", str(len(body)).encode()),
                    (b"connection", b"close"),
                ],
            }
        )
        await send({"type": "http.response.body", "body": body})
