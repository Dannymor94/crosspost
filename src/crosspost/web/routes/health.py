"""Anonymous, data-minimal endpoints for external availability probes."""

from __future__ import annotations

import os

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from crosspost.ops.health import HealthConfig, database_ready, evaluate_readiness

router = APIRouter(tags=["health"])


@router.get("/health/live", include_in_schema=False)
async def live() -> JSONResponse:
    """An HTTP process can respond; does not imply readiness to publish."""
    return JSONResponse({"status": "alive"}, headers={"Cache-Control": "no-store"})


@router.get("/health", include_in_schema=False)
async def ready(request: Request) -> JSONResponse:
    """DB and scheduler-ready, with a separate nonfatal error-spike signal."""
    try:
        config = HealthConfig.from_env()
    except (ValueError, OverflowError):
        return JSONResponse(
            {"status": "unavailable", "error_spike": False},
            status_code=503,
            headers={"Cache-Control": "no-store"},
        )
    app_state = request.app.state
    result = await evaluate_readiness(
        getattr(app_state, "health_factory", None),
        scheduler_enabled=getattr(app_state, "scheduler_enabled", None),
        scheduler_task=getattr(app_state, "scheduler_task", None),
        progress=getattr(app_state, "scheduler_progress", None),
        config=config,
        error_cache=getattr(app_state, "health_error_cache", None),
    )
    return JSONResponse(
        {"status": "ok" if result.ready else "unavailable", "error_spike": result.error_spike},
        status_code=200 if result.ready else 503,
        headers={"Cache-Control": "no-store"},
    )


_PILOT_DISABLED = (
    "CROSSPOST_LIVE_PUBLICATION_ENABLED",
    "CROSSPOST_OPERATOR_CONNECTION_ENABLED",
    "SCHEDULER_ENABLED",
    "HEALTH_CHECK_ENABLED",
    "CLIENT_INVITATIONS_ENABLED",
    "CLIENT_API_CONNECTION_ENABLED",
    "CLIENT_TELEGRAM_CONNECTION_ENABLED",
)


def _closed_pilot(request: Request) -> bool:
    state = request.app.state
    return (
        os.environ.get("CROSSPOST_AUTH_MODE") == "production"
        and all(os.environ.get(flag) == "false" for flag in _PILOT_DISABLED)
        and getattr(state, "scheduler_enabled", None) is False
        and getattr(state, "scheduler_task", None) is None
        and getattr(state, "connection_health_enabled", None) is False
    )


@router.get("/health/pilot", include_in_schema=False)
async def pilot_ready(request: Request) -> JSONResponse:
    """Closed-pilot HTTP/DB readiness only, never publication readiness."""
    ready = False
    if _closed_pilot(request):
        try:
            config = HealthConfig.from_env()
        except (ValueError, OverflowError):
            pass
        else:
            ready = await database_ready(
                getattr(request.app.state, "health_factory", None), config
            ) and _closed_pilot(request)
    return JSONResponse(
        {"status": "ok" if ready else "unavailable", "mode": "closed_pilot"},
        status_code=200 if ready else 503,
        headers={"Cache-Control": "no-store"},
    )
