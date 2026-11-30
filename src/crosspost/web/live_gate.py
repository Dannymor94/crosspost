"""Explicit Web and scheduler release gate; not a network sandbox."""

import os

from fastapi import HTTPException


def live_publication_enabled() -> bool:
    value = os.environ.get("CROSSPOST_LIVE_PUBLICATION_ENABLED")
    if value is not None:
        return value == "true"
    return os.environ.get("CROSSPOST_AUTH_MODE", "development").strip().lower() == "development"


def require_live_publication() -> None:
    if not live_publication_enabled():
        raise HTTPException(503, "Реальные публикации отключены на время пилота")


def operator_connections_enabled() -> bool:
    """Independent release gate for legacy operator-side provider interactions."""
    value = os.environ.get("CROSSPOST_OPERATOR_CONNECTION_ENABLED")
    if value is not None:
        return value == "true"
    return os.environ.get("CROSSPOST_AUTH_MODE", "development").strip().lower() == "development"


def require_operator_connections() -> None:
    if not operator_connections_enabled():
        raise HTTPException(503, "Подключение площадок оператором отключено")
