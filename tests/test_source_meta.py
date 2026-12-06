"""Metadados da origem no sidecar: o SGS não manda data, a procedência é explícita."""

import dataclasses
import datetime as dt
import hashlib
from decimal import Decimal
from pathlib import Path

from quantilica.core.manifests import read_sidecar_source_meta

from bcb_sgs_fetcher import bulk, storage
from bcb_sgs_fetcher.constants import BASIC, FULL
from bcb_sgs_fetcher.models import SeriesPoint


def _rows(*dates: str) -> list[dict]:
    return [
        {"series_id": 1, "date": d, "value": "1.5", "date_end": None} for d in dates
    ]


def test_ultima_observacao_vira_a_data_com_procedencia_api(tmp_path):
    path = storage.write_series_data(
        tmp_path,
        1,
        _rows("2020-01-01", "2026-10-01", "2025-03-01"),
        write_manifest=True,
    )
    meta = read_sidecar_source_meta(path)
    assert meta is not None
    assert meta.last_modified == "2026-10-01T00:00:00Z"
    assert meta.modified_source == "api"
    assert meta.requested_url == (
        "https://api.bcb.gov.br/dados/serie/bcdata.sgs.1/dados"
    )


def test_conteudo_e_sha_nao_mudam_com_o_source_meta(tmp_path):
    rows = _rows("2020-01-01", "2026-10-01")
    path = storage.write_series_data(tmp_path, 1, rows, write_manifest=True)
    import json

    sidecar = json.loads(Path(f"{path}.manifest.json").read_text(encoding="utf-8"))
    assert sidecar["sha256"] == hashlib.sha256(path.read_bytes()).hexdigest()
    # O arquivo é o mesmo que seria gravado sem manifesto.
    other = storage.write_series_data(tmp_path / "x", 1, rows)
    assert other.read_bytes() == path.read_bytes()


def test_pontos_reais_com_date_e_decimal(tmp_path):
    points = [
        SeriesPoint(
            series_id=7, date=dt.date(2026, 11, 3), value=Decimal("1.2"), date_end=None
        ),
        SeriesPoint(
            series_id=7, date=dt.date(2026, 9, 1), value=Decimal("1.1"), date_end=None
        ),
    ]
    path = storage.write_series_data(
        tmp_path, 7, [dataclasses.asdict(p) for p in points], write_manifest=True
    )
    meta = read_sidecar_source_meta(path)
    assert meta is not None
    assert meta.last_modified == "2026-11-03T00:00:00Z"
    assert meta.modified_source == "api"


def test_sem_observacao_legivel_registra_coleta_sem_data(tmp_path):
    path = storage.write_series_data(
        tmp_path, 1, [{"series_id": 1, "date": "lixo"}], write_manifest=True
    )
    meta = read_sidecar_source_meta(path)
    assert meta is not None
    assert meta.last_modified is None
    assert meta.modified_source == "coleta"


def test_last_observation_date_aceita_formas_e_ignora_lixo():
    rows = [
        {"date": dt.date(2020, 5, 1)},
        {"date": dt.datetime(2021, 6, 2, 3, 4)},
        {"date": "2019-01-01"},
        {"date": None},
        {"date": "x"},
        "nao e dict",
    ]
    assert storage.last_observation_date(rows) == dt.date(2021, 6, 2)
    assert storage.last_observation_date([]) is None


def test_manifesto_passado_pelo_chamador_nao_e_alterado(tmp_path):
    from quantilica.core.manifests import DownloadManifest

    manifest = DownloadManifest.from_content(
        source_id="bcb-sgs",
        dataset_id="series_1",
        url="https://example.test/x",
        content=b"[]",
    )
    path = storage.write_series_data(
        tmp_path, 1, _rows("2026-10-01"), manifest=manifest
    )
    assert read_sidecar_source_meta(path) is None


def test_arquivos_crus_e_metadados_registram_coleta(tmp_path):
    raw = tmp_path / "000001_basic.html"
    storage.save_bytes_with_manifest(
        b"<html></html>", raw, dataset_id="metadata_1", url="https://example.test/m"
    )
    meta = read_sidecar_source_meta(raw)
    assert meta is not None
    assert (meta.last_modified, meta.modified_source) == (None, "coleta")
    assert meta.requested_url == "https://example.test/m"

    combined = storage.write_combined_metadata(
        tmp_path, 1, basic={"a": 1}, full={"b": 2}
    )
    meta = read_sidecar_source_meta(combined)
    assert meta is not None
    assert meta.modified_source == "coleta"

    storage.write_metadata(
        tmp_path / "out", 2, basic={"a": 1}, full={"b": 2}, write_manifest=True
    )
    written = storage.metadata_dir(tmp_path / "out") / "000002.json"
    meta = read_sidecar_source_meta(written)
    assert meta is not None
    assert meta.modified_source == "coleta"


def test_sidecar_regenerado_pelo_bulk_registra_coleta(tmp_path):
    import json

    json_path = tmp_path / "000009.json"
    json_path.write_text(json.dumps({BASIC: {"a": 1}, FULL: {"b": 2}}))
    assert bulk.metadata_is_done(tmp_path, 9) is True
    meta = read_sidecar_source_meta(json_path)
    assert meta is not None
    assert meta.modified_source == "coleta"
