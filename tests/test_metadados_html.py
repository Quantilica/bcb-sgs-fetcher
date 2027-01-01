"""HTML de metadados que não serviu, e a decodificação das páginas do SGS."""

from __future__ import annotations

import json

import httpx2
import pytest
from typer.testing import CliRunner

from bcb_sgs_fetcher import (
    ScraperClient,
    bulk,
    parse_metadata_basic,
    parse_metadata_full,
    plugin,
)

from .fachadas import remendar

# Trechos mínimos no formato das páginas do SGS: cp1252, sem charset declarado.
BASIC = (
    "<html><body><table><tr><td>Dados básicos da série 7</td></tr>"
    "<tr><td>Nome abreviado</td><td>Índice de preços – variação</td></tr>"
    "<tr><td>Data início</td><td>02/01/1980</td></tr></table></body></html>"
).encode("cp1252")


def _full(descricao: str = "<tr><td>Campo</td><td>Variação</td></tr>") -> bytes:
    vazia = "<table><tr><td>h</td></tr></table>"
    return (
        "<html><body><center>"
        "<table><tr><td>Última atualização: 02/01/2024</td></tr></table>"
        f"{vazia}<table><tr><td>h</td></tr>{descricao}</table>{vazia}{vazia}"
        "</center></body></html>"
    ).encode("latin-1")


FULL = _full()
# Linha sem célula: o parser estoura com IndexError, não com ValueError.
FULL_QUEBRADO = _full("<tr></tr>")


class _Sgs:
    """Faz as vezes do ``ScraperClient`` em ``_fetch_one_metadata``."""

    def __init__(self, basic: bytes = BASIC, full: bytes = FULL) -> None:
        self.paginas = {"basic": basic, "full": full}
        self.pedidos = 0

    def request_metadata_html(self, series_id, progress=None):
        self.pedidos += 1
        return dict(self.paginas)


def _buscar(sgs: _Sgs, pasta) -> bool:
    return bulk._fetch_one_metadata(7, sgs, pasta, 0)


def _quarentena(pasta) -> list[bytes]:
    return sorted(p.read_bytes() for p in (pasta / ".quarentena").glob("*"))


def _em_cache(pasta) -> list[str]:
    return sorted(p.name for p in pasta.glob("*.html"))


def _lancar(erro: BaseException):
    def parser(_html):
        raise erro

    return parser


def test_pagina_que_estoura_o_parser_sai_do_cache_e_e_baixada_de_novo(tmp_path):
    assert _buscar(_Sgs(full=FULL_QUEBRADO), tmp_path) is False

    assert _em_cache(tmp_path) == []
    assert not list(tmp_path.glob("*.manifest.json"))
    assert _quarentena(tmp_path) == sorted([BASIC, FULL_QUEBRADO])

    sgs = _Sgs()
    assert _buscar(sgs, tmp_path) is True
    assert sgs.pedidos == 1


@pytest.mark.parametrize("parser", ["parse_metadata_basic", "parse_metadata_full"])
@pytest.mark.parametrize(
    "erro", [ValueError("x"), AttributeError("x")], ids=["valor", "defeito"]
)
def test_falha_do_parser_nunca_apaga_o_html(tmp_path, monkeypatch, parser, erro):
    remendar(monkeypatch, "bulk", parser, _lancar(erro))

    if isinstance(erro, ValueError):
        with pytest.raises(ValueError):
            _buscar(_Sgs(), tmp_path)
    else:
        assert _buscar(_Sgs(), tmp_path) is False

    assert _em_cache(tmp_path) == []
    assert _quarentena(tmp_path) == sorted([BASIC, FULL])


def test_serie_trocada_vai_para_a_quarentena(tmp_path):
    outra = BASIC.replace(b"rie 7<", b"rie 8<")

    with pytest.raises(bulk.SeriesMismatchError):
        _buscar(_Sgs(basic=outra), tmp_path)

    assert _quarentena(tmp_path) == sorted([outra, FULL])


def test_quarentena_guarda_cada_conteudo_uma_vez_e_nao_sobrescreve(tmp_path):
    outro = _full("<tr></tr><tr></tr>")

    for full in (FULL_QUEBRADO, FULL_QUEBRADO, outro):
        _buscar(_Sgs(full=full), tmp_path)

    assert _quarentena(tmp_path) == sorted([BASIC, FULL_QUEBRADO, outro])


@pytest.mark.parametrize("parser", ["parse_metadata_basic", "parse_metadata_full"])
@pytest.mark.parametrize("erro", [MemoryError(), KeyboardInterrupt()])
def test_falha_alheia_a_pagina_deixa_o_cache(tmp_path, monkeypatch, parser, erro):
    remendar(monkeypatch, "bulk", parser, _lancar(erro))

    with pytest.raises(type(erro)):
        _buscar(_Sgs(), tmp_path)

    assert _em_cache(tmp_path) == ["000007_basic.html", "000007_full.html"]


def test_disco_cheio_ao_gravar_o_json_deixa_o_cache(tmp_path, monkeypatch):
    def cheio(*a, **kw):
        raise OSError("disco cheio")

    monkeypatch.setattr(bulk.storage, "write_combined_metadata", cheio)

    with pytest.raises(OSError):
        _buscar(_Sgs(), tmp_path)

    assert _em_cache(tmp_path) == ["000007_basic.html", "000007_full.html"]


def test_parsers_leem_bytes_sem_adivinhar_a_codificacao():
    assert parse_metadata_basic(BASIC) == parse_metadata_basic(BASIC.decode("cp1252"))
    assert parse_metadata_full(FULL) == parse_metadata_full(FULL.decode("cp1252"))
    assert parse_metadata_full(FULL).description[0].value == "Variação"


def test_series_metadata_grava_o_mesmo_json_do_lote(tmp_path, monkeypatch):
    monkeypatch.setattr(
        ScraperClient,
        "request_metadata_html",
        lambda self, series_id, progress=None: {"basic": BASIC, "full": FULL},
    )
    transporte = httpx2.MockTransport(lambda r: httpx2.Response(200, content=b"ok"))
    remendar(
        monkeypatch,
        "plugin",
        "ScraperClient",
        lambda: ScraperClient(transport=transporte),
    )
    lote = tmp_path / "lote"
    assert _buscar(_Sgs(), lote) is True

    result = CliRunner().invoke(
        plugin.app, ["series", "metadata", "7", "-o", str(tmp_path / "um")]
    )

    assert result.exit_code == 0, result.output
    (gravado,) = (tmp_path / "um").rglob("000007.json")
    assert json.loads(gravado.read_text(encoding="utf-8")) == json.loads(
        (lote / "000007.json").read_text(encoding="utf-8")
    )
