"""Caracteres de 0x80 a 0x9F das páginas do SGS (cp1252)."""

from __future__ import annotations

import httpx2
import pytest
from typer.testing import CliRunner

from bcb_sgs_fetcher import (
    ScraperClient,
    bulk,
    looks_like_session_expired,
    parse_metadata_basic,
    parse_metadata_full,
    plugin,
)
from bcb_sgs_fetcher.scraper import SESSION_EXPIRED_MARKERS

from .fachadas import remendar

# O que o SGS de fato manda: aspas, marcador, travessões, apóstrofos e euro.
SGS = "“a” • b – c — ‘d’ €"
_VAZIA = "<table><tr><td>h</td></tr></table>"


def _pagina(corpo: str) -> bytes:
    return f"<html><body>{corpo}</body></html>".encode("cp1252")


def test_decode_page_le_cp1252_e_nunca_falha():
    from bcb_sgs_fetcher.encoding import decode_page

    sem_definicao = {0x81, 0x8D, 0x8F, 0x90, 0x9D}
    texto = decode_page(bytes(range(256)))

    assert len(texto) == 256
    for byte, caractere in enumerate(texto):
        codec = "latin-1" if byte in sem_definicao else "cp1252"
        assert caractere == bytes([byte]).decode(codec), hex(byte)


def test_metadados_basicos():
    pagina = _pagina(
        "<table><tr><td>Dados básicos da série 7</td></tr>"
        f"<tr><td>Nome abreviado</td><td>{SGS}</td>"
        f"<td>Full name</td><td>{SGS}</td></tr>"
        "<tr><td>Cadeia de temas</td>"
        f'<td><span class="textoPequeno">{SGS}<br/><b>Fim</b></span></td></tr></table>'
    )

    dados = parse_metadata_basic(pagina)

    assert dados.name_abbreviated == SGS
    assert dados.name_english == SGS
    assert dados.theme_hierarchy == [SGS, "Fim"]


# O byte 0x96 e a entidade numérica &#150; viram o mesmo travessão.
@pytest.mark.parametrize("travessao", ["–", "&#150;"], ids=["byte", "entidade"])
def test_metadados_completos(travessao):
    tabela = "<table><tr><td>h</td></tr><tr><td>c</td><td>{}</td></tr></table>"
    texto = f"“a” {travessao} b"
    pagina = _pagina(
        "<center><table><tr><td>02/01/2024</td></tr></table>"
        + tabela.format(texto)
        + tabela.format(f"<p>{texto}</p>")
        + _VAZIA
        + tabela.format(texto)
        + "</center>"
    )

    dados = parse_metadata_full(pagina)

    assert dados.provider_data[0].value == "“a” – b"
    assert dados.description[0].value.strip() == "“a” – b"
    assert dados.dissemination_formats[0].value == "“a” – b"


def _listagem(nome: str) -> bytes:
    colunas = [
        "Sel.", "Cód.", "Nome completo", "Unid.", "Per.",
        "Início dd/MM/aaaa", "Últ. valor", "Fonte", "Esp.", "Met.",
    ]  # fmt: skip
    valores = ["x", "1", nome, "u", "M", "01/01/2000", "-", "BCB", "N", "m"]
    cabecalho = "".join(f"<th>{c}</th>" for c in colunas)
    linha = "".join(f"<td>{v}</td>" for v in valores)
    return _pagina(
        f'<table id="tabelaSeries"><thead><tr>{cabecalho}</tr></thead>'
        f"<tr>{linha}</tr></table>"
    )


def test_series_search(monkeypatch):
    monkeypatch.setattr(
        ScraperClient,
        "search_series_by_text",
        lambda self, texto: _listagem("“Câmbio” – venda"),
    )
    transporte = httpx2.MockTransport(lambda r: httpx2.Response(200, content=b"ok"))
    remendar(
        monkeypatch,
        "plugin",
        "ScraperClient",
        lambda: ScraperClient(transport=transporte),
    )

    result = CliRunner().invoke(plugin.app, ["series", "search", "cambio"])

    assert result.exit_code == 0, result.output
    assert "“Câmbio” – venda" in result.output


def test_nome_de_subgrupo_na_arvore(tmp_path):
    class _Sgs:
        def get_grupos_principais(self):
            return _pagina(
                "<table><tr><td><a href=\"javascript:parent.montarArvoreGrupos('a',"
                '10,1,0)">Grupo – A</a></td></tr></table>'
            )

        def get_arvore_grupo(self, id_grupo, seq_grupo):
            return _pagina(
                "<a href=\"javascript:selecionarGrupoLink(20, 'Sub – B');\">s</a>"
            )

        def get_grupo_series(self, grupo_id):
            return _listagem("x")

    bulk.fetch_arvore_grupos(_Sgs(), tmp_path, sleeptime=0)

    assert (tmp_path / "0010-Grupo – A" / "0020-Sub – B_001.html").exists()


@pytest.mark.parametrize("marcador", SESSION_EXPIRED_MARKERS)
def test_marcadores_de_sessao_continuam_valendo(marcador):
    pagina = f"<html>“x” Š {marcador}</html>".encode("cp1252")

    assert looks_like_session_expired(content=pagina)
