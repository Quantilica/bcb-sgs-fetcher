"""Metadados de séries em lote: sessão, retentativas e retomada em disco."""

from __future__ import annotations

import dataclasses
import hashlib
import json
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from quantilica.core.http import RateLimiter
from quantilica.core.manifests import (
    DownloadManifest,
    manifest_sidecar_path,
    write_manifest_sidecar,
)

from . import logger, storage
from .constants import BASIC, FULL
from .reader.metadata import parse_metadata_basic, parse_metadata_full
from .scraper import ScraperClient

# Ceiling for the adaptive pacing backoff applied after a session expiry.
_MAX_SESSION_BACKOFF_INTERVAL = 60.0

# Wait before a worker tries to renew its session again after a failed
# renewal (doubles per consecutive failure, capped), so a portal that is
# down is not hammered by every worker at once.
_RENEW_BACKOFF_BASE = 30.0
_RENEW_BACKOFF_MAX = 300.0


class SeriesMismatchError(RuntimeError):
    """Raised when SGS returns metadata for a different series than requested.

    The SGS ``consultarMetadadosSeries`` endpoint occasionally serves the
    previously consulted series (server-side state drift), yielding an
    off-by-N ``series_id``.  Treated as a retryable condition: the caller
    renews the HTTP session and re-requests the series.
    """


def _unlink_artifact(path: Path) -> None:
    """Remove an artifact together with any manifest sidecar.

    Args:
        path: The data file to remove (its ``.manifest.json`` sidecar,
            when present, is removed as well so it does not linger as an
            orphan for the ephemeral uploader).
    """
    path.unlink(missing_ok=True)
    manifest_sidecar_path(path).unlink(missing_ok=True)


def _quarantine_artifact(path: Path) -> None:
    """Move an HTML page that did not serve out of the cache, keeping it.

    A parser error does not tell a bad page apart from a defect of our
    parser, so the page is never deleted: it goes to ``.quarentena/`` (hidden,
    so that who sweeps the raw data tree does not take it for data), named
    after its content (a later failure does not overwrite an earlier page,
    and the same page is not kept twice). The next run downloads it again.

    Args:
        path: The HTML file; its manifest sidecar is removed.
    """
    if path.exists():
        digest = hashlib.sha256(path.read_bytes()).hexdigest()[:12]
        target = path.parent / ".quarentena" / f"{path.name}.{digest}"
        target.parent.mkdir(exist_ok=True)
        path.replace(target)
        logger.warning("Moved %s to %s", path.name, target)
    manifest_sidecar_path(path).unlink(missing_ok=True)


def _metadata_url(series_id: int) -> str:
    return (
        "https://www3.bcb.gov.br/sgspub/consultarvalores/"
        "consultarValoresSeries.do?method=consultarMetadadosSeries"
        f"&codigoSerie={series_id}"
    )


def metadata_is_done(dest_dir: Path, series_id: int) -> bool:
    """Tell whether the combined metadata of a series is already complete.

    The combined ``{id:06d}.json`` is the last artifact written for a
    series, followed by its ``.manifest.json`` sidecar (both atomically).
    A series therefore counts as done when:

    - the sidecar exists, even if the JSON is gone: the uploader removes
      the data file once it is safely stored elsewhere and keeps the
      sidecar as the freshness marker; or
    - the JSON exists, parses and carries the expected sections, even if
      the sidecar is missing (the run was killed between the two writes).
      The missing sidecar is regenerated so the file is not left invisible
      to the uploader.

    A JSON that does not parse is removed so the series is fetched again.

    Args:
        dest_dir: The metadata directory.
        series_id: The series ID.

    Returns:
        bool: True when the series does not need to be fetched again.
    """
    json_path = dest_dir / f"{series_id:06d}.json"
    sidecar = manifest_sidecar_path(json_path)
    if sidecar.exists():
        return True
    if not json_path.exists():
        return False
    try:
        content = json_path.read_bytes()
        payload = json.loads(content)
        valid = isinstance(payload, dict) and BASIC in payload and FULL in payload
    except (OSError, ValueError):
        valid = False
    if not valid:
        logger.warning(
            "Incomplete metadata JSON for series %d — removing it to refetch",
            series_id,
        )
        _unlink_artifact(json_path)
        return False
    manifest = DownloadManifest.from_content(
        source_id="bcb-sgs",
        dataset_id=f"metadata_{series_id}",
        url=_metadata_url(series_id),
        content=content,
        path=str(json_path.absolute()),
        producer="bcb-sgs-fetcher",
    )
    write_manifest_sidecar(json_path, storage.with_source_meta(manifest))
    return True


def fetch_metadata_bulk(
    series_ids: list[int],
    scraper: ScraperClient,
    dest_dir: Path,
    sleeptime: float = 10,
    max_session_retries: int = 3,
    skip_existing: bool = False,
    workers: int = 4,
    on_start: Callable[[int], None] | None = None,
    on_progress: (Callable[[int, int, int, int, int], None] | None) = None,
    on_finish: Callable[[int, str], None] | None = None,
    on_file_progress: Callable[[int, int, int], None] | None = None,
    stop_event: threading.Event | None = None,
) -> tuple[int, int]:
    """Download and parse metadata for a list of series IDs.

    Per series saves:

    - ``dest_dir/{id:06d}_basic.html`` and ``_full.html`` (raw HTML;
      skipped when both already exist).
    - ``dest_dir/{id:06d}.json`` (parsed combined metadata).

    On parse failure the HTML files are moved to ``dest_dir/.quarentena/``
    (never deleted) so the next run re-fetches them.  On session-level errors
    the session is renewed up to *max_session_retries* times before giving up
    on that series.  A renewal that itself fails counts the series as failed
    and the worker moves on; before its next series the worker waits
    (exponentially, capped) and tries to renew again, so a portal that is down
    is not hammered.

    With *skip_existing*, a series whose combined JSON (or, once the file
    was handed off, its manifest sidecar) is already on disk is skipped,
    which lets a later run resume where an interrupted one stopped.  Every
    file is written atomically, so an interruption never leaves a partial
    file that would be mistaken for a finished series.

    Args:
        series_ids: List of series IDs to fetch.
        scraper: The ScraperClient instance.
        dest_dir: Destination directory.
        sleeptime: Sleep time between requests.
        max_session_retries: Maximum number of session retries.
        skip_existing: Whether to skip existing metadata files.
        workers: Number of concurrent workers.
        on_start: Callback for when a series starts processing.
        on_progress: Callback for overall progress updates.
        on_finish: Callback for when a series finishes processing.
        on_file_progress: Callback for file download progress.
        stop_event: Optional event that, once set, makes the workers stop
            taking new series (the ones in flight finish). Series left
            unprocessed are neither successful nor failed; the caller can
            tell the run was cut short by checking the event.

    Returns:
        tuple[int, int]: ``(successful, failed)`` counts.
    """
    if (
        hasattr(scraper, "min_interval")
        and sleeptime > 0
        and scraper.min_interval == 0.0
    ):
        scraper.min_interval = sleeptime

    total = len(series_ids)
    lock = threading.Lock()
    counters = {"processed": 0, "ok": 0, "failed": 0, "skipped": 0}
    stop = stop_event if stop_event is not None else threading.Event()

    # A single limiter shared by every worker enforces a *global* request
    # rate instead of a per-worker one. The default derives the global
    # spacing from the (per-worker) interval so the aggregate throughput
    # stays identical to the historical behaviour.
    worker_count = max(workers, 1)
    base_interval = getattr(scraper, "min_interval", 0.0)
    global_interval = base_interval / worker_count if base_interval > 0 else 0.0
    shared_limiter = RateLimiter(global_interval)

    def _apply_session_backoff() -> None:
        """Slow the global pacing after a session expiry.

        The SGS session is IP + User-Agent bound, so a burst that trips
        the WAF affects every worker at once. Multiplying the shared
        spacing (capped) gives the server room to recover without
        stalling a single worker in isolation.
        """
        with lock:
            current = shared_limiter.min_interval
            base = current if current > 0 else (base_interval or 1.0)
            shared_limiter.min_interval = min(base * 1.5, _MAX_SESSION_BACKOFF_INTERVAL)

    thread_local = threading.local()

    def get_scraper() -> ScraperClient | None:
        """Return the worker's client, ready to use, or ``None``.

        Builds the client on first use and, after a failed renewal,
        renews it again. Both can fail while the portal is down; each
        consecutive failure doubles the wait before the next attempt, so
        the worker does not hammer the WAF. ``None`` means the worker
        has no usable session now (or the run was asked to stop).
        """
        failures = getattr(thread_local, "failures", 0)
        if failures:
            wait = min(_RENEW_BACKOFF_BASE * 2 ** (failures - 1), _RENEW_BACKOFF_MAX)
            logger.warning(
                "Waiting %.0fs before trying to re-establish the SGS session "
                "(%d consecutive failure(s))",
                wait,
                failures,
            )
            if stop.wait(wait):
                return None
        try:
            client = getattr(thread_local, "client", None)
            if client is None:
                client = ScraperClient(
                    timeout=scraper.timeout,
                    language=scraper.language,
                    transport=scraper.transport,
                    shared_limiter=shared_limiter,
                )
                thread_local.client = client
            elif getattr(thread_local, "needs_renew", False):
                client.renew()
        except Exception as exc:
            thread_local.failures = failures + 1
            logger.error("Could not establish the SGS session: %s", exc)
            return None
        thread_local.failures = 0
        thread_local.needs_renew = False
        return client

    def _renew(worker_scraper: ScraperClient) -> bool:
        """Renew the worker's session; a failure must not kill the worker."""
        try:
            worker_scraper.renew()
        except Exception as exc:
            thread_local.failures = getattr(thread_local, "failures", 0) + 1
            thread_local.needs_renew = True
            logger.error("Failed to renew the SGS session: %s", exc)
            return False
        thread_local.failures = 0
        thread_local.needs_renew = False
        return True

    def _fetch_with_retries(series_id: int, worker_scraper: ScraperClient) -> str:
        """Fetch one series, renewing the session on errors; return the outcome."""
        outcome = ""
        session_retry = 0
        while not outcome and session_retry < max_session_retries:
            if stop.is_set():
                outcome = "interrupted"
                break
            try:

                def _prog(dl: int, tot: int) -> None:
                    if on_file_progress:
                        on_file_progress(series_id, dl, tot)

                ok = _fetch_one_metadata(
                    series_id, worker_scraper, dest_dir, sleeptime, _prog
                )
                outcome = "ok" if ok else "failed"
                break
            except SeriesMismatchError as exc:
                session_retry += 1
                logger.warning(
                    "SGS returned a different series for %d: %s — "
                    "renewing session and retrying (%d/%d)",
                    series_id,
                    exc,
                    session_retry,
                    max_session_retries,
                )
                if session_retry < max_session_retries:
                    wait = 10 * session_retry
                    worker_scraper.close()
                    _apply_session_backoff()
                    time.sleep(wait)
                    if not _renew(worker_scraper):
                        outcome = "failed"
                else:
                    logger.error(
                        "Giving up on series %d after %d retries",
                        series_id,
                        max_session_retries,
                    )
                    outcome = "failed"
            except Exception as exc:
                session_retry += 1
                logger.error("Session error for series %d: %s", series_id, exc)
                if session_retry < max_session_retries:
                    wait = 10 * session_retry
                    logger.warning(
                        "Renewing session, retrying series %d (%d/%d) after %ds",
                        series_id,
                        session_retry,
                        max_session_retries,
                        wait,
                    )
                    worker_scraper.close()
                    _apply_session_backoff()
                    time.sleep(wait)
                    if not _renew(worker_scraper):
                        outcome = "failed"
                else:
                    logger.error(
                        "Giving up on series %d after %d retries",
                        series_id,
                        max_session_retries,
                    )
                    outcome = "failed"
        return outcome

    def _worker(series_id: int) -> None:
        if stop.is_set():
            return

        if on_start is not None:
            on_start(series_id)

        outcome = ""
        if skip_existing and metadata_is_done(dest_dir, series_id):
            outcome = "skipped"
        else:
            worker_scraper = get_scraper()
            if worker_scraper is None:
                # Stop requested while waiting, or no session available.
                outcome = "interrupted" if stop.is_set() else "failed"
            else:
                outcome = _fetch_with_retries(series_id, worker_scraper)

        if outcome == "interrupted":
            # Not processed: neither successful nor failed; just release it.
            with lock:
                if on_finish is not None:
                    on_finish(series_id, outcome)
            return

        with lock:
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
    futures = [executor.submit(_worker, series_id) for series_id in sorted(series_ids)]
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


def _fetch_one_metadata(
    series_id: int,
    scraper: ScraperClient,
    dest_dir: Path,
    sleeptime: float,
    progress: Callable[[int, int], None] | None = None,
) -> bool:
    dest_basic = dest_dir / f"{series_id:06d}_basic.html"
    dest_full = dest_dir / f"{series_id:06d}_full.html"
    meta_url = _metadata_url(series_id)

    if dest_basic.exists() and dest_full.exists():
        html = {
            BASIC: dest_basic.read_bytes(),
            FULL: dest_full.read_bytes(),
        }
    else:
        logger.debug("Fetching metadata for series %d", series_id)
        html = scraper.request_metadata_html(series_id, progress=progress)
        storage.save_bytes_with_manifest(
            html[BASIC],
            dest_basic,
            dataset_id=f"metadata_{series_id}_basic",
            url=meta_url,
        )
        storage.save_bytes_with_manifest(
            html[FULL],
            dest_full,
            dataset_id=f"metadata_{series_id}_full",
            url=meta_url,
        )

    try:
        basic = parse_metadata_basic(html[BASIC].decode("latin-1"))
    except MemoryError:
        raise  # the machine failed, not the page
    except ValueError as exc:
        logger.error(
            "Structural error parsing basic metadata for series %d "
            "(possible session error): %s",
            series_id,
            exc,
        )
        _quarantine_artifact(dest_basic)
        _quarantine_artifact(dest_full)
        raise
    except Exception as exc:
        logger.error(
            "Error parsing basic metadata for series %d: %s",
            series_id,
            exc,
        )
        _quarantine_artifact(dest_basic)
        _quarantine_artifact(dest_full)
        return False

    if basic.series_id != series_id:
        _quarantine_artifact(dest_basic)
        _quarantine_artifact(dest_full)
        raise SeriesMismatchError(
            f"requested series {series_id} but SGS returned {basic.series_id}"
        )

    try:
        full = parse_metadata_full(html[FULL].decode("latin-1"))
    except MemoryError:
        raise
    except ValueError as exc:
        logger.error(
            "Structural error parsing full metadata for series %d "
            "(possible session error): %s",
            series_id,
            exc,
        )
        _quarantine_artifact(dest_basic)
        _quarantine_artifact(dest_full)
        raise
    except Exception as exc:
        logger.error(
            "Error parsing full metadata for series %d: %s",
            series_id,
            exc,
        )
        _quarantine_artifact(dest_basic)
        _quarantine_artifact(dest_full)
        return False

    storage.write_combined_metadata(
        dest_dir,
        series_id,
        basic=dataclasses.asdict(basic),
        full=dataclasses.asdict(full),
        write_manifest=True,
    )

    return True
