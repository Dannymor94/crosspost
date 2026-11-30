"""Serialize admission against account revocation and profile replacement."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from fastapi import HTTPException
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from crosspost.db.models import Profile, Role, User


@dataclass(frozen=True)
class AdmissionIdentity:
    actor_id: int
    generation: int
    actor_created_at: datetime
    password_hash: str
    role: str
    actor_profile_id: int | None
    profile_id: int
    profile_created_at: datetime


async def admission_identity(
    session: AsyncSession, user: User, profile_id: int
) -> AdmissionIdentity:
    profile = await session.get(Profile, profile_id)
    if profile is None:
        raise HTTPException(404, "Профиль не найден")
    return AdmissionIdentity(
        user.id,
        user.session_generation,
        user.created_at,
        user.password_hash,
        str(user.role),
        user.profile_id,
        profile_id,
        profile.created_at,
    )


async def acquire_admission_fence(session: AsyncSession, identity: AdmissionIdentity) -> None:
    """Caller ends read transaction first; holds SQLite writer until admission commits."""
    await session.execute(text("BEGIN IMMEDIATE"))
    allowed = await session.scalar(
        select(User.id)
        .join(Profile, Profile.id == identity.profile_id)
        .where(
            User.id == identity.actor_id,
            User.session_generation == identity.generation,
            User.created_at == identity.actor_created_at,
            User.password_hash == identity.password_hash,
            User.role == identity.role,
            User.profile_id == identity.actor_profile_id,
            Profile.created_at == identity.profile_created_at,
        )
    )
    if allowed is None:
        await session.rollback()
        raise HTTPException(409, "Сеанс или профиль изменился. Войдите заново.")


async def acquire_admin_fence(session: AsyncSession, admin: User) -> None:
    """Serialize a global owner mutation against revocation, without a profile."""
    await session.execute(text("BEGIN IMMEDIATE"))
    allowed = await session.scalar(
        select(User.id).where(
            User.id == admin.id,
            User.session_generation == admin.session_generation,
            User.created_at == admin.created_at,
            User.password_hash == admin.password_hash,
            User.role == Role.ADMIN,
            User.profile_id == admin.profile_id,
        )
    )
    if allowed is None:
        await session.rollback()
        raise HTTPException(409, "Сеанс владельца изменился. Войдите заново.")
