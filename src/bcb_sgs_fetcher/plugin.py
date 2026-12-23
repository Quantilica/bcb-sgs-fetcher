"""Typer plugin for quantilica-cli integration."""

from __future__ import annotations

import dataclasses
import datetime as dt
import signal
import threading
from pathlib import Path
from typing import Annotated, TypeGuard, get_args

import typer
from quantilica.cli.sdk import FetcherApp
from quantilica.cli.summary import SummaryRecorder
from quantilica.cli.ui import (
    get_console,
    make_batch_progress,
    setup_rich_logging,
)
from quantilica.core.registry import FetcherInfo
from quantilica.core.sync import FreshnessPolicy
from rich.markup import escape
from rich.panel import Panel
from rich.progress import (
    MofNCompleteColumn,
    Progress,
    SpinnerColumn,
    TaskID,
    TextColumn,
    TimeElapsedColumn,
)
from rich.rule import Rule
from rich.table import Table

from bcb_sgs_fetcher import (
    ScraperClient,
    SgsDataClient,
    bulk,
    extract_table_data,
    logger,
    parse_metadata_basic,
    parse_metadata_full,
    storage,
)
from bcb_sgs_fetcher.data import Period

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


@series_sub.command("sync")
def fetch(
    series_id: Annotated[
        int | None,
        typer.Argument(help="ID de uma série (omita para baixar todas)"),
    ] = None,
    output: Annotated[
        Path,
        typer.Option("-o", "--output", help="Diretório de saída"),
    ] = _DEFAULT_OUTPUT,
    frequency: Annotated[
        str | None,
        typer.Option(
            "-f",
            "--frequency",
            help="Periodicidade (D, S, M, T, Qd, A); aplica a todas.",
        ),
    ] = None,
    period: Annotated[
        str,
        typer.Option("--period", help="all (histórico) ou latest (últimas 20)"),
    ] = "all",
    ids_file: Annotated[
        Path | None,
        typer.Option("--ids-file", help="Baixar apenas os IDs deste arquivo"),
    ] = None,
    catalog_dir: Annotated[
        Path | None,
        typer.Option(
            "--catalog-dir",
            help="Dir. com arvore-grupos/series-desativadas (todas)",
        ),
    ] = None,
    skip_existing: Annotated[
        bool,
        typer.Option(
            "--skip-existing",
            help="Pular séries cujo snapshot do dia já existe",
        ),
    ] = False,
    workers: Annotated[
        int,
        typer.Option("--workers", help="Downloads concorrentes (padrão: 5)"),
    ] = 5,
    sleeptime: Annotated[
        float,
        typer.Option("--sleeptime", help="Pausa (s) por worker após cada série"),
    ] = 0.5,
    verbose: Annotated[bool, typer.Option("--verbose", help="Logs detalhados")] = False,
    summary_json: Annotated[
        Path | None,
        typer.Option(
            "--summary-json",
            help="Grava ao final um resumo JSON da coleta (total, baixadas, "
            "falhas e a causa de cada uma), no formato do 'sync' do host.",
        ),
    ] = None,
) -> None:
    """Baixar dados de todas as séries (padrão), de uma ou de uma lista."""
    setup_rich_logging(verbose, console=console)
    with SummaryRecorder(
        summary_json, fetcher=fetcher_app.name, command="sync"
    ) as recorder:
        _run_series_sync(
            recorder,
            series_id=series_id,
            output=output,
            frequency=frequency,
            period=period,
            ids_file=ids_file,
            catalog_dir=catalog_dir,
            skip_existing=skip_existing,
            workers=workers,
            sleeptime=sleeptime,
        )


def _is_period(value: str) -> TypeGuard[Period]:
    return value in get_args(Period)


def _run_series_sync(
    recorder: SummaryRecorder,
    *,
    series_id: int | None,
    output: Path,
    frequency: str | None,
    period: str,
    ids_file: Path | None,
    catalog_dir: Path | None,
    skip_existing: bool,
    workers: int,
    sleeptime: float,
) -> None:
    """Corpo do ``series sync``: preenche ``recorder`` e sai conforme o contrato."""
    if not _is_period(period):
        console.print(
            f"[red]Erro:[/red] --period inválido: {period!r} (use all ou latest)."
        )
        recorder.error = f"--period inválido: {period!r}"
        raise typer.Exit(code=1)
    if series_id is not None and ids_file is not None:
        console.print("[red]Erro:[/red] use series_id OU --ids-file, não ambos.")
        recorder.error = "series_id e --ids-file são excludentes"
        raise typer.Exit(code=1)

    cat_dir = catalog_dir or storage.get_data_dir(output, dt.date.today())
    series_freqs = bulk.build_series_freqs(
        series_id=series_id,
        ids_file=ids_file,
        catalog_dir=cat_dir,
        frequency=frequency,
    )
    if not series_freqs:
        # Sem catálogo do mês não há o que baixar: não é "tudo em dia", é
        # um sync que não fez nada. Saída 1 para quem agenda perceber.
        mensagem = (
            f"Nenhuma série encontrada em {cat_dir}. Gere o catálogo do mês com"
            " 'catalogo sync' (ou informe series_id, --ids-file ou --catalog-dir)."
        )
        logger.error(mensagem)
        console.print(f"[red]Erro:[/red] {escape(mensagem)}")
        recorder.error = mensagem
        recorder.total = 0
        raise typer.Exit(code=1)

    recorder.total = len(series_freqs)
    skipped_total = [0]
    failures: list[tuple[str, str]] = []
    dropped: dict[int, int] = {}
    try:
        import threading

        from quantilica.cli.ui import make_batch_progress, make_download_progress
        from rich.console import Group
        from rich.live import Live

        overall = make_batch_progress(console)
        file_prog = make_download_progress(console)

        with Live(Group(overall, file_prog), console=console, refresh_per_second=10):
            task = overall.add_task(
                "[cyan]0✓  0✗  0 skip[/cyan]", total=len(series_freqs)
            )
            worker_task_ids = [
                file_prog.add_task("[dim]Inativo[/dim]", total=1)
                for _ in range(workers)
            ]
            available_tasks = worker_task_ids.copy()
            active_tasks: dict[int, TaskID] = {}
            lock = threading.Lock()

            def on_start(series_id: int) -> None:
                with lock:
                    task_id = available_tasks.pop(0)
                    active_tasks[series_id] = task_id
                    file_prog.update(
                        task_id,
                        description=f"Série {series_id}",
                        completed=0,
                        total=None,
                    )

            def on_progress(
                processed: int, total: int, ok: int, failed: int, skipped: int
            ) -> None:
                skipped_total[0] = skipped
                overall.update(
                    task,
                    completed=processed,
                    description=(
                        f"[green]{ok}✓[/green]  "
                        f"[red]{failed}✗[/red]  "
                        f"[dim]{skipped} skip[/dim]"
                    ),
                )

            def on_finish(series_id: int, outcome: str) -> None:
                with lock:
                    task_id = active_tasks.pop(series_id, None)
                    if task_id is not None:
                        file_prog.update(
                            task_id,
                            description="[dim]Inativo[/dim]",
                            completed=0,
                            total=1,
                        )
                        available_tasks.append(task_id)

            def on_file_progress(series_id: int, downloaded: int, total: int) -> None:
                with lock:
                    task_id = active_tasks.get(series_id)
                    if task_id is not None:
                        file_prog.update(
                            task_id, completed=downloaded, total=total or None
                        )

            with SgsDataClient() as client:
                successful, failed_count = bulk.fetch_data_bulk(
                    series_freqs,
                    client,
                    output,
                    period=period,
                    skip_existing=skip_existing,
                    workers=workers,
                    sleeptime=sleeptime,
                    on_start=on_start,
                    on_progress=on_progress,
                    on_finish=on_finish,
                    on_file_progress=on_file_progress,
                    failures=failures,
                    dropped=dropped,
                )
    except KeyboardInterrupt:
        console.print("\n[yellow]Cancelado pelo usuário.[/yellow]")
        recorder.interrupted = True
        raise typer.Exit(code=130) from None

    recorder.succeeded = successful + skipped_total[0]
    recorder.errors = failures + [
        ("(não identificada)", "falha sem detalhe")
        for _ in range(failed_count - len(failures))
    ]
    if failed_count:
        console.print(
            f"[yellow]⚠[/yellow]  {successful} OK · [red]{failed_count} falha(s)[/red]"
        )
        for sid, causa in failures:
            console.print(f"  [red]✗[/red] série {escape(sid)}: {escape(causa)}")
    else:
        console.print(
            f"[green]✓[/green]  [bold]{successful}[/bold]"
            " série(s) baixada(s) com sucesso."
        )
    if dropped:
        console.print(
            f"[yellow]⚠[/yellow]  {sum(dropped.values())} ponto(s) descartado(s) "
            f"por data ou valor inválido em {len(dropped)} série(s): "
            + ", ".join(str(sid) for sid in sorted(dropped)[:20])
            + (" ..." if len(dropped) > 20 else "")
        )
    # Série pulada (--skip-existing: snapshot do dia já existe; ou sem dados) conta
    # como sucesso, como no cli (arquivo já atualizado conta como baixado).
    if code := sync_exit_code(successful + skipped_total[0], failed_count):
        raise typer.Exit(code)


@series_sub.command("metadata")
def metadata(
    series_id: Annotated[
        int,
        typer.Argument(help="ID da série no SGS/BCB"),
    ],
    output: Annotated[
        Path,
        typer.Option("-o", "--output", help="Diretório de saída"),
    ] = _DEFAULT_OUTPUT,
    verbose: Annotated[bool, typer.Option("--verbose", help="Logs detalhados")] = False,
) -> None:
    """Baixar metadados de uma série temporal do SGS/BCB."""
    setup_rich_logging(verbose, console=console)
    with console.status(f"[cyan]Baixando metadados da série {series_id}...[/cyan]"):
        with ScraperClient() as scraper:
            htmls = scraper.request_metadata_html(series_id=series_id)
        basic = parse_metadata_basic(htmls["basic"])
        full = parse_metadata_full(htmls["full"])
        data_dir = storage.get_data_dir(output, dt.date.today())
        meta_dir = data_dir / "metadata"
        storage.write_metadata(
            output=output,
            series_id=series_id,
            basic=dataclasses.asdict(basic),
            full=dataclasses.asdict(full),
            date=dt.date.today(),
            write_manifest=True,
        )

    lines = []
    if basic.name:
        lines.append(f"[bold]{basic.name}[/bold]")
    if basic.frequency:
        lines.append(f"Periodicidade: [cyan]{basic.frequency}[/cyan]")
    if basic.unit:
        lines.append(f"Unidade: [cyan]{basic.unit}[/cyan]")
    if basic.start_date or basic.end_date:
        lines.append(f"Período: [dim]{basic.start_date} → {basic.end_date}[/dim]")
    if basic.source:
        lines.append(f"Fonte: [dim]{basic.source}[/dim]")
    if lines:
        console.print(Panel("\n".join(lines), title=f"Série {series_id}"))
    console.print(f"[green]✓[/green] Metadados salvos em [dim]{meta_dir}[/dim]")


@catalogo_sub.command("arvore-grupos")
def arvore_grupos_cmd(
    output: Annotated[
        Path,
        typer.Option("-o", "--output", help="Diretório de saída"),
    ] = _DEFAULT_OUTPUT,
    sleeptime: Annotated[
        float,
        typer.Option(
            "--sleeptime",
            help="Segundos de espera entre requisições",
        ),
    ] = 10.0,
    verbose: Annotated[bool, typer.Option("--verbose", help="Logs detalhados")] = False,
) -> None:
    """Baixar a árvore de grupos e listas de séries do SGS/BCB."""
    setup_rich_logging(verbose, console=console)
    dest_dir = storage.get_data_dir(output, dt.date.today()) / "arvore-grupos"
    with Progress(
        SpinnerColumn(),
        TextColumn("[progress.description]{task.description}"),
        MofNCompleteColumn(),
        TimeElapsedColumn(),
        console=console,
    ) as progress:
        task = progress.add_task("[cyan]Iniciando...[/cyan]", total=None)
        sub_task = progress.add_task("[dim]Buscando páginas...[/dim]", total=None)

        def on_grupo(nome: str, done: int, total: int) -> None:
            progress.update(
                task,
                completed=done,
                total=total,
                description=f"[cyan]{nome[:40]}[/cyan]",
            )

        def on_subgrupo_page(nome: str, page: int, total_pages: int) -> None:
            progress.update(
                sub_task,
                completed=page,
                total=total_pages,
                description=f"[dim]{nome[:30]}[/dim]",
            )

        with ScraperClient() as scraper:
            bulk.fetch_arvore_grupos(
                scraper,
                dest_dir,
                sleeptime=sleeptime,
                on_grupo=on_grupo,
                on_subgrupo_page=on_subgrupo_page,
            )

    console.print(f"[green]✓[/green] Árvore de grupos salva em [dim]{dest_dir}[/dim]")


@catalogo_sub.command("series-desativadas")
def series_desativadas_cmd(
    output: Annotated[
        Path,
        typer.Option("-o", "--output", help="Diretório de saída"),
    ] = _DEFAULT_OUTPUT,
    sleeptime: Annotated[
        float,
        typer.Option(
            "--sleeptime",
            help="Segundos de espera entre requisições",
        ),
    ] = 10.0,
    verbose: Annotated[bool, typer.Option("--verbose", help="Logs detalhados")] = False,
) -> None:
    """Baixar todas as séries desativadas do SGS/BCB."""
    setup_rich_logging(verbose, console=console)
    dest_dir = storage.get_data_dir(output, dt.date.today()) / "series-desativadas"
    with make_batch_progress(console) as progress:
        task = progress.add_task("[cyan]Séries desativadas[/cyan]", total=None)

        def on_page(page: int, n_pages: int) -> None:
            progress.update(task, completed=page, total=n_pages)

        with ScraperClient() as scraper:
            bulk.fetch_series_desativadas(
                scraper,
                dest_dir,
                sleeptime=sleeptime,
                on_page=on_page,
            )

    console.print(
        f"[green]✓[/green] Séries desativadas salvas em [dim]{dest_dir}[/dim]"
    )


@catalogo_sub.command("metadata-bulk")
def metadata_bulk_cmd(
    ids_file: Annotated[
        Path | None,
        typer.Option(
            "--ids-file",
            help="Arquivo com IDs de séries (um por linha)",
        ),
    ] = None,
    series_id: Annotated[
        list[int] | None,
        typer.Option(
            "--series-id",
            help="ID de série (repita para múltiplos)",
        ),
    ] = None,
    output: Annotated[
        Path,
        typer.Option("-o", "--output", help="Diretório de saída"),
    ] = _DEFAULT_OUTPUT,
    sleeptime: Annotated[
        float,
        typer.Option(
            "--sleeptime",
            help="Segundos de espera entre requisições",
        ),
    ] = 10.0,
    skip_existing: Annotated[
        bool,
        typer.Option(
            "--skip-existing",
            help="Pular séries que já têm JSON de metadados no disco",
        ),
    ] = False,
    workers: Annotated[
        int,
        typer.Option("--workers", help="Downloads concorrentes (padrão: 4)"),
    ] = 4,
    verbose: Annotated[bool, typer.Option("--verbose", help="Logs detalhados")] = False,
) -> None:
    """Baixar metadados de múltiplas séries do SGS/BCB."""
    setup_rich_logging(verbose, console=console)

    ids: list[int] = list(series_id or [])
    if ids_file is not None:
        ids += [
            int(line.strip())
            for line in ids_file.read_text().splitlines()
            if line.strip()
        ]

    if not ids:
        console.print(
            "[red]Erro:[/red] forneça --ids-file ou pelo menos um --series-id.",
        )
        raise typer.Exit(code=1)

    dest_dir = storage.get_data_dir(output, dt.date.today()) / "metadata"
    import threading

    from quantilica.cli.ui import make_batch_progress, make_download_progress
    from rich.console import Group
    from rich.live import Live

    overall = make_batch_progress(console)
    file_prog = make_download_progress(console)

    with Live(Group(overall, file_prog), console=console, refresh_per_second=10):
        task = overall.add_task("[cyan]0✓  0✗  0 skip[/cyan]", total=len(ids))
        worker_task_ids = [
            file_prog.add_task("[dim]Inativo[/dim]", total=1) for _ in range(workers)
        ]
        available_tasks = worker_task_ids.copy()
        active_tasks: dict[int, TaskID] = {}
        lock = threading.Lock()

        def on_start(series_id: int) -> None:
            with lock:
                task_id = available_tasks.pop(0)
                active_tasks[series_id] = task_id
                file_prog.update(
                    task_id,
                    description=f"Metadados {series_id}",
                    completed=0,
                    total=None,
                )

        def on_progress(
            processed: int, total: int, ok: int, failed: int, skipped: int
        ) -> None:
            overall.update(
                task,
                completed=processed,
                description=(
                    f"[green]{ok}✓[/green]  "
                    f"[red]{failed}✗[/red]  "
                    f"[dim]{skipped} skip[/dim]"
                ),
            )

        def on_finish(series_id: int, outcome: str) -> None:
            with lock:
                task_id = active_tasks.pop(series_id, None)
                if task_id is not None:
                    file_prog.update(
                        task_id, description="[dim]Inativo[/dim]", completed=0, total=1
                    )
                    available_tasks.append(task_id)

        def on_file_progress(series_id: int, downloaded: int, total: int) -> None:
            with lock:
                task_id = active_tasks.get(series_id)
                if task_id is not None:
                    file_prog.update(task_id, completed=downloaded, total=total or None)

        scraper = ScraperClient()
        try:
            successful, failed_count = bulk.fetch_metadata_bulk(
                ids,
                scraper,
                dest_dir,
                sleeptime=sleeptime,
                skip_existing=skip_existing,
                workers=workers,
                on_start=on_start,
                on_progress=on_progress,
                on_finish=on_finish,
                on_file_progress=on_file_progress,
            )
        finally:
            scraper.close()

    if failed_count:
        console.print(
            f"[yellow]⚠[/yellow]  {successful} OK · [red]{failed_count} falha(s)[/red]"
        )
    else:
        console.print(
            f"[green]✓[/green]  [bold]{successful}[/bold] séries baixadas com sucesso."
        )


@catalogo_sub.command("extract-ids")
def extract_ids_cmd(
    output: Annotated[
        Path,
        typer.Option("-o", "--output", help="Diretório de dados"),
    ] = _DEFAULT_OUTPUT,
    ids_file: Annotated[
        Path | None,
        typer.Option(
            "--ids-file",
            help="Arquivo de saída (padrão: <output>/bcb-sgs_YYYY-MM/ids.txt)",
        ),
    ] = None,
    verbose: Annotated[bool, typer.Option("--verbose", help="Logs detalhados")] = False,
) -> None:
    """Extrair IDs dos HTMLs baixados (arvore-grupos + series-desativadas)."""
    setup_rich_logging(verbose, console=console)
    data_dir = storage.get_data_dir(output, dt.date.today())
    with console.status("[cyan]Extraindo IDs dos HTMLs...[/cyan]"):
        ids = bulk.extract_ids_from_data_dir(data_dir)
    if not ids:
        console.print(f"[red]Erro:[/red] Nenhum ID encontrado em {data_dir}")
        raise typer.Exit(code=1)
    outfile = ids_file or (data_dir / "ids.txt")
    outfile.parent.mkdir(parents=True, exist_ok=True)
    outfile.write_text("\n".join(str(i) for i in ids) + "\n")
    console.print(
        f"[green]✓[/green] [bold]{len(ids)}[/bold] IDs únicos → [dim]{outfile}[/dim]"
    )


@catalogo_sub.command("sync")
def pipeline_cmd(
    output: Annotated[
        Path,
        typer.Option("-o", "--output", help="Diretório de saída"),
    ] = _DEFAULT_OUTPUT,
    sleeptime: Annotated[
        float,
        typer.Option(
            "--sleeptime",
            help="Segundos de espera entre requisições (padrão: 10)",
        ),
    ] = 10.0,
    skip_existing: Annotated[
        bool,
        typer.Option(
            "--skip-existing",
            help="Pular séries que já têm JSON de metadados no disco",
        ),
    ] = False,
    workers: Annotated[
        int,
        typer.Option("--workers", help="Downloads concorrentes (padrão: 4)"),
    ] = 4,
    max_runtime: Annotated[
        float | None,
        typer.Option(
            "--max-runtime",
            min=1,
            help=(
                "Segundos de execução do passo 4: ao esgotar, para de iniciar séries, "
                "deixa as em andamento terminarem e sai com 3 (parcial; 1 se nada "
                "novo baixou). Combine com --skip-existing para retomar na próxima "
                "rodada. Sem a opção, só o SIGTERM interrompe."
            ),
        ),
    ] = None,
    verbose: Annotated[bool, typer.Option("--verbose", help="Logs detalhados")] = False,
) -> None:
    """Sincronizar o catálogo completo de metadados do SGS/BCB (4 passos).

    Com --skip-existing a rodada retoma o passo 4 de onde a anterior parou
    (no mesmo mês). SIGTERM e --max-runtime encerram com elegância: nada
    fica pela metade em disco e o código de saída é 3 quando houve progresso.
    """
    setup_rich_logging(verbose, console=console)
    data_dir = storage.get_data_dir(output, dt.date.today())

    results: dict[str, str] = {}
    # Falha dos passos 1 e 2 deixa o catálogo incompleto: vira código de saída
    # diferente de 0 no fim (diferente da falha de metadados do passo 4).
    step_errors: dict[str, str] = {}

    def _step_failed(step: str, exc: Exception) -> None:
        causa = f"{type(exc).__name__}: {exc}"
        step_errors[step] = causa
        results[step] = f"[red]✗ {escape(causa)}[/red]"
        logger.error(
            "catalogo sync: o passo '%s' falhou (%s); o catálogo do mês pode "
            "estar incompleto.",
            step,
            causa,
        )

    # --- Passo 1 ---
    console.print(Rule("[bold]Passo 1/4: Árvore de grupos[/bold]"))
    with Progress(
        SpinnerColumn(),
        TextColumn("[progress.description]{task.description}"),
        MofNCompleteColumn(),
        TimeElapsedColumn(),
        console=console,
    ) as progress:
        task = progress.add_task("[cyan]Iniciando...[/cyan]", total=None)
        sub_task = progress.add_task("[dim]Buscando páginas...[/dim]", total=None)

        def on_grupo(nome: str, done: int, total: int) -> None:
            progress.update(
                task,
                completed=done,
                total=total,
                description=f"[cyan]{nome[:40]}[/cyan]",
            )

        def on_subgrupo_page(nome: str, page: int, total_pages: int) -> None:
            progress.update(
                sub_task,
                completed=page,
                total=total_pages,
                description=f"[dim]{nome[:30]}[/dim]",
            )

        with ScraperClient() as scraper:
            try:
                bulk.fetch_arvore_grupos(
                    scraper,
                    data_dir / "arvore-grupos",
                    sleeptime=sleeptime,
                    on_grupo=on_grupo,
                    on_subgrupo_page=on_subgrupo_page,
                )
                results["Árvore de grupos"] = "[green]✓[/green]"
            except Exception as exc:
                _step_failed("Árvore de grupos", exc)

    # --- Passo 2 ---
    console.print(Rule("[bold]Passo 2/4: Séries desativadas[/bold]"))
    from quantilica.cli.ui import make_batch_progress

    with make_batch_progress(console) as progress:
        task = progress.add_task("[cyan]Séries desativadas[/cyan]", total=None)

        def on_page(page: int, n_pages: int) -> None:
            progress.update(task, completed=page, total=n_pages)

        with ScraperClient() as scraper:
            try:
                bulk.fetch_series_desativadas(
                    scraper,
                    data_dir / "series-desativadas",
                    sleeptime=sleeptime,
                    on_page=on_page,
                )
                results["Séries desativadas"] = "[green]✓[/green]"
            except Exception as exc:
                _step_failed("Séries desativadas", exc)

    # --- Passo 3 ---
    console.print(Rule("[bold]Passo 3/4: Extração de IDs[/bold]"))
    with console.status("[cyan]Extraindo IDs...[/cyan]"):
        ids = bulk.extract_ids_from_data_dir(data_dir)
    if not ids:
        console.print(
            f"[red]Erro:[/red] Nenhum ID extraído de [dim]{data_dir}[/dim]"
            " — verifique erros de conteúdo/sessão nos passos 1 e 2 acima"
            " e rode 'catalogo sync' novamente."
        )
        logger.error(
            "catalogo sync: nenhum ID extraído de %s%s",
            data_dir,
            f" (passos com falha: {', '.join(step_errors)})" if step_errors else "",
        )
        raise typer.Exit(code=1)
    ids_file = data_dir / "ids.txt"
    ids_file.parent.mkdir(parents=True, exist_ok=True)
    ids_file.write_text("\n".join(str(i) for i in ids) + "\n")
    results["Extração de IDs"] = f"[bold]{len(ids)}[/bold] IDs"
    console.print(
        f"[green]✓[/green] [bold]{len(ids)}[/bold] IDs únicos"
        f" salvos em [dim]{ids_file}[/dim]"
    )

    # --- Passo 4 ---
    console.print(Rule("[bold]Passo 4/4: Metadados[/bold]"))
    import threading

    from quantilica.cli.ui import make_batch_progress, make_download_progress
    from rich.console import Group
    from rich.live import Live

    overall = make_batch_progress(console)
    file_prog = make_download_progress(console)

    with Live(Group(overall, file_prog), console=console, refresh_per_second=10):
        task = overall.add_task("[cyan]0✓  0✗  0 skip[/cyan]", total=len(ids))
        worker_task_ids = [
            file_prog.add_task("[dim]Inativo[/dim]", total=1) for _ in range(workers)
        ]
        available_tasks = worker_task_ids.copy()
        active_tasks: dict[int, TaskID] = {}
        lock = threading.Lock()

        def on_start(series_id: int) -> None:
            with lock:
                task_id = available_tasks.pop(0)
                active_tasks[series_id] = task_id
                file_prog.update(
                    task_id,
                    description=f"Metadados {series_id}",
                    completed=0,
                    total=None,
                )

        def on_progress(
            processed: int, total: int, ok: int, failed: int, skipped: int
        ) -> None:
            overall.update(
                task,
                completed=processed,
                description=(
                    f"[green]{ok}✓[/green]  "
                    f"[red]{failed}✗[/red]  "
                    f"[dim]{skipped} skip[/dim]"
                ),
            )

        def on_finish(series_id: int, outcome: str) -> None:
            with lock:
                task_id = active_tasks.pop(series_id, None)
                if task_id is not None:
                    file_prog.update(
                        task_id, description="[dim]Inativo[/dim]", completed=0, total=1
                    )
                    available_tasks.append(task_id)

        def on_file_progress(series_id: int, downloaded: int, total: int) -> None:
            with lock:
                task_id = active_tasks.get(series_id)
                if task_id is not None:
                    file_prog.update(task_id, completed=downloaded, total=total or None)

        try:
            scraper = ScraperClient()
        except Exception as exc:
            console.print(
                f"[red]Erro:[/red] sessão do SGS indisponível ({exc}); os passos "
                "1 a 3 ficaram em disco, rode 'catalogo sync --skip-existing' "
                "de novo."
            )
            raise typer.Exit(code=1) from exc
        stop_event = threading.Event()
        tallies = {"processed": 0, "skipped": 0}

        def on_progress_tally(
            processed: int, total: int, ok: int, failed: int, skipped: int
        ) -> None:
            tallies["processed"] = processed
            tallies["skipped"] = skipped
            on_progress(processed, total, ok, failed, skipped)

        def _request_stop(signum: int, _frame: object) -> None:
            if not stop_event.is_set():
                logger.warning(
                    "Sinal %d recebido — concluindo as séries em andamento e "
                    "encerrando (retome com --skip-existing).",
                    signum,
                )
            stop_event.set()

        def _deadline_reached() -> None:
            logger.warning(
                "Tempo máximo (%ss) esgotado — concluindo as séries em "
                "andamento e encerrando (retome com --skip-existing).",
                max_runtime,
            )
            stop_event.set()

        previous_handler = None
        timer: threading.Timer | None = None
        if threading.current_thread() is threading.main_thread():
            previous_handler = signal.signal(signal.SIGTERM, _request_stop)
        if max_runtime is not None:
            timer = threading.Timer(max_runtime, _deadline_reached)
            timer.daemon = True
            timer.start()
        try:
            successful, failed_count = bulk.fetch_metadata_bulk(
                ids,
                scraper,
                data_dir / "metadata",
                sleeptime=sleeptime,
                skip_existing=skip_existing,
                workers=workers,
                on_start=on_start,
                on_progress=on_progress_tally,
                on_finish=on_finish,
                on_file_progress=on_file_progress,
                stop_event=stop_event,
            )
        finally:
            if timer is not None:
                timer.cancel()
            if previous_handler is not None:
                signal.signal(signal.SIGTERM, previous_handler)
            scraper.close()

    if failed_count:
        results["Metadados"] = (
            f"[green]{successful}✓[/green]  [red]{failed_count}✗[/red]"
        )
    else:
        results["Metadados"] = f"[green]{successful}✓[/green]"

    # --- Resumo final ---
    console.print(Rule("[bold]Resumo do pipeline[/bold]"))
    summary = Table(show_header=True, header_style="bold")
    summary.add_column("Passo", style="cyan")
    summary.add_column("Resultado")
    for step, result in results.items():
        summary.add_row(step, result)
    console.print(summary)

    if stop_event.is_set():
        pending = len(ids) - tallies["processed"]
        console.print(
            f"[yellow]⚠[/yellow]  Interrompido com {pending} série(s) "
            "pendente(s) de metadados. Rode 'catalogo sync --skip-existing' "
            "no mesmo mês para continuar de onde parou."
        )
        raise typer.Exit(code=interrupted_exit_code(successful))

    if step_errors:
        # O resto seguiu com o conjunto incompleto: parcial (3) se algo foi
        # baixado ou já estava pronto; 1 se não houve resultado nenhum.
        progresso = successful + tallies["skipped"] > 0
        console.print(
            "[yellow]⚠[/yellow]  Falha nos passos: "
            f"{escape(', '.join(step_errors))}. O catálogo pode estar "
            "incompleto; rode 'catalogo sync' de novo."
        )
        raise typer.Exit(code=EXIT_SYNC_PARTIAL if progresso else 1)


@series_sub.command("search")
def search(
    text: Annotated[str, typer.Argument(help="Texto de busca")],
    verbose: Annotated[bool, typer.Option("--verbose", help="Logs detalhados")] = False,
) -> None:
    """Buscar séries no SGS/BCB por texto."""
    from bs4 import BeautifulSoup

    setup_rich_logging(verbose, console=console)
    with console.status(f'[cyan]Buscando "{text}"...[/cyan]'):
        with ScraperClient() as scraper:
            html = scraper.search_series_by_text(text)
    soup = BeautifulSoup(html, "lxml")
    table = soup.find("table")
    if table is None:
        console.print("[yellow]Nenhum resultado encontrado.[/yellow]")
        return
    rows = extract_table_data(table)
    if not rows:
        console.print("[yellow]Nenhum resultado encontrado.[/yellow]")
        return

    result_table = Table(
        title=f'Resultados para "{text}"',
        show_header=True,
        header_style="bold",
    )
    result_table.add_column("ID", style="cyan", justify="right")
    result_table.add_column("Nome", style="green")
    for row in rows:
        result_table.add_row(str(row.series_id), row.name_index or "")
    console.print(result_table)
