"""Bulk orchestration helpers for batch-fetching from BCB SGS.

These functions implement the full metadata pipeline workflow so it
can be reproduced using ``bcb-sgs-fetcher`` alone, without a database.

Each :class:`~bcb_sgs_fetcher.scraper.ScraperClient` method already
carries ``quantilica-core`` retry decorators, so no additional retry
wrapper is needed here.
"""

# Fachada: os corpos vivem nos módulos bulk_*; aqui só se reexportam os nomes.
# ruff: noqa: F401

from __future__ import annotations

import dataclasses
import datetime as dt
import json
import re
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from bs4 import BeautifulSoup
from quantilica.core.http import RateLimiter
from quantilica.core.manifests import (
    DownloadManifest,
    manifest_sidecar_path,
    write_manifest_sidecar,
)

from . import logger, storage
from .bulk_catalog import (
    _fetch_grupo_series_pages,
    fetch_arvore_grupos,
    fetch_series_desativadas,
)
from .bulk_data import fetch_data_bulk
from .bulk_html import (
    _DIAGNOSTIC_SNIPPET_LIMIT,
    _diagnostic_snippet,
    _parse_validated_html,
)
from .bulk_ids import (
    _collect_freqs,
    _extract_rows_individually,
    build_series_freqs,
    extract_ids_from_data_dir,
    extract_series_freq_map_from_data_dir,
)
from .bulk_metadata import (
    _MAX_SESSION_BACKOFF_INTERVAL,
    _RENEW_BACKOFF_BASE,
    _RENEW_BACKOFF_MAX,
    SeriesMismatchError,
    _fetch_one_metadata,
    _metadata_url,
    _unlink_artifact,
    fetch_metadata_bulk,
    metadata_is_done,
)
from .constants import BASIC, FULL
from .data import Period, SgsDataClient
from .models import GrupoSeriesRow
from .reader import arvore_grupos as ag_reader
from .reader import table_utils
from .reader.metadata import parse_metadata_basic, parse_metadata_full
from .scraper import ScraperClient, looks_like_session_expired
