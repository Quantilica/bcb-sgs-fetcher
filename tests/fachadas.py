"""As fachadas ``bulk`` e ``plugin`` e os módulos que elas reúnem, para os testes."""

from __future__ import annotations

import importlib
from typing import Any

import pytest

MODULOS = {
    "bulk": (
        "bulk_catalog",
        "bulk_data",
        "bulk_html",
        "bulk_ids",
        "bulk_metadata",
    ),
    "plugin": ("plugin_app", "plugin_catalogo", "plugin_series"),
}


def remendar(
    monkeypatch: pytest.MonkeyPatch, fachada: str, nome: str, valor: Any
) -> None:
    """Troca ``nome`` na fachada e em todo módulo dela que o tem.

    Cada módulo enxerga os próprios globais: trocar só na fachada não muda o que o
    código dos outros chama.
    """
    modulos = [
        importlib.import_module(f"bcb_sgs_fetcher.{m}") for m in MODULOS[fachada]
    ]
    donos = [m for m in modulos if nome in vars(m)]
    assert donos, nome
    for modulo in [importlib.import_module(f"bcb_sgs_fetcher.{fachada}"), *donos]:
        monkeypatch.setattr(modulo, nome, valor)
