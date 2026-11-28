"""Fail closed for server-side user-selected sources until isolation is reviewed."""

from fastapi import HTTPException

from crosspost.content.article_blocks import ImageBlock, parse_blocks
from crosspost.web.auth_guard import production_mode

SOURCE_DISABLED = "Загрузка по ссылке или из папки сервера отключена. Загрузите файл напрямую."


def external_sources_allowed() -> bool:
    # Development compatibility only. No production bypass flag until the
    # DNS/redirect and tenant filesystem boundary have independent acceptance.
    return not production_mode()


def require_external_sources() -> None:
    if not external_sources_allowed():
        raise HTTPException(503, SOURCE_DISABLED)


def check_content_sources(image: str, article_text: str) -> None:
    if external_sources_allowed():
        return
    if image.strip() or any(isinstance(block, ImageBlock) for block in parse_blocks(article_text)):
        raise HTTPException(503, SOURCE_DISABLED)
