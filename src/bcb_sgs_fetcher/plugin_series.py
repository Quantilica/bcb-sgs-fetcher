"""Comandos ``series``: sync, metadata e search."""

from __future__ import annotations

import dataclasses
import datetime as dt
from pathlib import Path
from typing import Annotated, TypeGuard, get_args

import typer
from quantilica.cli.summary import SummaryRecorder
from quantilica.cli.ui import (
    setup_rich_logging,
)
from rich.markup import escape
from rich.panel import Panel
from rich.progress import (
    TaskID,
)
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
from bcb_sgs_fetcher.encoding import decode_page
from bcb_sgs_fetcher.plugin_app import (
    _DEFAULT_OUTPUT,
    console,
    fetcher_app,
    series_sub,
    sync_exit_code,
)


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
    soup = BeautifulSoup(decode_page(html), "lxml")  # o SGS não declara charset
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
