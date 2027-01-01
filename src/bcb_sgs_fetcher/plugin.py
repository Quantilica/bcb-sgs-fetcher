"""Typer plugin for quantilica-cli integration."""

# Fachada e entry point: os comandos se registram ao importar plugin_series e
# plugin_catalogo.
# ruff: noqa: F401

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
from bcb_sgs_fetcher.plugin_app import (
    _DEFAULT_OUTPUT,
    EXIT_SYNC_PARTIAL,
    BcbSgsFetcherApp,
    app,
    bcb_list_datasets,
    bcb_path_builder,
    catalogo_sub,
    console,
    fetcher_app,
    interrupted_exit_code,
    series_sub,
    sync_exit_code,
)
from bcb_sgs_fetcher.plugin_catalogo import (
    arvore_grupos_cmd,
    extract_ids_cmd,
    metadata_bulk_cmd,
    pipeline_cmd,
    series_desativadas_cmd,
)
from bcb_sgs_fetcher.plugin_series import (
    _is_period,
    _run_series_sync,
    fetch,
    metadata,
    search,
)
