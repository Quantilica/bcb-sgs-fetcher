"""Testes da CLI standalone (fina) do bcb-sgs-fetcher."""

from __future__ import annotations

import re

import pytest

from bcb_sgs_fetcher.cli import main

_ANSI = re.compile(r"\x1b\[[0-9;]*m")


def _flat(text: str) -> str:
    """Normalizar saída Rich para asserções imunes a layout.

    Versões de typer/rich resolvem diferente no CI (latest) e no workspace,
    mudando largura/quebra do painel de help. Remover ANSI e TODO o
    whitespace torna `--opt` localizável mesmo quebrado em duas linhas.
    """
    return "".join(_ANSI.sub("", text).split())


def _run_cli(argv: list[str]) -> int:
    """Executar a CLI fina (main) e retornar o código de saída.

    O modo standalone do Typer encerra com ``SystemExit`` mesmo em caso de
    sucesso (código 0).

    Args:
        argv (list[str]): Argumentos da linha de comando.

    Returns:
        int: Código de saída do processo.
    """
    with pytest.raises(SystemExit) as exc_info:
        main(argv)
    return exc_info.value.code


def test_help(capsys) -> None:
    """--help imprime os grupos de comandos (series e catalogo)."""
    assert _run_cli(["--help"]) == 0
    out = capsys.readouterr().out
    assert "series" in out
    assert "catalogo" in out


def test_series_help(capsys) -> None:
    """series --help lista os subcomandos por série."""
    assert _run_cli(["series", "--help"]) == 0
    out = capsys.readouterr().out
    assert "sync" in out
    assert "metadata" in out
    assert "search" in out


def test_catalogo_help(capsys) -> None:
    """catalogo --help lista os subcomandos do catálogo."""
    assert _run_cli(["catalogo", "--help"]) == 0
    out = capsys.readouterr().out
    assert "sync" in out
    assert "arvore-grupos" in out
    assert "extract-ids" in out


def test_series_metadata_help(capsys) -> None:
    """series metadata --help documenta o argumento series_id e a opção -o."""
    assert _run_cli(["series", "metadata", "--help"]) == 0
    out = capsys.readouterr().out
    assert "series_id" in out
    assert "-o" in out


def test_series_sync_help(capsys) -> None:
    """series sync --help documenta as principais opções."""
    assert _run_cli(["series", "sync", "--help"]) == 0
    out = _flat(capsys.readouterr().out)
    assert "--period" in out
    assert "--ids-file" in out
    assert "--skip-existing" in out


def test_series_search_le_a_pagina_em_latin_1(monkeypatch):
    from typer.testing import CliRunner

    from bcb_sgs_fetcher import plugin_series
    from bcb_sgs_fetcher.plugin import app

    pagina = (
        "<table><thead><tr><th>Cód.</th><th>Nome completo</th><th>Per.</th>"
        "<th>Início dd/MM/aaaa</th><th>Últ. valor</th></tr></thead>"
        "<tr><td>433</td><td>Inflação</td><td>A</td><td>02/01/1980</td>"
        "<td>2026</td></tr></table>"
    ).encode("latin-1")
    monkeypatch.setattr(
        plugin_series.ScraperClient, "__enter__", lambda self: self, raising=False
    )
    monkeypatch.setattr(
        plugin_series.ScraperClient, "__init__", lambda self, *a, **k: None
    )
    monkeypatch.setattr(
        plugin_series.ScraperClient, "__exit__", lambda *a: None, raising=False
    )
    monkeypatch.setattr(
        plugin_series.ScraperClient, "search_series_by_text", lambda self, t: pagina
    )

    resultado = CliRunner().invoke(app, ["series", "search", "ipca"])

    assert resultado.exit_code == 0, resultado.output
    assert "433" in resultado.output
    assert "Inflação" in resultado.output
