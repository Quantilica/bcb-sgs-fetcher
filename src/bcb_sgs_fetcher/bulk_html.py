"""Leitura validada das páginas HTML do SGS."""

from __future__ import annotations

from bs4 import BeautifulSoup

from . import logger
from .scraper import looks_like_session_expired

_DIAGNOSTIC_SNIPPET_LIMIT = 300


def _diagnostic_snippet(content: bytes, limit: int = _DIAGNOSTIC_SNIPPET_LIMIT) -> str:
    """Return a whitespace-collapsed snippet of *content* for error logs."""
    text = content[:2048].decode("latin-1", errors="replace")
    return " ".join(text.split())[:limit]


def _parse_validated_html(
    content: bytes,
    label: str,
    *,
    require_table: bool = False,
) -> BeautifulSoup | None:
    """Parse downloaded HTML and validate it carries useful content.

    Validation covers the failure modes observed against the SGS portal:
    empty responses, session-expiry pages (after a JSESSIONID timeout)
    and pages without the expected series table.

    Args:
        content: The raw HTML bytes.
        label: Human-readable origin of the content, used in logs.
        require_table: When True, also require at least one ``<table>``.

    Returns:
        BeautifulSoup | None: The parsed page, or None when invalid —
        in which case a diagnostic error with the received content is
        logged.
    """
    if not content or not content.strip():
        logger.error(
            "Conteúdo vazio recebido de %s (0 bytes) — possível erro de sessão "
            "ou rede; veja logs acima.",
            label,
        )
        return None
    if looks_like_session_expired(content=content):
        logger.error(
            "Conteúdo de %s parece uma página de sessão expirada do SGS. "
            "Snippet recebido: %s",
            label,
            _diagnostic_snippet(content),
        )
        return None
    soup = BeautifulSoup(content.decode("latin-1", errors="replace"), "lxml")
    if require_table and soup.find("table") is None:
        logger.error(
            "Conteúdo de %s não contém a tabela esperada. Snippet recebido: %s",
            label,
            _diagnostic_snippet(content),
        )
        return None
    return soup
