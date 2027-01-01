"""Extração dos IDs e periodicidades a partir das listagens."""

from __future__ import annotations

import re
from pathlib import Path

from . import logger
from .bulk_html import _diagnostic_snippet, _parse_validated_html
from .models import GrupoSeriesRow
from .reader import table_utils


def _collect_freqs(html_file: Path, freqs: dict[int, str | None]) -> None:
    """Parse one listing page, recording ``series_id -> acronym``.

    Resilient by design: unreadable files, pages without the series
    table and individual malformed rows are logged and skipped instead
    of aborting the whole extraction.
    """
    try:
        content = html_file.read_bytes()
    except OSError as exc:
        logger.error("Não foi possível ler %s: %s", html_file, exc)
        return
    soup = _parse_validated_html(content, str(html_file))
    if soup is None:
        return
    table = soup.select_one("table#tabelaSeries")
    if table is None:
        logger.warning(
            "%s não contém table#tabelaSeries — nenhuma série extraída "
            "deste arquivo. Snippet: %s",
            html_file,
            _diagnostic_snippet(content),
        )
        return
    try:
        rows = table_utils.extract_table_data(table)
    except Exception as exc:
        logger.warning(
            "Falha ao interpretar %s (%s) — extraindo linha a linha",
            html_file,
            exc,
        )
        rows = _extract_rows_individually(table, html_file)
    for row in rows:
        freqs[row.series_id] = row.frequency_acronym


def _extract_rows_individually(table, html_file: Path) -> list[GrupoSeriesRow]:
    """Best-effort per-row extraction, skipping malformed rows."""
    rows_out: list[GrupoSeriesRow] = []
    for tr in table.find_all("tr"):
        tds = tr.select("td")
        # Coluna 1 = "Cód." (series id), coluna 4 = "Per." (frequência).
        if len(tds) < 5:
            continue
        try:
            sid = int(re.sub(r"\s+", " ", tds[1].text.strip()))
        except ValueError:
            continue
        freq = re.sub(r"\s+", " ", tds[4].text.strip()) or None
        rows_out.append(
            GrupoSeriesRow(
                series_id=sid,
                name_index=None,
                frequency_acronym=freq,
                unit=None,
                start_date=None,
                end_date=None,
                source=None,
                special=False,
                message=None,
            )
        )
    if not rows_out:
        logger.warning("Nenhuma linha válida em %s", html_file)
    return rows_out


def extract_series_freq_map_from_data_dir(
    data_dir: Path,
) -> dict[int, str | None]:
    """Map ``series_id -> frequency_acronym`` from listing HTML.

    Reads series listing pages inside ``arvore-grupos`` subdirectories
    and all ``series-desativadas`` pages. The frequency acronym
    (``"D"``/``"S"``/``"M"``/``"T"``/``"Qd"``/``"A"``) comes straight from
    each row, so daily series can later be fetched with the retroactive
    year-by-year strategy without any extra HTTP calls.

    Args:
        data_dir: The data directory containing HTML pages.

    Returns:
        dict[int, str | None]: A mapping of series_id to frequency acronym.
    """
    freqs: dict[int, str | None] = {}

    arvore_dir = data_dir / "arvore-grupos"
    if not arvore_dir.exists():
        logger.warning(
            "Diretório não encontrado: %s — rode 'catalogo sync' ou "
            "'catalogo arvore-grupos' antes de extrair IDs.",
            arvore_dir,
        )
    else:
        series_files = [
            f for f in sorted(arvore_dir.rglob("*.html")) if f.parent != arvore_dir
        ]
        logger.debug(
            "%d arquivo(s) de séries em %s",
            len(series_files),
            arvore_dir,
        )
        before = len(freqs)
        for html_file in series_files:
            _collect_freqs(html_file, freqs)
        if len(freqs) == before and series_files:
            logger.warning(
                "Nenhuma série extraída dos %d arquivo(s) em %s",
                len(series_files),
                arvore_dir,
            )

    desativ_dir = data_dir / "series-desativadas"
    if not desativ_dir.exists():
        logger.warning(
            "Diretório não encontrado: %s — rode 'catalogo sync' ou "
            "'catalogo series-desativadas' antes de extrair IDs.",
            desativ_dir,
        )
    else:
        desativ_files = sorted(desativ_dir.glob("series-desativadas_*.html"))
        logger.debug(
            "%d arquivo(s) de séries desativadas em %s",
            len(desativ_files),
            desativ_dir,
        )
        before = len(freqs)
        for html_file in desativ_files:
            _collect_freqs(html_file, freqs)
        if len(freqs) == before and desativ_files:
            logger.warning(
                "Nenhuma série extraída dos %d arquivo(s) em %s",
                len(desativ_files),
                desativ_dir,
            )

    return freqs


def extract_ids_from_data_dir(data_dir: Path) -> list[int]:
    """Extract all series IDs from downloaded HTML files in *data_dir*.

    Reads series listing pages inside ``arvore-grupos`` subdirectories
    and all ``series-desativadas`` pages. Returns a sorted list of
    unique IDs.

    This is the equivalent of ``sgs-process index`` in bcb-sgs-app:
    it bridges the gap between ``arvore-grupos`` / ``series-desativadas``
    downloads and ``metadata-bulk``.

    Args:
        data_dir: The data directory containing HTML pages.

    Returns:
        list[int]: A sorted list of unique series IDs.
    """
    freqs = extract_series_freq_map_from_data_dir(data_dir)
    if not freqs:
        arvore_dir = data_dir / "arvore-grupos"
        desativ_dir = data_dir / "series-desativadas"
        logger.error(
            "Nenhum ID extraído de %s (arvore-grupos: %s | series-desativadas: "
            "%s). Verifique se os passos anteriores baixaram páginas válidas e "
            "se não há erros de sessão expirada/conteúdo vazio nos logs acima.",
            data_dir,
            "OK" if arvore_dir.exists() else "ausente",
            "OK" if desativ_dir.exists() else "ausente",
        )
        return []
    return sorted(freqs)


def build_series_freqs(
    *,
    series_id: int | None,
    ids_file: Path | None,
    catalog_dir: Path,
    frequency: str | None,
) -> dict[int, str | None]:
    """Resolve the ``series_id -> frequency_acronym`` map for a sync run.

    Precedence: a single *series_id*, then an *ids_file* (one id per line),
    otherwise **all** series read from the listing HTML under *catalog_dir*
    (the default scope). *frequency*, when given, overrides the acronym for
    every series; otherwise daily series are detected per row.

    Args:
        series_id: Optional specific series ID.
        ids_file: Optional file containing series IDs.
        catalog_dir: The catalog directory containing HTML listings.
        frequency: Optional frequency override.

    Returns:
        dict[int, str | None]: A mapping of series_id to frequency acronym.
    """
    if series_id is not None:
        return {series_id: frequency}
    if ids_file is not None:
        ids = [
            int(line.strip())
            for line in ids_file.read_text().splitlines()
            if line.strip()
        ]
        return {sid: frequency for sid in ids}
    freqs = extract_series_freq_map_from_data_dir(catalog_dir)
    if frequency is not None:
        return {sid: frequency for sid in freqs}
    return freqs
