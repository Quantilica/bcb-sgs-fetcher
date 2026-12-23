"""Client for the public BCB SGS JSON API (``api.bcb.gov.br``).

Public surface:

- :class:`SgsDataClient` — context-manager client that wraps a
  ``quantilica.core.HttpClient`` and exposes the high-level
  :meth:`SgsDataClient.fetch_series_data` method, which returns
  :class:`~bcb_sgs_fetcher.models.SeriesPoint` instances.
- :func:`fetch_series_data` and :func:`get_daily_series` — module-level
  helpers that accept an existing ``HttpClient`` for callers that already
  manage their own session.
"""

import datetime as dt
import os
from collections.abc import Callable
from decimal import Decimal, InvalidOperation
from types import TracebackType
from typing import Literal

import httpx2
from quantilica.core.exceptions import FetchError
from quantilica.core.http import HttpClient, HttpStatusError, resolve_verify_from_env

from . import logger
from .models import SeriesPoint

API_BASE_URL = "https://api.bcb.gov.br/dados/serie/bcdata.sgs."

# Earliest year the retroactive daily walk will probe — a crash guard;
# the API normally signals the series start with a 404 long before this.
_MIN_DAILY_YEAR = 1900

# Consecutive empty years (empty list or 404) that end the backward daily
# walk. One empty year in the middle of a history (a series discontinued and
# resumed) must not cut the older data; a few in a row mean the series start
# was passed, and the limit keeps an ended series from costing hundreds of
# requests.
_MAX_EMPTY_YEARS = 3

# Examples of dropped points quoted in the per-series warning.
_DROPPED_EXAMPLES = 2

# Request timeout of the data client when neither the caller nor
# ``QUANTILICA_HTTP_TIMEOUT`` sets one.
_DEFAULT_TIMEOUT = 60.0

Period = Literal["all", "latest"]


def _default_http_client() -> HttpClient:
    """Host default client (``QUANTILICA_HTTP_*``, SSL, CA), with a core fallback."""
    try:
        from quantilica.cli.sdk import default_client
    except ImportError:  # standalone CLI, without the host installed
        return HttpClient(verify=resolve_verify_from_env(), emulate_browser=True)
    return default_client()


def get_url(series_id: int, period: Period = "all") -> str:
    """Build the URL for fetching a series.

    ``period="all"`` returns the full history. ``period="latest"``
    returns the last 20 observations.

    Args:
        series_id: BCB SGS series identifier.
        period: "all" or "latest".

    Returns:
        str: The URL for fetching the series data.
    """
    if period == "all":
        latest = ""
    elif period == "latest":
        latest = "/ultimos/20"
    else:
        raise ValueError(f"Invalid period {period!r}")
    return f"{API_BASE_URL}{series_id}/dados{latest}?formato=json"


def _get_json(
    url: str, client: HttpClient, progress: Callable[[int, int], None] | None = None
) -> list[dict[str, str | None]]:
    """GET ``url`` and return the parsed JSON, asserting it is a list."""
    logger.info("Requesting data from %s", url)
    data = client.get_json(url, progress=progress)
    if not isinstance(data, list):
        raise ValueError(f"Unexpected response format: {data}")
    return data


def _is_not_found(exc: BaseException) -> bool:
    """True only for the HTTP 404 the API uses for "no data here"."""
    return isinstance(exc, HttpStatusError) and exc.status_code == 404


class SeriesPoints(list[SeriesPoint]):
    """Points of a series, plus how many raw records were dropped as invalid.

    Behaves as the plain ``list`` it extends; ``dropped`` is ``0`` when every
    record parsed.
    """

    dropped: int = 0


def _parse_point(
    raw: dict[str, str | None],
) -> tuple[dt.date, Decimal | None, dt.date | None]:
    """Parse the date, value and end date of a raw record.

    Raises:
        ValueError, TypeError, KeyError, InvalidOperation: when the record
            has no valid ``data`` or ``valor``.
    """
    raw_date = raw["data"]
    if raw_date is None:
        raise ValueError("campo 'data' ausente")
    point_date = dt.datetime.strptime(raw_date, "%d/%m/%Y").date()
    data_fim = raw.get("dataFim")
    point_date_end = (
        dt.datetime.strptime(data_fim, "%d/%m/%Y").date() if data_fim else None
    )
    valor = raw["valor"]
    point_value = Decimal(valor) if valor else None
    return point_date, point_value, point_date_end


def _parse_points(
    raw_points: list[dict[str, str | None]], series_id: int
) -> SeriesPoints:
    """Convert raw API records into points, counting the invalid ones.

    A record whose date or value cannot be parsed is not kept (the stored
    schema has no place for it), but it is never silent: one warning per
    series gives the count and the first examples, and the count stays in
    :attr:`SeriesPoints.dropped`.
    """
    points = SeriesPoints()
    examples: list[str] = []
    for raw in raw_points:
        try:
            point_date, point_value, point_date_end = _parse_point(raw)
        except (ValueError, TypeError, KeyError, InvalidOperation) as e:
            points.dropped += 1
            if len(examples) < _DROPPED_EXAMPLES:
                examples.append(f"{raw} ({type(e).__name__}: {e})")
            continue
        points.append(
            SeriesPoint(
                series_id=series_id,
                date=point_date,
                value=point_value,
                date_end=point_date_end,
            )
        )
    if points.dropped:
        logger.warning(
            "Série %s: %d de %d ponto(s) descartado(s) por data ou valor "
            "inválido; exemplos: %s",
            series_id,
            points.dropped,
            len(raw_points),
            "; ".join(examples),
        )
    return points


def get_daily_series(
    series_id: int,
    client: HttpClient,
    should_stop: Callable[[], bool] | None = None,
    progress: Callable[[int, int], None] | None = None,
) -> SeriesPoints:
    """Fetch a daily series using the year-by-year retroactive strategy.

    The BCB SGS API limits how far back the unscoped ``/dados`` endpoint
    returns data for high-frequency series, so we:

    1. Pull the last 20 observations from ``/ultimos/20`` to anchor the
       most recent date.
    2. Walk backwards year by year requesting the full Jan 1 — Dec 31
       window, accumulating points until the series start is reached.

    A 404 (or an empty list) on the initial ``/ultimos/20`` call means the
    series has no data: it logs a warning and returns an empty result. The
    API signals "no data in this year" with an HTTP 404 or an empty list;
    ``_MAX_EMPTY_YEARS`` of those in a row end the walk (a single empty year
    in the middle of the history does not), and the points collected so far
    are returned. Records with an invalid date or value are dropped and
    counted in ``SeriesPoints.dropped``. Any other failure (5xx, timeout,
    unexpected payload, invalid JSON) propagates: a series cut short must
    never look complete.
    ``_MIN_DAILY_YEAR`` is a crash guard.

    When *should_stop* returns ``True`` the backward walk halts, so a
    long backfill can be cancelled responsively (checked once per year).
    """
    raw_points: list[dict[str, str | None]] = []

    url = f"{API_BASE_URL}{series_id}/dados/ultimos/20?formato=json"
    try:
        latest = _get_json(url=url, client=client, progress=progress)
    except FetchError as e:
        if not _is_not_found(e):
            raise
        logger.warning("No data for series %s (HTTP 404): %s", series_id, e)
        return SeriesPoints()
    if not latest:
        return SeriesPoints()
    raw_points.extend(latest)

    latest_date = latest[0]["data"]
    if latest_date is None:
        raise FetchError(f"Resposta da série {series_id} sem o campo 'data'")
    last_date = dt.datetime.strptime(latest_date, "%d/%m/%Y").date()
    last_date -= dt.timedelta(days=1)

    year = last_date.year - 1
    start_date = dt.date(year, 1, 1)

    empty_years = 0
    while year >= _MIN_DAILY_YEAR:
        if should_stop is not None and should_stop():
            break
        url = (
            f"{API_BASE_URL}{series_id}/dados?formato=json"
            f"&dataInicial={start_date:%d/%m/%Y}"
            f"&dataFinal={last_date:%d/%m/%Y}"
        )
        try:
            data_in_interval = _get_json(url=url, client=client, progress=progress)
        except FetchError as e:
            if not _is_not_found(e):
                raise
            data_in_interval = []  # 404: no data in this year
        if data_in_interval:
            raw_points.extend(data_in_interval)
            empty_years = 0
        else:
            empty_years += 1
            if empty_years >= _MAX_EMPTY_YEARS:
                break  # past the series start
        year -= 1
        start_date = dt.date(year, 1, 1)
        last_date = dt.date(year, 12, 31)

    return _parse_points(raw_points, series_id)


def fetch_series_data(
    series_id: int,
    client: HttpClient,
    period: Period = "all",
    frequency_acronym: str | None = None,
    should_stop: Callable[[], bool] | None = None,
    progress: Callable[[int, int], None] | None = None,
) -> SeriesPoints:
    """Fetch the time series for ``series_id``.

    Args:
        series_id: BCB SGS series identifier.
        client: An ``HttpClient`` to use for the request.
        period: ``"all"`` (default) for the full history or ``"latest"``
            for the last 20 observations.
        frequency_acronym: One of ``"D"``, ``"S"``, ``"M"``, ``"T"``,
            ``"Qd"``, ``"A"``. Only ``"D"`` (daily) triggers the special
            retroactive strategy in :func:`get_daily_series`.
        should_stop: Optional predicate; when it returns ``True`` a daily
            backfill stops early (see :func:`get_daily_series`).

    Returns an empty result only when the API says there is no data (HTTP
    404 or an empty list). Records with an invalid date or value are dropped
    with a warning and counted in ``SeriesPoints.dropped``. Any other failure raises
    (:class:`~quantilica.core.exceptions.FetchError`, :class:`ValueError`
    for an unexpected payload, or the transport's timeout error).
    """
    logger.info("Fetching data series %s", series_id)
    if frequency_acronym == "D" and period == "all":
        return get_daily_series(
            series_id=series_id,
            client=client,
            should_stop=should_stop,
            progress=progress,
        )

    url = get_url(series_id=series_id, period=period)
    try:
        raw = _get_json(url=url, client=client, progress=progress)
    except FetchError as e:
        if not _is_not_found(e):
            raise
        logger.warning("No data for series %s (HTTP 404): %s", series_id, e)
        return SeriesPoints()
    return _parse_points(raw, series_id)


class SgsDataClient:
    """High-level client for the BCB SGS JSON data API.

    Use as a context manager::

        with SgsDataClient() as client:
            points = client.fetch_series_data(series_id=1)
    """

    def __init__(
        self,
        timeout: float | None = None,
        transport: httpx2.BaseTransport | None = None,
        min_interval: float = 0.0,
    ) -> None:
        self.client = _default_http_client()
        if timeout is not None:
            self.client.timeout = timeout
        elif "QUANTILICA_HTTP_TIMEOUT" not in os.environ:
            self.client.timeout = _DEFAULT_TIMEOUT
        self.client.transport = transport
        self.client.min_interval = min_interval

    def fetch_series_data(
        self,
        series_id: int,
        period: Period = "all",
        frequency_acronym: str | None = None,
        should_stop: Callable[[], bool] | None = None,
        progress: Callable[[int, int], None] | None = None,
    ) -> SeriesPoints:
        """Same as :func:`fetch_series_data` using the bound client."""
        return fetch_series_data(
            series_id=series_id,
            client=self.client,
            period=period,
            frequency_acronym=frequency_acronym,
            should_stop=should_stop,
            progress=progress,
        )

    def get_daily_series(
        self,
        series_id: int,
        should_stop: Callable[[], bool] | None = None,
        progress: Callable[[int, int], None] | None = None,
    ) -> SeriesPoints:
        """Same as :func:`get_daily_series` using the bound client."""
        return get_daily_series(
            series_id=series_id,
            client=self.client,
            should_stop=should_stop,
            progress=progress,
        )

    def close(self) -> None:
        self.client.close()

    def __enter__(self) -> "SgsDataClient":
        self.client.__enter__()
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self.close()
