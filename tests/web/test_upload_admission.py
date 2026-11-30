"""Admission before parsing: concurrent requests and cancellation release slots."""

import asyncio

import pytest

from crosspost.web.upload_admission import MultipartAdmissionMiddleware


async def test_multipart_admission_capacity_and_cancellation(monkeypatch):
    monkeypatch.setenv("CROSSPOST_AUTH_MODE", "production")
    started = asyncio.Queue()
    release = asyncio.Event()
    messages = []

    async def app(scope, receive, send):
        await started.put(scope)
        await release.wait()

    async def receive():
        raise AssertionError("The admission gate must not read upload bodies")

    async def send(message):
        messages.append(message)

    gate = MultipartAdmissionMiddleware(app)
    scope = {
        "type": "http",
        "method": "POST",
        "headers": [(b"content-type", b"multipart/form-data; boundary=example")],
    }
    first = asyncio.create_task(gate(scope, receive, send))
    second = asyncio.create_task(gate(scope, receive, send))
    await asyncio.wait_for(started.get(), timeout=1)
    await asyncio.wait_for(started.get(), timeout=1)
    try:
        await gate(scope, receive, send)
        assert messages[0]["status"] == 503
        assert gate.active == 2

        first.cancel()
        with pytest.raises(asyncio.CancelledError):
            await first
        assert gate.active == 1

        third = asyncio.create_task(gate(scope, receive, send))
        await asyncio.wait_for(started.get(), timeout=1)
        assert gate.active == 2
        release.set()
        await asyncio.gather(second, third)
        assert gate.active == 0
    finally:
        release.set()
        await asyncio.gather(first, second, return_exceptions=True)


async def test_nonmultipart_not_blocked_by_upload_slots(monkeypatch):
    monkeypatch.setenv("CROSSPOST_AUTH_MODE", "production")
    calls = []

    async def app(scope, receive, send):
        calls.append(scope)

    async def unused(*args):
        raise AssertionError("Not used")

    gate = MultipartAdmissionMiddleware(app)
    gate.active = 2
    scope = {"type": "http", "method": "POST", "headers": [(b"content-type", b"application/json")]}
    await gate(scope, unused, unused)
    assert calls == [scope]
    assert gate.active == 2
