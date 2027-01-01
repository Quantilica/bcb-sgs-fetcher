"""Árvore de grupos e listas de séries desativadas."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from bs4 import BeautifulSoup

from . import logger, storage
from .bulk_html import _parse_validated_html
from .encoding import decode_page
from .reader import arvore_grupos as ag_reader
from .reader import table_utils
from .scraper import ScraperClient


def fetch_arvore_grupos(
    scraper: ScraperClient,
    dest_dir: Path,
    sleeptime: float = 10,
    on_grupo: Callable[[str, int, int], None] | None = None,
    on_subgrupo_page: Callable[[str, int, int], None] | None = None,
) -> None:
    """Download the full group tree and paginated series listings.

    Saves to *dest_dir*:

    - ``GruposPrincipais.html`` — root group listing.
    - ``{id:04d}-{nome}.html`` — árvore of each top-level group.
    - ``{id:04d}-{nome}/{grupo_id:04d}-{nome}_{page:03d}.html`` —
      paginated series listings per sub-group.

    Args:
        scraper: The ScraperClient instance.
        dest_dir: Destination directory.
        sleeptime: Sleep time between requests.
        on_grupo: Callback for when a top-level group is processed.
        on_subgrupo_page: Callback for when a sub-group page is processed.
    """
    if (
        hasattr(scraper, "min_interval")
        and sleeptime > 0
        and scraper.min_interval == 0.0
    ):
        scraper.min_interval = sleeptime

    html = scraper.get_grupos_principais()
    soup = _parse_validated_html(html, "GruposPrincipais.html", require_table=True)
    if soup is None:
        raise RuntimeError(
            "Resposta inválida para GruposPrincipais (vazia ou sessão "
            "expirada) — catálogo não pode ser montado."
        )
    storage.save_bytes(html, dest_dir / "GruposPrincipais.html")

    table = soup.find("table")
    if table is None:  # require_table=True já garante a tabela
        raise RuntimeError("GruposPrincipais sem <table> — catálogo não montado.")
    grupo_links = ag_reader.extract_arvore_grupos(table)
    total_grupos = len(grupo_links)

    for done, link in enumerate(grupo_links, 1):
        id_grupo = int(link.hd_oid_grupo_selecionado)
        seq_grupo = int(link.hd_seq_grupo_selecionado)
        nome = link.nome
        dest_file = dest_dir / f"{id_grupo:04d}-{nome}.html"
        if dest_file.exists():
            logger.debug("Skipping %s (already exists)", dest_file)
            if on_grupo is not None:
                on_grupo(nome, done, total_grupos)
            continue
        logger.debug("Fetching grupo: %s", nome)
        try:
            content = scraper.get_arvore_grupo(id_grupo, seq_grupo)
        except Exception as exc:
            logger.error(
                "Failed to fetch grupo %s (id=%s, seq=%s): %s",
                nome,
                id_grupo,
                seq_grupo,
                exc,
            )
            if on_grupo is not None:
                on_grupo(nome, done, total_grupos)
            continue
        if not _parse_validated_html(content, f"árvore do grupo {nome}"):
            logger.error(
                "Conteúdo inválido para a árvore do grupo %s (id=%s) — "
                "arquivo não foi salvo; execute 'catalogo sync' novamente "
                "para refetch.",
                nome,
                id_grupo,
            )
            if on_grupo is not None:
                on_grupo(nome, done, total_grupos)
            continue
        storage.save_bytes(content, dest_file)
        if on_grupo is not None:
            on_grupo(nome, done, total_grupos)

    for file in sorted(dest_dir.glob("*-*.html")):
        try:
            soup = BeautifulSoup(decode_page(file.read_bytes()), "lxml")
            subgroup_links = ag_reader.extract_grupo_links(soup)
        except Exception as exc:
            logger.error("Failed to parse %s: %s", file, exc)
            continue
        if not subgroup_links:
            logger.debug("Nenhum subgrupo encontrado em %s", file)
        group_dest_dir = dest_dir / file.stem
        for gl in subgroup_links:
            grupo_id = int(gl.grupo_id)
            grupo_nome = gl.grupo_nome.replace("/", " ").replace(":", "_")
            _fetch_grupo_series_pages(
                scraper,
                grupo_id,
                grupo_nome,
                group_dest_dir,
                sleeptime,
                on_subgrupo_page,
            )


def _fetch_grupo_series_pages(
    scraper: ScraperClient,
    grupo_id: int,
    grupo_nome: str,
    dest_dir: Path,
    sleeptime: float,
    on_page: Callable[[str, int, int], None] | None = None,
) -> None:
    page = 1
    dest_file = dest_dir / f"{grupo_id:04d}-{grupo_nome}_{page:03d}.html"
    init_done = False

    content: bytes = b""
    if dest_file.exists():
        content = dest_file.read_bytes()
        if (
            _parse_validated_html(content, f"{dest_file} (cache)", require_table=True)
            is None
        ):
            logger.error(
                "Arquivo em cache inválido %s — removendo para refetch.",
                dest_file,
            )
            dest_file.unlink(missing_ok=True)
            content = b""

    if not content:
        try:
            content = scraper.get_grupo_series(grupo_id)
        except Exception as exc:
            logger.error(
                "Failed to fetch series for grupo %s: %s",
                grupo_id,
                exc,
            )
            return
        if (
            _parse_validated_html(
                content, f"séries do grupo {grupo_id}", require_table=True
            )
            is None
        ):
            return
        storage.save_bytes(content, dest_file)
        init_done = True

    soup = BeautifulSoup(decode_page(content), "lxml")
    n_pages = table_utils.get_n_pages(soup)
    if on_page is not None:
        on_page(grupo_nome, 1, n_pages)

    if n_pages == 1:
        return

    for page in range(2, n_pages + 1):
        dest_file = dest_dir / f"{grupo_id:04d}-{grupo_nome}_{page:03d}.html"
        if dest_file.exists():
            continue
        if not init_done:
            try:
                scraper.get_grupo_series(grupo_id)
                init_done = True
            except Exception as exc:
                logger.error(
                    "Failed to init grupo %s for page %d: %s",
                    grupo_id,
                    page,
                    exc,
                )
                return
        logger.debug(
            "Fetching page %d/%d for grupo %s",
            page,
            n_pages,
            grupo_id,
        )
        try:
            content = scraper.change_page(page)
        except Exception as exc:
            logger.error(
                "Failed to fetch page %d for grupo %s: %s",
                page,
                grupo_id,
                exc,
            )
            continue
        if (
            _parse_validated_html(
                content,
                f"página {page} do grupo {grupo_id}",
                require_table=True,
            )
            is None
        ):
            continue
        storage.save_bytes(content, dest_file)
        if on_page is not None:
            on_page(grupo_nome, page, n_pages)


def fetch_series_desativadas(
    scraper: ScraperClient,
    dest_dir: Path,
    sleeptime: float = 10,
    on_page: Callable[[int, int], None] | None = None,
) -> None:
    """Download all deactivated-series pages (paginated).

    Saves ``dest_dir/series-desativadas_{page:03d}.html`` per page.

    Args:
        scraper: The ScraperClient instance.
        dest_dir: Destination directory.
        sleeptime: Sleep time between requests.
        on_page: Callback for when a page is processed.
    """
    if (
        hasattr(scraper, "min_interval")
        and sleeptime > 0
        and scraper.min_interval == 0.0
    ):
        scraper.min_interval = sleeptime

    page = 1
    dest_file = dest_dir / f"series-desativadas_{page:03d}.html"
    try:
        content = scraper.get_series_desativadas()
    except Exception as exc:
        raise RuntimeError(
            f"Falha ao baixar a primeira página de séries desativadas: {exc}"
        ) from exc
    if (
        _parse_validated_html(
            content, "series-desativadas página 1", require_table=True
        )
        is None
    ):
        raise RuntimeError(
            "Resposta inválida para séries desativadas (vazia, sessão "
            "expirada ou sem tabela de séries)."
        )
    storage.save_bytes(content, dest_file)

    soup = BeautifulSoup(decode_page(content), "lxml")
    n_pages = table_utils.get_n_pages(soup)
    logger.debug("Found %d pages of disabled series", n_pages)
    if on_page is not None:
        on_page(1, n_pages)

    if n_pages == 1:
        return

    consecutive_failures = 0
    max_consecutive_failures = 3

    for page in range(2, n_pages + 1):
        dest_file = dest_dir / f"series-desativadas_{page:03d}.html"
        if dest_file.exists():
            logger.debug("Skipping page %d (already exists)", page)
            if on_page is not None:
                on_page(page, n_pages)
            continue
        try:
            content = scraper.change_page(page)
        except Exception as exc:
            consecutive_failures += 1
            logger.error("Failed to fetch page %d: %s", page, exc)
            if consecutive_failures >= max_consecutive_failures:
                logger.warning(
                    "Circuit breaker acionado: %d falhas consecutivas de "
                    "scraping/WAF em séries desativadas. Encerrando download.",
                    consecutive_failures,
                )
                break
            continue
        if (
            _parse_validated_html(
                content, f"series-desativadas página {page}", require_table=True
            )
            is None
        ):
            consecutive_failures += 1
            logger.error(
                "Página %d de séries desativadas inválida — arquivo não "
                "salvo; execute 'catalogo sync' novamente para refetch.",
                page,
            )
            if consecutive_failures >= max_consecutive_failures:
                logger.warning(
                    "Circuit breaker acionado: %d falhas consecutivas de "
                    "resposta inválida/WAF em séries desativadas.",
                    consecutive_failures,
                )
                break
            continue

        consecutive_failures = 0
        storage.save_bytes(content, dest_file)
        logger.debug("Saved page %d/%d", page, n_pages)
        if on_page is not None:
            on_page(page, n_pages)
