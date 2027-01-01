"""Código de saída do `series sync` com falhas (0 / 3 parcial / 1 nenhuma baixou)."""

from __future__ import annotations

import json
import re

import pytest
from typer.testing import CliRunner

from bcb_sgs_fetcher import plugin

from .fachadas import remendar

_ANSI_AJUDA = re.compile(r"\x1b\[[0-9;]*m")


def _sem_ansi(texto: str) -> str:
    """Ajuda sem cores nem quebras: o Rich do CI colore e quebra os nomes das opções."""
    return "".join(_ANSI_AJUDA.sub("", texto).split())


runner = CliRunner()


class _FakeClient:
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def _patch(monkeypatch, successful: int, failed: int) -> None:
    monkeypatch.setattr(
        plugin.bulk, "build_series_freqs", lambda **kw: [(1, "D"), (2, "D")]
    )
    remendar(monkeypatch, "plugin", "SgsDataClient", _FakeClient)
    monkeypatch.setattr(
        plugin.bulk, "fetch_data_bulk", lambda *a, **kw: (successful, failed)
    )


def test_sync_exit_code_helper() -> None:
    assert plugin.sync_exit_code(2, 0) == 0
    assert plugin.sync_exit_code(1, 1) == plugin.EXIT_SYNC_PARTIAL == 3
    assert plugin.sync_exit_code(0, 2) == 1


@pytest.mark.parametrize(("ok", "failed", "code"), [(2, 0, 0), (1, 1, 3), (0, 2, 1)])
def test_series_sync_sai_conforme_as_falhas(
    monkeypatch, tmp_path, ok, failed, code
) -> None:
    _patch(monkeypatch, ok, failed)
    result = runner.invoke(plugin.app, ["series", "sync", "-o", str(tmp_path)])
    assert result.exit_code == code, result.output


def test_serie_pulada_conta_como_sucesso(monkeypatch, tmp_path) -> None:
    """--skip-existing: pulada conta como sucesso (1 falha + 1 pulada = parcial, 3)."""
    monkeypatch.setattr(
        plugin.bulk, "build_series_freqs", lambda **kw: [(1, "D"), (2, "D")]
    )
    remendar(monkeypatch, "plugin", "SgsDataClient", _FakeClient)

    def fake_bulk(series_freqs, client, output, **kw):
        # 0 baixadas, 1 falha, 1 pulada (snapshot do dia já existia)
        kw["on_progress"](2, 2, 0, 1, 1)
        return 0, 1

    monkeypatch.setattr(plugin.bulk, "fetch_data_bulk", fake_bulk)
    result = runner.invoke(
        plugin.app, ["series", "sync", "--skip-existing", "-o", str(tmp_path)]
    )
    assert result.exit_code == 3, result.output

    def fake_bulk_so_puladas(series_freqs, client, output, **kw):
        kw["on_progress"](2, 2, 0, 0, 2)
        return 0, 0

    monkeypatch.setattr(plugin.bulk, "fetch_data_bulk", fake_bulk_so_puladas)
    result = runner.invoke(
        plugin.app, ["series", "sync", "--skip-existing", "-o", str(tmp_path)]
    )
    assert result.exit_code == 0, result.output


def test_series_sync_sem_catalogo_do_mes_sai_com_1(monkeypatch, tmp_path) -> None:
    """Sem catálogo (nem series_id/--ids-file) não há o que baixar: erro, não 0."""
    erros: list[str] = []
    monkeypatch.setattr(
        plugin.logger, "error", lambda msg, *args: erros.append(msg % args)
    )
    result = runner.invoke(plugin.app, ["series", "sync", "-o", str(tmp_path)])
    assert result.exit_code == 1, result.output
    assert "catalogo sync" in result.output
    assert any("catalogo sync" in e for e in erros)


# --- --summary-json (mesmo contrato do ``sync`` do host) ----------------------


def _resumo(tmp_path, *args: str):
    arq = tmp_path / "resumo.json"
    result = runner.invoke(
        plugin.app,
        [
            "series",
            "sync",
            "-o",
            str(tmp_path / "out"),
            "--summary-json",
            str(arq),
            *args,
        ],
    )
    return result, json.loads(arq.read_text(encoding="utf-8"))


def test_series_sync_anuncia_summary_json_na_ajuda() -> None:
    result = runner.invoke(plugin.app, ["series", "sync", "--help"])
    assert "--summary-json" in _sem_ansi(result.output)


def test_summary_json_parcial_lista_serie_e_causa(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(
        plugin.bulk, "build_series_freqs", lambda **kw: {1: "D", 2: "D", 3: "M"}
    )
    remendar(monkeypatch, "plugin", "SgsDataClient", _FakeClient)

    def fake_bulk(series_freqs, client, output, **kw):
        kw["failures"].append(("2", "FetchError: HTTP 403 while fetching x"))
        kw["on_progress"](3, 3, 1, 1, 1)
        return 1, 1

    monkeypatch.setattr(plugin.bulk, "fetch_data_bulk", fake_bulk)
    result, resumo = _resumo(tmp_path)
    assert result.exit_code == 3, result.output
    assert resumo["status"] == "partial"
    assert resumo["exit_code"] == 3
    assert resumo["fetcher"] == "bcb-sgs"
    assert (resumo["total"], resumo["succeeded"], resumo["failed"]) == (3, 2, 1)
    assert resumo["errors"] == [
        {"id": "2", "message": "FetchError: HTTP 403 while fetching x"}
    ]
    assert "série 2" in result.output


def test_summary_json_sucesso(monkeypatch, tmp_path) -> None:
    _patch(monkeypatch, 2, 0)
    result, resumo = _resumo(tmp_path)
    assert result.exit_code == 0, result.output
    assert resumo["status"] == "success"
    assert resumo["errors"] == []


def test_summary_json_sem_catalogo_registra_o_motivo(tmp_path) -> None:
    result, resumo = _resumo(tmp_path)
    assert result.exit_code == 1, result.output
    assert resumo["status"] == "failed"
    assert "catalogo sync" in resumo["error"]
