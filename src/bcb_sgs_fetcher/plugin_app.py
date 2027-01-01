"""App Typer do plugin, os subcomandos e o contrato de códigos de saída."""

from __future__ import annotations

from pathlib import Path

import typer
from quantilica.cli.sdk import FetcherApp
from quantilica.cli.ui import (
    get_console,
)
from quantilica.core.registry import FetcherInfo
from quantilica.core.sync import FreshnessPolicy

_DEFAULT_OUTPUT = Path("/data/bcb-sgs")


def bcb_list_datasets(group: str) -> list[dict]:
    return []


def bcb_path_builder(output_dir: Path, entry: dict, last_modified) -> Path:
    return output_dir / entry.get("id", "unknown")


class BcbSgsFetcherApp(FetcherApp):
    def _build_commands(self) -> None:
        # Override to avoid creating default sync/list commands
        pass


fetcher_app = BcbSgsFetcherApp(
    name="bcb-sgs",
    help="Dados do SGS/BCB (séries temporais).",
    info=FetcherInfo(
        id="bcb-sgs",
        nome="BCB - Sistema Gerenciador de Séries Temporais (SGS)",
        aliases=("bcb",),
        orgao="Banco Central do Brasil (BCB)",
        licenca="Open Data Commons Open Database License (ODbL)",
        homepage="https://www.bcb.gov.br/estatisticas/tabelaestatistica",
        cadencia="daily",
        dominio="macroeconomia",
    ),
    groups_dict={},
    aliases_dict={},
    list_datasets=bcb_list_datasets,
    path_builder=bcb_path_builder,
    default_output=_DEFAULT_OUTPUT,
    # API JSON sem HEAD/ETag confiável: sem sondagem remota (F3).
    freshness_policy=FreshnessPolicy.REMOTE_ONLY,
)

app = fetcher_app.app
series_sub = typer.Typer(help="Operações por série (dados, metadados, busca).")
catalogo_sub = typer.Typer(
    help="Catálogo de metadados do SGS/BCB (sync completo e passos)."
)
app.add_typer(series_sub, name="series")
app.add_typer(catalogo_sub, name="catalogo")
console = get_console()


# Mesmo contrato do ``sync`` do ``FetcherApp`` (quantilica-cli >= 0.19.0,
# ``EXIT_SYNC_PARTIAL``): 3 = parte das séries baixou e parte falhou; 1 = nenhuma
# baixou; 0 = sem falhas. Definido aqui para não exigir a versão nova do host.
# Vale para ``series sync``. ``catalogo sync`` tolera falhas de metadados por
# desenho (passo 4: série sem metadados não derruba a rodada, a próxima com
# ``--skip-existing`` repete), mas falha dos passos 1 e 2 (árvore de grupos e
# séries desativadas) deixa o conjunto incompleto e sai com 3 (ou 1).
EXIT_SYNC_PARTIAL = 3


def interrupted_exit_code(successful: int) -> int:
    """Código de saída do ``catalogo sync`` cortado por tempo ou por sinal.

    ``3`` (``EXIT_SYNC_PARTIAL``) quando houve progresso nesta rodada: o que
    baixou está íntegro em disco e uma nova rodada com ``--skip-existing``
    continua de onde parou. ``1`` quando nada novo baixou.
    """
    return EXIT_SYNC_PARTIAL if successful > 0 else 1


def sync_exit_code(successful: int, failed: int) -> int:
    """Código de saída do ``series sync`` dadas as séries baixadas e as que falharam."""
    if not failed:
        return 0
    return EXIT_SYNC_PARTIAL if successful > 0 else 1
