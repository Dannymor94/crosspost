"""Роут массового импорта контент-плана. Трек A, часть 1.

Эндпоинты (под profile_id — изоляция):
  POST .../import/preview — stateless: таблица + имена файлов → отчёт (без БД)
  POST .../import/commit  — таблица + картинки + правило + каналы → ScheduledPost

Ошибки уровня строки НЕ прерывают импорт — возвращаются явно в problems.
Ошибки уровня таблицы (нет колонки, битый формат) → 422.
Правило необязательно, если все строки таблицы имеют явную дату.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
from datetime import UTC, datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from pydantic import BaseModel

from crosspost.channels.validators import VALIDATORS
from crosspost.content.canonical import ContentType
from crosspost.content.capabilities import supports
from crosspost.db.models import ConnectionState
from crosspost.db.operation_repo import OperationConflict, OperationRepository
from crosspost.db.profile_repo import ProfileRepository
from crosspost.db.publication_repo import PublicationRepository
from crosspost.db.settings_repo import ProfileSettingsRepository
from crosspost.db.target_repo import ChannelTargetRepository
from crosspost.db.vault import get_vault
from crosspost.orchestrator.publish_service import selections_from_stored
from crosspost.orchestrator.task import new_publication_id
from crosspost.scheduler.import_plan import (
    TABLE_MAX_BYTES,
    ImportReport,
    PlanImportError,
    ResolvedRow,
    RowProblem,
    analyze_headers,
    build_plan,
    parse_rule,
    parse_table,
    peek_headers,
)
from crosspost.scheduler.media_sources import MediaSourceError, fetch_media
from crosspost.scheduler.remote_table import RemoteTableError, fetch_sheet_csv
from crosspost.scheduler.schedule_time import wall_candidates
from crosspost.web import media as media_store
from crosspost.web.auth_guard import production_mode
from crosspost.web.deps import CurrentUser, SessionDep, require_profile_access
from crosspost.web.moderation import require_unmoderated_action
from crosspost.web.operation_admission import immediate_fingerprint, operation_conflict
from crosspost.web.session_fence import acquire_admission_fence, admission_identity
from crosspost.web.source_gate import (
    check_content_sources,
    external_sources_allowed,
    require_external_sources,
)

logger = logging.getLogger(__name__)
router = APIRouter(tags=["import"], dependencies=[Depends(require_profile_access)])


# ── Схемы ─────────────────────────────────────────────────────────────────────


class ResolvedOut(BaseModel):
    row_number: int
    file: str
    text: str
    scheduled_at: str  # ISO-8601
    source: str  # "rule" | "explicit"
    has_article: bool = False  # строка несёт article_text → превью покажет бейдж «+ статья»
    media_source: str = ""  # откуда картинка: upload|folder|http|yadisk|""


class ProblemOut(BaseModel):
    row_number: int
    file: str
    reason: str


class PreviewOut(BaseModel):
    resolved: list[ResolvedOut]
    problems: list[ProblemOut]
    warnings: list[ProblemOut]  # файл не найден → пост выйдет без фото
    unmatched_files: list[str]
    resolved_count: int
    problem_count: int
    schedule_zone: str | None = None
    # Фолбэк распознавания колонок: если обязательная колонка не угадана,
    # превью НЕ падает — просит сопоставить руками (маппинг колонка→поле).
    needs_mapping: bool = False
    headers: list[str] = []  # заголовки таблицы для ручного маппинга
    detected: dict[str, str] = {}  # logical → распознанный заголовок
    missing: list[str] = []  # обязательные логические поля без колонки


class CommitOut(BaseModel):
    created: int
    problems: list[ProblemOut]
    warnings: list[ProblemOut]  # посты без фото (файл не был загружен)
    skipped_count: int  # число строк, не попавших в БД


class SettingsOut(BaseModel):
    media_folder: str = ""  # папка-источник картинок (вариант «имя файла»)
    column_mapping: dict[str, str] = {}  # сохранённый маппинг колонка→поле


class SettingsIn(BaseModel):
    media_folder: str | None = None
    column_mapping: dict[str, str] | None = None


# ── Helpers ───────────────────────────────────────────────────────────────────


def _parse_rule_or_422(
    start_date: str | None,
    times_csv: str | None,
    *,
    interval: str = "daily",
    interval_n: int = 1,
    weekdays_csv: str | None = None,
):
    """None, если оба поля пусты (допустимо при all-explicit таблице)."""
    if not start_date and not times_csv:
        return None
    weekdays: tuple[int, ...] = ()
    if weekdays_csv:
        try:
            weekdays = tuple(int(p) for p in weekdays_csv.split(",") if p.strip())
        except ValueError as exc:
            raise HTTPException(status_code=422, detail="Дни недели: список чисел 0…6.") from exc
    try:
        return parse_rule(
            start_date or "",
            times_csv or "",
            interval=interval or "daily",
            interval_n=interval_n,
            weekdays=weekdays,
        )
    except PlanImportError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


def _parse_table_or_422(data: bytes, filename: str, *, mapping: dict[str, str] | None = None):
    try:
        return parse_table(data, filename, mapping=mapping)
    except PlanImportError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


async def _load_table_bytes(table: UploadFile | None, sheet_url: str | None) -> tuple[bytes, str]:
    """Источник таблицы: загруженный файл ИЛИ ссылка на Google Таблицу.

    Возвращает (bytes, filename). Ровно один источник должен быть задан.
    Ссылку не логируем (может содержать приватный id таблицы).
    """
    has_file = table is not None and (table.filename or "")
    has_link = bool((sheet_url or "").strip())
    if has_file and has_link:
        raise HTTPException(
            status_code=422, detail="Выберите один источник: файл ИЛИ ссылку на таблицу."
        )
    if has_link:
        require_external_sources()
        try:
            data = await fetch_sheet_csv(sheet_url.strip())  # type: ignore[union-attr]
        except RemoteTableError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return data, "plan.csv"
    if has_file and table is not None:
        data = await table.read(TABLE_MAX_BYTES + 1)
        if len(data) > TABLE_MAX_BYTES:
            raise HTTPException(413, "Размер таблицы превышает 5 МиБ.")
        return data, table.filename or "plan.csv"
    raise HTTPException(status_code=422, detail="Приложите таблицу или дайте ссылку на неё.")


def _parse_mapping(column_mapping: str | None) -> dict[str, str]:
    """JSON-поле column_mapping → {logical: заголовок}. Пусто/битое → {}."""
    if not column_mapping:
        return {}
    try:
        parsed = json.loads(column_mapping)
    except (ValueError, TypeError) as exc:
        raise HTTPException(
            status_code=422, detail="column_mapping: ожидается JSON-объект"
        ) from exc
    if not isinstance(parsed, dict):
        raise HTTPException(status_code=422, detail="column_mapping: ожидается JSON-объект")
    return {str(k): str(v) for k, v in parsed.items() if v}


def _needs_mapping_preview(headers: list[str], detected_idx: dict[str, int], missing: list[str]):
    """Ответ превью, когда обязательная колонка не распознана — просим маппинг руками."""
    detected_names = {
        logical: headers[idx] for logical, idx in detected_idx.items() if idx < len(headers)
    }
    return PreviewOut(
        resolved=[],
        problems=[],
        warnings=[],
        unmatched_files=[],
        resolved_count=0,
        problem_count=0,
        needs_mapping=True,
        headers=headers,
        detected=detected_names,
        missing=missing,
    )


def _to_preview(report: ImportReport, zone: ZoneInfo | None = None) -> PreviewOut:
    return PreviewOut(
        resolved=[
            ResolvedOut(
                row_number=r.row_number,
                file=r.file,
                text=r.text,
                scheduled_at=r.scheduled_at.isoformat(),
                source=r.source,
                has_article=bool(r.article_text),
                media_source=r.media_source,
            )
            for r in report.resolved
        ],
        problems=[
            ProblemOut(row_number=p.row_number, file=p.file, reason=p.reason)
            for p in report.problems
        ],
        warnings=[
            ProblemOut(row_number=w.row_number, file=w.file, reason=w.reason)
            for w in report.warnings
        ],
        unmatched_files=report.unmatched_files,
        resolved_count=report.matched_count,
        problem_count=len(report.problems),
        schedule_zone=zone.key if zone is not None else None,
    )


async def _import_zone(
    settings: ProfileSettingsRepository, requested: str | None
) -> ZoneInfo | None:
    """Legacy requests remain compatible; explicit imports pin a configured zone."""
    if requested is None:
        return None
    configured = await settings.get_schedule_timezone()
    if configured is None or requested != configured:
        raise HTTPException(status_code=409, detail="Часовой пояс изменился или не настроен")
    try:
        return ZoneInfo(configured)
    except (ValueError, ZoneInfoNotFoundError) as exc:
        raise HTTPException(status_code=422, detail="Некорректный часовой пояс IANA") from exc


def _resolve_import_times(report: ImportReport, zone: ZoneInfo, now: datetime) -> None:
    """Resolve before any media writes; invalid rows never enter the schedule."""
    valid = []
    for row in report.resolved:
        try:
            candidates = wall_candidates(row.scheduled_at, zone)
        except (ValueError, OverflowError):
            candidates = ()
        if len(candidates) != 1:
            reason = "Неоднозначное или несуществующее местное время"
        elif candidates[0] <= now:
            reason = "Время публикации уже прошло"
        else:
            row.scheduled_at = candidates[0]
            valid.append(row)
            continue
        report.problems.append(RowProblem(row.row_number, row.file, reason))
    report.resolved = sorted(valid, key=lambda row: row.scheduled_at)


def _basename_lower(name: str) -> str:
    return re.split(r"[\\/]", (name or "").strip())[-1].lower()


async def _validate_channels(
    profile_repo: ProfileRepository,
    profile_id: int,
    channel_list: list,
    content_type: str,
    *,
    session,
    seed_legacy: bool = True,
) -> None:
    """Проверка выбора на уровне ЦЕЛИ (мультицели): канал enabled/live/поддерживает,
    а для needs_target — выбранная цель существует (или, для legacy-выбора без
    target_id, заведена хотя бы одна цель; список лениво сидится из старой одиночной).
    """
    try:
        ctype = ContentType(content_type)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=f"Неизвестный тип: {content_type}") from exc
    try:
        selections = selections_from_stored(channel_list)
    except (TypeError, KeyError) as exc:
        raise HTTPException(status_code=422, detail="channels: некорректный элемент") from exc
    conns = {c.channel: c.state for c in await profile_repo.get_connections(profile_id)}
    trepo = ChannelTargetRepository(session, vault=get_vault(), profile_id=profile_id)
    for sel in selections:
        ch = sel.channel
        v = VALIDATORS.get(ch)
        if v is None or not v.enabled:
            raise HTTPException(status_code=422, detail=f"Канал '{ch}' недоступен")
        if not supports(ch, ctype):
            raise HTTPException(status_code=422, detail=f"'{ch}' не поддерживает {ctype.value}")
        if conns.get(ch) != ConnectionState.LIVE:
            raise HTTPException(
                status_code=422, detail=f"'{ch}' не подключён — переподключите в настройках"
            )
        if not v.needs_target:
            continue
        if sel.target_id:
            try:
                target = await trepo.get_target(int(sel.target_id))
            except (ValueError, TypeError):
                target = None
            if target is None or target.channel != ch:
                raise HTTPException(status_code=422, detail=f"'{ch}': выбранная цель не найдена")
        elif not await trepo.list_targets(ch, seed_legacy=seed_legacy):
            raise HTTPException(
                status_code=422,
                detail=f"'{ch}': укажите «{v.target_label.lower()}» в настройках",
            )


# ── Endpoints ─────────────────────────────────────────────────────────────────


@router.post("/api/profiles/{profile_id}/import/preview", response_model=PreviewOut)
async def import_preview(
    profile_id: int,
    session: SessionDep,
    user: CurrentUser,
    table: UploadFile | None = File(None),  # noqa: B008
    sheet_url: str | None = Form(None),  # альтернатива файлу: ссылка на Google Таблицу
    filenames: str = Form(...),  # JSON list[str] — имена будущих картинок
    start_date: str | None = Form(None),
    times_csv: str | None = Form(None),
    interval: str = Form("daily"),  # daily | every_n_days | weekly | monthly
    interval_n: int = Form(1),  # шаг для every_n_days
    weekdays_csv: str | None = Form(None),  # для weekly: '0,2,4' (пн,ср,пт)
    column_mapping: str | None = Form(None),  # JSON {logical: заголовок} — ручной маппинг
    schedule_zone: str | None = Form(None),
) -> PreviewOut:
    """Stateless превью: таблица + имена картинок → отчёт связывания без записи в БД.

    Источник таблицы — загруженный файл ИЛИ ссылка на Google Таблицу (sheet_url).
    Если обязательная колонка не распознана — НЕ падаем: возвращаем needs_mapping
    с заголовками для ручного сопоставления. Присланный column_mapping применяется
    и сохраняется для профиля (в следующий раз применится автоматически).
    Возвращает: resolved (что связалось + время), problems, unmatched_files.
    """
    try:
        file_list: list[str] = json.loads(filenames)
    except (ValueError, TypeError) as exc:
        raise HTTPException(
            status_code=422, detail="filenames: ожидается JSON-массив строк"
        ) from exc
    if not isinstance(file_list, list):
        raise HTTPException(status_code=422, detail="filenames: ожидается JSON-массив строк")

    explicit_mapping = _parse_mapping(column_mapping)
    identity = await admission_identity(session, user, profile_id) if explicit_mapping else None
    data, filename = await _load_table_bytes(table, sheet_url)

    settings = ProfileSettingsRepository(session, profile_id=profile_id)
    zone = await _import_zone(settings, schedule_zone)
    mapping = explicit_mapping or await settings.get_column_mapping()

    # Распознавание колонок с фолбэком — без падения.
    try:
        headers = peek_headers(data, filename)
    except PlanImportError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    detected_idx, missing = analyze_headers(headers, mapping=mapping)
    if missing:
        return _needs_mapping_preview(headers, detected_idx, missing)

    rows = _parse_table_or_422(data, filename, mapping=mapping)
    rule = _parse_rule_or_422(
        start_date,
        times_csv,
        interval=interval,
        interval_n=interval_n,
        weekdays_csv=weekdays_csv,
    )
    folder = await settings.get_media_folder() if external_sources_allowed() else ""
    report = build_plan(rows, file_list, rule, folder_configured=bool(folder))
    if zone is not None:
        _resolve_import_times(report, zone, datetime.now(UTC))

    # The preview writes only a valid explicit mapping, fenced against revocation.
    if identity is not None:
        await session.rollback()
        await acquire_admission_fence(session, identity)
        await settings.set_column_mapping(explicit_mapping)
    return _to_preview(report, zone)


def bulk_import_allowed() -> bool:
    # Production still denies external sources and requires the protected local path.
    production_mode()
    return True


def require_bulk_import() -> None:
    if not bulk_import_allowed():
        raise HTTPException(503, "Массовое планирование отключено. Используйте редактор поста.")


@router.post(
    "/api/profiles/{profile_id}/import/commit",
    response_model=CommitOut,
    dependencies=[Depends(require_bulk_import)],
)
async def import_commit(
    profile_id: int,
    session: SessionDep,
    user: CurrentUser,
    table: UploadFile | None = File(None),  # noqa: B008
    sheet_url: str | None = Form(None),  # альтернатива файлу: ссылка на Google Таблицу
    media: list[UploadFile] = File(default=[]),  # noqa: B008
    channels: str = Form(...),
    content_type: str = Form("post"),
    start_date: str | None = Form(None),
    times_csv: str | None = Form(None),
    interval: str = Form("daily"),  # daily | every_n_days | weekly | monthly
    interval_n: int = Form(1),  # шаг для every_n_days
    weekdays_csv: str | None = Form(None),  # для weekly: '0,2,4' (пн,ср,пт)
    column_mapping: str | None = Form(None),  # JSON {logical: заголовок} — ручной маппинг
    schedule_zone: str | None = Form(None),
) -> CommitOut:
    """Создать ScheduledPost на каждую строку плана (без исполнения).

    Каждая строка получает отдельный медиа-каталог sched-<uuid>.
    Строки с проблемами (файл не загружен, нет даты) пропускаются — остальные создаются.
    Каналы валидируются один раз до начала импорта (live + поддержка content_type).
    """
    try:
        # Вербатим-снимок выбора: старый list[str] ИЛИ новый list[{channel,target_id}].
        channel_list: list = json.loads(channels)
    except (ValueError, TypeError) as exc:
        raise HTTPException(status_code=422, detail="channels: ожидается JSON-массив") from exc
    if not isinstance(channel_list, list) or not channel_list:
        raise HTTPException(status_code=422, detail="Выберите хотя бы один канал")

    profile_repo = ProfileRepository(session, vault=get_vault())
    pub_repo = PublicationRepository(session, profile_id=profile_id)

    identity = await admission_identity(session, user, profile_id)
    protected = production_mode()
    if protected and schedule_zone is None:
        raise HTTPException(422, "Для импорта укажите часовой пояс профиля")

    await require_unmoderated_action(user, session, profile_id)
    await _validate_channels(
        profile_repo,
        profile_id,
        channel_list,
        content_type,
        session=session,
        seed_legacy=not protected,
    )

    data, filename = await _load_table_bytes(table, sheet_url)
    settings = ProfileSettingsRepository(session, profile_id=profile_id)
    zone = await _import_zone(settings, schedule_zone)
    explicit_mapping = _parse_mapping(column_mapping)
    mapping = explicit_mapping or await settings.get_column_mapping()
    rows = _parse_table_or_422(data, filename, mapping=mapping)
    # Индекс загруженных файлов: lower(basename) → UploadFile
    real_media = [f for f in (media or []) if getattr(f, "filename", None)]
    available_names = [f.filename for f in real_media if f.filename]  # имена для build_plan
    if protected and len(real_media) > 200:
        raise HTTPException(413, "За один импорт можно загрузить не более 200 файлов.")
    media_by_basename: dict[str, UploadFile] = {}
    for f in real_media:
        media_by_basename.setdefault(_basename_lower(f.filename or ""), f)

    rule = _parse_rule_or_422(
        start_date,
        times_csv,
        interval=interval,
        interval_n=interval_n,
        weekdays_csv=weekdays_csv,
    )
    folder = await settings.get_media_folder() if external_sources_allowed() else ""
    report = build_plan(rows, available_names, rule, folder_configured=bool(folder))
    if zone is not None:
        _resolve_import_times(report, zone, datetime.now(UTC))

    if not external_sources_allowed():
        for row in report.resolved:
            if row.media_source not in ("", "upload"):
                require_external_sources()
            check_content_sources(
                "", row.article_text or (row.text if content_type == "article" else "")
            )
    if protected:
        # Count actual copies, not unique uploads: the same file may appear in many rows.
        staged_bytes = 0
        for row in report.resolved:
            if row.media_source == "upload":
                upload = media_by_basename.get(_basename_lower(row.file))
                if upload is not None:
                    if upload.size is None or upload.size < 0:
                        raise HTTPException(422, "Не удалось определить размер файла.")
                    staged_bytes += upload.size
                    if staged_bytes > 512 * 1024 * 1024:
                        raise HTTPException(413, "Объём медиа одного импорта превышает 512 МиБ.")

    # The protected key depends on exact submitted data and profile incarnation,
    # not a browser session or mutable stored defaults. Re-login cannot re-admit it.
    operation_key = None
    fingerprint = None
    operation_repo = OperationRepository(session, actor_id=user.id, profile_id=profile_id)
    if protected:
        fingerprint = await immediate_fingerprint(
            {
                "table_sha256": hashlib.sha256(data).hexdigest(),
                "table_name": filename,
                "channels": channel_list,
                "content_type": content_type,
                "start_date": start_date,
                "times_csv": times_csv,
                "interval": interval,
                "interval_n": interval_n,
                "weekdays_csv": weekdays_csv,
                "column_mapping": explicit_mapping,
                "schedule_zone": schedule_zone,
            },
            real_media,
            kind="bulk_import",
        )
        material = (
            f"bulk-import-v1:{profile_id}:{identity.profile_created_at.isoformat()}:{fingerprint}"
        )
        operation_key = hashlib.sha256(material.encode()).hexdigest()[:32]
        if await operation_repo.exists(operation_key):
            raise operation_conflict()

    problems: list[RowProblem] = list(report.problems)
    commit_warnings: list[RowProblem] = list(report.warnings)
    prepared: list[tuple[ResolvedRow, list[str]]] = []

    for rrow in report.resolved:
        saved_paths: list[str] = []
        if rrow.file:
            key = f"sched-{new_publication_id()}"
            if rrow.media_source == "upload":
                upload = media_by_basename.get(_basename_lower(rrow.file))
                if upload is None:
                    commit_warnings.append(
                        RowProblem(
                            rrow.row_number,
                            rrow.file,
                            "картинка не загружена — пост выйдет без фото",
                        )
                    )
                else:
                    await upload.seek(0)
                    try:
                        saved_paths = await media_store.save_uploads([upload], key)
                    except media_store.MediaUploadError as exc:
                        raise HTTPException(422, str(exc)) from exc
            elif rrow.media_source:
                # Внешний источник (папка/http/Яндекс.Диск) — скачиваем/читаем сейчас.
                try:
                    fetched = await fetch_media(rrow.file, folder=folder)
                    saved_paths = media_store.save_binaries([(fetched.filename, fetched.data)], key)
                except MediaSourceError as exc:
                    commit_warnings.append(
                        RowProblem(rrow.row_number, rrow.file, f"не удалось получить файл: {exc}")
                    )

        # Video eligibility gate (тот же хелпер и тексты, что у publish):
        # пропускаем строку, если хотя бы один выбранный канал не примет медиа
        # (или требует видео, а его нет).
        from crosspost.content.capabilities import video_ineligible_reason  # noqa: PLC0415
        from crosspost.content.media_kind import MediaKind, detect_media_kind  # noqa: PLC0415

        has_video = False
        file_size = 0
        if saved_paths:
            from pathlib import Path  # noqa: PLC0415

            has_video = detect_media_kind(saved_paths[0]) == MediaKind.VIDEO
            try:
                file_size = Path(saved_paths[0]).stat().st_size
            except OSError:
                file_size = 0
        _skip = False
        for sel in selections_from_stored(channel_list):
            v_def = VALIDATORS.get(sel.channel)
            if v_def is None:
                continue
            reason = video_ineligible_reason(
                sel.channel, v_def.max_video_bytes, has_video=has_video, video_bytes=file_size
            )
            if reason:
                commit_warnings.append(
                    RowProblem(
                        rrow.row_number,
                        rrow.file,
                        f"{sel.channel}: {reason} — строка пропущена",
                    )
                )
                _skip = True
                break
        if _skip:
            continue

        prepared.append((rrow, saved_paths))

    # File preparation is outside the writer transaction. The database batch,
    # mapping and durable operation receipt commit together or roll back together.
    await session.rollback()
    await acquire_admission_fence(session, identity)
    await require_unmoderated_action(user, session, profile_id)
    await _validate_channels(
        profile_repo,
        profile_id,
        channel_list,
        content_type,
        session=session,
        seed_legacy=False,
    )
    if await _import_zone(settings, schedule_zone) != zone:
        raise HTTPException(409, "Часовой пояс изменился")
    if not explicit_mapping and await settings.get_column_mapping() != mapping:
        raise HTTPException(409, "Сопоставление колонок изменилось. Повторите предпросмотр.")
    reservation = None
    if operation_key is not None:
        assert fingerprint is not None
        try:
            reservation = await operation_repo.reserve(
                operation_key, kind="bulk_import", fingerprint=fingerprint, commit=False
            )
        except OperationConflict as exc:
            raise operation_conflict() from exc
        if not reservation.acquired:
            await session.rollback()
            raise operation_conflict()
    if explicit_mapping:
        await settings.set_column_mapping(explicit_mapping, commit=False)
    created = 0
    for rrow, saved_paths in prepared:
        if zone is not None and rrow.scheduled_at <= datetime.now(UTC):
            problems.append(RowProblem(rrow.row_number, rrow.file, "Время публикации уже прошло"))
            continue
        utc_time = rrow.scheduled_at.replace(tzinfo=None) if zone is not None else None
        wall = (
            rrow.scheduled_at.astimezone().replace(tzinfo=None)
            if zone is not None
            else rrow.scheduled_at
        )
        await pub_repo.create_scheduled(
            content_type=content_type,
            text=rrow.text,
            title=None,
            media_paths=saved_paths,
            channels=channel_list,
            scheduled_at=wall,
            scheduled_at_utc=utc_time,
            article_text=rrow.article_text or None,
            commit=False,
        )
        created += 1

    result = CommitOut(
        created=created,
        problems=[
            ProblemOut(row_number=p.row_number, file=p.file, reason=p.reason) for p in problems
        ],
        warnings=[
            ProblemOut(row_number=w.row_number, file=w.file, reason=w.reason)
            for w in commit_warnings
        ],
        skipped_count=len(problems),
    )
    if reservation is not None:
        await operation_repo.finish(
            reservation.publication_id, [{"status": "bulk_scheduled", "created": str(created)}]
        )
    else:
        await session.commit()
    return result


@router.get("/api/profiles/{profile_id}/import/settings", response_model=SettingsOut)
async def get_import_settings(profile_id: int, session: SessionDep) -> SettingsOut:
    """Настройки импорта профиля: папка-источник картинок + сохранённый маппинг колонок."""
    settings = ProfileSettingsRepository(session, profile_id=profile_id)
    return SettingsOut(
        media_folder=await settings.get_media_folder() if external_sources_allowed() else "",
        column_mapping=await settings.get_column_mapping(),
    )


@router.put("/api/profiles/{profile_id}/import/settings", response_model=SettingsOut)
async def put_import_settings(
    profile_id: int, session: SessionDep, user: CurrentUser, body: SettingsIn
) -> SettingsOut:
    """Сохранить настройки импорта атомарно, с проверкой текущего сеанса."""
    identity = await admission_identity(session, user, profile_id)
    if body.media_folder is not None and body.media_folder.strip():
        require_external_sources()
    await session.rollback()
    await acquire_admission_fence(session, identity)
    settings = ProfileSettingsRepository(session, profile_id=profile_id)
    if body.media_folder is not None:
        await settings.set_media_folder(body.media_folder.strip(), commit=False)
    if body.column_mapping is not None:
        await settings.set_column_mapping(body.column_mapping, commit=False)
    await session.commit()
    return SettingsOut(
        media_folder=await settings.get_media_folder() if external_sources_allowed() else "",
        column_mapping=await settings.get_column_mapping(),
    )
