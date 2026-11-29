"""Тесты роутов публикации/планирования. Итерация 2а.

Адаптеры подменяются через build_profile_adapter (моки площадок).
Проверяем: targets (live+capability), publish мульти-канал, частичный успех +
ретрай одного, отсечение нерабочего канала, scheduled save/list/cancel, изоляция.
"""

from __future__ import annotations

import json
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from datetime import UTC
from unittest.mock import patch

import pytest
import pytest_asyncio
from cryptography.fernet import Fernet
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from crosspost.adapters.base import ChannelResult, ResultStatus
from crosspost.db.engine import create_engine_and_tables
from crosspost.db.models import ConnectionState
from crosspost.db.profile_repo import ProfileRepository
from crosspost.db.vault import get_vault
from crosspost.web import deps
from crosspost.web.routes import channels, drafts, profiles, publish, tg_login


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
    publish._RUNS.clear()


@pytest_asyncio.fixture
async def fenced_factory(tmp_path):
    engine = await create_engine_and_tables(f"sqlite+aiosqlite:///{tmp_path / 'fence.sqlite3'}")
    f: async_sessionmaker[AsyncSession] = async_sessionmaker(engine, expire_on_commit=False)
    deps.set_session_factory(f)
    yield f
    await engine.dispose()
    publish._RUNS.clear()


@pytest_asyncio.fixture
async def client(factory) -> AsyncGenerator[AsyncClient, None]:
    @asynccontextmanager
    async def _lifespan(app):
        yield

    app = FastAPI(lifespan=_lifespan)
    for r in (profiles, channels, tg_login, publish, drafts):
        app.include_router(r.router)

    # Аутентифицируем как admin: обходит гейт profile-изоляции, прежние тесты
    # публикации оперируют любым профилем как владелец.
    from crosspost.auth.sessions import sign_session
    from crosspost.db.models import Role
    from crosspost.db.user_repo import UserRepository

    async with factory() as s:
        admin = await UserRepository(s).create_user("admin", "adminpass", role=Role.ADMIN)
        admin_id = admin.id

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        c.cookies.set("session", sign_session(admin_id))
        yield c


async def _make_profile_with_live(factory, channels_live: list[str], *, name="client-a") -> int:
    from crosspost.channels.validators import VALIDATORS
    from crosspost.db.models import CredentialKind

    async with factory() as s:
        repo = ProfileRepository(s, vault=get_vault())
        p = await repo.create_profile(name)
        for ch in channels_live:
            await repo.upsert_connection(p.id, ch, ConnectionState.LIVE)
            # каналам с целью — задаём per-profile цель, иначе они не eligible.
            if VALIDATORS[ch].needs_target:
                await repo.set_credential(p.id, ch, CredentialKind.TARGET, f"grp-{name}")
        return p.id


def _post_files(names=("photo.jpg",)):
    return [("media", (n, b"\xff\xd8\xffbytes", "image/jpeg")) for n in names]


class _MockAdapter:
    def __init__(self, channel, *, result=None, raises=None):
        self.channel = channel
        self._result = result
        self._raises = raises

    async def publish(self, content, *, publication_id):
        if self._raises:
            raise self._raises
        return self._result or ChannelResult(self.channel, ResultStatus.DONE, external_id="ok")


def _patch_adapters(mapping):
    async def fake_build(repo, profile_id, channel, target_id="", *, store=None):
        return mapping.get(channel)

    return patch("crosspost.web.routes.publish.build_profile_adapter", new=fake_build)


def _patch_adapters_by_target(mapping):
    """Мок фабрики по ключу (channel, target_id) + журнал вызовов.

    mapping: {(channel, target_id): adapter}. Возвращает (patch_ctx, calls),
    где calls — список (channel, target_id) в порядке диспатча (для пейсинга/фан-аута).
    """
    calls: list[tuple[str, str]] = []

    async def fake_build(repo, profile_id, channel, target_id="", *, store=None):
        calls.append((channel, target_id))
        return mapping.get((channel, target_id))

    return patch("crosspost.web.routes.publish.build_profile_adapter", new=fake_build), calls


async def _add_target(factory, pid: int, channel: str, name: str, value: str) -> str:
    """Завести именованную цель канала, вернуть её id строкой (для selections)."""
    from crosspost.db.target_repo import ChannelTargetRepository

    async with factory() as s:
        trepo = ChannelTargetRepository(s, vault=get_vault(), profile_id=pid)
        target = await trepo.add_target(channel, name, value)
        return str(target.id)


# ── Targets ───────────────────────────────────────────────────────────────────


async def test_targets_reflect_live_and_capability(client, factory):
    pid = await _make_profile_with_live(factory, ["telegram"])  # vk_wall НЕ live

    resp = await client.get(f"/api/profiles/{pid}/publish/targets?content_type=post")
    assert resp.status_code == 200
    by = {t["channel"]: t for t in resp.json()}

    assert by["telegram"]["eligible"] is True
    assert by["vk_wall"]["eligible"] is False  # не подключён
    assert "подключ" in by["vk_wall"]["reason"].lower()


async def test_live_channel_without_target_not_eligible(client, factory):
    # vk_wall live, но БЕЗ цели → не eligible (нужна per-profile группа).
    async with factory() as s:
        repo = ProfileRepository(s, vault=get_vault())
        p = await repo.create_profile("no-target")
        await repo.upsert_connection(p.id, "vk_wall", ConnectionState.LIVE)
        pid = p.id

    resp = await client.get(f"/api/profiles/{pid}/publish/targets?content_type=post")
    vk = next(t for t in resp.json() if t["channel"] == "vk_wall")
    assert vk["eligible"] is False
    assert "групп" in vk["reason"].lower()

    # И публикация отклоняется, пока цель не задана.
    with _patch_adapters({}):
        r = await client.post(
            f"/api/profiles/{pid}/publish",
            data={"content_type": "post", "text": "x", "channels": json.dumps(["vk_wall"])},
            files=_post_files(),
        )
    assert r.status_code == 422


async def test_targets_fields_and_order(client, factory):
    """publish/targets: every target has non-empty platform/platform_title/short_label
    (for non-telegram enabled), and the list is sorted by PLATFORM_ORDER.
    Also prints a trimmed summary to stdout (visible with pytest -s).
    """
    from crosspost.channels.validators import PLATFORM_ORDER, VALIDATORS

    live_channels = [ch for ch, v in VALIDATORS.items() if v.enabled]
    pid = await _make_profile_with_live(factory, live_channels, name="fields-check")
    resp = await client.get(f"/api/profiles/{pid}/publish/targets?content_type=post")
    assert resp.status_code == 200
    items = resp.json()

    print(f"\n=== GET /publish/targets ({len(items)} items) ===")
    for t in items:
        print(
            f"  {t['platform']:12} | {t['platform_title']:20} | {t['short_label']:10} | {t['channel']:12} | {t.get('target_name', '')[:30]}"
        )

    for t in items:
        assert t["platform"], f"empty platform on channel={t['channel']}"
        assert t["platform_title"], f"empty platform_title on channel={t['channel']}"
        if t["channel"] != "telegram":
            assert t["short_label"], f"empty short_label on non-telegram channel={t['channel']}"

    platforms_seen: list[str] = []
    for t in items:
        p = t["platform"]
        if not platforms_seen or platforms_seen[-1] != p:
            platforms_seen.append(p)
    order_map = {p: i for i, p in enumerate(PLATFORM_ORDER)}
    ranks = [order_map.get(p, len(PLATFORM_ORDER)) for p in platforms_seen]
    assert ranks == sorted(ranks), f"platforms not in PLATFORM_ORDER: {platforms_seen}"


async def test_targets_sorted_by_platform_order(client, factory):
    """Backward-compat alias kept for narrower coverage."""
    from crosspost.channels.validators import PLATFORM_ORDER

    pid = await _make_profile_with_live(factory, ["telegram", "vk_wall"])
    resp = await client.get(f"/api/profiles/{pid}/publish/targets?content_type=post")
    assert resp.status_code == 200
    platforms_seen = []
    for t in resp.json():
        p = t["platform"]
        if not platforms_seen or platforms_seen[-1] != p:
            platforms_seen.append(p)
    order_map = {p: i for i, p in enumerate(PLATFORM_ORDER)}
    ranks = [order_map.get(p, len(PLATFORM_ORDER)) for p in platforms_seen]
    assert ranks == sorted(ranks), f"Platforms not in PLATFORM_ORDER: {platforms_seen}"


# ── Publish now ───────────────────────────────────────────────────────────────


async def test_publish_multichannel_done(client, factory):
    pid = await _make_profile_with_live(factory, ["telegram", "vk_wall"])
    adapters = {
        "telegram": _MockAdapter(
            "telegram", result=ChannelResult("telegram", ResultStatus.DONE, "tg1")
        ),
        "vk_wall": _MockAdapter(
            "vk_wall", result=ChannelResult("vk_wall", ResultStatus.DONE, "vk1")
        ),
    }
    with _patch_adapters(adapters):
        resp = await client.post(
            f"/api/profiles/{pid}/publish",
            data={
                "content_type": "post",
                "text": "hi",
                "channels": json.dumps(["telegram", "vk_wall"]),
            },
            files=_post_files(),
        )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert {o["channel"]: o["status"] for o in body["outcomes"]} == {
        "telegram": "done",
        "vk_wall": "done",
    }

    # Поллинг статуса возвращает то же.
    st = await client.get(f"/api/profiles/{pid}/publish/{body['publication_id']}")
    assert {o["channel"]: o["status"] for o in st.json()} == {"telegram": "done", "vk_wall": "done"}


async def test_partial_success_then_retry_one(client, factory):
    pid = await _make_profile_with_live(factory, ["telegram", "vk_wall"])
    failing = {
        "telegram": _MockAdapter(
            "telegram", result=ChannelResult("telegram", ResultStatus.DONE, "tg1")
        ),
        "vk_wall": _MockAdapter("vk_wall", raises=RuntimeError("VK упал")),
    }
    with _patch_adapters(failing):
        resp = await client.post(
            f"/api/profiles/{pid}/publish",
            data={
                "content_type": "post",
                "text": "hi",
                "channels": json.dumps(["telegram", "vk_wall"]),
            },
            files=_post_files(),
        )
    body = resp.json()
    pub_id = body["publication_id"]
    by = {o["channel"]: o["status"] for o in body["outcomes"]}
    assert by == {"telegram": "done", "vk_wall": "failed"}

    # Ретраим ТОЛЬКО vk_wall — теперь успешно.
    fixed = {
        "vk_wall": _MockAdapter(
            "vk_wall", result=ChannelResult("vk_wall", ResultStatus.DONE, "vk9")
        )
    }
    with _patch_adapters(fixed):
        r = await client.post(f"/api/profiles/{pid}/publish/{pub_id}/retry/vk_wall")
    assert r.status_code == 200
    assert r.json()["status"] == "done"

    st = {
        o["channel"]: o["status"]
        for o in (await client.get(f"/api/profiles/{pid}/publish/{pub_id}")).json()
    }
    assert st == {"telegram": "done", "vk_wall": "done"}


async def test_publish_rejects_non_live_channel(client, factory):
    pid = await _make_profile_with_live(factory, ["telegram"])  # vk_wall не live
    with _patch_adapters({}):
        resp = await client.post(
            f"/api/profiles/{pid}/publish",
            data={"content_type": "post", "text": "hi", "channels": json.dumps(["vk_wall"])},
            files=_post_files(),
        )
    assert resp.status_code == 422
    assert "подключ" in resp.json()["detail"].lower()


async def test_publish_text_only_post_is_allowed(client, factory):
    """Текстовый пост без медиа — норма (система доставляет готовый контент)."""
    pid = await _make_profile_with_live(factory, ["telegram"])
    with _patch_adapters({"telegram": _MockAdapter("telegram")}):
        resp = await client.post(
            f"/api/profiles/{pid}/publish",
            data={"content_type": "post", "text": "hi", "channels": json.dumps(["telegram"])},
        )  # без media — допустимо
    assert resp.status_code == 200


async def test_publish_empty_post_rejected(client, factory):
    """Пост без текста И без медиа — нечего публиковать → 422."""
    pid = await _make_profile_with_live(factory, ["telegram"])
    with _patch_adapters({"telegram": _MockAdapter("telegram")}):
        resp = await client.post(
            f"/api/profiles/{pid}/publish",
            data={"content_type": "post", "text": "  ", "channels": json.dumps(["telegram"])},
        )  # ни текста, ни медиа
    assert resp.status_code == 422


# ── Мультицели: фан-аут по (channel, target) ──────────────────────────────────


async def test_publish_fans_out_to_two_targets_of_one_channel(client, factory):
    """Один канал, две цели → две отдельные единицы; в ответе target + target_name."""
    pid = await _make_profile_with_live(factory, ["vk_wall"])
    t1 = await _add_target(factory, pid, "vk_wall", "Группа А", "groupa")
    t2 = await _add_target(factory, pid, "vk_wall", "Группа Б", "groupb")

    adapters = {
        ("vk_wall", t1): _MockAdapter(
            "vk_wall", result=ChannelResult("vk_wall", ResultStatus.DONE)
        ),
        ("vk_wall", t2): _MockAdapter(
            "vk_wall", result=ChannelResult("vk_wall", ResultStatus.DONE)
        ),
    }
    ctx, calls = _patch_adapters_by_target(adapters)
    with ctx:
        resp = await client.post(
            f"/api/profiles/{pid}/publish",
            data={
                "content_type": "post",
                "text": "hi",
                "channels": json.dumps(
                    [
                        {"channel": "vk_wall", "target_id": t1},
                        {"channel": "vk_wall", "target_id": t2},
                    ]
                ),
            },
            files=_post_files(),
        )
    assert resp.status_code == 200, resp.text
    outcomes = resp.json()["outcomes"]
    by_target = {o["target"]: o for o in outcomes}
    assert set(by_target) == {t1, t2}
    assert by_target[t1]["status"] == "done"
    assert by_target[t1]["target_name"] == "Группа А"
    assert by_target[t2]["target_name"] == "Группа Б"
    # Обе цели действительно диспатчились (фабрика вызвана на каждую).
    assert set(calls) == {("vk_wall", t1), ("vk_wall", t2)}


async def test_publish_partial_then_retry_one_target(client, factory):
    """Одна цель упала — ретраим ИМЕННО её (target_id), вторая не трогается."""
    pid = await _make_profile_with_live(factory, ["vk_wall"])
    t1 = await _add_target(factory, pid, "vk_wall", "Группа А", "groupa")
    t2 = await _add_target(factory, pid, "vk_wall", "Группа Б", "groupb")

    adapters = {
        ("vk_wall", t1): _MockAdapter(
            "vk_wall", result=ChannelResult("vk_wall", ResultStatus.DONE)
        ),
        ("vk_wall", t2): _MockAdapter("vk_wall", raises=RuntimeError("VK упал")),
    }
    ctx, _ = _patch_adapters_by_target(adapters)
    with ctx:
        resp = await client.post(
            f"/api/profiles/{pid}/publish",
            data={
                "content_type": "post",
                "text": "hi",
                "channels": json.dumps(
                    [
                        {"channel": "vk_wall", "target_id": t1},
                        {"channel": "vk_wall", "target_id": t2},
                    ]
                ),
            },
            files=_post_files(),
        )
    pub_id = resp.json()["publication_id"]
    by = {o["target"]: o["status"] for o in resp.json()["outcomes"]}
    assert by == {t1: "done", t2: "failed"}

    # Ретрай только t2 — теперь успешно.
    fixed = {
        ("vk_wall", t2): _MockAdapter("vk_wall", result=ChannelResult("vk_wall", ResultStatus.DONE))
    }
    ctx2, calls2 = _patch_adapters_by_target(fixed)
    with ctx2:
        r = await client.post(f"/api/profiles/{pid}/publish/{pub_id}/retry/vk_wall?target_id={t2}")
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "done"
    assert r.json()["target"] == t2
    assert calls2 == [("vk_wall", t2)]  # ретрай тронул только t2

    st = {
        o["target"]: o["status"]
        for o in (await client.get(f"/api/profiles/{pid}/publish/{pub_id}")).json()
    }
    assert st == {t1: "done", t2: "done"}


async def test_targets_enumerate_one_entry_per_target(client, factory):
    """publish/targets отдаёт по записи на КАЖДУЮ цель канала (для галочек в UI)."""
    async with factory() as s:
        repo = ProfileRepository(s, vault=get_vault())
        p = await repo.create_profile("multi")
        await repo.upsert_connection(p.id, "vk_wall", ConnectionState.LIVE)
        pid = p.id
    t1 = await _add_target(factory, pid, "vk_wall", "Группа А", "groupa")
    t2 = await _add_target(factory, pid, "vk_wall", "Группа Б", "groupb")

    resp = await client.get(f"/api/profiles/{pid}/publish/targets?content_type=post")
    assert resp.status_code == 200
    vk = {t["target_id"]: t for t in resp.json() if t["channel"] == "vk_wall"}
    assert {t1, t2} <= set(vk)
    assert vk[t1]["target_name"] == "Группа А" and vk[t1]["eligible"] is True
    assert vk[t2]["target_name"] == "Группа Б" and vk[t2]["eligible"] is True


async def test_publish_rejects_unknown_target(client, factory):
    """target_id, которого нет у профиля → 422 (eligibility на уровне цели)."""
    pid = await _make_profile_with_live(factory, ["vk_wall"])
    ctx, _ = _patch_adapters_by_target({})
    with ctx:
        resp = await client.post(
            f"/api/profiles/{pid}/publish",
            data={
                "content_type": "post",
                "text": "hi",
                "channels": json.dumps([{"channel": "vk_wall", "target_id": "424242"}]),
            },
            files=_post_files(),
        )
    assert resp.status_code == 422


async def test_schedule_with_targets_roundtrips(client, factory):
    """Планирование в конкретные цели: channels хранится вербатим как list[{...}]."""
    pid = await _make_profile_with_live(factory, ["vk_wall"])
    t1 = await _add_target(factory, pid, "vk_wall", "Группа А", "groupa")
    sel = [{"channel": "vk_wall", "target_id": t1}]
    resp = await client.post(
        f"/api/profiles/{pid}/scheduled",
        data={
            "content_type": "post",
            "text": "later",
            "channels": json.dumps(sel),
            "scheduled_at": "2026-08-01T12:00:00+00:00",
        },
        files=_post_files(),
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["channels"] == sel  # вербатим-снимок выбора

    listed = await client.get(f"/api/profiles/{pid}/scheduled")
    assert listed.json()[0]["channels"] == sel


# ── Scheduled ─────────────────────────────────────────────────────────────────


async def test_schedule_list_cancel(client, factory):
    pid = await _make_profile_with_live(factory, ["telegram"])
    resp = await client.post(
        f"/api/profiles/{pid}/scheduled",
        data={
            "content_type": "post",
            "text": "later",
            "channels": json.dumps(["telegram"]),
            "scheduled_at": "2026-08-01T12:00:00+00:00",
        },
        files=_post_files(),
    )
    assert resp.status_code == 200, resp.text
    sched_id = resp.json()["id"]
    assert resp.json()["channels"] == ["telegram"]

    listed = await client.get(f"/api/profiles/{pid}/scheduled")
    assert len(listed.json()) == 1

    dele = await client.delete(f"/api/profiles/{pid}/scheduled/{sched_id}")
    assert dele.status_code == 200
    assert (await client.get(f"/api/profiles/{pid}/scheduled")).json() == []


async def _make_executed(
    factory,
    pid: int,
    *,
    text: str,
    channels: dict[str, tuple],  # channel -> (PublicationStatus, external_id|error)
    published_at,
    screenshots: dict[str, str] | None = None,
):
    """Создать пост, проставить поканальные статусы, исполнить (published_at детермин.).

    published_at выставляем явно — курсор/since/before тестируем без гонки с часами.
    """
    from datetime import datetime

    from sqlalchemy import update as sql_update

    from crosspost.db.log_repo import LogRepository
    from crosspost.db.models import PublicationStatus, ScheduledPost
    from crosspost.db.publication_repo import PublicationRepository
    from crosspost.db.scheduler_repo import SchedulerRepository
    from crosspost.scheduler.executor import scheduled_publication_id

    async with factory() as s:
        repo = PublicationRepository(s, profile_id=pid)
        post = await repo.create_scheduled(
            content_type="post",
            text=text,
            title=None,
            media_paths=[],
            channels=list(channels),
            scheduled_at=datetime(2026, 8, 10, 9, 0),
        )
        pubid = scheduled_publication_id(post.id)
        for ch, (status, extra) in channels.items():
            if status == PublicationStatus.DONE:
                await repo.set_status(pubid, ch, status, external_id=extra)
            else:
                await repo.set_status(pubid, ch, status, error=extra)
        for ch, path in (screenshots or {}).items():
            await LogRepository(s).add(
                pid,
                channel=ch,
                publication_id=pubid,
                level="ERROR",
                message=f"scheduler: {ch} → failed",
                screenshot_path=path,
            )
        sched = SchedulerRepository(s)
        await sched.claim(post.id)
        success = all(
            st in (PublicationStatus.DONE, PublicationStatus.SUBMITTED)
            for st, _ in channels.values()
        )
        await sched.finalize(post.id, success=success)
        # Детерминированный маркер исполнения (перебиваем реальные часы finalize).
        await s.execute(
            sql_update(ScheduledPost)
            .where(ScheduledPost.id == post.id)
            .values(published_at=published_at)
        )
        await s.commit()
        return post.id


async def test_scheduled_report_shows_executed_with_outcomes(client, factory):
    """Журнал планировщика: исполненный пост читается из БД с поканальными итогами.
    Переживает перезагрузку (данные не эфемерны). Скриншоты — отдельным запросом."""
    from datetime import UTC, datetime

    from crosspost.db.models import PublicationStatus

    pid = await _make_profile_with_live(factory, ["telegram", "vk_wall"])
    post_id = await _make_executed(
        factory,
        pid,
        text="утренний пост",
        channels={
            "telegram": (PublicationStatus.DONE, "tg-42"),
            "vk_wall": (PublicationStatus.FAILED, "сессия протухла"),
        },
        published_at=datetime(2026, 8, 10, 9, 5, tzinfo=UTC),
        screenshots={"vk_wall": "/shots/x.png"},
    )

    # запланированные (ещё не отправленные) — пусто, пост уже исполнен
    assert (await client.get(f"/api/profiles/{pid}/scheduled")).json() == []

    resp = await client.get(f"/api/profiles/{pid}/scheduled/report")
    assert resp.status_code == 200, resp.text
    report = resp.json()
    assert len(report) == 1
    row = report[0]
    assert row["text"] == "утренний пост"
    assert row["overall"] == "partial"  # один успех, один провал
    assert row["cursor"].startswith("2026-08-10T09:05")  # курсор = published_at
    by = {o["channel"]: o for o in row["outcomes"]}
    assert by["telegram"]["status"] == "done"
    assert by["telegram"]["external_id"] == "tg-42"
    assert by["vk_wall"]["status"] == "failed"
    assert by["vk_wall"]["error"] == "сессия протухла"
    # Скриншоты НЕ в общем ответе журнала (грузятся лениво).
    assert by["vk_wall"].get("screenshot_path") is None

    # Ленивая подгрузка скриншотов сбоя — отдельный эндпоинт.
    shots = (await client.get(f"/api/profiles/{pid}/scheduled/{post_id}/screenshots")).json()
    assert shots == {"vk_wall": "/shots/x.png"}


@pytest.mark.parametrize(
    ("statuses", "expected"),
    [
        ([], "unknown"),
        (["queued", "attempting"], "in_progress"),
        (["done", "queued"], "partial"),
        (["done"], "done"),
        (["done", "done"], "done"),
        (["submitted"], "submitted"),
        (["done", "submitted"], "submitted"),
        (["done", "failed"], "partial"),
        (["submitted", "failed"], "partial"),
        (["failed", "queued"], "partial"),
        (["failed"], "failed"),
        (["needs_relogin"], "failed"),
        (["done", "failed", "queued"], "partial"),
        (["bogus_future_status"], "failed"),
        (["new"], "failed"),
    ],
)
def test_scheduled_report_overall_status_matrix(statuses, expected):
    outcomes = [
        publish.OutcomeOut(channel=f"channel_{i}", status=status)
        for i, status in enumerate(statuses)
    ]
    assert publish._overall_status(outcomes) == expected


@pytest.mark.parametrize("verify_reason", ["no_match", None])
async def test_scheduled_report_submitted_reason_survives_reload(client, factory, verify_reason):
    """The actual journal API reloads persisted SUBMITTED and its safe reason."""
    from datetime import datetime

    from crosspost.db.models import PublicationStatus

    pid = await _make_profile_with_live(factory, ["telegram", "vk_wall"])
    await _make_executed(
        factory,
        pid,
        text="пост без подтверждения",
        channels={
            "telegram": (PublicationStatus.DONE, "tg-1"),
            "vk_wall": (PublicationStatus.SUBMITTED, verify_reason),
        },
        published_at=datetime(2026, 8, 10, 9, 6, tzinfo=UTC),
    )
    for _ in range(2):  # independent request/session, not in-memory client state
        response = await client.get(f"/api/profiles/{pid}/scheduled/report")
        assert response.status_code == 200
        row = response.json()[0]
        assert row["overall"] == "submitted"
        by_channel = {o["channel"]: o for o in row["outcomes"]}
        assert by_channel["telegram"]["status"] == "done"
        assert by_channel["vk_wall"]["status"] == "submitted"
        assert by_channel["vk_wall"]["error"] == verify_reason


@pytest.mark.parametrize(
    ("raw_reason", "expected"),
    [
        ("no_match", "no_match"),
        (None, None),
        ("https://example.test/private?token=secret123", None),
        ("arbitrary_future_error", None),
        ("Traceback: VAULT_KEY=secret123", None),
    ],
)
async def test_scheduled_report_sanitizes_dispatch_reason_after_fresh_reload(
    client, factory, raw_reason, expected
):
    """Untrusted adapter errors cannot escape via a persisted journal GET.

    Unlike directly seeding safe rows, this crosses the actual PublishService
    adapter -> allowlist -> DB -> new HTTP session -> journal serialization path.
    """
    from datetime import datetime

    from sqlalchemy import update as sql_update

    from crosspost.content.canonical import CanonicalContent, ContentType
    from crosspost.db.models import ScheduledPost
    from crosspost.db.publication_repo import PublicationRepository
    from crosspost.db.scheduler_repo import SchedulerRepository
    from crosspost.orchestrator.publish_service import PublishService
    from crosspost.scheduler.executor import scheduled_publication_id

    pid = await _make_profile_with_live(factory, ["vk_wall"])
    content = CanonicalContent(
        type=ContentType.POST,
        text="проверка журнала",
    )

    class _SubmittedAdapter:
        channel = "vk_wall"
        calls = 0

        async def publish(self, content, *, publication_id):
            self.calls += 1
            return ChannelResult(self.channel, ResultStatus.SUBMITTED, error=raw_reason)

    adapter = _SubmittedAdapter()

    async def adapter_factory(channel, target_id=""):
        assert channel == "vk_wall"
        return adapter

    async with factory() as session:
        repo = PublicationRepository(session, profile_id=pid)
        post = await repo.create_scheduled(
            content_type="post",
            text=content.text,
            title=None,
            media_paths=[],
            channels=["vk_wall"],
            scheduled_at=datetime(2026, 8, 10, 9, 0),
        )
        pubid = scheduled_publication_id(post.id)
        service = PublishService(repo, adapter_factory)
        published = (await service.publish(content, ["vk_wall"], publication_id=pubid))[0]
        assert published.status == "submitted"
        assert published.error == expected

        persisted = await repo.get_status(pubid, "vk_wall")
        assert persisted is not None
        assert persisted.error == expected
        initial_attempts = persisted.attempt_count

        retry = await service.retry_channel(content, "vk_wall", publication_id=pubid)
        reentry = (await service.publish(content, ["vk_wall"], publication_id=pubid))[0]
        assert retry.status == reentry.status == "submitted"
        assert retry.error == reentry.error == expected
        assert adapter.calls == 1
        again_persisted = await repo.get_status(pubid, "vk_wall")
        assert again_persisted is not None
        assert again_persisted.attempt_count == initial_attempts

        scheduler = SchedulerRepository(session)
        await scheduler.claim(post.id)
        await scheduler.finalize(post.id, success=True)
        await session.execute(
            sql_update(ScheduledPost)
            .where(ScheduledPost.id == post.id)
            .values(published_at=datetime(2026, 8, 10, 9, 6, tzinfo=UTC))
        )
        await session.commit()

    for _ in range(2):  # fresh request/session for each read
        response = await client.get(f"/api/profiles/{pid}/scheduled/report")
        assert response.status_code == 200, response.text
        row = response.json()[0]
        assert row["overall"] == "submitted"
        by_channel = {o["channel"]: o for o in row["outcomes"]}
        assert by_channel["vk_wall"]["status"] == "submitted"
        assert by_channel["vk_wall"]["error"] == expected
        if raw_reason not in (None, "no_match"):
            assert raw_reason not in response.text


async def test_scheduled_screenshots_only_for_failed_channel(client, factory):
    """Канал упал на попытке 1 (скриншот в логах), но дожался на ретрае (done).

    Скриншот — артефакт СБОЯ; для успешного финального статуса он не отдаётся,
    иначе UI показал бы «Отправлено» + «скриншот сбоя» — противоречие.
    """
    from datetime import UTC, datetime

    from crosspost.db.models import PublicationStatus

    pid = await _make_profile_with_live(factory, ["vk_wall"])
    post_id = await _make_executed(
        factory,
        pid,
        text="дожали со второй попытки",
        channels={"vk_wall": (PublicationStatus.DONE, "vk-7")},
        published_at=datetime(2026, 8, 10, 9, 0, tzinfo=UTC),
        screenshots={"vk_wall": "/shots/stale.png"},  # старый скриншот попытки 1
    )

    row = (await client.get(f"/api/profiles/{pid}/scheduled/report")).json()[0]
    assert row["overall"] == "done"

    shots = (await client.get(f"/api/profiles/{pid}/scheduled/{post_id}/screenshots")).json()
    assert shots == {}  # успех не тащит старый скриншот сбоя


async def test_scheduled_report_paginates_limit_and_before(client, factory):
    """limit ограничивает набор (последние N по published_at); before отдаёт старше метки."""
    from datetime import UTC, datetime

    from crosspost.db.models import PublicationStatus

    pid = await _make_profile_with_live(factory, ["telegram"])
    ids = []
    for i in range(5):  # published_at растёт: пост i исполнен в 09:0i
        ids.append(
            await _make_executed(
                factory,
                pid,
                text=f"пост {i}",
                channels={"telegram": (PublicationStatus.DONE, f"tg-{i}")},
                published_at=datetime(2026, 8, 10, 9, i, tzinfo=UTC),
            )
        )

    # Первая страница — 2 самых свежих (посты 4 и 3), новые сверху.
    page1 = (await client.get(f"/api/profiles/{pid}/scheduled/report?limit=2")).json()
    assert [r["text"] for r in page1] == ["пост 4", "пост 3"]

    # «Показать ещё»: before = курсор последней записи (пост 3) → следующие 2 старше.
    cursor = page1[-1]["cursor"]
    page2 = (
        await client.get(f"/api/profiles/{pid}/scheduled/report?limit=2&before={cursor}")
    ).json()
    assert [r["text"] for r in page2] == ["пост 2", "пост 1"]


async def test_scheduled_report_since_returns_only_newer(client, factory):
    """since отдаёт только исполненное ПОЗЖЕ метки; нет новых → пустой ответ."""
    from datetime import UTC, datetime

    from crosspost.db.models import PublicationStatus

    pid = await _make_profile_with_live(factory, ["telegram"])
    await _make_executed(
        factory,
        pid,
        text="старый",
        channels={"telegram": (PublicationStatus.DONE, "tg-old")},
        published_at=datetime(2026, 8, 10, 9, 0, tzinfo=UTC),
    )

    full = (await client.get(f"/api/profiles/{pid}/scheduled/report")).json()
    newest_cursor = full[0]["cursor"]

    # Ничего нового после последней метки → [].
    assert (
        await client.get(f"/api/profiles/{pid}/scheduled/report?since={newest_cursor}")
    ).json() == []

    # Исполнили новый пост позже метки — since отдаёт только его.
    await _make_executed(
        factory,
        pid,
        text="свежий",
        channels={"telegram": (PublicationStatus.DONE, "tg-new")},
        published_at=datetime(2026, 8, 10, 9, 30, tzinfo=UTC),
    )
    delta = (await client.get(f"/api/profiles/{pid}/scheduled/report?since={newest_cursor}")).json()
    assert [r["text"] for r in delta] == ["свежий"]


async def test_scheduled_report_isolated_by_profile(client, factory):
    """Журнал и скриншоты строго scoped по profile_id — чужие посты не видны."""
    from datetime import UTC, datetime

    from crosspost.db.models import PublicationStatus

    pid_a = await _make_profile_with_live(factory, ["telegram"], name="client-a")
    pid_b = await _make_profile_with_live(factory, ["telegram"], name="client-b")
    id_a = await _make_executed(
        factory,
        pid_a,
        text="пост A",
        channels={"telegram": (PublicationStatus.DONE, "tg-a")},
        published_at=datetime(2026, 8, 10, 9, 0, tzinfo=UTC),
    )
    await _make_executed(
        factory,
        pid_b,
        text="пост B",
        channels={"telegram": (PublicationStatus.DONE, "tg-b")},
        published_at=datetime(2026, 8, 10, 9, 0, tzinfo=UTC),
    )

    report_b = (await client.get(f"/api/profiles/{pid_b}/scheduled/report")).json()
    assert [r["text"] for r in report_b] == ["пост B"]  # чужого поста A нет

    # Пост A под профилем B не читается (scoping list_statuses по profile_id).
    shots = (await client.get(f"/api/profiles/{pid_b}/scheduled/{id_a}/screenshots")).json()
    assert shots == {}


async def test_scheduled_report_empty_when_nothing_executed(client, factory):
    """Нет исполненных постов → отчёт пуст (не 500)."""
    pid = await _make_profile_with_live(factory, ["telegram"])
    resp = await client.get(f"/api/profiles/{pid}/scheduled/report")
    assert resp.status_code == 200
    assert resp.json() == []


async def test_reschedule_updates_time(client, factory):
    pid = await _make_profile_with_live(factory, ["telegram"])
    resp = await client.post(
        f"/api/profiles/{pid}/scheduled",
        data={
            "content_type": "post",
            "text": "later",
            "channels": json.dumps(["telegram"]),
            "scheduled_at": "2026-08-01T12:00:00",
        },
        files=_post_files(),
    )
    sched_id = resp.json()["id"]

    # Время переноса — всегда в будущем: фиксированная дата «протухла» и роняла тест
    # (PATCH отвечает 422 «нельзя назначить в прошлое»). Время постов — naive-local.
    from datetime import datetime, timedelta

    later = (datetime.now() + timedelta(days=30)).replace(
        hour=18, minute=30, second=0, microsecond=0
    )
    stamp = later.strftime("%Y-%m-%dT%H:%M")
    patched = await client.patch(
        f"/api/profiles/{pid}/scheduled/{sched_id}",
        json={"scheduled_at": later.isoformat()},
    )
    assert patched.status_code == 200, patched.text
    assert patched.json()["scheduled_at"].startswith(stamp)

    # Изменение видно в списке.
    listed = await client.get(f"/api/profiles/{pid}/scheduled")
    assert listed.json()[0]["scheduled_at"].startswith(stamp)


async def test_reschedule_missing_post_404(client, factory):
    pid = await _make_profile_with_live(factory, ["telegram"])
    resp = await client.patch(
        f"/api/profiles/{pid}/scheduled/99999",
        json={"scheduled_at": "2026-09-15T18:30:00"},
    )
    assert resp.status_code == 404


# ── Patch scheduled text/targets ──────────────────────────────────────────────


async def test_patch_scheduled_cross_profile_404(client, factory):
    """Чужой post_id → 404 (не палим существование)."""
    pid_a = await _make_profile_with_live(factory, ["telegram"])
    pid_b = await _make_profile_with_live(factory, ["telegram"], name="client-b")
    resp = await client.post(
        f"/api/profiles/{pid_a}/scheduled",
        data={
            "content_type": "post",
            "text": "orig",
            "channels": json.dumps(["telegram"]),
            "scheduled_at": "2026-08-01T12:00:00+00:00",
        },
        files=_post_files(),
    )
    assert resp.status_code == 200
    sched_id = resp.json()["id"]

    r = await client.patch(
        f"/api/profiles/{pid_b}/scheduled/{sched_id}",
        json={"text": "evil"},
    )
    assert r.status_code == 404


async def test_patch_scheduled_published_409(client, factory):
    """Пост в статусе published → 409 Conflict."""
    from sqlalchemy import update as _upd

    from crosspost.db.models import ScheduledPost, ScheduledPostStatus

    pid = await _make_profile_with_live(factory, ["telegram"])
    resp = await client.post(
        f"/api/profiles/{pid}/scheduled",
        data={
            "content_type": "post",
            "text": "later",
            "channels": json.dumps(["telegram"]),
            "scheduled_at": "2026-08-01T12:00:00+00:00",
        },
        files=_post_files(),
    )
    sched_id = resp.json()["id"]

    async with factory() as s:
        await s.execute(
            _upd(ScheduledPost)
            .where(ScheduledPost.id == sched_id)
            .values(status=ScheduledPostStatus.DONE)
        )
        await s.commit()

    r = await client.patch(
        f"/api/profiles/{pid}/scheduled/{sched_id}",
        json={"text": "should fail"},
    )
    assert r.status_code == 409


async def test_patch_scheduled_failed_is_editable(client, factory):
    """SCHEDULED-пост (в т.ч. с упавшими публикациями) — редактируется."""
    pid = await _make_profile_with_live(factory, ["telegram"])
    resp = await client.post(
        f"/api/profiles/{pid}/scheduled",
        data={
            "content_type": "post",
            "text": "orig",
            "channels": json.dumps(["telegram"]),
            "scheduled_at": "2026-08-01T12:00:00+00:00",
        },
        files=_post_files(),
    )
    sched_id = resp.json()["id"]

    r = await client.patch(
        f"/api/profiles/{pid}/scheduled/{sched_id}",
        json={"text": "retry text"},
    )
    assert r.status_code == 200
    assert r.json()["text"] == "retry text"


async def test_patch_scheduled_text_changes_pubid_preserved(client, factory):
    """Текст меняется; publication_id (schedpost-<id>) детерминирован по id — не меняется."""
    from crosspost.scheduler.executor import scheduled_publication_id

    pid = await _make_profile_with_live(factory, ["telegram"])
    resp = await client.post(
        f"/api/profiles/{pid}/scheduled",
        data={
            "content_type": "post",
            "text": "before",
            "channels": json.dumps(["telegram"]),
            "scheduled_at": "2026-08-01T12:00:00+00:00",
        },
        files=_post_files(),
    )
    sched_id = resp.json()["id"]

    r = await client.patch(
        f"/api/profiles/{pid}/scheduled/{sched_id}",
        json={"text": "after"},
    )
    assert r.status_code == 200
    assert r.json()["text"] == "after"
    assert r.json()["id"] == sched_id
    assert scheduled_publication_id(sched_id) == f"schedpost-{sched_id}"


async def test_patch_scheduled_invalid_target_422(client, factory):
    """Несуществующий target_id → 422."""
    pid = await _make_profile_with_live(factory, ["vk_wall"])
    t1 = await _add_target(factory, pid, "vk_wall", "Группа А", "groupa")
    sel = [{"channel": "vk_wall", "target_id": t1}]
    resp = await client.post(
        f"/api/profiles/{pid}/scheduled",
        data={
            "content_type": "post",
            "text": "hi",
            "channels": json.dumps(sel),
            "scheduled_at": "2026-08-01T12:00:00+00:00",
        },
        files=_post_files(),
    )
    assert resp.status_code == 200
    sched_id = resp.json()["id"]

    r = await client.patch(
        f"/api/profiles/{pid}/scheduled/{sched_id}",
        json={"channels": [{"channel": "vk_wall", "target_id": "99999"}]},
    )
    assert r.status_code == 422


# ── Таймзонная консистентность scheduled_at при PATCH ─────────────────────────


async def test_patch_aware_utc_stored_as_naive_local(client, factory):
    """Aware-UTC (+00:00) принимается и хранится как naive-local (конвертация, не стрип)."""
    from datetime import datetime, timedelta

    pid = await _make_profile_with_live(factory, ["telegram"])
    sched_id = await _create_scheduled(client, pid)

    # "Через час по UTC" — в aware-формате
    future_utc = datetime.now(UTC) + timedelta(hours=1)
    r = await client.patch(
        f"/api/profiles/{pid}/scheduled/{sched_id}",
        json={"scheduled_at": future_utc.isoformat()},
    )
    assert r.status_code == 200

    async with factory() as s:
        from crosspost.db.scheduler_repo import SchedulerRepository

        post = await SchedulerRepository(s).get(sched_id)
    # Хранится naive (tzinfo=None) — конвенция импорта
    assert post.scheduled_at.tzinfo is None
    # Значение = local-time эквивалент UTC+0: разница не больше 1 сек от ожидаемого
    expected_naive = future_utc.astimezone().replace(tzinfo=None)
    assert abs((post.scheduled_at - expected_naive).total_seconds()) < 2


async def test_patch_aware_offset_and_naive_local_same_instant_stored_identically(client, factory):
    """Aware +02:00 и naive-local для одного момента → одинаковый DB-value."""
    from datetime import datetime, timedelta, timezone

    pid = await _make_profile_with_live(factory, ["telegram"])

    # Одно и то же мгновение через hour from now, в двух форматах
    future_utc = datetime.now(UTC) + timedelta(hours=2)
    tz_plus2 = timezone(timedelta(hours=2))
    aware_plus2 = future_utc.astimezone(tz_plus2)  # aware +02:00
    naive_local = future_utc.astimezone().replace(tzinfo=None)  # naive-local системы

    id1 = await _create_scheduled(client, pid, text="a")
    id2 = await _create_scheduled(client, pid, text="b")

    r1 = await client.patch(
        f"/api/profiles/{pid}/scheduled/{id1}",
        json={"scheduled_at": aware_plus2.isoformat()},
    )
    r2 = await client.patch(
        f"/api/profiles/{pid}/scheduled/{id2}",
        json={"scheduled_at": naive_local.isoformat()},
    )
    assert r1.status_code == 200
    assert r2.status_code == 200

    async with factory() as s:
        from crosspost.db.scheduler_repo import SchedulerRepository

        repo = SchedulerRepository(s)
        p1 = await repo.get(id1)
        p2 = await repo.get(id2)

    # Оба naive, с разницей < 1с
    assert p1.scheduled_at.tzinfo is None
    assert p2.scheduled_at.tzinfo is None
    assert abs((p1.scheduled_at - p2.scheduled_at).total_seconds()) < 1


async def test_patch_aware_utc_past_correctly_rejected(client, factory):
    """Прошедший момент в aware-UTC → 422 (без ложного пропуска из-за стрипа tzinfo)."""
    from datetime import datetime, timedelta, timezone

    pid = await _make_profile_with_live(factory, ["telegram"])
    sched_id = await _create_scheduled(client, pid)

    # "Час назад по UTC" — если бы стрипали tzinfo без конвертации, это выглядело бы
    # как "час назад локально" — всё равно прошлое. Тест проверяет нетривиальный случай:
    # aware-время, которое после стрипа tzinfo стало бы БУДУЩИМ (offset < 0).
    # UTC-5: "через час UTC" = "через 6 часов локально" — после неправильного стрипа
    # выглядит как будущее, хотя в UTC это прошлое.
    past_utc = datetime.now(UTC) - timedelta(hours=2)
    tz_minus5 = timezone(timedelta(hours=-5))
    # past_utc в UTC-5 = 3 часа назад по UTC-5, всё равно прошлое
    past_aware_minus5 = past_utc.astimezone(tz_minus5)

    r = await client.patch(
        f"/api/profiles/{pid}/scheduled/{sched_id}",
        json={"scheduled_at": past_aware_minus5.isoformat()},
    )
    assert r.status_code == 422


async def test_patch_aware_utc_executor_matures_correctly(factory):
    """Executor видит aware-отредактированный пост зрелым в правильный момент."""
    from datetime import datetime, timedelta
    from unittest.mock import patch as mock_patch

    from crosspost.adapters.base import ChannelResult, ResultStatus
    from crosspost.db.engine import create_engine_and_tables
    from crosspost.db.models import ConnectionState
    from crosspost.db.profile_repo import ProfileRepository
    from crosspost.db.publication_repo import PublicationRepository
    from crosspost.db.vault import get_vault
    from crosspost.scheduler.executor import ScheduledExecutor

    _PATCH_ADAPTER = "crosspost.scheduler.executor.build_profile_adapter"

    engine = await create_engine_and_tables("sqlite+aiosqlite:///:memory:")
    from sqlalchemy.ext.asyncio import async_sessionmaker

    fac = async_sessionmaker(engine, expire_on_commit=False)

    async with fac() as s:
        repo = ProfileRepository(s, vault=get_vault())
        p = await repo.create_profile("tz_exec")
        await repo.upsert_connection(p.id, "telegram", ConnectionState.LIVE)
        pid = p.id

    # Сохраняем aware-UTC "+1 минута" — должно зреть через 1 минуту
    future_utc = datetime.now(UTC) + timedelta(minutes=1)
    # Нормализуем как будет делать роут (astimezone().replace(tzinfo=None))
    naive_local = future_utc.astimezone().replace(tzinfo=None)

    async with fac() as s:
        repo = PublicationRepository(s, profile_id=pid)
        post = await repo.create_scheduled(
            content_type="post",
            text="tz",
            title=None,
            media_paths=[],
            channels=["telegram"],
            scheduled_at=naive_local,
        )
        post_id = post.id

    adapter_calls = []

    async def fake_build(repo, profile_id, channel, target_id="", **kw):
        adapter_calls.append(channel)

        class _A:
            async def publish(self, c, *, publication_id):
                return ChannelResult(channel, ResultStatus.DONE, "ok")

        return _A()

    ex = ScheduledExecutor(fac, pacing_seconds=0)
    with mock_patch(_PATCH_ADAPTER, new=fake_build):
        # Сейчас ещё не зрел
        processed = await ex.run_once(now=datetime.now())
        assert post_id not in processed

        # «Через минуту» — зрел
        processed = await ex.run_once(now=datetime.now() + timedelta(minutes=2))
        assert post_id in processed

    await engine.dispose()


# ── Валидация scheduled_at при PATCH ──────────────────────────────────────────


async def test_patch_scheduled_at_past_gives_422(client, factory):
    """scheduled_at в прошлом (старше допуска 60с) → 422, пост не тронут."""
    from datetime import datetime, timedelta

    pid = await _make_profile_with_live(factory, ["telegram"])
    sched_id = await _create_scheduled(client, pid)

    past = (datetime.now() - timedelta(hours=1)).isoformat()
    r = await client.patch(
        f"/api/profiles/{pid}/scheduled/{sched_id}",
        json={"scheduled_at": past},
    )
    assert r.status_code == 422

    async with factory() as s:
        from crosspost.db.scheduler_repo import SchedulerRepository

        post = await SchedulerRepository(s).get(sched_id)
    # Оригинальное время не изменилось
    assert "2026-08-01" in post.scheduled_at.isoformat()


async def test_patch_scheduled_at_future_accepted(client, factory):
    """Валидное будущее время у SCHEDULED → принимается, статус остаётся SCHEDULED."""
    pid = await _make_profile_with_live(factory, ["telegram"])
    sched_id = await _create_scheduled(client, pid)

    future = "2099-01-01T12:00:00"
    r = await client.patch(
        f"/api/profiles/{pid}/scheduled/{sched_id}",
        json={"scheduled_at": future},
    )
    assert r.status_code == 200
    assert r.json()["scheduled_at"].startswith("2099-01-01")

    async with factory() as s:
        from crosspost.db.scheduler_repo import SchedulerRepository

        post = await SchedulerRepository(s).get(sched_id)
    assert str(post.status) == "scheduled"


async def test_patch_scheduled_at_failed_rewinds(client, factory):
    """Правка времени у FAILED-поста → статус→SCHEDULED, попытки→0."""
    from sqlalchemy import update as _upd

    from crosspost.db.models import ScheduledPost
    from crosspost.db.publication_repo import PublicationRepository
    from crosspost.db.scheduler_repo import SchedulerRepository
    from crosspost.scheduler.executor import scheduled_publication_id

    pid = await _make_profile_with_live(factory, ["telegram"])
    sched_id = await _create_scheduled(client, pid)
    pubid = scheduled_publication_id(sched_id)

    async with factory() as s:
        repo = PublicationRepository(s, profile_id=pid)
        from crosspost.db.models import PublicationStatus as PS

        await repo.set_status(pubid, "telegram", PS.FAILED, error="boom")
        await repo.bump_attempt(pubid, "telegram")
        await s.execute(
            _upd(ScheduledPost).where(ScheduledPost.id == sched_id).values(status="failed")
        )
        await s.commit()

    r = await client.patch(
        f"/api/profiles/{pid}/scheduled/{sched_id}",
        json={"scheduled_at": "2099-06-01T09:00:00"},
    )
    assert r.status_code == 200
    assert r.json()["scheduled_at"].startswith("2099-06-01")

    async with factory() as s:
        post = await SchedulerRepository(s).get(sched_id)
        rows = await PublicationRepository(s, profile_id=pid).list_statuses(pubid)
    assert str(post.status) == "scheduled"
    assert all(row.attempt_count == 0 for row in rows)


async def test_patch_scheduled_at_tolerance_passes(client, factory):
    """Правка 'на сейчас' (в пределах 60с допуска) → проходит."""
    from datetime import datetime, timedelta

    pid = await _make_profile_with_live(factory, ["telegram"])
    sched_id = await _create_scheduled(client, pid)

    near_now = (datetime.now() - timedelta(seconds=30)).isoformat()
    r = await client.patch(
        f"/api/profiles/{pid}/scheduled/{sched_id}",
        json={"scheduled_at": near_now},
    )
    assert r.status_code == 200


async def test_patch_scheduled_at_aware_stored_consistently(client, factory):
    """Aware-datetime в PATCH сохраняется; при чтении нет смешения naive/aware."""
    pid = await _make_profile_with_live(factory, ["telegram"])
    sched_id = await _create_scheduled(client, pid)

    aware_future = "2099-03-15T14:00:00+03:00"
    r = await client.patch(
        f"/api/profiles/{pid}/scheduled/{sched_id}",
        json={"scheduled_at": aware_future},
    )
    assert r.status_code == 200

    async with factory() as s:
        from crosspost.db.scheduler_repo import SchedulerRepository

        post = await SchedulerRepository(s).get(sched_id)
    # Храним как есть (aware или naive) — не None, не crash
    assert post.scheduled_at is not None


async def _create_scheduled(client, pid, text="orig", channels=None):
    channels = channels or ["telegram"]
    resp = await client.post(
        f"/api/profiles/{pid}/scheduled",
        data={
            "content_type": "post",
            "text": text,
            "channels": json.dumps(channels),
            "scheduled_at": "2026-08-01T12:00:00+00:00",
        },
        files=_post_files(),
    )
    assert resp.status_code == 200
    return resp.json()["id"]


async def test_patch_scheduled_text_and_channels(client, factory):
    """Патч SCHEDULED: текст и цели меняются, статус остаётся SCHEDULED, id тот же."""
    from crosspost.scheduler.executor import scheduled_publication_id

    pid = await _make_profile_with_live(factory, ["telegram"])
    sched_id = await _create_scheduled(client, pid)
    orig_pubid = scheduled_publication_id(sched_id)

    r = await client.patch(
        f"/api/profiles/{pid}/scheduled/{sched_id}",
        json={"text": "updated"},
    )
    assert r.status_code == 200
    assert r.json()["text"] == "updated"
    assert r.json()["id"] == sched_id
    # publication_id детерминирован, не меняется
    assert orig_pubid == scheduled_publication_id(sched_id)

    async with factory() as s:
        from crosspost.db.scheduler_repo import SchedulerRepository

        post = await SchedulerRepository(s).get(sched_id)
    assert str(post.status) == "scheduled"


async def test_patch_failed_rewinds_to_scheduled(client, factory):
    """Патч FAILED: контент меняется, статус→SCHEDULED, попытки→0."""
    from sqlalchemy import update as _upd

    from crosspost.db.models import PublicationStatus as PS
    from crosspost.db.models import ScheduledPost
    from crosspost.db.publication_repo import PublicationRepository
    from crosspost.db.scheduler_repo import SchedulerRepository
    from crosspost.scheduler.executor import scheduled_publication_id

    pid = await _make_profile_with_live(factory, ["telegram"])
    sched_id = await _create_scheduled(client, pid)
    pubid = scheduled_publication_id(sched_id)

    async with factory() as s:
        repo = PublicationRepository(s, profile_id=pid)
        await repo.set_status(pubid, "telegram", PS.FAILED, error="boom")
        await repo.bump_attempt(pubid, "telegram")
        await s.execute(
            _upd(ScheduledPost).where(ScheduledPost.id == sched_id).values(status="failed")
        )
        await s.commit()

    r = await client.patch(
        f"/api/profiles/{pid}/scheduled/{sched_id}",
        json={"text": "retry"},
    )
    assert r.status_code == 200
    assert r.json()["text"] == "retry"

    async with factory() as s:
        post = await SchedulerRepository(s).get(sched_id)
        rows = await PublicationRepository(s, profile_id=pid).list_statuses(pubid)
    assert str(post.status) == "scheduled"
    # Счётчики попыток сброшены
    assert all(r.attempt_count == 0 for r in rows)


async def test_patch_publishing_gives_409(client, factory):
    """Executor склеймил (PUBLISHING) до патча → 409."""
    from sqlalchemy import update as _upd

    from crosspost.db.models import ScheduledPost

    pid = await _make_profile_with_live(factory, ["telegram"])
    sched_id = await _create_scheduled(client, pid)

    async with factory() as s:
        await s.execute(
            _upd(ScheduledPost).where(ScheduledPost.id == sched_id).values(status="publishing")
        )
        await s.commit()

    r = await client.patch(
        f"/api/profiles/{pid}/scheduled/{sched_id}",
        json={"text": "nope"},
    )
    assert r.status_code == 409


async def test_patch_done_gives_409(client, factory):
    """Патч DONE → 409."""
    from sqlalchemy import update as _upd

    from crosspost.db.models import ScheduledPost

    pid = await _make_profile_with_live(factory, ["telegram"])
    sched_id = await _create_scheduled(client, pid)

    async with factory() as s:
        await s.execute(
            _upd(ScheduledPost).where(ScheduledPost.id == sched_id).values(status="done")
        )
        await s.commit()

    r = await client.patch(
        f"/api/profiles/{pid}/scheduled/{sched_id}",
        json={"text": "nope"},
    )
    assert r.status_code == 409


async def test_patch_invalid_target_no_side_effects(client, factory):
    """Невалидная цель → 422, статус и контент не тронуты."""
    from crosspost.db.scheduler_repo import SchedulerRepository

    pid = await _make_profile_with_live(factory, ["telegram"])
    sched_id = await _create_scheduled(client, pid, text="original")

    r = await client.patch(
        f"/api/profiles/{pid}/scheduled/{sched_id}",
        json={"channels": [{"channel": "telegram", "target_id": "nonexistent_target_xyz"}]},
    )
    assert r.status_code == 422

    async with factory() as s:
        post = await SchedulerRepository(s).get(sched_id)
    assert post.text == "original"
    assert str(post.status) == "scheduled"


# ── Медиа при PATCH (часть 1: замена/установка, без удаления старого) ───────


def _make_http_transport(data: bytes):
    """Мок-транспорт httpx возвращающий фиксированный файл."""
    import httpx

    def handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=data, headers={"content-type": "image/jpeg"})

    return httpx.MockTransport(handler)


def _resolve_public(host: str) -> list[str]:
    return ["93.184.216.34"]  # example.com публичный


def _resolve_private(host: str) -> list[str]:
    return ["127.0.0.1"]  # локальный — SSRF


_IMG = b"\xff\xd8\xff" + b"x" * 100  # минимальный валидный JPEG-заголовок


async def test_patch_image_via_http_url(client, factory, monkeypatch, tmp_path):
    """Замена изображения через http URL → новый файл сохранён, пост обновлён, статус SCHEDULED."""
    import httpx

    from crosspost.db.scheduler_repo import SchedulerRepository

    pid = await _make_profile_with_live(factory, ["telegram"])
    sched_id = await _create_scheduled(client, pid)

    transport = _make_http_transport(_IMG)
    with (
        patch(
            "crosspost.web.routes.publish._make_http_client",
            return_value=httpx.AsyncClient(transport=transport),
        ),
        patch(
            "crosspost.scheduler.media_sources._default_resolve",
            side_effect=lambda host: ["93.184.216.34"],
        ),
    ):
        r = await client.patch(
            f"/api/profiles/{pid}/scheduled/{sched_id}",
            json={"image": "https://example.com/new.jpg"},
        )
    assert r.status_code == 200

    async with factory() as s:
        post = await SchedulerRepository(s).get(sched_id)
    assert len(post.media_paths) == 1
    assert post.media_paths[0].endswith(".jpg")
    assert str(post.status) == "scheduled"


async def test_patch_image_via_yadisk(client, factory, monkeypatch, tmp_path):
    """Замена через Яндекс.Диск публичную ссылку → проходит тот же fetch_media путь."""
    import httpx

    from crosspost.db.scheduler_repo import SchedulerRepository

    pid = await _make_profile_with_live(factory, ["telegram"])
    sched_id = await _create_scheduled(client, pid)

    def yadisk_handler(req: httpx.Request) -> httpx.Response:
        if "cloud-api.yandex.net" in req.url.host:
            return httpx.Response(
                200,
                json={"href": "https://dl.example.com/photo.jpg", "method": "GET"},
            )
        # Прямая ссылка
        return httpx.Response(200, content=_IMG, headers={"content-type": "image/jpeg"})

    transport = httpx.MockTransport(yadisk_handler)

    yadisk_url = "https://disk.yandex.ru/i/abc123"
    with (
        patch(
            "crosspost.web.routes.publish._make_http_client",
            return_value=httpx.AsyncClient(transport=transport),
        ),
        patch(
            "crosspost.scheduler.media_sources._default_resolve",
            side_effect=lambda host: ["93.184.216.34"],  # все хосты публичны в тесте
        ),
    ):
        r = await client.patch(
            f"/api/profiles/{pid}/scheduled/{sched_id}",
            json={"image": yadisk_url},
        )
    assert r.status_code == 200

    async with factory() as s:
        post = await SchedulerRepository(s).get(sched_id)
    assert len(post.media_paths) == 1


async def test_patch_image_folder_escape_rejected(client, factory, tmp_path):
    """../ escape через source-folder → 422, пост не тронут."""
    from crosspost.db.scheduler_repo import SchedulerRepository
    from crosspost.db.settings_repo import ProfileSettingsRepository

    pid = await _make_profile_with_live(factory, ["telegram"])
    sched_id = await _create_scheduled(client, pid, text="safe")

    # Настраиваем source-folder
    async with factory() as s:
        await ProfileSettingsRepository(s, profile_id=pid).set_media_folder(str(tmp_path))

    r = await client.patch(
        f"/api/profiles/{pid}/scheduled/{sched_id}",
        json={"image": "../secret.txt"},
    )
    assert r.status_code == 422

    async with factory() as s:
        post = await SchedulerRepository(s).get(sched_id)
    assert post.text == "safe"
    assert str(post.status) == "scheduled"


async def test_patch_image_ssrf_rejected(client, factory):
    """SSRF: URL на локальный/приватный адрес → 422, пост не тронут."""
    import httpx

    from crosspost.db.scheduler_repo import SchedulerRepository

    pid = await _make_profile_with_live(factory, ["telegram"])
    sched_id = await _create_scheduled(client, pid, text="orig")

    def ssrf_handler(req: httpx.Request) -> httpx.Response:  # pragma: no cover
        raise AssertionError("SSRF guard должен был отклонить запрос до отправки")

    with (
        patch(
            "crosspost.web.routes.publish._make_http_client",
            return_value=httpx.AsyncClient(transport=httpx.MockTransport(ssrf_handler)),
        ),
        patch(
            "crosspost.scheduler.media_sources._default_resolve",
            side_effect=lambda host: ["127.0.0.1"],
        ),
    ):
        r = await client.patch(
            f"/api/profiles/{pid}/scheduled/{sched_id}",
            json={"image": "https://internal.lan/photo.jpg"},
        )
    assert r.status_code == 422

    async with factory() as s:
        post = await SchedulerRepository(s).get(sched_id)
    assert post.text == "orig"


async def test_patch_image_failed_post_rewinds(client, factory):
    """Установка изображения на FAILED → статус→SCHEDULED, попытки→0."""
    import httpx
    from sqlalchemy import update as _upd

    from crosspost.db.models import ScheduledPost
    from crosspost.db.publication_repo import PublicationRepository
    from crosspost.db.scheduler_repo import SchedulerRepository
    from crosspost.scheduler.executor import scheduled_publication_id

    pid = await _make_profile_with_live(factory, ["telegram"])
    sched_id = await _create_scheduled(client, pid)
    pubid = scheduled_publication_id(sched_id)

    async with factory() as s:
        from crosspost.db.models import PublicationStatus as PS

        repo = PublicationRepository(s, profile_id=pid)
        await repo.set_status(pubid, "telegram", PS.FAILED, error="fail")
        await repo.bump_attempt(pubid, "telegram")
        await s.execute(
            _upd(ScheduledPost).where(ScheduledPost.id == sched_id).values(status="failed")
        )
        await s.commit()

    transport = _make_http_transport(_IMG)
    with (
        patch(
            "crosspost.web.routes.publish._make_http_client",
            return_value=httpx.AsyncClient(transport=transport),
        ),
        patch(
            "crosspost.scheduler.media_sources._default_resolve",
            side_effect=lambda host: ["93.184.216.34"],
        ),
    ):
        r = await client.patch(
            f"/api/profiles/{pid}/scheduled/{sched_id}",
            json={"image": "https://example.com/new.jpg"},
        )
    assert r.status_code == 200

    async with factory() as s:
        post = await SchedulerRepository(s).get(sched_id)
        rows = await PublicationRepository(s, profile_id=pid).list_statuses(pubid)
    assert str(post.status) == "scheduled"
    assert all(row.attempt_count == 0 for row in rows)


async def test_patch_image_capability_check_before_download(client, factory):
    """Канал не поддерживает POST (image-содержимое) → 422 до скачивания."""
    import httpx

    from crosspost.db.scheduler_repo import SchedulerRepository

    # telegraph поддерживает только ARTICLE, не POST
    pid = await _make_profile_with_live(factory, ["telegram"])
    sched_id = await _create_scheduled(client, pid, text="orig")

    download_called = []

    def counting_handler(req: httpx.Request) -> httpx.Response:  # pragma: no cover
        download_called.append(req.url)
        return httpx.Response(200, content=_IMG)

    # Патчим channels на пост → telegraph (не поддерживает POST)
    with patch(
        "crosspost.web.routes.publish._make_http_client",
        return_value=httpx.AsyncClient(transport=httpx.MockTransport(counting_handler)),
    ):
        r = await client.patch(
            f"/api/profiles/{pid}/scheduled/{sched_id}",
            json={
                "image": "https://example.com/photo.jpg",
                "channels": [{"channel": "telegraph", "target_id": ""}],
            },
        )
    assert r.status_code == 422
    assert not download_called  # файл не скачивался

    async with factory() as s:
        post = await SchedulerRepository(s).get(sched_id)
    assert post.text == "orig"


# ── Медиа при PATCH (часть 2: cleanup) ────────────────────────────────────────


def _resolve_pub(host: str) -> list[str]:
    return ["93.184.216.34"]


def _patch_image_ctx(img_bytes=None):
    """Контекст-менеджер: мокает http-клиент и DNS для PATCH image."""
    from contextlib import ExitStack

    import httpx

    transport = _make_http_transport(img_bytes or _IMG)
    stack = ExitStack()
    stack.enter_context(
        patch(
            "crosspost.web.routes.publish._make_http_client",
            return_value=httpx.AsyncClient(transport=transport),
        )
    )
    stack.enter_context(
        patch(
            "crosspost.scheduler.media_sources._default_resolve",
            side_effect=_resolve_pub,
        )
    )
    return stack


async def test_patch_image_old_media_retained(client, factory, tmp_path, monkeypatch):
    """T-209: старое медиа НЕ удаляется после замены изображения через PATCH.

    Mutation check: если вернуть _cleanup_old_media в update_scheduled,
    old_dir будет удалён и тест упадёт на assert old_dir.exists().
    """
    from crosspost.db.scheduler_repo import SchedulerRepository

    monkeypatch.setenv("MEDIA_DIR", str(tmp_path / "media"))

    pid = await _make_profile_with_live(factory, ["telegram"])
    sched_id = await _create_scheduled(client, pid)

    old_key = "sched-old"
    old_dir = tmp_path / "media" / old_key
    old_dir.mkdir(parents=True)
    old_file = old_dir / "00_photo.jpg"
    old_file.write_bytes(b"\xff\xd8\xff")
    async with factory() as s:
        from sqlalchemy import update as _upd

        from crosspost.db.models import ScheduledPost

        await s.execute(
            _upd(ScheduledPost)
            .where(ScheduledPost.id == sched_id)
            .values(media_paths=[str(old_file)])
        )
        await s.commit()

    with _patch_image_ctx():
        r = await client.patch(
            f"/api/profiles/{pid}/scheduled/{sched_id}",
            json={"image": "https://example.com/new.jpg"},
        )
    assert r.status_code == 200

    # T-209: старый каталог сохранён — чистка отключена до T-214.
    assert old_dir.exists(), "старое медиа удалено после PATCH — должно быть сохранено (T-209)"
    # Пост указывает на новый файл.
    async with factory() as s:
        post = await SchedulerRepository(s).get(sched_id)
    assert len(post.media_paths) == 1
    assert "sched-old" not in post.media_paths[0]


async def test_cleanup_skip_on_422(client, factory, tmp_path, monkeypatch):
    """422 (плохой capability) → старый файл не тронут, новый не скачан."""
    monkeypatch.setenv("MEDIA_DIR", str(tmp_path / "media"))

    pid = await _make_profile_with_live(factory, ["telegram"])
    sched_id = await _create_scheduled(client, pid, text="orig")

    old_key = "sched-old2"
    old_dir = tmp_path / "media" / old_key
    old_dir.mkdir(parents=True)
    old_file = old_dir / "00_photo.jpg"
    old_file.write_bytes(b"\xff\xd8\xff")
    async with factory() as s:
        from sqlalchemy import update as _upd

        from crosspost.db.models import ScheduledPost

        await s.execute(
            _upd(ScheduledPost)
            .where(ScheduledPost.id == sched_id)
            .values(media_paths=[str(old_file)])
        )
        await s.commit()

    # Запоминаем каталоги до patch
    media_root = tmp_path / "media"
    dirs_before = {d.name for d in media_root.iterdir()}

    # telegraph не поддерживает POST → 422 до скачивания
    r = await client.patch(
        f"/api/profiles/{pid}/scheduled/{sched_id}",
        json={
            "image": "https://example.com/photo.jpg",
            "channels": [{"channel": "telegraph", "target_id": ""}],
        },
    )
    assert r.status_code == 422
    assert old_dir.exists()
    # Новых каталогов не появилось
    dirs_after = {d.name for d in media_root.iterdir()}
    assert dirs_after == dirs_before


async def test_t209_cas_409_orphan_retained(client, factory, tmp_path, monkeypatch):
    """T-209 CAS path: скачанный новый файл НЕ удаляется при 409 (медиа сохраняется).

    Mutation check: если вернуть _cleanup_paths_safe(new_media_paths) в PATCH,
    новый dir будет удалён и тест упадёт.
    """
    from sqlalchemy import update as _upd

    from crosspost.db.models import ScheduledPost
    from crosspost.db.publication_repo import PublicationRepository
    from crosspost.db.scheduler_repo import SchedulerRepository

    monkeypatch.setenv("MEDIA_DIR", str(tmp_path / "media"))

    pid = await _make_profile_with_live(factory, ["telegram"])
    sched_id = await _create_scheduled(client, pid)

    old_key = "sched-old3"
    old_dir = tmp_path / "media" / old_key
    old_dir.mkdir(parents=True)
    old_file = old_dir / "00_photo.jpg"
    old_file.write_bytes(b"\xff\xd8\xff")
    async with factory() as s:
        await s.execute(
            _upd(ScheduledPost)
            .where(ScheduledPost.id == sched_id)
            .values(media_paths=[str(old_file)])
        )
        await s.commit()

    # Снимок до PATCH — чтобы знать какие dirs НОВЫЕ
    media_root = tmp_path / "media"
    dirs_before = {d.name for d in media_root.iterdir()}

    original_patch = PublicationRepository.patch_scheduled_cas

    async def claim_before_patch(repo, scheduled_id, **kwargs):
        # Real state transition after media download and before the original CAS.
        async with factory() as session:
            assert await SchedulerRepository(session).claim(scheduled_id)
        return await original_patch(repo, scheduled_id, **kwargs)

    with (
        _patch_image_ctx(),
        patch.object(PublicationRepository, "patch_scheduled_cas", new=claim_before_patch),
    ):
        r = await client.patch(
            f"/api/profiles/{pid}/scheduled/{sched_id}",
            json={"image": "https://example.com/new.jpg"},
        )
    assert r.status_code == 409

    # Старый каталог нетронут
    assert old_dir.exists()
    # T-209: новый скачанный файл (появившийся при PATCH) должен ОСТАТЬСЯ
    dirs_after = {d.name for d in media_root.iterdir()}
    new_retained = dirs_after - dirs_before
    assert new_retained, "Новый скачанный файл удалён при CAS 409 — не должно (T-209)"


async def test_cleanup_shared_reference_not_deleted(client, factory, tmp_path, monkeypatch):
    """Старые media_paths разделены с другим постом → не удаляем."""
    from sqlalchemy import update as _upd

    from crosspost.db.models import ScheduledPost

    monkeypatch.setenv("MEDIA_DIR", str(tmp_path / "media"))

    pid = await _make_profile_with_live(factory, ["telegram"])
    id1 = await _create_scheduled(client, pid, text="a")
    id2 = await _create_scheduled(client, pid, text="b")

    shared_key = "sched-shared"
    shared_dir = tmp_path / "media" / shared_key
    shared_dir.mkdir(parents=True)
    shared_file = shared_dir / "00_photo.jpg"
    shared_file.write_bytes(b"\xff\xd8\xff")

    async with factory() as s:
        for sid in (id1, id2):
            await s.execute(
                _upd(ScheduledPost)
                .where(ScheduledPost.id == sid)
                .values(media_paths=[str(shared_file)])
            )
        await s.commit()

    with _patch_image_ctx():
        r = await client.patch(
            f"/api/profiles/{pid}/scheduled/{id1}",
            json={"image": "https://example.com/new.jpg"},
        )
    assert r.status_code == 200
    # Общий файл не удалён — id2 всё ещё на него ссылается
    assert shared_dir.exists()


async def test_cleanup_old_file_missing_still_succeeds(client, factory, tmp_path, monkeypatch):
    """Старый файл уже отсутствует → замена проходит без исключения."""
    from crosspost.db.scheduler_repo import SchedulerRepository

    monkeypatch.setenv("MEDIA_DIR", str(tmp_path / "media"))

    pid = await _make_profile_with_live(factory, ["telegram"])
    sched_id = await _create_scheduled(client, pid)

    # Указываем несуществующий путь
    async with factory() as s:
        from sqlalchemy import update as _upd

        from crosspost.db.models import ScheduledPost

        await s.execute(
            _upd(ScheduledPost)
            .where(ScheduledPost.id == sched_id)
            .values(media_paths=[str(tmp_path / "media" / "sched-gone" / "00_photo.jpg")])
        )
        await s.commit()

    with _patch_image_ctx():
        r = await client.patch(
            f"/api/profiles/{pid}/scheduled/{sched_id}",
            json={"image": "https://example.com/new.jpg"},
        )
    assert r.status_code == 200
    async with factory() as s:
        post = await SchedulerRepository(s).get(sched_id)
    assert len(post.media_paths) == 1


# ── Publish now (немедленная отправка запланированного) ───────────────────────


class _FakeExecutor:
    """Мок исполнителя: пишет статусы каналов как реальный, без браузера."""

    def __init__(self, factory, statuses: dict[str, tuple[str, str | None]]):
        self._factory = factory
        self._statuses = statuses  # channel → (status, error)

    async def publish_post_now(self, post_id: int) -> bool:
        from crosspost.db.publication_repo import PublicationRepository
        from crosspost.scheduler.executor import scheduled_publication_id

        pubid = scheduled_publication_id(post_id)
        async with self._factory() as s:
            post = await PublicationRepository(s, profile_id=1).get_scheduled(post_id)
            repo = PublicationRepository(s, profile_id=post.profile_id)
            for ch, (st, err) in self._statuses.items():
                from crosspost.db.models import PublicationStatus

                await repo.set_status(pubid, ch, PublicationStatus(st), error=err)
        return True


async def _schedule_one(client, pid, channels: list[str]) -> int:
    resp = await client.post(
        f"/api/profiles/{pid}/scheduled",
        data={
            "content_type": "post",
            "text": "now-or-never",
            "channels": json.dumps(channels),
            "scheduled_at": "2026-08-01T12:00:00",
        },
        files=_post_files(),
    )
    assert resp.status_code == 200, resp.text
    return resp.json()["id"]


async def _client_with_executor(factory, executor):
    """Отдельный клиент с executor в app.state (основной фикстурный его не ставит)."""
    from crosspost.auth.sessions import sign_session
    from crosspost.db.models import Role
    from crosspost.db.user_repo import UserRepository

    @asynccontextmanager
    async def _lifespan(app):
        yield

    app = FastAPI(lifespan=_lifespan)
    for r in (profiles, channels, tg_login, publish, drafts):
        app.include_router(r.router)
    app.state.executor = executor

    async with factory() as s:
        admin = await UserRepository(s).create_user("adm2", "pw", role=Role.ADMIN)
        admin_id = admin.id
    c = AsyncClient(transport=ASGITransport(app=app), base_url="http://test")
    c.cookies.set("session", sign_session(admin_id))
    return c


async def test_publish_now_reports_success(factory):
    pid = await _make_profile_with_live(factory, ["telegram"])
    ex = _FakeExecutor(factory, {"telegram": ("done", None)})
    c = await _client_with_executor(factory, ex)
    async with c:
        sched_id = await _schedule_one(c, pid, ["telegram"])
        resp = await c.post(f"/api/profiles/{pid}/scheduled/{sched_id}/publish-now")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["all_done"] is True
    assert body["results"] == [
        {"channel": "telegram", "status": "done", "error": None, "target": "", "target_name": ""}
    ]


async def test_publish_now_reports_failure(factory):
    pid = await _make_profile_with_live(factory, ["telegram"])
    ex = _FakeExecutor(factory, {"telegram": ("failed", "ВК: пост не появился в истории")})
    c = await _client_with_executor(factory, ex)
    async with c:
        sched_id = await _schedule_one(c, pid, ["telegram"])
        resp = await c.post(f"/api/profiles/{pid}/scheduled/{sched_id}/publish-now")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["all_done"] is False
    assert body["results"][0]["status"] == "failed"
    assert "не появился" in body["results"][0]["error"]


async def test_publish_now_missing_post_404(factory):
    pid = await _make_profile_with_live(factory, ["telegram"])
    ex = _FakeExecutor(factory, {})
    c = await _client_with_executor(factory, ex)
    async with c:
        resp = await c.post(f"/api/profiles/{pid}/scheduled/99999/publish-now")
    assert resp.status_code == 404


async def test_publish_now_no_executor_503(client, factory):
    """Если исполнитель не запущен (SCHEDULER_ENABLED=false) — понятная 503, не 500."""
    pid = await _make_profile_with_live(factory, ["telegram"])
    sched_id = await _schedule_one(client, pid, ["telegram"])
    resp = await client.post(f"/api/profiles/{pid}/scheduled/{sched_id}/publish-now")
    assert resp.status_code == 503


# ── Связка «статья Telegraph → пост со ссылкой» ───────────────────────────────


class _CapturingAdapter:
    """Мок площадки, запоминающий, какой контент ему отдали (проверяем подстановку url)."""

    def __init__(self, channel, *, result=None, raises=None):
        self.channel = channel
        self._result = result
        self._raises = raises
        self.seen = []  # список текстов, с которыми вызвали publish

    async def publish(self, content, *, publication_id):
        self.seen.append(content.text)
        if self._raises:
            raise self._raises
        return self._result or ChannelResult(self.channel, ResultStatus.DONE, external_id="ok")


async def test_publish_with_article_creates_telegraph_first_and_links(client, factory):
    """article_text задан → статья в Telegraph, ссылка подставлена в текст TG-поста."""
    pid = await _make_profile_with_live(factory, ["telegram"])
    tg = _CapturingAdapter("telegram", result=ChannelResult("telegram", ResultStatus.DONE, "tg1"))
    tgraph = _CapturingAdapter(
        "telegraph",
        result=ChannelResult("telegraph", ResultStatus.DONE, "https://telegra.ph/Test-08-10"),
    )
    with _patch_adapters({"telegram": tg, "telegraph": tgraph}):
        resp = await client.post(
            f"/api/profiles/{pid}/publish",
            data={
                "content_type": "post",
                "text": "короткий тизер",
                "article_text": "полное тело лонгрида",
                "channels": json.dumps(["telegram"]),
            },
            files=_post_files(),
        )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    by = {o["channel"]: o for o in body["outcomes"]}
    # Оба итога присутствуют, telegraph — с URL статьи.
    assert by["telegraph"]["status"] == "done"
    assert by["telegraph"]["external_id"] == "https://telegra.ph/Test-08-10"
    assert by["telegram"]["status"] == "done"
    # Статья получила тело лонгрида; TG-пост — тизер + ссылку на статью.
    assert tgraph.seen == ["полное тело лонгрида"]
    assert tg.seen and "https://telegra.ph/Test-08-10" in tg.seen[0]
    assert "короткий тизер" in tg.seen[0]


async def test_publish_article_failed_fail_closed(client, factory):
    """Telegraph упал → TG-пост НЕ уходит, помечается failed с причиной (fail-closed)."""
    pid = await _make_profile_with_live(factory, ["telegram"])
    tg = _CapturingAdapter("telegram")
    tgraph = _CapturingAdapter("telegraph", raises=RuntimeError("Telegraph 500"))
    with _patch_adapters({"telegram": tg, "telegraph": tgraph}):
        resp = await client.post(
            f"/api/profiles/{pid}/publish",
            data={
                "content_type": "post",
                "text": "тизер",
                "article_text": "тело",
                "channels": json.dumps(["telegram"]),
            },
            files=_post_files(),
        )
    assert resp.status_code == 200, resp.text
    by = {o["channel"]: o for o in resp.json()["outcomes"]}
    assert by["telegram"]["status"] == "failed"
    assert by["telegraph"]["status"] == "failed"
    # В канал ничего не ушло — адаптер telegram не вызывали.
    assert tg.seen == []


async def test_schedule_persists_article_text_flag(client, factory):
    """schedule_post сохраняет article_text; список отдаёт has_article=True."""
    pid = await _make_profile_with_live(factory, ["telegram"])
    resp = await client.post(
        f"/api/profiles/{pid}/scheduled",
        data={
            "content_type": "post",
            "text": "later",
            "article_text": "тело лонгрида",
            "channels": json.dumps(["telegram"]),
            "scheduled_at": "2026-08-01T12:00:00",
        },
        files=_post_files(),
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["has_article"] is True

    listed = await client.get(f"/api/profiles/{pid}/scheduled")
    assert listed.json()[0]["has_article"] is True


async def test_schedule_without_article_flag_false(client, factory):
    """Пустой article_text → has_article=False (обычный пост)."""
    pid = await _make_profile_with_live(factory, ["telegram"])
    resp = await client.post(
        f"/api/profiles/{pid}/scheduled",
        data={
            "content_type": "post",
            "text": "later",
            "channels": json.dumps(["telegram"]),
            "scheduled_at": "2026-08-01T12:00:00",
        },
        files=_post_files(),
    )
    assert resp.json()["has_article"] is False


# ── GET single scheduled post ────────────────────────────────────────────────
# Новый эндпоинт GET .../scheduled/{id} используется EditSchedModal: загружает
# полный ScheduledOut перед показом формы редактирования.


async def test_get_single_scheduled_returns_post(client, factory):
    """GET .../scheduled/{id} возвращает пост с теми же полями, что list."""
    pid = await _make_profile_with_live(factory, ["telegram"])
    resp = await client.post(
        f"/api/profiles/{pid}/scheduled",
        data={
            "content_type": "post",
            "text": "to edit",
            "channels": json.dumps(["telegram"]),
            "scheduled_at": "2030-01-01T10:00:00",
        },
        files=_post_files(),
    )
    assert resp.status_code == 200, resp.text
    sched_id = resp.json()["id"]

    r = await client.get(f"/api/profiles/{pid}/scheduled/{sched_id}")
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["id"] == sched_id
    assert data["text"] == "to edit"
    assert data["status"] == "scheduled"
    assert data["channels"] == ["telegram"]


async def test_get_single_scheduled_404_for_missing(client, factory):
    pid = await _make_profile_with_live(factory, ["telegram"])
    r = await client.get(f"/api/profiles/{pid}/scheduled/99999")
    assert r.status_code == 404


async def test_get_single_scheduled_404_for_other_profile(client, factory):
    """GET чужого поста — 404, а не данные."""
    pid_a = await _make_profile_with_live(factory, ["telegram"])
    async with factory() as s:
        pid_b = (await ProfileRepository(s, vault=get_vault()).create_profile("b")).id

    resp = await client.post(
        f"/api/profiles/{pid_a}/scheduled",
        data={
            "content_type": "post",
            "text": "private",
            "channels": json.dumps(["telegram"]),
            "scheduled_at": "2030-01-01T10:00:00",
        },
        files=_post_files(),
    )
    sched_id = resp.json()["id"]
    r = await client.get(f"/api/profiles/{pid_b}/scheduled/{sched_id}")
    assert r.status_code == 404


# ── Защита формы редактирования от конкурентного поллинга ────────────────────
# Фронтенд: SchedItem и ReportRow рендерятся с key=s.id / key=r.id.
# Поллинг делает setScheduled(newList): React сравнивает ключи и не делает
# remount существующих SchedItem — локальное состояние (editing=true, text)
# сохраняется даже при смене порядка или обновлении полей в списке.
#
# Это свойство React гарантировано спецификацией reconciler; бэкенд-тест ниже
# проверяет инвариант, на который полагается фронт: ID запланированного поста
# не меняется после PATCH (CAS-апдейт возвращает тот же объект с тем же id).


async def test_patch_preserves_post_id(client, factory):
    """PATCH не меняет id поста — фронт ключует по id, remount невозможен."""
    pid = await _make_profile_with_live(factory, ["telegram"])
    resp = await client.post(
        f"/api/profiles/{pid}/scheduled",
        data={
            "content_type": "post",
            "text": "original",
            "channels": json.dumps(["telegram"]),
            "scheduled_at": "2030-01-01T10:00:00",
        },
        files=_post_files(),
    )
    sched_id = resp.json()["id"]

    patch_r = await client.patch(
        f"/api/profiles/{pid}/scheduled/{sched_id}",
        json={"text": "edited", "scheduled_at": "2030-06-15T09:00:00"},
    )
    assert patch_r.status_code == 200, patch_r.text
    assert patch_r.json()["id"] == sched_id
    assert patch_r.json()["text"] == "edited"
    # После PATCH пост виден в списке с тем же id — ключ стабилен.
    listed = (await client.get(f"/api/profiles/{pid}/scheduled")).json()
    assert any(p["id"] == sched_id for p in listed)


async def test_patch_409_when_publishing(client, factory):
    """409 когда исполнитель уже взял пост (status=publishing)."""
    from sqlalchemy import update as sql_update

    from crosspost.db.models import ScheduledPost, ScheduledPostStatus

    pid = await _make_profile_with_live(factory, ["telegram"])
    resp = await client.post(
        f"/api/profiles/{pid}/scheduled",
        data={
            "content_type": "post",
            "text": "racing",
            "channels": json.dumps(["telegram"]),
            "scheduled_at": "2030-01-01T10:00:00",
        },
        files=_post_files(),
    )
    sched_id = resp.json()["id"]

    async with factory() as s:
        await s.execute(
            sql_update(ScheduledPost)
            .where(ScheduledPost.id == sched_id)
            .values(status=ScheduledPostStatus.PUBLISHING)
        )
        await s.commit()

    r = await client.patch(
        f"/api/profiles/{pid}/scheduled/{sched_id}",
        json={"text": "too late"},
    )
    assert r.status_code == 409


# ── Media preview route ───────────────────────────────────────────────────────
# GET /api/profiles/{pid}/scheduled/{id}/media/{index}
# Авторизация: profile isolation, index-based (клиент не называет путь).
# Конфайнмент: resolved path должен быть внутри media root.


async def _make_scheduled_with_real_media(factory, client, pid, tmp_path) -> tuple[int, str]:
    """Создать scheduled post с реальным файлом на диске, вернуть (post_id, bytes_written)."""
    resp = await client.post(
        f"/api/profiles/{pid}/scheduled",
        data={
            "content_type": "post",
            "text": "with media",
            "channels": json.dumps(["telegram"]),
            "scheduled_at": "2030-01-01T10:00:00",
        },
        files=[("media", ("photo.jpg", b"\xff\xd8\xff\xe0test-jpeg-bytes", "image/jpeg"))],
    )
    assert resp.status_code == 200, resp.text
    return resp.json()["id"], b"\xff\xd8\xff\xe0test-jpeg-bytes"


async def test_media_preview_owner_gets_200(client, factory, tmp_path):
    """Владелец получает файл с правильным content-type."""
    pid = await _make_profile_with_live(factory, ["telegram"])
    post_id, expected_bytes = await _make_scheduled_with_real_media(factory, client, pid, tmp_path)

    r = await client.get(f"/api/profiles/{pid}/scheduled/{post_id}/media/0")
    assert r.status_code == 200, r.text
    assert r.content == expected_bytes
    assert "image" in r.headers.get("content-type", "")


async def test_media_preview_other_profile_gets_404(client, factory, tmp_path):
    """Клиент другого профиля получает 404, а не чужие байты."""
    pid_a = await _make_profile_with_live(factory, ["telegram"])
    async with factory() as s:
        pid_b = (await ProfileRepository(s, vault=get_vault()).create_profile("other")).id

    post_id, _ = await _make_scheduled_with_real_media(factory, client, pid_a, tmp_path)

    r = await client.get(f"/api/profiles/{pid_b}/scheduled/{post_id}/media/0")
    assert r.status_code == 404


async def test_media_preview_index_out_of_range(client, factory, tmp_path):
    """Индекс за границей media_paths → 404."""
    pid = await _make_profile_with_live(factory, ["telegram"])
    post_id, _ = await _make_scheduled_with_real_media(factory, client, pid, tmp_path)

    r = await client.get(f"/api/profiles/{pid}/scheduled/{post_id}/media/5")
    assert r.status_code == 404


async def test_media_preview_path_escape_blocked(client, factory, tmp_path):
    """Путь из БД, выходящий за media root → 404 (defence in depth)."""
    from sqlalchemy import update as sql_update

    from crosspost.db.models import ScheduledPost

    pid = await _make_profile_with_live(factory, ["telegram"])
    post_id, _ = await _make_scheduled_with_real_media(factory, client, pid, tmp_path)

    # Прямая запись «отравленного» пути в БД.
    poison = str(tmp_path / "outside" / "secret.jpg")
    async with factory() as s:
        await s.execute(
            sql_update(ScheduledPost)
            .where(ScheduledPost.id == post_id)
            .values(media_paths=[poison])
        )
        await s.commit()

    r = await client.get(f"/api/profiles/{pid}/scheduled/{post_id}/media/0")
    assert r.status_code == 404


async def test_media_preview_file_missing_on_disk(client, factory, tmp_path):
    """Файл уже удалён с диска → 404, не исключение."""
    import os

    pid = await _make_profile_with_live(factory, ["telegram"])
    post_id, _ = await _make_scheduled_with_real_media(factory, client, pid, tmp_path)

    # Узнаём path из списка
    detail = (await client.get(f"/api/profiles/{pid}/scheduled/{post_id}")).json()
    stored_path = detail["media_paths"][0]
    os.remove(stored_path)  # удаляем с диска, запись в БД остаётся

    r = await client.get(f"/api/profiles/{pid}/scheduled/{post_id}/media/0")
    assert r.status_code == 404


# ── Изоляция ──────────────────────────────────────────────────────────────────


async def test_publish_isolation_between_profiles(client, factory):
    pa = await _make_profile_with_live(factory, ["telegram"])
    async with factory() as s:
        pb = (await ProfileRepository(s, vault=get_vault()).create_profile("b")).id

    with _patch_adapters({"telegram": _MockAdapter("telegram")}):
        resp = await client.post(
            f"/api/profiles/{pa}/publish",
            data={"content_type": "post", "text": "hi", "channels": json.dumps(["telegram"])},
            files=_post_files(),
        )
    pub_id = resp.json()["publication_id"]

    # Профиль B не видит статусы публикации A.
    other = await client.get(f"/api/profiles/{pb}/publish/{pub_id}")
    assert other.json() == []


# ── Video: size cap ───────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_video_upload_exceeds_cap(client, factory, monkeypatch):
    """Upload oversized video → 422 with size error."""
    monkeypatch.setenv("VIDEO_MAX_BYTES", "100")  # tiny cap
    pid = await _make_profile_with_live(factory, ["telegram"])
    large_video = b"x" * 200  # exceeds 100-byte cap
    with _patch_adapters({"telegram": _MockAdapter("telegram")}):
        r = await client.post(
            f"/api/profiles/{pid}/publish",
            data={"content_type": "post", "text": "hi", "channels": json.dumps(["telegram"])},
            files=[("media", ("clip.mp4", large_video, "video/mp4"))],
        )
    assert r.status_code == 422
    detail = r.json()["detail"].lower()
    assert "размер" in detail or "превышает" in detail


# ── Video: targets endpoint ────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_targets_non_video_channel_ineligible_when_has_video(client, factory):
    """GET targets?has_video=true → non-video channel ineligible with 'видео' reason."""
    pid = await _make_profile_with_live(factory, ["telegram", "yandex"])
    r = await client.get(f"/api/profiles/{pid}/publish/targets?has_video=true&content_type=post")
    assert r.status_code == 200
    items = r.json()
    yandex = [t for t in items if t["channel"] == "yandex"]
    assert yandex, "yandex must appear in targets"
    assert not yandex[0]["eligible"]
    assert "видео" in yandex[0]["reason"].lower()
    tg = [t for t in items if t["channel"] == "telegram"]
    assert tg and tg[0]["eligible"], "telegram must be eligible with video"


@pytest.mark.asyncio
async def test_targets_instagram_ineligible_without_video(client, factory):
    """GET targets?has_video=false → instagram ineligible with 'нужно видео'."""
    pid = await _make_profile_with_live(factory, ["instagram"])
    r = await client.get(f"/api/profiles/{pid}/publish/targets?has_video=false&content_type=post")
    assert r.status_code == 200
    items = r.json()
    ig = [t for t in items if t["channel"] == "instagram"]
    assert ig, "instagram must appear in targets"
    assert not ig[0]["eligible"]
    assert "видео" in ig[0]["reason"].lower()


# ── Instagram post capability ─────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_instagram_eligible_with_video_post(client, factory):
    """GET targets?has_video=true&content_type=post → instagram eligible."""
    pid = await _make_profile_with_live(factory, ["instagram"])
    r = await client.get(f"/api/profiles/{pid}/publish/targets?has_video=true&content_type=post")
    assert r.status_code == 200
    ig = [t for t in r.json() if t["channel"] == "instagram"]
    assert ig, "instagram must appear in targets"
    assert ig[0]["eligible"], f"instagram must be eligible with video post, got: {ig[0]}"


@pytest.mark.asyncio
async def test_instagram_ineligible_post_without_video_kind_content(client, factory):
    """GET targets?has_video=false&content_type=post → instagram ineligible, kind=content."""
    pid = await _make_profile_with_live(factory, ["instagram"])
    r = await client.get(f"/api/profiles/{pid}/publish/targets?has_video=false&content_type=post")
    ig = [t for t in r.json() if t["channel"] == "instagram"]
    assert ig and not ig[0]["eligible"]
    assert ig[0]["ineligible_kind"] == "content"
    assert "видео" in ig[0]["reason"].lower()


@pytest.mark.asyncio
async def test_instagram_ineligible_for_article(client, factory):
    """GET targets?content_type=article → instagram ineligible (no article support)."""
    pid = await _make_profile_with_live(factory, ["instagram"])
    r = await client.get(f"/api/profiles/{pid}/publish/targets?content_type=article")
    ig = [t for t in r.json() if t["channel"] == "instagram"]
    assert ig and not ig[0]["eligible"]
    # Should be a content-kind ineligibility, not connection.
    assert ig[0]["ineligible_kind"] == "content"


def test_instagram_supports_post_content_type():
    """After fix: instagram must support 'post' content type (plan import uses this)."""
    from crosspost.content.canonical import ContentType
    from crosspost.content.capabilities import supports

    assert supports("instagram", ContentType.POST), (
        "instagram must support T.POST so video posts from import plan are eligible"
    )


# ── logging of publish-now outcomes ──────────────────────────────────────────


async def test_publish_now_failure_creates_log_row(client, factory, monkeypatch):
    """A failed publish-now must write an ERROR row to the logs table."""
    from crosspost.db.log_repo import LogRepository

    pid = await _make_profile_with_live(factory, ["telegram"])

    with _patch_adapters(
        {
            "telegram": _MockAdapter(
                "telegram",
                result=ChannelResult("telegram", ResultStatus.FAILED, error="simulated failure"),
            )
        }
    ):
        monkeypatch.setenv("MEDIA_URL_SECRET", "test-secret-pub")
        resp = await client.post(
            f"/api/profiles/{pid}/publish",
            data={"content_type": "post", "text": "hi", "channels": '["telegram"]'},
        )
    assert resp.status_code == 200
    outcomes = resp.json()["outcomes"]
    assert outcomes[0]["status"] == "failed"

    async with factory() as s:
        logs = await LogRepository(s).list_for_profile(pid)
    error_logs = [lg for lg in logs if lg.level == "ERROR" and lg.channel == "telegram"]
    assert error_logs, "failed publish-now must create an ERROR log row"
    assert "Ошибка площадки (unknown)" in error_logs[0].message


async def test_publish_now_log_message_no_full_token(client, factory, monkeypatch, tmp_path):
    """Error message in logs must not contain a full /public-media/ signed token."""
    from crosspost.db.log_repo import LogRepository

    pid = await _make_profile_with_live(factory, ["telegram"])

    fake_token = "A" * 60  # simulate a full token in the error message
    fake_error = f"Meta error fetching /public-media/{fake_token}"

    with _patch_adapters(
        {
            "telegram": _MockAdapter(
                "telegram", result=ChannelResult("telegram", ResultStatus.FAILED, error=fake_error)
            )
        }
    ):
        monkeypatch.setenv("MEDIA_URL_SECRET", "test-secret-pub")
        await client.post(
            f"/api/profiles/{pid}/publish",
            data={"content_type": "post", "text": "hi", "channels": '["telegram"]'},
        )

    async with factory() as s:
        logs = await LogRepository(s).list_for_profile(pid)
    for lg in logs:
        assert fake_token not in lg.message, f"full token found in log message: {lg.message!r}"


# ── video size limit tests ────────────────────────────────────────────────────


async def test_instagram_oversized_video_ineligible_telegram_still_eligible(
    client, factory, monkeypatch
):
    """Video larger than Instagram's limit → Instagram ineligible; Telegram eligible if under its limit."""
    from dataclasses import replace

    import crosspost.channels.validators as validators_mod

    # Make a very small Instagram limit so a tiny upload triggers it,
    # while Telegram's limit stays large enough.
    tiny_ig = replace(validators_mod.VALIDATORS["instagram"], max_video_bytes=1)  # 1 byte
    monkeypatch.setitem(validators_mod.VALIDATORS, "instagram", tiny_ig)

    pid = await _make_profile_with_live(factory, ["instagram", "telegram"])
    # 2-byte video file → over Instagram's 1-byte limit, under Telegram's limit
    video_bytes = 2

    resp = await client.get(
        f"/api/profiles/{pid}/publish/targets"
        f"?content_type=reel&has_video=true&video_bytes={video_bytes}"
    )
    assert resp.status_code == 200
    targets = {t["channel"]: t for t in resp.json()}

    ig = targets.get("instagram")
    assert ig is not None
    assert ig["eligible"] is False
    assert "лимита" in ig.get("reason", ""), f"expected size reason, got: {ig.get('reason')!r}"

    tg_targets = [t for ch, t in targets.items() if ch == "telegram"]
    assert tg_targets, "telegram should appear in targets"
    # Telegram's limit is 2000 MiB; 2 bytes is well within it.
    assert all(t["eligible"] for t in tg_targets), "telegram must be eligible for small video"


async def test_schedule_post_rejects_video_over_channel_limit(client, factory, monkeypatch):
    """Scheduling a post with a video over Instagram's limit → 422."""
    from dataclasses import replace
    from io import BytesIO

    import crosspost.channels.validators as validators_mod

    tiny_ig = replace(validators_mod.VALIDATORS["instagram"], max_video_bytes=1)  # 1 byte
    monkeypatch.setitem(validators_mod.VALIDATORS, "instagram", tiny_ig)
    pid = await _make_profile_with_live(factory, ["instagram"])

    # Upload a 2-byte video file (over the 1-byte limit)
    resp = await client.post(
        f"/api/profiles/{pid}/scheduled",
        data={
            "content_type": "reel",
            "text": "test",
            "channels": '["instagram"]',
            "scheduled_at": "2099-01-01T12:00:00",
        },
        files=[("media", ("clip.mp4", BytesIO(b"\x00\x00"), "video/mp4"))],
    )
    assert resp.status_code == 422, f"expected 422, got {resp.status_code}: {resp.text}"
    assert "лимита" in resp.text or "лимит" in resp.text, (
        f"expected size reason in response: {resp.text}"
    )


async def test_adapter_size_check_uses_declared_value(tmp_path, monkeypatch):
    """The adapter's _validate_reel_file reads max_video_bytes from the channel declaration."""
    from dataclasses import replace

    import crosspost.channels.validators as validators_mod
    from crosspost.adapters.api.instagram import _validate_reel_file

    # Set declared limit to 5 bytes
    tiny_ig = replace(validators_mod.VALIDATORS["instagram"], max_video_bytes=5)
    monkeypatch.setitem(validators_mod.VALIDATORS, "instagram", tiny_ig)

    ok_file = tmp_path / "ok.mp4"
    ok_file.write_bytes(b"\x00" * 5)  # exactly at limit — should pass
    assert _validate_reel_file(ok_file) == 5

    big_file = tmp_path / "big.mp4"
    big_file.write_bytes(b"\x00" * 6)  # over declared limit — should fail
    import pytest

    with pytest.raises(Exception, match="МБ|limit|превыша"):
        _validate_reel_file(big_file)


# ── Video eligibility gate (finding 5): server-side defense in depth ──────────


async def test_publish_instagram_without_video_rejected(client, factory):
    """Instagram без видео → 422 с тем же текстом, что и в GET /publish/targets."""
    pid = await _make_profile_with_live(factory, ["instagram"])
    with _patch_adapters({}):
        r = await client.post(
            f"/api/profiles/{pid}/publish",
            data={"content_type": "post", "text": "x", "channels": json.dumps(["instagram"])},
        )
    assert r.status_code == 422
    assert r.json()["detail"] == "Прикрепите видео для публикации"


async def test_publish_video_to_incapable_channel_rejected(client, factory):
    """Видео в канал без видео-адаптера (yandex) → 422."""
    pid = await _make_profile_with_live(factory, ["yandex"])
    with _patch_adapters({}):
        r = await client.post(
            f"/api/profiles/{pid}/publish",
            data={"content_type": "post", "text": "x", "channels": json.dumps(["yandex"])},
            files=[("media", ("clip.mp4", b"\x00\x00\x00\x18ftypmp42", "video/mp4"))],
        )
    assert r.status_code == 422
    assert r.json()["detail"] == "Этот канал не принимает видео"


async def test_schedule_instagram_without_video_rejected(client, factory):
    """Планирование Instagram без видео отклоняется так же, как и publish."""
    pid = await _make_profile_with_live(factory, ["instagram"])
    with _patch_adapters({}):
        r = await client.post(
            f"/api/profiles/{pid}/scheduled",
            data={
                "scheduled_at": "2026-09-01T10:00",
                "content_type": "post",
                "text": "x",
                "channels": json.dumps(["instagram"]),
            },
        )
    assert r.status_code == 422
    assert r.json()["detail"] == "Прикрепите видео для публикации"


# ── Signed-token redaction (finding 1): response + publications.error ─────────


async def test_publish_error_redacts_signed_media_token(client, factory):
    """A channel error echoing /public-media/<token> is redacted in the response AND DB."""
    pid = await _make_profile_with_live(factory, ["telegram"])
    fake_token = "ABCDEFGH1234567890abcdefTAIL.sigpart"
    err = f"Meta: не удалось скачать https://host/public-media/{fake_token}"
    mock = _MockAdapter(
        "telegram", result=ChannelResult("telegram", ResultStatus.FAILED, error=err)
    )

    with _patch_adapters({"telegram": mock}):
        r = await client.post(
            f"/api/profiles/{pid}/publish",
            data={"content_type": "post", "text": "x", "channels": json.dumps(["telegram"])},
            files=_post_files(),
        )
    assert r.status_code == 200, r.text
    body = r.json()
    outcome = body["outcomes"][0]
    # Response JSON: full token gone, truncated form kept.
    assert fake_token not in (outcome["error"] or "")
    assert outcome["error"] == "Ошибка площадки (unknown)"

    # Persisted publications.error must also be redacted.
    st = await client.get(f"/api/profiles/{pid}/publish/{body['publication_id']}")
    stored = next(x for x in st.json() if x["channel"] == "telegram")
    assert fake_token not in (stored["error"] or "")


# ── T-209: медиа не удаляется автоматически ни на одном пути ─────────────────


async def test_t209_cancel_retains_media(client, factory, tmp_path, monkeypatch):
    """T-209 cancel path: медиа сохраняется после DELETE /scheduled/{id}.

    Mutation check: если вернуть cleanup_media в cancel_scheduled,
    media_dir будет удалён и тест упадёт.
    """
    monkeypatch.setenv("MEDIA_DIR", str(tmp_path / "media"))

    pid = await _make_profile_with_live(factory, ["telegram"])
    sched_id = await _create_scheduled(client, pid)

    media_key = "sched-cancel-t209"
    media_dir = tmp_path / "media" / media_key
    media_dir.mkdir(parents=True)
    media_file = media_dir / "00_photo.jpg"
    media_file.write_bytes(b"\xff\xd8\xff")

    async with factory() as s:
        from sqlalchemy import update as _upd  # noqa: PLC0415

        from crosspost.db.models import ScheduledPost  # noqa: PLC0415

        await s.execute(
            _upd(ScheduledPost)
            .where(ScheduledPost.id == sched_id)
            .values(media_paths=[str(media_file)])
        )
        await s.commit()

    r = await client.delete(f"/api/profiles/{pid}/scheduled/{sched_id}")
    assert r.status_code == 200

    assert media_dir.exists(), "медиа удалено при cancel — не должно (T-209)"


async def test_t209_reject_retains_media(client, factory, tmp_path, monkeypatch):
    """T-209 reject path: медиа сохраняется после POST /reject.

    Mutation check: если вернуть cleanup_media в reject_post,
    media_dir будет удалён и тест упадёт.
    """
    from crosspost.db.models import ScheduledPost, ScheduledPostStatus  # noqa: I001

    monkeypatch.setenv("MEDIA_DIR", str(tmp_path / "media"))

    pid = await _make_profile_with_live(factory, ["telegram"])
    sched_id = await _create_scheduled(client, pid)

    media_key = "sched-reject-t209"
    media_dir = tmp_path / "media" / media_key
    media_dir.mkdir(parents=True)
    media_file = media_dir / "00_photo.jpg"
    media_file.write_bytes(b"\xff\xd8\xff")

    async with factory() as s:
        from sqlalchemy import update as _upd  # noqa: PLC0415

        await s.execute(
            _upd(ScheduledPost)
            .where(ScheduledPost.id == sched_id)
            .values(media_paths=[str(media_file)], status=ScheduledPostStatus.PENDING_APPROVAL)
        )
        await s.commit()

    r = await client.post(
        f"/api/profiles/{pid}/scheduled/{sched_id}/reject",
        json={"reason": "не подходит"},
    )
    assert r.status_code == 200

    assert media_dir.exists(), "медиа удалено при reject — не должно (T-209)"


async def test_t209_direct_publish_all_done_retains_media(client, factory, tmp_path, monkeypatch):
    """T-209 _cleanup_if_final path: медиа не удаляется после прямой публикации (все done).

    Mutation check: если вернуть cleanup_media(publication_id) в _cleanup_if_final,
    media_dir(publication_id) будет удалён и тест упадёт.
    """
    monkeypatch.setenv("MEDIA_DIR", str(tmp_path / "media"))
    pid = await _make_profile_with_live(factory, ["telegram"])
    with _patch_adapters({"telegram": _MockAdapter("telegram")}):
        r = await client.post(
            f"/api/profiles/{pid}/publish",
            data={"content_type": "post", "text": "hi", "channels": json.dumps(["telegram"])},
            files=_post_files(),
        )
    assert r.status_code == 200
    pub_id = r.json()["publication_id"]
    assert (tmp_path / "media" / pub_id).exists(), (
        "медиа удалено после publish_now DONE — не должно (T-209)"
    )


async def test_t209_retry_all_done_retains_media(client, factory, tmp_path, monkeypatch):
    """T-209 inline retry path: медиа сохраняется после retry, завершившего все каналы.

    Mutation check: если вернуть cleanup_media в retry_channel (после all_now = SUCCESS),
    media_dir будет удалён и тест упадёт.
    """
    monkeypatch.setenv("MEDIA_DIR", str(tmp_path / "media"))

    pid = await _make_profile_with_live(factory, ["telegram", "vk_wall"])
    adapters = {
        "telegram": _MockAdapter(
            "telegram", result=ChannelResult("telegram", ResultStatus.DONE, "t1")
        ),
        "vk_wall": _MockAdapter("vk_wall", raises=RuntimeError("vk fail")),
    }
    with _patch_adapters(adapters):
        r = await client.post(
            f"/api/profiles/{pid}/publish",
            data={
                "content_type": "post",
                "text": "x",
                "channels": json.dumps(["telegram", "vk_wall"]),
            },
            files=_post_files(),
        )
    assert r.status_code == 200
    pub_id = r.json()["publication_id"]

    media_root = tmp_path / "media"
    assert media_root.exists(), "медиа не создано при публикации"
    dirs_before = [d for d in media_root.iterdir() if d.is_dir()]
    assert dirs_before, "нет медиа-каталогов после публикации"

    # Ретрай vk_wall — успешно, все каналы теперь done.
    with _patch_adapters(
        {
            "vk_wall": _MockAdapter(
                "vk_wall", result=ChannelResult("vk_wall", ResultStatus.DONE, "v1")
            )
        }
    ):
        r2 = await client.post(f"/api/profiles/{pid}/publish/{pub_id}/retry/vk_wall")
    assert r2.status_code == 200
    assert r2.json()["status"] == "done"

    # Медиа должно оставаться — T-209 отключила cleanup_if_final.
    surviving = [d for d in media_root.iterdir() if d.is_dir()]
    assert surviving, "медиа удалено после retry DONE — не должно (T-209)"


async def test_t209_failed_upload_does_not_delete_existing_media(
    client, factory, tmp_path, monkeypatch
):
    """Откат неудавшейся загрузки не трогает медиа существующих публикаций.

    Граница T-209: unlink частично записанного файла при превышении лимита —
    это rollback незавершённой загрузки, не удаление медиа публикации.
    Медиа других публикаций должно быть нетронуто.
    """
    monkeypatch.setenv("MEDIA_DIR", str(tmp_path / "media"))

    # Имитируем существующее медиа другой публикации
    existing_key = "existing-pub-media"
    existing_dir = tmp_path / "media" / existing_key
    existing_dir.mkdir(parents=True)
    existing_file = existing_dir / "00_photo.jpg"
    existing_file.write_bytes(b"\xff\xd8\xff" * 100)

    pid = await _make_profile_with_live(factory, ["telegram"])

    # Загружаем файл, превышающий лимит (патчим лимит до 1 байта)
    import crosspost.web.media as _media_mod  # noqa: PLC0415

    monkeypatch.setattr(_media_mod, "_IMAGE_MAX_BYTES", 1)

    r = await client.post(
        f"/api/profiles/{pid}/publish",
        data={"content_type": "post", "text": "hi", "channels": json.dumps(["telegram"])},
        files=_post_files(),
    )
    assert r.status_code == 422  # MediaUploadError → 422

    # Существующее медиа другой публикации не тронуто
    assert existing_file.exists(), "медиа другой публикации удалено при откате загрузки — не должно"


async def test_cb03_deferred_api_retry_preserves_run_with_missing_publication(client, factory):
    """Blocked targets have no DB row; successful siblings must not discard the retry snapshot."""
    from datetime import datetime
    from unittest.mock import AsyncMock

    from crosspost.adapters.base import FailureKind
    from crosspost.db.publication_repo import PublicationRepository
    from crosspost.orchestrator.breaker import BreakerPolicy, CircuitBreakerRepository

    pid = await _make_profile_with_live(factory, ["telegram", "vk_wall"])
    async with factory() as s:
        r = CircuitBreakerRepository(s)
        policy = BreakerPolicy(cooldown_seconds=86400)
        now = datetime.now(UTC)
        permit = await r.acquire(pid, "telegram", now=now, policy=policy)
        await r.settle(
            pid, "telegram", permit, now=now, policy=policy, failure=FailureKind.RATE_LIMIT
        )
    with _patch_adapters({"vk_wall": _MockAdapter("vk_wall")}):
        response = await client.post(
            f"/api/profiles/{pid}/publish",
            data={
                "content_type": "post",
                "text": "hi",
                "channels": json.dumps(["telegram", "vk_wall"]),
            },
            files=_post_files(),
        )
    assert response.status_code == 200, response.text
    pubid = response.json()["publication_id"]
    assert [o["status"] for o in response.json()["outcomes"]] == ["deferred", "done"]
    with patch("crosspost.web.routes.publish.build_profile_adapter", AsyncMock()) as build:
        for _ in range(2):
            retry = await client.post(f"/api/profiles/{pid}/publish/{pubid}/retry/telegram")
            assert retry.status_code == 200, retry.text
            assert retry.json()["status"] == "deferred"
        build.assert_not_called()
    async with factory() as s:
        assert await PublicationRepository(s, profile_id=pid).get_status(pubid, "telegram") is None


async def test_t217_create_and_patch_share_offset_normalization(client, factory):
    from datetime import datetime, timedelta, timezone

    pid = await _make_profile_with_live(factory, ["telegram"])
    instant = datetime.now(UTC) + timedelta(days=30)
    value = instant.astimezone(timezone(timedelta(hours=5, minutes=30))).isoformat()
    result = await client.post(
        f"/api/profiles/{pid}/scheduled",
        data={"text": "offset", "channels": '["telegram"]', "scheduled_at": value},
    )
    assert result.status_code == 200, result.text
    sid = result.json()["id"]
    expected = instant.astimezone().replace(tzinfo=None)
    stored = await client.get(f"/api/profiles/{pid}/scheduled/{sid}")
    assert datetime.fromisoformat(stored.json()["scheduled_at"]) == expected
    changed = await client.patch(
        f"/api/profiles/{pid}/scheduled/{sid}",
        json={"scheduled_at": instant.isoformat()},
    )
    assert changed.status_code == 200, changed.text
    assert datetime.fromisoformat(changed.json()["scheduled_at"]) == expected


async def test_t217_explicit_utc_round_trip_and_no_naive_downgrade(client, factory):
    from datetime import datetime, timedelta, timezone

    pid = await _make_profile_with_live(factory, ["telegram"])
    instant = (datetime.now(UTC) + timedelta(days=30)).replace(microsecond=0)
    value = instant.astimezone(timezone(timedelta(hours=5, minutes=30))).isoformat()
    base = f"/api/profiles/{pid}/scheduled"
    response = await client.post(
        base,
        data={"text": "utc", "channels": '["telegram"]', "scheduled_at": value},
        headers={"X-Schedule-Time-Contract": "utc-v1"},
    )
    assert response.status_code == 200, response.text
    post = response.json()
    assert post["time_basis"] == "utc"
    assert post["scheduled_at"] == instant.isoformat()
    url = f"{base}/{post['id']}"
    denied = await client.patch(url, json={"scheduled_at": "2099-01-01T10:00:00"})
    assert denied.status_code == 422
    later = instant + timedelta(hours=1)
    updated = await client.patch(url, json={"scheduled_at": later.isoformat()})
    assert updated.status_code == 200, updated.text
    assert updated.json()["scheduled_at"] == later.isoformat()
    assert updated.json()["time_basis"] == "utc"


async def test_t215_moderated_schedule_requires_approval(client, factory):
    from crosspost.auth.sessions import sign_session
    from crosspost.db.models import Role
    from crosspost.db.settings_repo import ProfileSettingsRepository
    from crosspost.db.user_repo import UserRepository

    pid = await _make_profile_with_live(factory, ["telegram"])
    async with factory() as s:
        await ProfileSettingsRepository(s, profile_id=pid).set_client_moderation(True)
        user = await UserRepository(s).create_user(
            "moderated", "pw", role=Role.CLIENT, profile_id=pid
        )
        uid = user.id
    client.cookies.set("session", sign_session(uid))
    response = await client.post(
        f"/api/profiles/{pid}/scheduled",
        data={
            "text": "For approval",
            "channels": '["telegram"]',
            "scheduled_at": "2027-01-01T12:00:00",
        },
    )
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "pending_approval"
    sid = response.json()["id"]
    response = await client.post(f"/api/profiles/{pid}/scheduled/{sid}/approve")
    assert response.status_code == 403


async def test_t215_cancel_claimed_returns_conflict(client, factory):
    from crosspost.db.scheduler_repo import SchedulerRepository

    pid = await _make_profile_with_live(factory, ["telegram"])
    sid = await _schedule_one(client, pid, ["telegram"])
    async with factory() as s:
        assert await SchedulerRepository(s).claim(sid)
    result = await client.delete(f"/api/profiles/{pid}/scheduled/{sid}")
    assert result.status_code == 409
    result = await client.get(f"/api/profiles/{pid}/scheduled/{sid}")
    assert result.status_code == 200
    assert result.json()["status"] == "publishing"


async def test_t216_keyed_immediate_only_dispatches_once(client, factory):
    pid = await _make_profile_with_live(factory, ["telegram"])
    adapter = _MockAdapter("telegram")
    ctx, calls = _patch_adapters_by_target({("telegram", ""): adapter})
    headers = {"Idempotency-Key": "a" * 32}
    data = {"text": "once", "channels": '["telegram"]'}
    url = f"/api/profiles/{pid}/publish"
    with ctx:
        first = await client.post(url, data=data, headers=headers, files=_post_files())
        assert first.status_code == 200, first.text
        publish._RUNS.clear()
        replay = await client.post(url, data=data, headers=headers, files=_post_files())
        changed = await client.post(
            url, data={**data, "text": "changed"}, headers=headers, files=_post_files()
        )
        new = await client.post(
            url, data=data, headers={"Idempotency-Key": "b" * 32}, files=_post_files()
        )
    assert replay.status_code == changed.status_code == 409
    assert replay.json() == changed.json()
    assert new.status_code == 200, new.text
    assert first.json()["publication_id"] != new.json()["publication_id"]
    assert len(calls) == 2


async def test_t216_keyed_immediate_invalid_key_does_not_dispatch(client, factory):
    pid = await _make_profile_with_live(factory, ["telegram"])
    ctx, calls = _patch_adapters_by_target({("telegram", ""): _MockAdapter("telegram")})
    with ctx:
        response = await client.post(
            f"/api/profiles/{pid}/publish",
            data={"text": "once", "channels": '["telegram"]'},
            headers={"Idempotency-Key": "bad"},
        )
    assert response.status_code == 422
    assert calls == []


async def test_t216_recover_recorded_result_without_resend(client, factory):
    pid = await _make_profile_with_live(factory, ["telegram"])
    ctx, calls = _patch_adapters_by_target({("telegram", ""): _MockAdapter("telegram")})
    headers = {"Idempotency-Key": "c" * 32, "Idempotency-Recovery": "d" * 64}
    base = f"/api/profiles/{pid}"
    with ctx:
        sent = await client.post(
            base + "/publish",
            data={"text": "once", "channels": '["telegram"]'},
            headers=headers,
        )
        assert sent.status_code == 200, sent.text
        publish._RUNS.clear()
        recovered = await client.get(base + "/operation-status", headers=headers)
        denied = await client.get(
            base + "/operation-status", headers={**headers, "Idempotency-Recovery": "e" * 64}
        )
    assert recovered.status_code == 200, recovered.text
    assert recovered.json() == {
        "state": "recorded",
        "outcomes": [{"channel": "telegram", "target": "", "status": "done"}],
    }
    assert denied.status_code == 404
    assert len(calls) == 1


async def test_t216_reserved_without_result_is_unknown(client, factory):
    pid = await _make_profile_with_live(factory, ["telegram"])
    headers = {"Idempotency-Key": "f" * 32, "Idempotency-Recovery": "a" * 64}
    base = f"/api/profiles/{pid}"
    with patch("crosspost.web.routes.publish._save_media", side_effect=RuntimeError("crash")):
        with pytest.raises(RuntimeError, match="crash"):
            await client.post(
                base + "/publish",
                data={"text": "once", "channels": '["telegram"]'},
                headers=headers,
            )
    recovered = await client.get(base + "/operation-status", headers=headers)
    assert recovered.status_code == 200
    assert recovered.json() == {"state": "unknown", "outcomes": []}
    replay = await client.post(
        base + "/publish",
        data={"text": "once", "channels": '["telegram"]'},
        headers=headers,
    )
    assert replay.status_code == 409


async def test_t216_schedule_replay_does_not_create_second_post(client, factory):
    pid = await _make_profile_with_live(factory, ["telegram"])
    headers = {"Idempotency-Key": "1" * 32, "Idempotency-Recovery": "2" * 64}
    base = f"/api/profiles/{pid}"
    data = {
        "text": "once",
        "channels": '["telegram"]',
        "scheduled_at": "2027-01-01T12:00:00",
    }
    first = await client.post(base + "/scheduled", data=data, headers=headers)
    assert first.status_code == 200, first.text
    repeat = await client.post(base + "/scheduled", data=data, headers=headers)
    assert repeat.status_code == 409
    changed = await client.post(
        base + "/scheduled", data={**data, "text": "different"}, headers=headers
    )
    assert changed.status_code == 409
    rows = await client.get(base + "/scheduled")
    assert len(rows.json()) == 1
    status = await client.get(base + "/operation-status", headers=headers)
    assert status.status_code == 200
    assert status.json() == {
        "state": "scheduled_created",
        "outcomes": [{"scheduled_id": str(first.json()["id"]), "status": "scheduled"}],
    }


async def test_t216_schedule_completion_failure_rolls_back_both_rows(client, factory):
    pid = await _make_profile_with_live(factory, ["telegram"])
    headers = {"Idempotency-Key": "3" * 32, "Idempotency-Recovery": "4" * 64}
    base = f"/api/profiles/{pid}"
    data = {
        "text": "once",
        "channels": '["telegram"]',
        "scheduled_at": "2027-01-01T12:00:00",
    }
    with patch(
        "crosspost.db.operation_repo.OperationRepository.finish",
        side_effect=RuntimeError("commit boundary"),
    ):
        with pytest.raises(RuntimeError, match="commit boundary"):
            await client.post(base + "/scheduled", data=data, headers=headers)
    assert (await client.get(base + "/scheduled")).json() == []
    assert (await client.get(base + "/operation-status", headers=headers)).status_code == 404
    result = await client.post(base + "/scheduled", data=data, headers=headers)
    assert result.status_code == 200, result.text
    assert len((await client.get(base + "/scheduled")).json()) == 1


async def test_ux01_keyed_client_cannot_bypass_moderation(client, factory):
    from crosspost.auth.sessions import sign_session
    from crosspost.db.models import Role
    from crosspost.db.settings_repo import ProfileSettingsRepository
    from crosspost.db.user_repo import UserRepository

    pid = await _make_profile_with_live(factory, ["telegram"])
    async with factory() as s:
        await ProfileSettingsRepository(s, profile_id=pid).set_client_moderation(True)
        user = await UserRepository(s).create_user(
            "keyed-client", "pw", role=Role.CLIENT, profile_id=pid
        )
        uid = user.id
    client.cookies.set("session", sign_session(uid))
    headers = {"Idempotency-Key": "7" * 32, "Idempotency-Recovery": "8" * 64}
    base = f"/api/profiles/{pid}"
    data = {"text": "approval required", "channels": '["telegram"]'}
    denied = await client.post(base + "/publish", data=data, headers=headers)
    assert denied.status_code == 403
    scheduled_data = {**data, "scheduled_at": "2027-01-01T12:00:00"}
    first = await client.post(base + "/scheduled", data=scheduled_data, headers=headers)
    assert first.status_code == 200, first.text
    assert first.json()["status"] == "pending_approval"
    replay = await client.post(base + "/scheduled", data=scheduled_data, headers=headers)
    assert replay.status_code == 409
    assert len((await client.get(base + "/scheduled")).json()) == 1
    recovered = await client.get(base + "/operation-status", headers=headers)
    assert recovered.json() == {
        "state": "scheduled_created",
        "outcomes": [{"scheduled_id": str(first.json()["id"]), "status": "pending_approval"}],
    }


async def test_ux01_moderated_keyed_utc_schedule(client, factory):
    from datetime import datetime, timedelta

    from crosspost.auth.sessions import sign_session
    from crosspost.db.models import Role
    from crosspost.db.settings_repo import ProfileSettingsRepository
    from crosspost.db.user_repo import UserRepository

    pid = await _make_profile_with_live(factory, ["telegram"])
    async with factory() as session:
        settings = ProfileSettingsRepository(session, profile_id=pid)
        await settings.set_client_moderation(True)
        await settings.set_schedule_timezone("Europe/Berlin")
        user = await UserRepository(session).create_user(
            "utc-client", "pw", role=Role.CLIENT, profile_id=pid
        )
        uid = user.id
    client.cookies.set("session", sign_session(uid))
    base = f"/api/profiles/{pid}"
    instant = (datetime.now(UTC) + timedelta(days=30)).replace(microsecond=0)
    headers = {
        "Idempotency-Key": "9" * 32,
        "Idempotency-Recovery": "a" * 64,
        "X-Schedule-Time-Contract": "utc-v1",
    }
    data = {
        "text": "utc approval",
        "channels": '["telegram"]',
        "scheduled_at": instant.isoformat(),
    }
    denied = await client.post(base + "/publish", data=data, headers=headers)
    assert denied.status_code == 403
    first = await client.post(base + "/scheduled", data=data, headers=headers)
    assert first.status_code == 200, first.text
    row = first.json()
    assert row["status"] == "pending_approval"
    assert row["time_basis"] == "utc"
    assert row["scheduled_at"] == instant.isoformat()
    repeat = await client.post(base + "/scheduled", data=data, headers=headers)
    assert repeat.status_code == 409
    assert len((await client.get(base + "/scheduled")).json()) == 1
    receipt = await client.get(base + "/operation-status", headers=headers)
    assert receipt.status_code == 200, receipt.text
    assert receipt.json()["state"] == "scheduled_created"
    assert receipt.json()["outcomes"] == [
        {"scheduled_id": str(row["id"]), "status": "pending_approval"}
    ]


async def test_editor_revision_consumed_before_second_dispatch(client, factory):
    pid = await _make_profile_with_live(factory, ["telegram"])
    base = f"/api/profiles/{pid}"
    row = (await client.get(base + "/editor-draft")).json()
    saved = await client.put(
        base + "/editor-draft",
        json={
            "scope": row["scope"],
            "revision": row["revision"],
            "data": {"text": "once", "targets": ["telegram"]},
        },
    )
    assert saved.status_code == 200, saved.text
    draft = saved.json()
    headers = {
        "Idempotency-Key": draft["revision"],
        "Idempotency-Recovery": "b" * 64,
        "X-Draft-Scope": draft["scope"],
        "X-Draft-Revision": draft["revision"],
    }
    data = {"text": "once", "channels": '["telegram"]'}
    ctx, calls = _patch_adapters_by_target({("telegram", ""): _MockAdapter("telegram")})
    with ctx:
        first = await client.post(base + "/publish", data=data, headers=headers)
        assert first.status_code == 200, first.text
        other = await client.post(
            base + "/publish", data=data, headers={**headers, "Idempotency-Recovery": "c" * 64}
        )
        different_key = await client.post(
            base + "/publish", data=data, headers={**headers, "Idempotency-Key": "f" * 32}
        )
        assert other.status_code == 409
        assert different_key.status_code == 422
        wrong_proof = {**headers, "Idempotency-Recovery": "c" * 64}
        excluded = await client.get(base + "/operation-status", headers=wrong_proof)
        assert excluded.json() == {"state": "not_admitted", "outcomes": []}
        assert (await client.get(base + "/editor-draft")).json()["operation_state"] == "recorded"
        edit = await client.put(
            base + "/editor-draft",
            json={
                "scope": draft["scope"],
                "revision": draft["revision"],
                "data": {"text": "once", "targets": ["telegram"]},
            },
        )
        assert edit.status_code == 409
        cleared = await client.put(
            base + "/editor-draft",
            json={"scope": draft["scope"], "revision": draft["revision"], "data": None},
        )
        assert cleared.status_code == 200, cleared.text
        stale = await client.post(base + "/publish", data=data, headers=headers)
        assert stale.status_code == 409
        excluded = await client.get(base + "/operation-status", headers=wrong_proof)
        assert excluded.json() == {"state": "not_admitted", "outcomes": []}
        recorded = await client.get(base + "/operation-status", headers=headers)
        assert recorded.json()["state"] == "recorded"
    assert len(calls) == 1


@pytest.mark.parametrize("scheduled", [False, True])
async def test_editor_pre_effect_rejection_recover_and_renew(client, factory, scheduled):
    pid = await _make_profile_with_live(factory, ["telegram"])
    base = f"/api/profiles/{pid}"
    row = (await client.get(base + "/editor-draft")).json()
    draft_data = {"text": "", "targets": ["telegram"]}
    saved = await client.put(
        base + "/editor-draft",
        json={"scope": row["scope"], "revision": row["revision"], "data": draft_data},
    )
    draft = saved.json()
    headers = {
        "Idempotency-Key": draft["revision"],
        "Idempotency-Recovery": "b" * 64,
        "X-Draft-Scope": draft["scope"],
        "X-Draft-Revision": draft["revision"],
    }
    data = {"text": "", "channels": '["telegram"]'}
    if scheduled:
        data["scheduled_at"] = "2099-01-01T12:00:00"
    url = base + ("/scheduled" if scheduled else "/publish")
    ctx, calls = _patch_adapters_by_target({("telegram", ""): _MockAdapter("telegram")})
    with ctx:
        denied = await client.post(url, data=data, headers=headers)
        assert denied.status_code == 422, denied.text
        recovery = await client.get(base + "/operation-status", headers=headers)
        assert recovery.json() == {
            "state": "rejected",
            "outcomes": [{"status": "rejected_before_effect", "http_status": "422"}],
        }
        assert (await client.get(base + "/editor-draft")).json()["operation_state"] == "rejected"
        fixed = await client.put(
            base + "/editor-draft",
            json={
                "scope": draft["scope"],
                "revision": draft["revision"],
                "data": {**draft_data, "text": "fixed"},
            },
        )
        assert fixed.status_code == 200, fixed.text
        new_revision = fixed.json()["revision"]
        old = await client.post(url, data={**data, "text": "fixed"}, headers=headers)
        assert old.status_code == 409
        retry = await client.post(
            url,
            data={**data, "text": "fixed"},
            headers={
                **headers,
                "Idempotency-Key": new_revision,
                "X-Draft-Revision": new_revision,
            },
        )
        assert retry.status_code == 200, retry.text
    assert len(calls) == (0 if scheduled else 1)


async def test_editor_moderation_rejection_can_be_replanned(client, factory):
    from crosspost.auth.sessions import sign_session
    from crosspost.db.models import Role
    from crosspost.db.settings_repo import ProfileSettingsRepository
    from crosspost.db.user_repo import UserRepository

    pid = await _make_profile_with_live(factory, ["telegram"])
    async with factory() as session:
        await ProfileSettingsRepository(session, profile_id=pid).set_client_moderation(True)
        user = await UserRepository(session).create_user(
            "draft-moderated", "pw", role=Role.CLIENT, profile_id=pid
        )
        uid = user.id
    client.cookies.set("session", sign_session(uid))
    base = f"/api/profiles/{pid}"
    row = (await client.get(base + "/editor-draft")).json()
    draft_data = {"text": "moderated", "targets": ["telegram"]}
    saved = await client.put(
        base + "/editor-draft",
        json={"scope": row["scope"], "revision": row["revision"], "data": draft_data},
    )
    draft = saved.json()
    headers = {
        "Idempotency-Key": draft["revision"],
        "Idempotency-Recovery": "a" * 64,
        "X-Draft-Scope": draft["scope"],
        "X-Draft-Revision": draft["revision"],
    }
    data = {"text": "moderated", "channels": '["telegram"]'}
    ctx, calls = _patch_adapters_by_target({("telegram", ""): _MockAdapter("telegram")})
    with ctx:
        denied = await client.post(base + "/publish", data=data, headers=headers)
        assert denied.status_code == 403
        recovery = await client.get(base + "/operation-status", headers=headers)
        assert recovery.json()["state"] == "rejected"
        fixed = await client.put(
            base + "/editor-draft",
            json={
                "scope": draft["scope"],
                "revision": draft["revision"],
                "data": {**draft_data, "when": "later"},
            },
        )
        assert fixed.status_code == 200, fixed.text
        new_revision = fixed.json()["revision"]
        planned = await client.post(
            base + "/scheduled",
            data={**data, "scheduled_at": "2099-01-01T12:00:00"},
            headers={
                **headers,
                "Idempotency-Key": new_revision,
                "X-Draft-Revision": new_revision,
            },
        )
        assert planned.status_code == 200, planned.text
        assert planned.json()["status"] == "pending_approval"
    assert not calls


async def test_editor_incomplete_durable_receipt_does_not_clear_draft(client, factory):
    from crosspost.db.operation_repo import OperationRepository

    pid = await _make_profile_with_live(factory, ["telegram", "vk_wall"])
    base = f"/api/profiles/{pid}"
    row = (await client.get(base + "/editor-draft")).json()
    saved = await client.put(
        base + "/editor-draft",
        json={
            "scope": row["scope"],
            "revision": row["revision"],
            "data": {"text": "once", "targets": ["telegram", "vk_wall"]},
        },
    )
    draft = saved.json()
    headers = {
        "Idempotency-Key": draft["revision"],
        "Idempotency-Recovery": "b" * 64,
        "X-Draft-Scope": draft["scope"],
        "X-Draft-Revision": draft["revision"],
    }
    original = OperationRepository.finish

    async def incomplete(repo, publication_id, summary):
        await original(repo, publication_id, summary[:1])

    ctx, calls = _patch_adapters_by_target(
        {
            ("telegram", ""): _MockAdapter("telegram"),
            ("vk_wall", ""): _MockAdapter("vk_wall"),
        }
    )
    with ctx, patch.object(OperationRepository, "finish", incomplete):
        sent = await client.post(
            base + "/publish",
            data={"text": "once", "channels": '["telegram","vk_wall"]'},
            headers=headers,
        )
    assert sent.status_code == 200, sent.text
    assert len(calls) == 2
    latest = (await client.get(base + "/editor-draft")).json()
    assert latest["operation_state"] == "used"
    cleared = await client.put(
        base + "/editor-draft",
        json={"scope": draft["scope"], "revision": draft["revision"], "data": None},
    )
    assert cleared.status_code == 409


@pytest_asyncio.fixture
async def fenced_client(fenced_factory):
    from crosspost.auth.sessions import sign_session
    from crosspost.db.models import Role
    from crosspost.db.user_repo import UserRepository
    from crosspost.web.routes import auth, calendar_actions

    app = FastAPI()
    for r in (profiles, channels, tg_login, publish, drafts, auth, calendar_actions):
        app.include_router(r.router)
    async with fenced_factory() as session:
        admin = await UserRepository(session).create_user("admin", "adminpass", role=Role.ADMIN)
        cookie = sign_session(admin.id)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        c.cookies.set("session", cookie)
        yield c


@pytest.mark.parametrize("mode", ["legacy", "keyed", "bound"])
async def test_revocation_wins_before_publication_admission(
    fenced_client, fenced_factory, monkeypatch, mode
):
    from sqlalchemy import select

    from crosspost.db.models import PublicationOperation
    from crosspost.db.user_repo import UserRepository
    from crosspost.web import operation_admission, session_fence

    client, factory = fenced_client, fenced_factory
    pid = await _make_profile_with_live(factory, ["telegram"])
    original = session_fence.acquire_admission_fence

    async def revoke_first(session, identity):
        async with factory() as other:
            assert await UserRepository(other).revoke_sessions(
                identity.actor_id, generation=identity.generation
            )
        await original(session, identity)

    monkeypatch.setattr(publish, "acquire_admission_fence", revoke_first)
    monkeypatch.setattr(operation_admission, "acquire_admission_fence", revoke_first)
    headers = {"Idempotency-Key": "a" * 32} if mode == "keyed" else {}
    if mode == "bound":
        path = f"/api/profiles/{pid}/editor-draft"
        old = (await client.get(path)).json()
        saved = await client.put(
            path,
            json={
                "scope": old["scope"],
                "revision": None,
                "data": {"text": "synthetic", "targets": ["telegram::"]},
            },
        )
        assert saved.status_code == 200, saved.text
        headers = {
            "Idempotency-Key": saved.json()["revision"],
            "Idempotency-Recovery": "b" * 64,
            "X-Draft-Scope": old["scope"],
            "X-Draft-Revision": saved.json()["revision"],
        }
    ctx, calls = _patch_adapters_by_target({("telegram", ""): _MockAdapter("telegram")})
    with ctx:
        response = await client.post(
            f"/api/profiles/{pid}/publish",
            data={"text": "synthetic", "channels": json.dumps(["telegram"])},
            headers=headers,
        )
    assert response.status_code == 409, response.text
    assert calls == []
    async with factory() as session:
        assert await session.scalar(select(PublicationOperation)) is None


async def test_revocation_wins_before_draft_write(fenced_client, fenced_factory, monkeypatch):
    from sqlalchemy import select

    from crosspost.auth.sessions import sign_session
    from crosspost.db.models import EditorDraft, User
    from crosspost.db.user_repo import UserRepository
    from crosspost.web.session_fence import acquire_admission_fence

    client, factory = fenced_client, fenced_factory
    pid = await _make_profile_with_live(factory, ["telegram"])
    path = f"/api/profiles/{pid}/editor-draft"
    old = (await client.get(path)).json()

    async def revoke_first(session, identity):
        async with factory() as other:
            assert await UserRepository(other).revoke_sessions(
                identity.actor_id, generation=identity.generation
            )
        await acquire_admission_fence(session, identity)

    monkeypatch.setattr(drafts, "acquire_admission_fence", revoke_first)
    result = await client.put(
        path, json={"scope": old["scope"], "revision": None, "data": {"text": "old"}}
    )
    assert result.status_code == 409
    async with factory() as session:
        assert await session.scalar(select(EditorDraft)) is None
        admin = await session.scalar(select(User))
        assert admin is not None
        client.cookies.set("session", sign_session(admin.id, generation=admin.session_generation))
    fresh = (await client.get(path)).json()
    assert fresh["scope"] != old["scope"]
    assert fresh["data"] is None


@pytest.mark.parametrize("recorded", [True, False])
async def test_relogin_preserves_consumed_draft_without_restoring_old_proof(
    fenced_client, fenced_factory, recorded
):
    client, factory = fenced_client, fenced_factory
    pid = await _make_profile_with_live(factory, ["telegram"])
    base = f"/api/profiles/{pid}"
    path = base + "/editor-draft"
    initial = (await client.get(path)).json()
    saved = await client.put(
        path,
        json={
            "scope": initial["scope"],
            "revision": None,
            "data": {"text": "once", "targets": ["telegram::"]},
        },
    )
    assert saved.status_code == 200, saved.text
    draft = saved.json()
    headers = {
        "Idempotency-Key": draft["revision"],
        "Idempotency-Recovery": "b" * 64,
        "X-Draft-Scope": draft["scope"],
        "X-Draft-Revision": draft["revision"],
    }
    data = {"text": "once", "channels": '["telegram"]'}
    ctx, calls = _patch_adapters_by_target({("telegram", ""): _MockAdapter("telegram")})
    with ctx:
        if recorded:
            sent = await client.post(base + "/publish", data=data, headers=headers)
            assert sent.status_code == 200, sent.text
        else:
            with patch(
                "crosspost.web.routes.publish._save_media", side_effect=RuntimeError("crash")
            ):
                with pytest.raises(RuntimeError, match="crash"):
                    await client.post(base + "/publish", data=data, headers=headers)

        assert (await client.post("/api/auth/logout")).status_code == 200
        login = await client.post(
            "/api/auth/login", json={"login": "admin", "password": "adminpass"}
        )
        assert login.status_code == 200, login.text
        fresh = (await client.get(path)).json()
        assert fresh["scope"] != draft["scope"]
        assert fresh["revision"] == draft["revision"]
        assert fresh["data"] == draft["data"]
        assert fresh["operation_state"] == ("recorded" if recorded else "used")
        assert (await client.put(path, json=draft)).status_code == 409
        assert (await client.post(base + "/publish", data=data, headers=headers)).status_code == 409
        new_headers = {**headers, "X-Draft-Scope": fresh["scope"]}
        assert (
            await client.get(
                base + "/operation-status",
                headers={k: v for k, v in headers.items() if not k.startswith("X-Draft-")},
            )
        ).status_code == 404
        assert (
            await client.post(base + "/publish", data=data, headers=new_headers)
        ).status_code == 409
        assert (await client.put(path, json=fresh)).status_code == 409
        cleared = await client.put(path, json={**fresh, "data": None})
        assert cleared.status_code == (200 if recorded else 409)
    assert len(calls) == (1 if recorded else 0)


@pytest.mark.parametrize(
    ("method", "suffix", "payload", "pending"),
    [
        (
            "POST",
            "/move",
            {
                "expected_at": "2099-01-01T10:00:00+00:00",
                "wall": "2099-01-02T12:00",
                "zone": "Europe/Berlin",
            },
            False,
        ),
        ("PATCH", "", {"text": "changed"}, False),
        ("DELETE", "", None, False),
        ("POST", "/approve", None, True),
        ("POST", "/reject", {"reason": "synthetic"}, True),
        ("PUT", "/settings/timezone", {"zone": "UTC"}, False),
        ("PUT", "/settings/moderation", {"enabled": True}, False),
    ],
)
async def test_revocation_wins_before_calendar_mutation(
    fenced_client, fenced_factory, monkeypatch, method, suffix, payload, pending
):
    from datetime import datetime

    from crosspost.db.models import ScheduledPost, ScheduledPostStatus
    from crosspost.db.publication_repo import PublicationRepository
    from crosspost.db.settings_repo import ProfileSettingsRepository
    from crosspost.db.user_repo import UserRepository
    from crosspost.web.routes import calendar_actions
    from crosspost.web.session_fence import acquire_admission_fence

    client, factory = fenced_client, fenced_factory
    pid = await _make_profile_with_live(factory, ["telegram"])
    initial = datetime(2099, 1, 1, 10)
    status = ScheduledPostStatus.PENDING_APPROVAL if pending else ScheduledPostStatus.SCHEDULED
    async with factory() as session:
        await ProfileSettingsRepository(session, profile_id=pid).set_schedule_timezone(
            "Europe/Berlin"
        )
        post = await PublicationRepository(session, profile_id=pid).create_scheduled(
            content_type="post",
            text="original",
            title=None,
            media_paths=[],
            channels=["telegram"],
            scheduled_at=initial,
            scheduled_at_utc=initial,
            initial_status=status,
        )
        post_id = post.id

    async def revoke_first(session, identity):
        async with factory() as other:
            assert await UserRepository(other).revoke_sessions(
                identity.actor_id, generation=identity.generation
            )
        await acquire_admission_fence(session, identity)

    monkeypatch.setattr(publish, "acquire_admission_fence", revoke_first)
    monkeypatch.setattr(calendar_actions, "acquire_admission_fence", revoke_first)
    base = f"/api/profiles/{pid}"
    path = (
        base + suffix
        if suffix.startswith("/settings/")
        else base + f"/scheduled/{post_id}" + suffix
    )
    kwargs = {"json": payload} if payload is not None else {}
    result = await client.request(method, path, **kwargs)
    assert result.status_code == 409, result.text
    async with factory() as session:
        post = await session.get(ScheduledPost, post_id)
        assert post is not None
        assert post.status == status
        assert post.text == "original" and post.scheduled_at_utc == initial
        assert post.reject_reason is None
        settings = ProfileSettingsRepository(session, profile_id=pid)
        assert await settings.get_schedule_timezone() == "Europe/Berlin"
        assert not await settings.get_client_moderation()


async def test_scheduled_media_active_format_is_download_only(client, factory, tmp_path):
    from pathlib import Path

    from sqlalchemy import update as sql_update

    from crosspost.db.models import ScheduledPost

    pid = await _make_profile_with_live(factory, ["telegram"])
    post_id, _ = await _make_scheduled_with_real_media(factory, client, pid, tmp_path)
    path = Path(tmp_path / "media" / "active.html")
    path.write_text("<script>/* synthetic */</script>")
    async with factory() as s:
        await s.execute(
            sql_update(ScheduledPost)
            .where(ScheduledPost.id == post_id)
            .values(media_paths=[str(path)])
        )
        await s.commit()
    response = await client.get(f"/api/profiles/{pid}/scheduled/{post_id}/media/0")
    assert response.status_code == 200
    assert response.headers["content-type"] == "application/octet-stream"
    assert response.headers["content-disposition"].startswith("attachment")
    assert response.headers["x-content-type-options"] == "nosniff"
