"""Filesystem layout for BCB SGS artifacts.

Single source of truth for the on-disk layout shared by ``bcb-sgs-fetcher``
and ``bcb-sgs-sql``. Built on ``quantilica-core`` (atomic writes,
``stamp_filename``, ``StampedDataRepository``) to avoid duplicated code.

Layout under ``<root>``::

    data/series_{id}@{YYYYMMDDTHHMMSS}.json        # observation snapshots
    bcb-sgs_{YYYY-MM}/metadata/{id:06d}.json       # combined basic+full
    bcb-sgs_{YYYY-MM}/metadata/{id:06d}_basic.html # raw HTML (bulk)
    bcb-sgs_{YYYY-MM}/metadata/{id:06d}_full.html
    bcb-sgs_{YYYY-MM}/metadata/{id:06d}_basic.json # split (single-series cmd)
    bcb-sgs_{YYYY-MM}/metadata/{id:06d}_full.json

Observation snapshots are stamped with **datetime** precision, so
re-fetching a series on the same day never overwrites a prior snapshot;
:func:`latest_series_file` returns the newest one (older date-only stamps
remain valid and sort before same-day datetime stamps).
"""

import dataclasses
import datetime as dt
import json
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any, Literal

from quantilica.core.dates import isoformat_utc
from quantilica.core.files import write_bytes_atomic, write_text_atomic
from quantilica.core.manifests import (
    DownloadManifest,
    ModifiedSource,
    SourceMetadata,
    write_manifest_sidecar,
)
from quantilica.core.storage import (
    BaseDataRepository,
    StampedDataRepository,
    stamp_filename,
)

from .constants import BASIC, FULL

_DATA_DATASET = "data"
_METADATA_DIR = "metadata"


def get_data_dir(data_dir: Path, date: dt.date) -> Path:
    """Return the month-partitioned subdirectory for ``date``.

    Args:
        data_dir: The base data directory.
        date: The date to partition by.

    Returns:
        Path: The partitioned subdirectory path.
    """
    return data_dir / f"bcb-sgs_{date:%Y-%m}"


def last_observation_date(rows: Iterable[Any]) -> dt.date | None:
    """Date of the latest observation in ``rows`` (``None`` if there is none).

    ``rows`` are the observation dicts written by :func:`write_series_data`;
    ``date`` may be a ``date``, a ``datetime`` or an ISO ``YYYY-MM-DD`` text.
    Unreadable rows are ignored.
    """
    latest: dt.date | None = None
    for row in rows:
        raw = row.get("date") if isinstance(row, Mapping) else None
        day: dt.date | None = None
        if isinstance(raw, dt.datetime):
            day = raw.date()
        elif isinstance(raw, dt.date):
            day = raw
        elif isinstance(raw, str):
            try:
                day = dt.date.fromisoformat(raw[:10])
            except ValueError:
                day = None
        if day is not None and (latest is None or day > latest):
            latest = day
    return latest


def with_source_meta(
    manifest: DownloadManifest, *, last_observation: dt.date | None = None
) -> DownloadManifest:
    """Return ``manifest`` with the origin metadata the SGS lets us record.

    The SGS endpoints send no ``Last-Modified``/``ETag``. For an observations
    file the date of the **latest observation** goes in ``last_modified`` with
    ``modified_source="api"``: it is the API's own statement of how far the
    series goes, not the instant the source changed (a monthly series keeps
    the same date until the next release). Everything else (metadata pages,
    raw HTML) has no date at all and records ``modified_source="coleta"``.
    The file content, and so the ``sha256``, is untouched.
    """
    if last_observation is not None:
        meta = SourceMetadata(
            last_modified=isoformat_utc(
                dt.datetime.combine(last_observation, dt.time(), tzinfo=dt.UTC)
            ),
            modified_source=ModifiedSource.API.value,
            requested_url=manifest.url,
        )
    else:
        meta = SourceMetadata(
            modified_source=ModifiedSource.COLETA.value, requested_url=manifest.url
        )
    return dataclasses.replace(manifest, source_meta=meta)


def _series_slug(series_id: int) -> str:
    return f"series_{int(series_id)}"


# ---------------------------------------------------------------------------
# Observations
# ---------------------------------------------------------------------------


def data_file_path(
    output: Path,
    series_id: int,
    timestamp: dt.date | dt.datetime | None = None,
) -> Path:
    """Return the stamped path for a series snapshot.

    ``<output>/data/series_{id}@{YYYYMMDDTHHMMSS}.json``. Defaults to the
    current time; datetime precision means same-day re-fetches coexist
    instead of overwriting.

    Args:
        output: The output directory.
        series_id: The series ID.
        timestamp: The timestamp for the snapshot.

    Returns:
        Path: The stamped path for the snapshot.
    """
    ts = timestamp if timestamp is not None else dt.datetime.now()
    name = stamp_filename(_series_slug(series_id), "json", ts, precision="datetime")
    return output / _DATA_DATASET / name


def latest_series_file(output: Path, series_id: int) -> Path | None:
    """Return the newest snapshot for a series, or ``None``.

    Delegates the latest-stamp selection to ``StampedDataRepository`` and
    recognizes both date-only and datetime stamps.

    Args:
        output: The output directory.
        series_id: The series ID.

    Returns:
        Path | None: The newest snapshot path, or None.
    """
    repo = StampedDataRepository(output)
    return repo.get_latest_stamped_file(_DATA_DATASET, _series_slug(series_id), "json")


def latest_series_datetime(output: Path, series_id: int) -> dt.datetime | None:
    """Download timestamp of the newest snapshot for a series, or ``None``.

    Parses the stamp embedded in the filename. Recognizes both the datetime
    stamp (``@YYYYMMDDTHHMMSS``) and the legacy date-only stamp
    (``@YYYYMMDD``).

    Args:
        output: The output directory.
        series_id: The series ID.

    Returns:
        dt.datetime | None: The timestamp of the newest snapshot, or None.
    """
    path = latest_series_file(output, series_id)
    if path is None:
        return None
    slug = _series_slug(series_id)
    if not path.name.startswith(f"{slug}@"):
        return None
    stem = path.name[len(slug) + 1 :].removesuffix(".json")
    for fmt in ("%Y%m%dT%H%M%S", "%Y%m%d"):
        try:
            return dt.datetime.strptime(stem, fmt)
        except ValueError:
            continue
    return None


def snapshot_exists_for_date(output: Path, series_id: int, date: dt.date) -> bool:
    """Return True if any snapshot for the series exists for ``date``.

    Args:
        output: The output directory.
        series_id: The series ID.
        date: The date to check.

    Returns:
        bool: True if a snapshot exists, False otherwise.
    """
    data_dir = output / _DATA_DATASET
    if not data_dir.exists():
        return False
    prefix = f"{_series_slug(series_id)}@{date:%Y%m%d}"
    return any(data_dir.glob(f"{prefix}*.json"))


class DataRepository(BaseDataRepository):
    """Repository for the BCB SGS layout under ``<root>``."""

    def path_for_entry(
        self,
        entry: Mapping[str, Any],
        *,
        last_modified: dt.date | dt.datetime | None = None,
        precision: Literal["date", "datetime"] = "date",
        subdir_by_year: bool = False,
    ) -> Path:
        """Return the stamped snapshot path of a series entry.

        Overrides ``BaseDataRepository.path_for_entry``: SGS snapshots live in
        the fixed layout of :func:`data_file_path`
        (``data/series_{id}@{YYYYMMDDTHHMMSS}.json``), so ``precision`` and
        ``subdir_by_year`` are accepted for signature compatibility and ignored.

        Args:
            entry: Entry with the series ``id`` (or ``series_id``).
            last_modified: The snapshot timestamp; defaults to now.
            precision: Ignored.
            subdir_by_year: Ignored.

        Returns:
            Path: The stamped path for the series snapshot.
        """
        series_id = int(entry.get("id") or entry["series_id"])
        return data_file_path(self.storage.root, series_id, last_modified)


def write_series_data(
    output: Path,
    series_id: int,
    rows: list[Any],
    timestamp: dt.date | dt.datetime | None = None,
    *,
    manifest: DownloadManifest | None = None,
    write_manifest: bool = False,
) -> Path:
    """Write a list of observation dicts as a stamped snapshot.

    Args:
        output: The output directory.
        series_id: The series ID.
        rows: The rows to write.
        timestamp: The timestamp for the snapshot.
        manifest: Optional DownloadManifest sidecar.
        write_manifest: Whether to automatically generate and write a manifest sidecar.

    Returns:
        Path: The path to the written snapshot.
    """
    path = data_file_path(output, series_id, timestamp)
    save_json(rows, path)
    if manifest is not None or write_manifest:
        if manifest is None:
            content = path.read_bytes()
            manifest = DownloadManifest.from_content(
                source_id="bcb-sgs",
                dataset_id=f"series_{series_id}",
                url=f"https://api.bcb.gov.br/dados/serie/bcdata.sgs.{series_id}/dados",
                content=content,
                path=str(path.absolute()),
                producer="bcb-sgs-fetcher",
            )
            manifest = with_source_meta(
                manifest, last_observation=last_observation_date(rows)
            )
        write_manifest_sidecar(path, manifest)
    return path


def read_series_data(filepath: Path) -> list[dict]:
    """Read an observations JSON file written by :func:`write_series_data`.

    Args:
        filepath: The path to the JSON file.

    Returns:
        list[dict]: The parsed observation rows.
    """
    data = json.loads(Path(filepath).read_text(encoding="utf-8"))
    if not isinstance(data, list):
        raise ValueError(f"Unexpected observations format in {filepath}")
    return data


# ---------------------------------------------------------------------------
# Generic writers
# ---------------------------------------------------------------------------


def save_json(data: Any, filepath: Path) -> None:
    """Write ``data`` as pretty-printed UTF-8 JSON atomically.

    Args:
        data: The JSON serializable data.
        filepath: The destination path.
    """
    filepath.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(data, indent=1, default=str, ensure_ascii=False)
    write_text_atomic(filepath, text)


def save_bytes(data: bytes, filepath: Path) -> None:
    """Write raw bytes atomically.

    Args:
        data: The bytes to write.
        filepath: The destination path.
    """
    filepath.parent.mkdir(parents=True, exist_ok=True)
    write_bytes_atomic(filepath, data)


def save_bytes_with_manifest(
    data: bytes,
    filepath: Path,
    *,
    dataset_id: str,
    url: str,
    source_id: str = "bcb-sgs",
    producer: str = "bcb-sgs-fetcher",
) -> None:
    """Write raw bytes atomically alongside a manifest sidecar.

    Used for raw artifacts that would otherwise be invisible to the
    concurrent ephemeral uploader (which only considers files carrying a
    ``.manifest.json`` sidecar) — e.g. the raw metadata ``*_basic.html``
    and ``*_full.html`` files.

    Args:
        data: The bytes to write.
        filepath: The destination path.
        dataset_id: The dataset identifier recorded in the manifest.
        url: The source URL recorded in the manifest.
        source_id: The source identifier (default ``"bcb-sgs"``):
            the canonical fetcher ID, so that sidecar-consumers matching
            on ``--fetcher bcb-sgs`` (e.g. ``cleanup-orphans``) find them.
        producer: The producing package name.
    """
    save_bytes(data, filepath)
    manifest = DownloadManifest.from_content(
        source_id=source_id,
        dataset_id=dataset_id,
        url=url,
        content=data,
        path=str(filepath.absolute()),
        producer=producer,
    )
    write_manifest_sidecar(filepath, with_source_meta(manifest))


# ---------------------------------------------------------------------------
# Metadata
# ---------------------------------------------------------------------------


def metadata_dir(output: Path, date: dt.date | None = None) -> Path:
    """Return the month-partitioned metadata directory for ``date``.

    Args:
        output: The output directory.
        date: The optional date to partition by.

    Returns:
        Path: The metadata directory path.
    """
    return get_data_dir(output, date or dt.date.today()) / _METADATA_DIR


def _find_metadata_file(output: Path, name: str) -> Path | None:
    """Find ``name`` under ``<output>/metadata`` or the latest month dir."""
    direct = output / _METADATA_DIR / name
    if direct.exists():
        return direct
    for meta_dir in sorted(output.glob(f"bcb-sgs_*/{_METADATA_DIR}"), reverse=True):
        candidate = meta_dir / name
        if candidate.exists():
            return candidate
    return None


def find_combined_metadata(output: Path, series_id: int) -> Path | None:
    """Locate the combined ``{id:06d}.json`` (``{"basic", "full"}``).

    Args:
        output: The output directory.
        series_id: The series ID.

    Returns:
        Path | None: The path to the combined metadata, or None.
    """
    return _find_metadata_file(output, f"{int(series_id):06d}.json")


def read_combined_metadata(output: Path, series_id: int) -> dict | None:
    """Read the combined metadata file, or ``None`` when absent.

    Args:
        output: The output directory.
        series_id: The series ID.

    Returns:
        dict | None: The combined metadata, or None.
    """
    path = find_combined_metadata(output, series_id)
    if path is None:
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def read_basic_metadata(output: Path, series_id: int) -> dict | None:
    """Read a split ``{id:06d}_basic.json`` file, or ``None``.

    Args:
        output: The output directory.
        series_id: The series ID.

    Returns:
        dict | None: The basic metadata, or None.
    """
    path = _find_metadata_file(output, f"{int(series_id):06d}_basic.json")
    if path is None:
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def read_full_metadata(output: Path, series_id: int) -> dict | None:
    """Read a split ``{id:06d}_full.json`` file, or ``None``.

    Args:
        output: The output directory.
        series_id: The series ID.

    Returns:
        dict | None: The full metadata, or None.
    """
    path = _find_metadata_file(output, f"{int(series_id):06d}_full.json")
    if path is None:
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def has_basic_metadata(output: Path, series_id: int) -> bool:
    """Return True if a split basic-metadata file exists for the series.

    Args:
        output: The output directory.
        series_id: The series ID.

    Returns:
        bool: True if it exists, False otherwise.
    """
    return _find_metadata_file(output, f"{int(series_id):06d}_basic.json") is not None


def write_metadata(
    output: Path,
    series_id: int,
    *,
    basic: dict | None,
    full: dict | None,
    html_basic: bytes | None = None,
    html_full: bytes | None = None,
    date: dt.date | None = None,
    manifest: DownloadManifest | None = None,
    write_manifest: bool = False,
) -> None:
    """Write metadata in the ``catalogo sync`` layout.

    A combined ``{id:06d}.json`` (``{"basic": ..., "full": ...}``) and,
    when supplied, the raw ``{id:06d}_basic.html`` / ``_full.html`` pair —
    under ``<output>/bcb-sgs_{YYYY-MM}/metadata/``.

    Args:
        output: The output directory.
        series_id: The series ID.
        basic: Basic metadata dictionary.
        full: Full metadata dictionary.
        html_basic: Raw HTML bytes for basic metadata.
        html_full: Raw HTML bytes for full metadata.
        date: The date for month-partitioning.
        manifest: Optional DownloadManifest sidecar.
        write_manifest: Whether to automatically generate and write a manifest sidecar.
    """
    md = metadata_dir(output, date)
    meta_path = md / f"{int(series_id):06d}.json"
    meta_data = {BASIC: basic, FULL: full}
    save_json(meta_data, meta_path)
    if manifest is not None or write_manifest:
        if manifest is None:
            content = meta_path.read_bytes()
            manifest = DownloadManifest.from_content(
                source_id="bcb-sgs",
                dataset_id=f"metadata_{series_id}",
                url=f"https://www3.bcb.gov.br/sgspub/consultarvalores/consultarValoresSeries.do?method=consultarMetadadosSeries&codigoSerie={series_id}",
                content=content,
                path=str(meta_path.absolute()),
                producer="bcb-sgs-fetcher",
            )
            manifest = with_source_meta(manifest)
        write_manifest_sidecar(meta_path, manifest)
    if html_basic is not None:
        save_bytes(html_basic, md / f"{int(series_id):06d}_basic.html")
    if html_full is not None:
        save_bytes(html_full, md / f"{int(series_id):06d}_full.html")


def write_combined_metadata(
    dest_dir: Path,
    series_id: int,
    *,
    basic: dict | None,
    full: dict | None,
    write_manifest: bool = True,
) -> Path:
    """Write the combined ``{id:06d}.json`` directly into *dest_dir*.

    Unlike :func:`write_metadata`, *dest_dir* is the metadata directory
    itself (no month re-partitioning), matching the ``catalogo sync``
    layout where the combined JSON sits next to its raw ``_basic.html`` /
    ``_full.html`` siblings under ``bcb-sgs_{YYYY-MM}/metadata/``.

    Args:
        dest_dir: The metadata directory (already month-partitioned).
        series_id: The series ID.
        basic: Basic metadata dictionary.
        full: Full metadata dictionary.
        write_manifest: Whether to also write a manifest sidecar.

    Returns:
        Path: The path to the written combined metadata file.
    """
    path = dest_dir / f"{int(series_id):06d}.json"
    content = json.dumps(
        {BASIC: basic, FULL: full},
        indent=1,
        default=str,
        ensure_ascii=False,
    ).encode("utf-8")
    if write_manifest:
        url = (
            "https://www3.bcb.gov.br/sgspub/consultarvalores/"
            "consultarValoresSeries.do?method=consultarMetadadosSeries"
            f"&codigoSerie={int(series_id)}"
        )
        save_bytes_with_manifest(
            content,
            path,
            dataset_id=f"metadata_{int(series_id)}",
            url=url,
        )
    else:
        save_bytes(content, path)
    return path
