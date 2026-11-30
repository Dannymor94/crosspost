"""Pilot must not send, including direct route calls."""

import pytest
from fastapi import HTTPException
from fastapi.routing import APIRoute

from crosspost.web.app import create_app
from crosspost.web.live_gate import (
    live_publication_enabled,
    operator_connections_enabled,
    require_live_publication,
    require_operator_connections,
)


def test_live_publication_explicit_gate(monkeypatch):
    monkeypatch.delenv("CROSSPOST_LIVE_PUBLICATION_ENABLED", raising=False)
    monkeypatch.setenv("CROSSPOST_AUTH_MODE", "production")
    assert not live_publication_enabled()
    for value in ("false", "invalid", "TRUE", ""):
        monkeypatch.setenv("CROSSPOST_LIVE_PUBLICATION_ENABLED", value)
        assert not live_publication_enabled()
        with pytest.raises(HTTPException) as exc:
            require_live_publication()
        assert exc.value.status_code == 503
    monkeypatch.setenv("CROSSPOST_LIVE_PUBLICATION_ENABLED", "true")
    assert live_publication_enabled()


def test_all_direct_publication_routes_have_release_gate():
    expected = {
        "/api/profiles/{profile_id}/publish",
        "/api/profiles/{profile_id}/publish/{publication_id}/retry/{channel}",
        "/api/profiles/{profile_id}/scheduled/{scheduled_id}/publish-now",
    }
    guarded = {
        route.path
        for route in create_app().routes
        if isinstance(route, APIRoute)
        and "POST" in route.methods
        and any(dep.call is require_live_publication for dep in route.dependant.dependencies)
    }
    assert guarded == expected


def test_operator_gate_is_independent_and_fail_closed(monkeypatch):
    monkeypatch.setenv("CROSSPOST_AUTH_MODE", "production")
    monkeypatch.setenv("CROSSPOST_LIVE_PUBLICATION_ENABLED", "true")
    monkeypatch.delenv("CROSSPOST_OPERATOR_CONNECTION_ENABLED", raising=False)
    assert not operator_connections_enabled()
    for value in ("false", "invalid", "TRUE", ""):
        monkeypatch.setenv("CROSSPOST_OPERATOR_CONNECTION_ENABLED", value)
        with pytest.raises(HTTPException) as exc:
            require_operator_connections()
        assert exc.value.status_code == 503
    monkeypatch.setenv("CROSSPOST_OPERATOR_CONNECTION_ENABLED", "true")
    require_operator_connections()
    monkeypatch.setenv("CROSSPOST_LIVE_PUBLICATION_ENABLED", "false")
    assert operator_connections_enabled()
    assert not live_publication_enabled()


def test_legacy_provider_routes_require_operator_release():
    expected = {
        "/api/profiles/{profile_id}/channels/{channel}/" + suffix
        for suffix in (
            "connect",
            "validate",
            "disconnect",
            "browser-login/begin",
            "browser-login/confirm",
            "browser-login/cancel",
        )
    }
    guarded = {
        route.path
        for route in create_app().routes
        if isinstance(route, APIRoute)
        and any(dep.call is require_operator_connections for dep in route.dependant.dependencies)
    }
    assert expected <= guarded
    assert len(guarded) == 16
    assert all(
        route.path in guarded
        for route in create_app().routes
        if isinstance(route, APIRoute)
        and (
            "/telegram/login/" in route.path
            or "/telegram/dialogs" in route.path
            or route.path.endswith("/telegram/targets/bulk")
            or route.path.endswith("/telegram/targets/from-link")
        )
    )
