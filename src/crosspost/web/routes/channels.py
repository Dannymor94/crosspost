"""Channels router. Epic 4."""

from __future__ import annotations

import json
import logging
from typing import Annotated

import httpx
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, model_validator

from crosspost.channels.connection_validator import is_expires_soon, validate_connection
from crosspost.channels.guide import target_value_field
from crosspost.channels.validators import VALIDATORS, ValidatorResult, normalize_target
from crosspost.db.models import ConnectionState, CredentialKind, Role, User
from crosspost.db.target_repo import ChannelTargetRepository
from crosspost.db.vault import get_vault
from crosspost.web.auth_guard import production_mode
from crosspost.web.deps import CurrentUser, RepoDep, SessionDep, require_profile_access
from crosspost.web.live_gate import require_operator_connections
from crosspost.web.private_routes import PrivateRoute
from crosspost.web.session_fence import acquire_admission_fence, admission_identity

logger = logging.getLogger(__name__)
router = APIRouter(tags=["channels"], route_class=PrivateRoute)

# Гейт изоляции для profile-scoped роутов (client — только свой profile_id → иначе 403).
# Реестр каналов и поля формы (/api/channels/*) — НЕ per-profile, остаются открытыми
# для любого вошедшего (метаданные каналов, без данных клиента).
_PROFILE_GUARD = [Depends(require_profile_access)]


async def _legacy_connection_operator(
    actor: Annotated[User, Depends(require_profile_access)],
) -> None:
    if production_mode() and actor.role != Role.ADMIN:
        raise HTTPException(403, "Обратитесь к администратору или используйте клиентский мастер")


_OPERATOR_GUARD = [Depends(_legacy_connection_operator), Depends(require_operator_connections)]

# ── Channel field definitions (for frontend dynamic forms) ────────────────────

# Поля шага 1 интерактивного входа Telegram (сам вход — через /telegram/login/*).
CHANNEL_FIELDS: dict[str, list[dict]] = {
    "telegram": [
        {
            "name": "api_id",
            "label": "api_id",
            "hint": "my.telegram.org → API development tools → App api_id",
            "link": "https://my.telegram.org/apps",
            "secret": False,
        },
        {
            "name": "api_hash",
            "label": "api_hash",
            "hint": "my.telegram.org → API development tools → App api_hash",
            "link": "https://my.telegram.org/apps",
            "secret": True,
        },
        {
            "name": "target_channel",
            "label": "Канал назначения",
            "hint": "@username канала, куда публикуем (вы должны быть админом)",
            "link": "",
            "secret": False,
        },
    ],
    "vk": [
        {
            "name": "token",
            "label": "Токен VK",
            "hint": "Настройки → Безопасность → Токены доступа",
            "link": "",
            "secret": True,
        }
    ],
    "telegraph": [
        {
            "name": "token",
            "label": "Токен Telegraph",
            "hint": "Технический токен доступа — если его нет, напишите мне, создам",
            "link": "",
            "secret": True,
        }
    ],
}

# Maps channel → (field_name_in_fields_dict → CredentialKind).
# Только для НЕинтерактивных API-каналов (/connect). Telegram сюда не входит —
# у него многошаговый вход через /telegram/login/*.
_FIELD_TO_CREDENTIAL: dict[str, dict[str, CredentialKind]] = {
    "vk": {"token": CredentialKind.API_TOKEN},
    "telegraph": {"token": CredentialKind.API_TOKEN},
}

# Instagram хранит учётку как один JSON-блоб из нескольких полей.
# Поля: ig_user_id + access_token → собираем в {"ig_user_id":…, "access_token":…}.
_BLOB_CHANNELS: dict[str, tuple[str, ...]] = {
    "instagram": ("ig_user_id", "access_token"),
}


# ── Schemas ───────────────────────────────────────────────────────────────────


class GuideBlockOut(BaseModel):
    label: str
    steps: list[str]
    link: str = ""
    link_label: str = ""
    field: str = ""


class StepHintOut(BaseModel):
    key: str
    text: str


class ErrorHintOut(BaseModel):
    symptom: str
    check: str


class WizardFieldOut(BaseModel):
    name: str
    label: str
    placeholder: str = ""
    secret: bool = False
    hint: str = ""
    pattern: str = ""
    invalid_message: str = ""
    normalize: str = "trim"
    paste: bool = True
    required: bool = True


class WizardStepOut(BaseModel):
    key: str
    kind: str
    title: str
    body: str = ""
    landmark: str = ""
    link: str = ""
    link_label: str = ""
    fields: list[WizardFieldOut] = []
    optional: bool = False
    resend_label: str = ""
    alt_step: str = ""
    alt_label: str = ""


class ChannelGuideOut(BaseModel):
    intro: str = ""
    blocks: list[GuideBlockOut] = []
    step_hints: list[StepHintOut] = []
    browser_note: str = ""
    errors: list[ErrorHintOut] = []
    steps: list[WizardStepOut] = []


def _wizard_field_out(f) -> WizardFieldOut:
    return WizardFieldOut(
        name=f.name,
        label=f.label,
        placeholder=f.placeholder,
        secret=f.secret,
        hint=f.hint,
        pattern=f.pattern,
        invalid_message=f.invalid_message,
        normalize=f.normalize,
        paste=f.paste,
        required=f.required,
    )


def _target_field_out(guide) -> WizardFieldOut | None:
    """Декларация поля-значения цели (из мастера) → сериализуемый вид или None."""
    f = target_value_field(guide)
    return _wizard_field_out(f) if f is not None else None


def _guide_out(guide) -> ChannelGuideOut | None:
    """Декларация инструкции (dataclass) → сериализуемый вид для UI."""
    if guide is None:
        return None
    return ChannelGuideOut(
        intro=guide.intro,
        blocks=[
            GuideBlockOut(
                label=b.label,
                steps=list(b.steps),
                link=b.link,
                link_label=b.link_label,
                field=b.field,
            )
            for b in guide.blocks
        ],
        step_hints=[StepHintOut(key=s.key, text=s.text) for s in guide.step_hints],
        browser_note=guide.browser_note,
        errors=[ErrorHintOut(symptom=e.symptom, check=e.check) for e in guide.errors],
        steps=[
            WizardStepOut(
                key=s.key,
                kind=s.kind,
                title=s.title,
                body=s.body,
                landmark=s.landmark,
                link=s.link,
                link_label=s.link_label,
                optional=s.optional,
                resend_label=s.resend_label,
                alt_step=s.alt_step,
                alt_label=s.alt_label,
                fields=[
                    WizardFieldOut(
                        name=f.name,
                        label=f.label,
                        placeholder=f.placeholder,
                        secret=f.secret,
                        hint=f.hint,
                        pattern=f.pattern,
                        invalid_message=f.invalid_message,
                        normalize=f.normalize,
                        paste=f.paste,
                        required=f.required,
                    )
                    for f in s.fields
                ],
            )
            for s in guide.steps
        ],
    )


class ChannelStatusOut(BaseModel):
    channel: str
    title: str
    kind: str
    state: str
    has_credential: bool
    interactive: bool
    needs_target: bool = False
    target_label: str = ""
    target_hint: str = ""
    target: str = ""  # текущая per-profile цель (не секрет — адрес группы/орг)
    target_field: WizardFieldOut | None = None  # декларация поля цели (для формы мультицелей)
    guide: ChannelGuideOut | None = None  # инструкция подключения (из декларации)
    expires_soon: bool = False  # True → токен истекает менее чем через 7 дней (оценка)
    expires_at: str = ""  # оценочная дата истечения (ISO, YYYY-MM-DD); "" — неизвестна


class TargetBody(BaseModel):
    target: str


class ChannelTargetOut(BaseModel):
    """Одна цель канала (мультицели). value — нормализованное значение (не секрет)."""

    id: int
    name: str
    value: str
    topic_id: int | None = None
    topic_title: str | None = None


class TargetCreateBody(BaseModel):
    name: str
    value: str
    topic_id: int | None = None

    @model_validator(mode="before")
    @classmethod
    def _no_peer_access_hash(cls, data: dict) -> dict:
        if isinstance(data, dict) and "peer_access_hash" in data:
            raise ValueError("peer_access_hash is set by discovery only")
        return data


class TargetPatchBody(BaseModel):
    name: str | None = None
    value: str | None = None
    topic_id: int | None = None

    @model_validator(mode="before")
    @classmethod
    def _no_peer_access_hash(cls, data: dict) -> dict:
        if isinstance(data, dict) and "peer_access_hash" in data:
            raise ValueError("peer_access_hash is set by discovery only")
        return data


class ChannelRegistryItem(BaseModel):
    channel: str
    title: str
    kind: str
    credential_kind: str
    interactive: bool


class ChannelFieldDef(BaseModel):
    name: str
    label: str
    hint: str
    secret: bool
    link: str = ""


class ConnectBody(BaseModel):
    fields: dict[str, str]


class TelegraphCreateBody(BaseModel):
    short_name: str
    author_name: str
    author_url: str = ""


class TelegraphCreateOut(BaseModel):
    author_name: str
    author_url: str


class ValidationResult(BaseModel):
    state: str
    message: str
    field_errors: dict[str, str] = {}


# ── Registry endpoint ─────────────────────────────────────────────────────────


@router.get("/api/channels/registry", response_model=list[ChannelRegistryItem])
async def get_registry() -> list[ChannelRegistryItem]:
    return [
        ChannelRegistryItem(
            channel=ch,
            title=v.title or ch,
            kind=v.kind,
            credential_kind=str(v.credential_kind),
            interactive=v.interactive,
        )
        for ch, v in VALIDATORS.items()
        if v.enabled
    ]


@router.get("/api/channels/{channel}/fields", response_model=list[ChannelFieldDef])
async def get_channel_fields(channel: str) -> list[ChannelFieldDef]:
    if channel not in VALIDATORS:
        raise HTTPException(status_code=404, detail=f"Channel '{channel}' not in registry")
    fields = CHANNEL_FIELDS.get(channel, [])
    return [ChannelFieldDef(**f) for f in fields]


@router.get("/api/channels/{channel}/guide", response_model=ChannelGuideOut)
async def get_channel_guide(channel: str) -> ChannelGuideOut:
    """Инструкция подключения канала (из декларации). 404 — канал/инструкции нет."""
    v = VALIDATORS.get(channel)
    if v is None:
        raise HTTPException(status_code=404, detail=f"Channel '{channel}' not in registry")
    out = _guide_out(v.guide)
    if out is None:
        raise HTTPException(status_code=404, detail=f"No guide for channel '{channel}'")
    return out


# ── Profile-scoped channel endpoints ─────────────────────────────────────────


@router.get(
    "/api/profiles/{profile_id}/channels",
    response_model=list[ChannelStatusOut],
    dependencies=_PROFILE_GUARD,
)
async def list_channel_statuses(profile_id: int, repo: RepoDep) -> list[ChannelStatusOut]:
    profile = await repo.get_profile(profile_id)
    if profile is None:
        raise HTTPException(status_code=404, detail="Profile not found")

    connections = await repo.get_connections(profile_id)
    conn_map = {c.channel: c for c in connections}

    result = []
    for ch, v in VALIDATORS.items():
        if not v.enabled:
            continue
        conn = conn_map.get(ch)
        state_str = str(conn.state) if conn is not None else "not_connected"

        expires_soon = False
        expires_at = ""
        exp = conn.expires_at if conn is not None else None
        if exp is not None:
            expires_soon = is_expires_soon(exp)
            expires_at = exp.date().isoformat()  # оценочная дата (не точная)

        cred = await repo.get_credential(profile_id, ch, v.credential_kind)
        has_cred = cred is not None

        target = ""
        if v.needs_target:
            raw_target = await repo.get_credential(profile_id, ch, CredentialKind.TARGET) or ""
            target = normalize_target(ch, raw_target)  # показываем чистое значение

        result.append(
            ChannelStatusOut(
                channel=ch,
                title=v.title or ch,
                kind=v.kind,
                state=state_str,
                has_credential=has_cred,
                interactive=v.interactive,
                needs_target=v.needs_target,
                target_label=v.target_label,
                target_hint=v.target_hint,
                target=target,
                target_field=_target_field_out(v.guide),
                guide=_guide_out(v.guide),
                expires_soon=expires_soon,
                expires_at=expires_at,
            )
        )
    return result


@router.get(
    "/api/profiles/{profile_id}/channels/{channel}/target",
    response_model=TargetBody,
    dependencies=_PROFILE_GUARD,
)
async def get_target(profile_id: int, channel: str, repo: RepoDep) -> TargetBody:
    if channel not in VALIDATORS:
        raise HTTPException(status_code=404, detail=f"Channel '{channel}' not in registry")
    target = await repo.get_credential(profile_id, channel, CredentialKind.TARGET)
    return TargetBody(target=normalize_target(channel, target or ""))


@router.put(
    "/api/profiles/{profile_id}/channels/{channel}/target",
    response_model=TargetBody,
    dependencies=_PROFILE_GUARD,
)
async def set_target(
    profile_id: int, channel: str, body: TargetBody, repo: RepoDep, user: CurrentUser
) -> TargetBody:
    """Сохранить per-profile цель постинга (группа/организация). Изоляция клиентов."""
    identity = await admission_identity(repo.session, user, profile_id)
    v = VALIDATORS.get(channel)
    if v is None or not v.needs_target:
        raise HTTPException(status_code=400, detail="Канал не требует цели постинга")
    raw = body.target.strip()
    if not raw:
        raise HTTPException(status_code=422, detail="Укажите цель (группу/организацию)")
    # Нормализуем: из полного URL/адреса вытягиваем чистое значение (screen_name/id).
    try:
        target = v.target_normalizer(raw) if v.target_normalizer else raw
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    await repo.session.rollback()
    await acquire_admission_fence(repo.session, identity)
    await repo.set_credential(profile_id, channel, CredentialKind.TARGET, target)
    return TargetBody(target=target)


# ── Мультицели канала (список именованных целей) ──────────────────────────────


def _require_target_channel(channel: str):
    """Валидатор канала, поддерживающего цели. 404 — нет канала, 400 — канал без целей."""
    v = VALIDATORS.get(channel)
    if v is None:
        raise HTTPException(status_code=404, detail=f"Channel '{channel}' not in registry")
    if not v.needs_target:
        raise HTTPException(status_code=400, detail="Канал не имеет целей публикации")
    return v


def _normalize_target_value(v, raw: str) -> str:
    """Сырой ввод → чистое значение цели через нормализатор канала. 422 при ошибке."""
    raw = raw.strip()
    if not raw:
        raise HTTPException(status_code=422, detail="Укажите значение цели")
    try:
        return v.target_normalizer(raw) if v.target_normalizer else raw
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


def _target_repo(session, profile_id: int) -> ChannelTargetRepository:
    return ChannelTargetRepository(session, vault=get_vault(), profile_id=profile_id)


def _target_out(trepo: ChannelTargetRepository, channel: str, target) -> ChannelTargetOut:
    """Сериализовать цель, показывая значение нормализованным (как get_target)."""
    return ChannelTargetOut(
        id=target.id,
        name=target.name,
        value=normalize_target(channel, trepo.decrypt_value(target)),
        topic_id=target.topic_id,
        topic_title=getattr(target, "topic_title", None),
    )


def _coerce_topic_id(topic_id: int | None) -> int | None:
    """Normalize topic_id: General topic (1) → None."""
    if topic_id is None or topic_id == 1:
        return None
    return topic_id


def _validate_topic_id(channel: str, topic_id: int | None) -> None:
    if topic_id is not None and channel != "telegram":
        raise HTTPException(
            status_code=422, detail="topic_id поддерживается только для канала telegram"
        )


@router.get(
    "/api/profiles/{profile_id}/channels/{channel}/targets",
    response_model=list[ChannelTargetOut],
    dependencies=_PROFILE_GUARD,
)
async def list_targets(
    profile_id: int, channel: str, session: SessionDep
) -> list[ChannelTargetOut]:
    """Список целей канала. Пустой список лениво засевается из legacy-одиночной цели."""
    _require_target_channel(channel)
    trepo = _target_repo(session, profile_id)
    return [_target_out(trepo, channel, t) for t in await trepo.list_targets(channel)]


@router.post(
    "/api/profiles/{profile_id}/channels/{channel}/targets",
    response_model=ChannelTargetOut,
    dependencies=_PROFILE_GUARD,
)
async def create_target(
    profile_id: int, channel: str, body: TargetCreateBody, session: SessionDep, user: CurrentUser
) -> ChannelTargetOut:
    identity = await admission_identity(session, user, profile_id)
    v = _require_target_channel(channel)
    name = body.name.strip()
    if not name:
        raise HTTPException(status_code=422, detail="Укажите название цели")
    _validate_topic_id(channel, body.topic_id)
    value = _normalize_target_value(v, body.value)
    await session.rollback()
    await acquire_admission_fence(session, identity)
    trepo = _target_repo(session, profile_id)
    target = await trepo.add_target(channel, name, value, topic_id=_coerce_topic_id(body.topic_id))
    return _target_out(trepo, channel, target)


@router.patch(
    "/api/profiles/{profile_id}/channels/{channel}/targets/{target_id}",
    response_model=ChannelTargetOut,
    dependencies=_PROFILE_GUARD,
)
async def patch_target(
    profile_id: int,
    channel: str,
    target_id: int,
    body: TargetPatchBody,
    session: SessionDep,
    user: CurrentUser,
) -> ChannelTargetOut:
    """Атомарное изменение цели с проверкой профиля, канала и сессии."""
    identity = await admission_identity(session, user, profile_id)
    v = _require_target_channel(channel)
    _validate_topic_id(channel, body.topic_id)
    name = body.name.strip() if body.name is not None else None
    if name == "":
        raise HTTPException(status_code=422, detail="Название цели не может быть пустым")
    value = _normalize_target_value(v, body.value) if body.value is not None else None
    await session.rollback()
    await acquire_admission_fence(session, identity)
    trepo = _target_repo(session, profile_id)
    target = await trepo.get_target(target_id)
    if target is None or target.channel != channel:
        raise HTTPException(status_code=404, detail="Цель не найдена")
    await trepo.update_target(
        target,
        name=name,
        value=value,
        topic_id=_coerce_topic_id(body.topic_id),
        update_topic="topic_id" in body.model_fields_set,
    )
    return _target_out(trepo, channel, target)


@router.delete(
    "/api/profiles/{profile_id}/channels/{channel}/targets/{target_id}",
    dependencies=_PROFILE_GUARD,
)
async def delete_target(
    profile_id: int, channel: str, target_id: int, session: SessionDep, user: CurrentUser
) -> dict:
    identity = await admission_identity(session, user, profile_id)
    _require_target_channel(channel)
    await session.rollback()
    await acquire_admission_fence(session, identity)
    trepo = _target_repo(session, profile_id)
    target = await trepo.get_target(target_id)
    if target is None or target.channel != channel:
        raise HTTPException(status_code=404, detail="Цель не найдена")
    deleted = await trepo.delete_target(target_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Цель не найдена")
    return {"deleted": True}


@router.post(
    "/api/profiles/{profile_id}/channels/{channel}/connect",
    response_model=ValidationResult,
    dependencies=_OPERATOR_GUARD,
)
async def connect_channel(
    profile_id: int,
    channel: str,
    body: ConnectBody,
    repo: RepoDep,
) -> ValidationResult:
    profile = await repo.get_profile(profile_id)
    if profile is None:
        raise HTTPException(status_code=404, detail="Profile not found")

    validator = VALIDATORS.get(channel)
    if validator is None:
        raise HTTPException(status_code=404, detail=f"Channel '{channel}' not in registry")

    if validator.kind == "browser":
        raise HTTPException(
            status_code=400,
            detail="Browser-tier channels use the /browser-login/* flow, not /connect",
        )

    if validator.interactive:
        raise HTTPException(
            status_code=400,
            detail="Interactive channels use the /telegram/login/* flow, not /connect",
        )

    blob_fields = _BLOB_CHANNELS.get(channel)
    if blob_fields:
        # Multi-field blob channel (e.g. instagram): assemble JSON from individual fields.
        data: dict[str, str] = {}
        for fname in blob_fields:
            val = body.fields.get(fname)
            if not val:
                raise HTTPException(
                    status_code=422, detail=f"Missing field '{fname}' for channel '{channel}'"
                )
            data[fname] = val
        await repo.set_credential(profile_id, channel, CredentialKind.API_TOKEN, json.dumps(data))
    else:
        field_map = _FIELD_TO_CREDENTIAL.get(channel, {})
        if not field_map:
            raise HTTPException(status_code=422, detail=f"No field mapping defined for '{channel}'")
        for field_name, cred_kind in field_map.items():
            value = body.fields.get(field_name)
            if not value:
                raise HTTPException(
                    status_code=422, detail=f"Missing field '{field_name}' for channel '{channel}'"
                )
            await repo.set_credential(profile_id, channel, cred_kind, value)

    # Validate; collect field-level errors from ValidatorResult when available.
    # persist_expiry=True: учётка только что сохранена/заменена — фиксируем срок токена.
    state = await validate_connection(repo, profile_id, channel, persist_expiry=True)
    field_errors: dict[str, str] = {}
    if state != ConnectionState.LIVE:
        # Re-run validator to get structured error (idempotent: credential already saved).
        vdef = VALIDATORS[channel]
        session_key = vdef.session_channel or channel
        cred = await repo.get_credential(profile_id, session_key, vdef.credential_kind)
        try:
            raw = await vdef.fn(cred)
        except Exception:
            raw = None
        if isinstance(raw, ValidatorResult):
            if raw.error_field:
                field_errors[raw.error_field] = raw.error
            elif raw.error:
                field_errors[""] = raw.error

    msg = (
        "Connected and validated"
        if state == ConnectionState.LIVE
        else "Saved but validation failed"
    )
    return ValidationResult(state=str(state), message=msg, field_errors=field_errors)


@router.post(
    "/api/profiles/{profile_id}/channels/telegraph/create-account",
    response_model=TelegraphCreateOut,
    dependencies=_OPERATOR_GUARD,
)
async def telegraph_create_account(
    profile_id: int,
    body: TelegraphCreateBody,
    repo: RepoDep,
) -> TelegraphCreateOut:
    """Создать аккаунт Telegraph и сохранить токен в vault.

    Клиент токен не видит и не копирует — он сохраняется зашифрованным.
    Токен НИКОГДА не логируется и не возвращается в ответе.
    """
    if await repo.get_profile(profile_id) is None:
        raise HTTPException(status_code=404, detail="Profile not found")

    short_name = body.short_name.strip()
    author_name = body.author_name.strip()
    author_url = body.author_url.strip()

    if not short_name:
        raise HTTPException(status_code=422, detail="short_name обязателен")
    if not author_name:
        raise HTTPException(status_code=422, detail="author_name обязателен")

    params: dict[str, str] = {"short_name": short_name, "author_name": author_name}
    if author_url:
        params["author_url"] = author_url

    try:
        async with httpx.AsyncClient(timeout=15) as client:
            resp = await client.post("https://api.telegra.ph/createAccount", data=params)
            resp.raise_for_status()
            data = resp.json()
    except httpx.HTTPError as exc:
        raise HTTPException(status_code=502, detail=f"Telegraph API недоступен: {exc}") from exc

    if not data.get("ok"):
        err = data.get("error", "неизвестная ошибка")
        raise HTTPException(status_code=422, detail=f"Telegraph: {err}")

    result = data["result"]
    token: str = result["access_token"]  # остаётся только в памяти, не логируется
    await repo.set_credential(profile_id, "telegraph", CredentialKind.API_TOKEN, token)
    await validate_connection(repo, profile_id, "telegraph")

    return TelegraphCreateOut(
        author_name=result.get("author_name", author_name),
        author_url=result.get("author_url", author_url),
    )


@router.post(
    "/api/profiles/{profile_id}/channels/{channel}/validate",
    response_model=ValidationResult,
    dependencies=_OPERATOR_GUARD,
)
async def validate_channel(
    profile_id: int,
    channel: str,
    repo: RepoDep,
) -> ValidationResult:
    profile = await repo.get_profile(profile_id)
    if profile is None:
        raise HTTPException(status_code=404, detail="Profile not found")

    if channel not in VALIDATORS:
        raise HTTPException(status_code=404, detail=f"Channel '{channel}' not in registry")

    state = await validate_connection(repo, profile_id, channel)
    msg = "Соединение активно" if state == ConnectionState.LIVE else "Требуется повторный вход"
    return ValidationResult(state=str(state), message=msg)


def _require_browser_channel(profile, channel: str):
    """Проверить, что профиль есть и канал браузерный. Вернуть валидатор."""
    if profile is None:
        raise HTTPException(status_code=404, detail="Profile not found")
    validator = VALIDATORS.get(channel)
    if validator is None:
        raise HTTPException(status_code=404, detail=f"Channel '{channel}' not in registry")
    if validator.kind != "browser":
        raise HTTPException(status_code=400, detail="Только браузерные каналы имеют вход в окне")
    return validator


def _channels_sharing_session(session_key: str) -> set[str]:
    """Все включённые каналы, использующие эту сессию (session_channel или сам канал).

    Для vk_wall вернёт {vk_wall, vk_channel} — они делят один VK-аккаунт.
    """
    return {
        ch for ch, v in VALIDATORS.items() if v.enabled and (v.session_channel or ch) == session_key
    }


@router.post(
    "/api/profiles/{profile_id}/channels/{channel}/disconnect",
    response_model=ValidationResult,
    dependencies=_OPERATOR_GUARD,
)
async def disconnect_channel(profile_id: int, channel: str, repo: RepoDep) -> ValidationResult:
    """Сбросить вход: удалить учётку канала у профиля и вернуть его в «не подключён».

    Учётка (StringSession / storageState) хранится по session_key. Для каналов,
    делящих аккаунт (vk_channel ↔ vk_wall), сброс одной сбрасывает общую VK-сессию —
    оба канала становятся «не подключён» (иначе состояние рассинхронится).
    """
    profile = await repo.get_profile(profile_id)
    if profile is None:
        raise HTTPException(status_code=404, detail="Profile not found")

    validator = VALIDATORS.get(channel)
    if validator is None:
        raise HTTPException(status_code=404, detail=f"Channel '{channel}' not in registry")

    # Закрыть возможное открытое окно браузерного входа.
    if validator.kind == "browser":
        from crosspost.channels import browser_login as bl  # noqa: PLC0415

        await bl.cancel(profile_id, channel)

    session_key = validator.session_channel or channel
    await repo.delete_credential(profile_id, session_key, validator.credential_kind)

    # Снять подключения всех каналов, деливших эту сессию (+ сам канал на всякий).
    for ch in _channels_sharing_session(session_key) | {channel}:
        await repo.delete_connection(profile_id, ch)

    return ValidationResult(state="not_connected", message="Вход сброшен")


@router.post(
    "/api/profiles/{profile_id}/channels/{channel}/browser-login/begin",
    response_model=ValidationResult,
    dependencies=_OPERATOR_GUARD,
)
async def browser_login_begin(profile_id: int, channel: str, repo: RepoDep) -> ValidationResult:
    """Открыть браузер со СВЕЖИМ пустым контекстом на странице входа канала."""
    _require_browser_channel(await repo.get_profile(profile_id), channel)

    from crosspost.channels import browser_login as bl  # noqa: PLC0415 — ленивый (Playwright)

    try:
        await bl.begin(profile_id, channel)
    except bl.BrowserLoginError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        logger.warning("browser login begin failed %s/%s: %s", profile_id, channel, exc)
        raise HTTPException(status_code=500, detail=f"Не удалось открыть браузер: {exc}") from exc

    return ValidationResult(
        state="opening",
        message="Войдите в открывшемся окне браузера, затем нажмите «Я вошёл».",
    )


@router.post(
    "/api/profiles/{profile_id}/channels/{channel}/browser-login/confirm",
    response_model=ValidationResult,
    dependencies=_OPERATOR_GUARD,
)
async def browser_login_confirm(profile_id: int, channel: str, repo: RepoDep) -> ValidationResult:
    """Пользователь подтвердил вход — ПОЗИТИВНО проверяем и сохраняем сессию профиля."""
    validator = _require_browser_channel(await repo.get_profile(profile_id), channel)

    from crosspost.channels import browser_login as bl  # noqa: PLC0415

    try:
        state_dict = await bl.confirm(profile_id, channel)
    except bl.BrowserLoginError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    if state_dict is None:
        # Вход ещё не виден — окно оставлено открытым, пользователь может дожать.
        raise HTTPException(
            status_code=409,
            detail="Вход ещё не завершён. Войдите в окне до рабочего кабинета и повторите.",
        )

    # Сессия per-profile: пишем под session_key (vk_channel делит с vk_wall).
    session_key = validator.session_channel or channel
    await repo.set_credential(
        profile_id, session_key, CredentialKind.STORAGE_STATE, json.dumps(state_dict)
    )

    state = await validate_connection(repo, profile_id, channel)
    msg = "Вход выполнен, канал активен" if state == ConnectionState.LIVE else "Вход сохранён"
    return ValidationResult(state=str(state), message=msg)


@router.post(
    "/api/profiles/{profile_id}/channels/{channel}/browser-login/cancel",
    response_model=ValidationResult,
    dependencies=_OPERATOR_GUARD,
)
async def browser_login_cancel(profile_id: int, channel: str, repo: RepoDep) -> ValidationResult:
    """Закрыть окно входа, ничего не сохранять."""
    _require_browser_channel(await repo.get_profile(profile_id), channel)

    from crosspost.channels import browser_login as bl  # noqa: PLC0415

    await bl.cancel(profile_id, channel)
    return ValidationResult(state="cancelled", message="Вход отменён.")
