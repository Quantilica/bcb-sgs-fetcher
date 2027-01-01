"""Download concorrente das observações de muitas séries."""

from __future__ import annotations

import dataclasses
import datetime as dt
import threading
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from . import logger, storage
from .data import Period, SgsDataClient


def fetch_data_bulk(
    series_freqs: dict[int, str | None],
    client: SgsDataClient,
    output: Path,
    *,
    period: Period = "all",
    skip_existing: bool = False,
    workers: int = 5,
    sleeptime: float = 0.5,
    date: dt.date | None = None,
    on_start: Callable[[int], None] | None = None,
    on_progress: (Callable[[int, int, int, int, int], None] | None) = None,
    on_finish: Callable[[int, str], None] | None = None,
    on_file_progress: Callable[[int, int, int], None] | None = None,
    failures: list[tuple[str, str]] | None = None,
    dropped: dict[int, int] | None = None,
) -> tuple[int, int]:
    """Fetch time-series data for many series concurrently.

    Per series writes ``output/data/series_{id}@YYYYMMDD.json`` (skipped
    when *skip_existing* and the snapshot for *date* already exists).
    Daily series (acronym ``"D"``) use the retroactive year-by-year
    strategy via :meth:`SgsDataClient.fetch_series_data`. The shared
    ``client`` is safe across threads because ``HttpClient`` opens a fresh
    connection per request and already retries 408/429/5xx.

    Empty results (the API answered "no data") are counted as *skipped*
    (many series are legitimately empty) and no file is written. Any fetch
    error, including one in the middle of a daily backfill, counts the
    series as *failed* and writes nothing: a truncated series is never
    saved as a complete snapshot.

    ``KeyboardInterrupt`` (Ctrl+C) cancels gracefully: pending series are
    dropped, in-flight ones (including daily backfills) stop at the next
    checkpoint, partial data is not persisted, and the exception is
    re-raised so the caller can report cancellation.

    Args:
        series_freqs: A mapping of series_id to frequency acronym.
        client: The SgsDataClient instance.
        output: Destination output directory.
        period: "all" or "latest".
        skip_existing: Whether to skip existing snapshot files.
        workers: Number of concurrent workers.
        sleeptime: Sleep time between requests.
        date: The target snapshot date.
        on_start: Callback for when a series starts processing.
        on_progress: Callback for overall progress updates.
        on_finish: Callback for when a series finishes processing.
        on_file_progress: Callback for file download progress.
        failures: Optional list that receives one ``(series_id, cause)``
            pair per failed series (the cause is the exception class and
            message), for the caller's summary.
        dropped: Optional dict that receives ``series_id -> count`` for each
            series that had records dropped for an invalid date or value
            (the snapshot is still written, without them).

    Returns:
        tuple[int, int]: ``(successful, failed)`` counts.
    """
    snapshot_date = date or dt.date.today()
    total = len(series_freqs)
    lock = threading.Lock()
    stop = threading.Event()
    counters = {"processed": 0, "ok": 0, "failed": 0, "skipped": 0}

    if hasattr(client, "client") and hasattr(client.client, "min_interval"):
        if sleeptime > 0 and client.client.min_interval == 0.0:
            client.client.min_interval = sleeptime

    def _worker(series_id: int, freq: str | None) -> None:
        if stop.is_set():
            return
        if on_start is not None:
            on_start(series_id)
        cause = ""
        if skip_existing and storage.snapshot_exists_for_date(
            output, series_id, snapshot_date
        ):
            outcome = "skipped"
        else:
            try:

                def _prog(dl: int, tot: int) -> None:
                    if on_file_progress:
                        on_file_progress(series_id, dl, tot)

                points = client.fetch_series_data(
                    series_id=series_id,
                    period=period,
                    frequency_acronym=freq,
                    should_stop=stop.is_set,
                    progress=_prog,
                )
                if stop.is_set():
                    return  # cancelled mid-fetch — don't persist partial
                if points.dropped and dropped is not None:
                    with lock:
                        dropped[series_id] = points.dropped
                if points:
                    storage.write_series_data(
                        output,
                        series_id,
                        [dataclasses.asdict(p) for p in points],
                        write_manifest=True,
                    )
                    outcome = "ok"
                else:
                    logger.warning("Nenhum dado para série %d", series_id)
                    outcome = "skipped"
            except Exception as exc:
                logger.error(
                    "Falha ao baixar série %d (nada gravado): %s: %s",
                    series_id,
                    type(exc).__name__,
                    exc,
                )
                outcome = "failed"
                cause = f"{type(exc).__name__}: {exc}"[:500]
        with lock:
            if outcome == "failed" and failures is not None:
                failures.append((str(series_id), cause))
            counters[outcome] += 1
            counters["processed"] += 1
            if on_progress is not None:
                on_progress(
                    counters["processed"],
                    total,
                    counters["ok"],
                    counters["failed"],
                    counters["skipped"],
                )
            if on_finish is not None:
                on_finish(series_id, outcome)

    executor = ThreadPoolExecutor(max_workers=workers)
    futures = [
        executor.submit(_worker, series_id, freq)
        for series_id, freq in sorted(series_freqs.items())
    ]
    try:
        for future in as_completed(futures):
            future.result()
    except KeyboardInterrupt:
        logger.warning("Interrompido — cancelando downloads pendentes...")
        stop.set()
        for future in futures:
            future.cancel()
        raise
    finally:
        executor.shutdown(wait=True, cancel_futures=True)

    logger.info(
        "Completed: %d successful, %d failed, %d skipped",
        counters["ok"],
        counters["failed"],
        counters["skipped"],
    )
    return counters["ok"], counters["failed"]
