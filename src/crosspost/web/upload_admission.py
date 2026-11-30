"""Bound concurrent multipart parsing and staging in the single-worker deployment."""

from fastapi import HTTPException
from starlette.datastructures import Headers
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from crosspost.web.auth_guard import production_mode


class MultipartAdmissionMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app
        self.active = 0

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        kind = Headers(scope=scope).get("content-type", "").split(";", 1)[0].strip().lower()
        if kind != "multipart/form-data":
            await self.app(scope, receive, send)
            return
        try:
            protected = production_mode()
        except HTTPException as exc:
            await JSONResponse(
                {"detail": exc.detail},
                status_code=exc.status_code,
                headers={"Cache-Control": "no-store"},
            )(scope, receive, send)
            return
        if not protected:
            await self.app(scope, receive, send)
            return
        # The production deployment has exactly one worker/event loop.
        # No await between testing and incrementing the counter.
        if self.active >= 2:
            await JSONResponse(
                {"detail": "Слишком много загрузок. Повторите позже после проверки результата."},
                status_code=503,
                headers={"Retry-After": "30", "Cache-Control": "no-store"},
            )(scope, receive, send)
            return
        self.active += 1
        try:
            await self.app(scope, receive, send)
        finally:
            self.active -= 1
