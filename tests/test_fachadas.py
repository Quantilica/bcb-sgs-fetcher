"""``bulk`` e ``plugin`` continuam sendo as portas de entrada."""

from __future__ import annotations

import ast
import importlib
from pathlib import Path

import pytest
import typer.main

from bcb_sgs_fetcher import logger, plugin

from .fachadas import MODULOS

_PASTA = Path(plugin.__file__).parent

#: o que os módulos únicos tinham; quem importa das fachadas conta com eles
_NOMES = {
    "bulk": """
        BASIC BeautifulSoup Callable DownloadManifest FULL GrupoSeriesRow Path Period
        RateLimiter ScraperClient SeriesMismatchError SgsDataClient ThreadPoolExecutor
        _DIAGNOSTIC_SNIPPET_LIMIT _MAX_SESSION_BACKOFF_INTERVAL _RENEW_BACKOFF_BASE
        _RENEW_BACKOFF_MAX _collect_freqs _diagnostic_snippet
        _extract_rows_individually _fetch_grupo_series_pages _fetch_one_metadata
        _metadata_url _parse_validated_html _unlink_artifact ag_reader annotations
        as_completed build_series_freqs dataclasses dt extract_ids_from_data_dir
        extract_series_freq_map_from_data_dir fetch_arvore_grupos fetch_data_bulk
        fetch_metadata_bulk fetch_series_desativadas json logger
        looks_like_session_expired manifest_sidecar_path metadata_is_done
        parse_metadata_basic parse_metadata_full re storage table_utils threading time
        write_manifest_sidecar
    """,
    "plugin": """
        Annotated BcbSgsFetcherApp EXIT_SYNC_PARTIAL FetcherApp FetcherInfo
        FreshnessPolicy MofNCompleteColumn Panel Path Period Progress Rule
        ScraperClient SgsDataClient SpinnerColumn SummaryRecorder Table TaskID
        TextColumn TimeElapsedColumn TypeGuard _DEFAULT_OUTPUT _is_period
        _run_series_sync annotations app arvore_grupos_cmd bcb_list_datasets
        bcb_path_builder bulk catalogo_sub console dataclasses dt escape
        extract_ids_cmd extract_table_data fetch fetcher_app get_args get_console
        interrupted_exit_code logger make_batch_progress metadata metadata_bulk_cmd
        parse_metadata_basic parse_metadata_full pipeline_cmd search
        series_desativadas_cmd series_sub setup_rich_logging signal storage
        sync_exit_code threading typer
    """,
}


@pytest.mark.parametrize("fachada", sorted(MODULOS))
def test_fachada_tem_todos_os_nomes_do_modulo_unico(fachada) -> None:
    modulo = importlib.import_module(f"bcb_sgs_fetcher.{fachada}")
    assert [n for n in _NOMES[fachada].split() if not hasattr(modulo, n)] == []


@pytest.mark.parametrize("fachada", sorted(MODULOS))
def test_fachada_reexporta_o_mesmo_objeto_que_os_modulos_usam(fachada) -> None:
    porta = importlib.import_module(f"bcb_sgs_fetcher.{fachada}")
    for nome in MODULOS[fachada]:
        modulo = importlib.import_module(f"bcb_sgs_fetcher.{nome}")
        for definido, objeto in vars(modulo).items():
            if definido in _NOMES[fachada].split():
                assert getattr(porta, definido) is objeto, (nome, definido)


@pytest.mark.parametrize("fachada", sorted(MODULOS))
def test_modulos_estao_todos_na_lista_e_abaixo_de_mil_linhas(fachada) -> None:
    arquivos = sorted(_PASTA.glob(f"{fachada}*.py"))
    assert [a.stem for a in arquivos] == sorted([fachada, *MODULOS[fachada]])
    for arquivo in arquivos:
        assert len(arquivo.read_text(encoding="utf-8").splitlines()) < 1000, arquivo


def test_um_so_logger_com_o_nome_do_pacote() -> None:
    assert logger.name == "bcb_sgs_fetcher"
    for fachada, nomes in MODULOS.items():
        for nome in (fachada, *nomes):
            modulo = importlib.import_module(f"bcb_sgs_fetcher.{nome}")
            if "logger" in vars(modulo):
                assert modulo.logger is logger, nome


@pytest.mark.parametrize("fachada", sorted(MODULOS))
def test_modulos_nao_importam_a_fachada(fachada) -> None:
    for nome in MODULOS[fachada]:
        arvore = ast.parse((_PASTA / f"{nome}.py").read_text(encoding="utf-8"))
        for no in ast.walk(arvore):
            if isinstance(no, ast.ImportFrom):
                alvo = (no.module or "").removeprefix("bcb_sgs_fetcher.")
                assert alvo != fachada, nome


def test_comandos_e_a_ordem_deles() -> None:
    raiz = typer.main.get_command(plugin.app)
    assert list(raiz.commands) == ["series", "catalogo"]
    assert list(raiz.commands["series"].commands) == ["sync", "metadata", "search"]
    assert list(raiz.commands["catalogo"].commands) == [
        "arvore-grupos",
        "series-desativadas",
        "metadata-bulk",
        "extract-ids",
        "sync",
    ]
