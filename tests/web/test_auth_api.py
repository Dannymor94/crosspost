"""Тесты авторизации и изоляции по ролям (Часть 1).

Ключевое:
  - client A НЕ видит и НЕ может запросить профиль B (403) — на бэкенде;
  - admin видит оба профиля;
  - без входа любой profile-scoped роут → 401;
  - admin заводит client-аккаунт; клиент входит и оперирует только своим профилем.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

import pytest
import pytest_asyncio
from cryptography.fernet import Fernet
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from crosspost.db.engine import create_engine_and_tables
from crosspost.db.models import Role
from crosspost.db.profile_repo import ProfileRepository
from crosspost.db.user_repo import UserRepository
from crosspost.db.vault import get_vault
from crosspost.web import deps
from crosspost.web.routes import auth, channels, profiles, publish, tg_login, users


@pytest.fixture(autouse=True)
def _env(monkeypatch, tmp_path):
    monkeypatch.setenv("VAULT_KEY", Fernet.generate_key().decode())
    monkeypatch.setenv("SESSION_SECRET", "test-secret-please-change")
    monkeypatch.setenv("MEDIA_DIR", str(tmp_path / "media"))


@pytest_asyncio.fixture
async def factory():
    engine = await create_engine_and_tables("sqlite+aiosqlite:///:memory:")
    f: async_sessionmaker[AsyncSession] = async_sessionmaker(engine, expire_on_commit=False)
    deps.set_session_factory(f)
    yield f
    await engine.dispose()


@pytest_asyncio.fixture
async def app(factory) -> FastAPI:
    @asynccontextmanager
    async def _lifespan(a: FastAPI) -> AsyncGenerator[None, None]:
        yield

    a = FastAPI(lifespan=_lifespan)
    for r in (auth, users, profiles, channels, tg_login, publish):
        a.include_router(r.router)
    return a


@pytest_asyncio.fixture
async def seed(factory) -> dict[str, int]:
    """Два профиля (A, B), admin, client alice→A. Возвращает id-шники."""
    async with factory() as s:
        prepo = ProfileRepository(s, vault=get_vault())
        a = await prepo.create_profile("client-A")
        b = await prepo.create_profile("client-B")
        urepo = UserRepository(s)
        admin = await urepo.create_user("admin", "adminpass", role=Role.ADMIN)
        alice = await urepo.create_user("alice", "alicepass", role=Role.CLIENT, profile_id=a.id)
    return {"a": a.id, "b": b.id, "admin": admin.id, "alice": alice.id}


async def _login(app: FastAPI, login: str, password: str) -> AsyncClient:
    c = AsyncClient(transport=ASGITransport(app=app), base_url="http://test")
    r = await c.post("/api/auth/login", json={"login": login, "password": password})
    assert r.status_code == 200, r.text
    return c


def _anon(app: FastAPI) -> AsyncClient:
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


# ── Вход / выход / me ─────────────────────────────────────────────────────────


async def test_login_ok_and_me(app, seed):
    c = await _login(app, "alice", "alicepass")
    try:
        r = await c.get("/api/auth/me")
        assert r.status_code == 200
        body = r.json()
        assert body["login"] == "alice"
        assert body["role"] == "client"
        assert body["profile_id"] == seed["a"]
    finally:
        await c.aclose()


async def test_login_wrong_password(app, seed):
    c = _anon(app)
    try:
        r = await c.post("/api/auth/login", json={"login": "alice", "password": "nope"})
        assert r.status_code == 401
    finally:
        await c.aclose()


async def test_login_unknown_user(app, seed):
    c = _anon(app)
    try:
        r = await c.post("/api/auth/login", json={"login": "ghost", "password": "x"})
        assert r.status_code == 401
    finally:
        await c.aclose()


async def test_logout_clears_session(app, seed):
    c = await _login(app, "alice", "alicepass")
    try:
        assert (await c.get("/api/auth/me")).status_code == 200
        await c.post("/api/auth/logout")
        c.cookies.clear()
        assert (await c.get("/api/auth/me")).status_code == 401
    finally:
        await c.aclose()


# ── Требуется вход (401 без куки) ─────────────────────────────────────────────


async def test_anonymous_blocked_everywhere(app, seed):
    c = _anon(app)
    try:
        assert (await c.get("/api/profiles")).status_code == 401
        assert (await c.get(f"/api/profiles/{seed['a']}")).status_code == 401
        assert (await c.get(f"/api/profiles/{seed['a']}/channels")).status_code == 401
    finally:
        await c.aclose()


# ── ИЗОЛЯЦИЯ: client A не видит профиль B ──────────────────────────────────────


async def test_client_cannot_read_foreign_profile(app, seed):
    c = await _login(app, "alice", "alicepass")
    try:
        own = await c.get(f"/api/profiles/{seed['a']}")
        assert own.status_code == 200  # свой — можно
        foreign = await c.get(f"/api/profiles/{seed['b']}")
        assert foreign.status_code == 403  # чужой — 403 на бэкенде
    finally:
        await c.aclose()


async def test_client_cannot_touch_foreign_channels(app, seed):
    """Гейт роутера channels/publish: чужой profile_id → 403, не только в UI."""
    c = await _login(app, "alice", "alicepass")
    try:
        assert (await c.get(f"/api/profiles/{seed['b']}/channels")).status_code == 403
        r = await c.get(f"/api/profiles/{seed['b']}/publish/targets?content_type=post")
        assert r.status_code == 403
    finally:
        await c.aclose()


async def test_client_cannot_touch_foreign_targets(app, seed):
    """CRUD целей канала строго profile-scoped: чужой profile_id → 403."""
    c = await _login(app, "alice", "alicepass")
    try:
        base_own = f"/api/profiles/{seed['a']}/channels/vk_wall/targets"
        base_foreign = f"/api/profiles/{seed['b']}/channels/vk_wall/targets"
        # свой профиль — доступ есть (список, пусть и пустой)
        assert (await c.get(base_own)).status_code == 200
        # чужой — 403 на всех методах
        assert (await c.get(base_foreign)).status_code == 403
        assert (await c.post(base_foreign, json={"name": "x", "value": "grp"})).status_code == 403
        assert (await c.patch(f"{base_foreign}/1", json={"name": "y"})).status_code == 403
        assert (await c.delete(f"{base_foreign}/1")).status_code == 403
    finally:
        await c.aclose()


async def test_client_list_shows_only_own(app, seed):
    c = await _login(app, "alice", "alicepass")
    try:
        r = await c.get("/api/profiles")
        assert r.status_code == 200
        ids = [p["id"] for p in r.json()]
        assert ids == [seed["a"]]  # видит ТОЛЬКО свой
    finally:
        await c.aclose()


async def test_client_cannot_create_profile(app, seed):
    c = await _login(app, "alice", "alicepass")
    try:
        r = await c.post("/api/profiles", json={"name": "sneaky"})
        assert r.status_code == 403  # создание профилей — только admin
    finally:
        await c.aclose()


# ── admin видит всё ────────────────────────────────────────────────────────────


async def test_admin_sees_all_profiles(app, seed):
    c = await _login(app, "admin", "adminpass")
    try:
        r = await c.get("/api/profiles")
        assert r.status_code == 200
        ids = {p["id"] for p in r.json()}
        assert {seed["a"], seed["b"]} <= ids
        # и в любой может зайти
        assert (await c.get(f"/api/profiles/{seed['b']}")).status_code == 200
        assert (await c.get(f"/api/profiles/{seed['a']}/channels")).status_code == 200
    finally:
        await c.aclose()


# ── admin заводит client-аккаунт ───────────────────────────────────────────────


async def test_admin_creates_client_who_can_login(app, seed):
    admin = await _login(app, "admin", "adminpass")
    try:
        r = await admin.post(
            "/api/users",
            json={"login": "bob", "password": "bobpass", "profile_id": seed["b"]},
        )
        assert r.status_code == 201, r.text
        assert r.json()["role"] == "client"
        assert r.json()["profile_id"] == seed["b"]
    finally:
        await admin.aclose()

    bob = await _login(app, "bob", "bobpass")
    try:
        # bob видит только B, а A ему запрещён
        assert [p["id"] for p in (await bob.get("/api/profiles")).json()] == [seed["b"]]
        assert (await bob.get(f"/api/profiles/{seed['a']}")).status_code == 403
    finally:
        await bob.aclose()


async def test_client_cannot_create_users(app, seed):
    c = await _login(app, "alice", "alicepass")
    try:
        r = await c.post(
            "/api/users", json={"login": "x", "password": "yyyyyy", "profile_id": seed["a"]}
        )
        assert r.status_code == 403  # только admin
        assert (await c.get("/api/users")).status_code == 403
    finally:
        await c.aclose()


async def test_admin_create_client_bad_profile_and_dup(app, seed):
    admin = await _login(app, "admin", "adminpass")
    try:
        # несуществующий профиль
        r = await admin.post(
            "/api/users", json={"login": "carol", "password": "secret", "profile_id": 9999}
        )
        assert r.status_code == 404
        # дублирующийся логин (alice уже есть)
        r = await admin.post(
            "/api/users", json={"login": "alice", "password": "secret", "profile_id": seed["a"]}
        )
        assert r.status_code == 409
    finally:
        await admin.aclose()


async def test_t406_owner_recovery_revokes_old_sessions_and_is_one_time(app, seed, factory):
    admin = await _login(app, "admin", "adminpass")
    alice = await _login(app, "alice", "alicepass")
    anon = _anon(app)
    try:
        issued = await admin.post(
            f"/api/users/{seed['alice']}/recovery-token", json={"admin_password": "adminpass"}
        )
        assert issued.status_code == 200, issued.text
        token = issued.json()["token"]
        assert issued.json()["expires_in_seconds"] == 900
        assert "alicepass" not in issued.text

        recovered = await anon.post(
            "/api/auth/recover", json={"token": token, "new_password": "new-strong-passphrase"}
        )
        assert recovered.status_code == 200, recovered.text
        assert (await alice.get("/api/auth/me")).status_code == 401
        assert (
            await anon.post("/api/auth/login", json={"login": "alice", "password": "alicepass"})
        ).status_code == 401
        assert (
            await anon.post(
                "/api/auth/recover", json={"token": token, "new_password": "other-password"}
            )
        ).status_code == 400

        fresh = await _login(app, "alice", "new-strong-passphrase")
        try:
            assert (await fresh.get(f"/api/profiles/{seed['a']}")).status_code == 200
            assert (await fresh.get(f"/api/profiles/{seed['b']}")).status_code == 403
        finally:
            await fresh.aclose()
        assert (await admin.get(f"/api/profiles/{seed['a']}")).status_code == 200

        from sqlalchemy import select

        from crosspost.db.models import Log

        async with factory() as session:
            messages = list((await session.scalars(select(Log.message))).all())
        assert any("recovery_token_issued" in msg for msg in messages)
        assert any("password_recovered" in msg for msg in messages)
        assert all(token not in msg for msg in messages)
    finally:
        await admin.aclose()
        await alice.aclose()
        await anon.aclose()


async def test_t406_recovery_issuance_is_admin_only_and_cannot_reset_admin(app, seed):
    alice = await _login(app, "alice", "alicepass")
    admin = await _login(app, "admin", "adminpass")
    anon = _anon(app)
    try:
        issue_body = {"admin_password": "adminpass"}
        assert (
            await anon.post(f"/api/users/{seed['alice']}/recovery-token", json=issue_body)
        ).status_code == 401
        assert (
            await alice.post(f"/api/users/{seed['alice']}/recovery-token", json=issue_body)
        ).status_code == 403
        assert (
            await admin.post(f"/api/users/{seed['admin']}/recovery-token", json=issue_body)
        ).status_code == 404
        assert (
            await admin.post("/api/users/999999/recovery-token", json=issue_body)
        ).status_code == 404
        assert (
            await admin.post(
                f"/api/users/{seed['alice']}/recovery-token", json={"admin_password": "wrongpass"}
            )
        ).status_code == 403
        assert (
            await anon.post(
                "/api/auth/recover", json={"token": "not-a-token", "new_password": "good-password"}
            )
        ).status_code == 400
    finally:
        await alice.aclose()
        await admin.aclose()
        await anon.aclose()


async def test_t406_concurrent_redeem_one_wins_and_unrelated_user_stays_logged_in(app, seed):
    admin = await _login(app, "admin", "adminpass")
    alice = await _login(app, "alice", "alicepass")
    anon = _anon(app)
    try:
        issued = await admin.post(
            f"/api/users/{seed['alice']}/recovery-token", json={"admin_password": "adminpass"}
        )
        assert issued.status_code == 200
        token = issued.json()["token"]

        async def redeem(password: str) -> int:
            result = await anon.post(
                "/api/auth/recover", json={"token": token, "new_password": password}
            )
            return result.status_code

        codes = await asyncio.gather(redeem("new-passphrase-one"), redeem("new-passphrase-two"))
        assert sorted(codes) == [200, 400]
        assert (await alice.get("/api/auth/me")).status_code == 401
        assert (await admin.get("/api/auth/me")).status_code == 200

        login_codes = []
        for password in ("new-passphrase-one", "new-passphrase-two"):
            result = await anon.post(
                "/api/auth/login", json={"login": "alice", "password": password}
            )
            login_codes.append(result.status_code)
        assert sorted(login_codes) == [200, 401]
    finally:
        await admin.aclose()
        await alice.aclose()
        await anon.aclose()


async def test_admin_creation_rechecks_session_before_write(app, seed, factory, monkeypatch):
    from fastapi import HTTPException

    from crosspost.web.routes import profiles, users

    async def denied(_session, _identity):
        raise HTTPException(409, "Сеанс изменился")

    admin = await _login(app, "admin", "adminpass")
    try:
        monkeypatch.setattr(users, "acquire_admission_fence", denied)
        monkeypatch.setattr(profiles, "acquire_admin_fence", denied)
        response = await admin.post(
            "/api/users",
            json={"login": "denied", "password": "long-test-password", "profile_id": seed["a"]},
        )
        assert response.status_code == 409
        response = await admin.post("/api/profiles", json={"name": "denied-profile"})
        assert response.status_code == 409
        async with factory() as s:
            assert await UserRepository(s).get_by_login("denied") is None
            assert all(
                p.name != "denied-profile"
                for p in await ProfileRepository(s, vault=get_vault()).list_profiles()
            )
    finally:
        await admin.aclose()
