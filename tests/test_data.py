"""Tests for the JSON data fetcher (api.bcb.gov.br)."""

import datetime as dt
import json
import sys
from decimal import Decimal

import httpx2
import pytest
from quantilica.core.exceptions import FetchError
from quantilica.core.http import HttpClient
from quantilica.core.retry import RetryError

from bcb_sgs_fetcher import (
    SeriesPoint,
    SgsDataClient,
    fetch_series_data,
    get_url,
)


def test_get_url_all():
    assert get_url(1, "all") == (
        "https://api.bcb.gov.br/dados/serie/bcdata.sgs.1/dados?formato=json"
    )


def test_get_url_latest():
    assert get_url(4189, "latest") == (
        "https://api.bcb.gov.br/dados/serie/bcdata.sgs.4189"
        "/dados/ultimos/20?formato=json"
    )


def test_get_url_invalid_period():
    with pytest.raises(ValueError):
        get_url(1, "bogus")  # type: ignore[arg-type]


def _handler_json(payload):
    """Build an httpx2.MockTransport handler returning ``payload`` as JSON."""

    def handler(request: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(
            200,
            content=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
        )

    return handler


def test_fetch_monthly_series_returns_points():
    payload = [
        {"data": "01/01/2024", "valor": "10.5"},
        {"data": "01/02/2024", "valor": "11.0"},
        {"data": "01/03/2024", "valor": ""},  # null value
    ]
    transport = httpx2.MockTransport(_handler_json(payload))
    client = HttpClient(transport=transport)
    points = fetch_series_data(
        series_id=4189, client=client, period="all", frequency_acronym="M"
    )

    assert points == [
        SeriesPoint(
            series_id=4189,
            date=dt.date(2024, 1, 1),
            value=Decimal("10.5"),
        ),
        SeriesPoint(
            series_id=4189,
            date=dt.date(2024, 2, 1),
            value=Decimal("11.0"),
        ),
        SeriesPoint(
            series_id=4189,
            date=dt.date(2024, 3, 1),
            value=None,
        ),
    ]


def test_fetch_period_with_data_fim():
    payload = [
        {
            "data": "01/01/2024",
            "dataFim": "31/01/2024",
            "valor": "1.2345",
        },
    ]
    transport = httpx2.MockTransport(_handler_json(payload))
    client = HttpClient(transport=transport)
    points = fetch_series_data(series_id=99, client=client, period="latest")

    assert points == [
        SeriesPoint(
            series_id=99,
            date=dt.date(2024, 1, 1),
            value=Decimal("1.2345"),
            date_end=dt.date(2024, 1, 31),
        )
    ]


def test_unexpected_payload_raises():
    # ``get_json`` returns an error JSON object: it is not "no data", so
    # fetch_series_data must raise instead of returning an empty list.
    def handler(request: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(
            200,
            content=json.dumps({"error": "Series not found"}).encode(),
            headers={"Content-Type": "application/json"},
        )

    transport = httpx2.MockTransport(handler)
    client = HttpClient(transport=transport)
    with pytest.raises(ValueError):
        fetch_series_data(series_id=1, client=client, period="all")


def test_daily_series_walks_years_backwards():
    """Daily fetch starts with ``/ultimos/20`` then walks back year-by-year.

    The mock answers ``/ultimos/20`` with two points; the first
    historical window returns one extra point; the next returns an
    empty list and stops the loop.
    """
    calls: list[str] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        url = str(request.url)
        calls.append(url)
        if "/ultimos/20" in url:
            payload = [
                {"data": "05/03/2024", "valor": "5.5"},
                {"data": "04/03/2024", "valor": "5.4"},
            ]
        elif "dataInicial=01/01/2023" in url:
            payload = [{"data": "15/06/2023", "valor": "5.0"}]
        else:
            # Anything earlier than 2023 → no data (empty list) and the
            # loop terminates.
            return httpx2.Response(
                200,
                content=b"[]",
                headers={"Content-Type": "application/json"},
            )
        return httpx2.Response(
            200,
            content=json.dumps(payload).encode(),
            headers={"Content-Type": "application/json"},
        )

    transport = httpx2.MockTransport(handler)
    with SgsDataClient(transport=transport) as client:
        points = client.fetch_series_data(
            series_id=1, period="all", frequency_acronym="D"
        )

    dates = [p.date for p in points]
    assert dt.date(2024, 3, 5) in dates
    assert dt.date(2024, 3, 4) in dates
    assert dt.date(2023, 6, 15) in dates
    # The first /ultimos/20 must be hit, plus at least one window.
    assert any("ultimos/20" in c for c in calls)
    assert any("dataInicial=01/01/2023" in c for c in calls)


def test_daily_series_stops_on_404():
    """A 404 (before series start) ends the walk; data so far is kept."""

    def handler(request: httpx2.Request) -> httpx2.Response:
        url = str(request.url)
        if "/ultimos/20" in url:
            payload = [
                {"data": "05/03/2024", "valor": "5.5"},
                {"data": "04/03/2024", "valor": "5.4"},
            ]
        elif "dataInicial=01/01/2023" in url:
            payload = [{"data": "15/06/2023", "valor": "5.0"}]
        else:
            # The real BCB API returns 404 for years before the start.
            return httpx2.Response(404, content=b"not found")
        return httpx2.Response(
            200,
            content=json.dumps(payload).encode(),
            headers={"Content-Type": "application/json"},
        )

    transport = httpx2.MockTransport(handler)
    with SgsDataClient(transport=transport) as client:
        points = client.fetch_series_data(
            series_id=1, period="all", frequency_acronym="D"
        )

    dates = {p.date for p in points}
    assert {
        dt.date(2024, 3, 5),
        dt.date(2024, 3, 4),
        dt.date(2023, 6, 15),
    } <= dates


def _walk_handler(failure):
    """Handler where the 2023 window answers 200 and older windows ``failure``."""

    def handler(request: httpx2.Request) -> httpx2.Response:
        url = str(request.url)
        if "/ultimos/20" in url:
            payload = [{"data": "05/03/2024", "valor": "5.5"}]
        elif "dataInicial=01/01/2023" in url:
            payload = [{"data": "15/06/2023", "valor": "5.0"}]
        else:
            return failure(request)
        return httpx2.Response(
            200,
            content=json.dumps(payload).encode(),
            headers={"Content-Type": "application/json"},
        )

    return handler


_FAILURES = (FetchError, RetryError)


def _fast_client(handler) -> SgsDataClient:
    """Client whose HTTP retries (5xx, timeouts) do not wait."""
    client = SgsDataClient(transport=httpx2.MockTransport(handler))
    client.client.retry_base_delay = 0.0
    client.client.jitter = 0.0
    client.client._sleep = lambda _s: None
    return client


def test_daily_series_empty_list_ends_walk():
    """An empty list is the other "no data here" answer: walk ends cleanly."""
    handler = _walk_handler(
        lambda request: httpx2.Response(
            200, content=b"[]", headers={"Content-Type": "application/json"}
        )
    )
    with SgsDataClient(transport=httpx2.MockTransport(handler)) as client:
        points = client.fetch_series_data(
            series_id=1, period="all", frequency_acronym="D"
        )
    assert dt.date(2023, 6, 15) in {p.date for p in points}


@pytest.mark.parametrize("status", [403, 500, 501, 503])
def test_daily_series_5xx_mid_walk_propagates(status):
    """A 5xx in the middle of the walk is a failure, not the series start."""
    handler = _walk_handler(lambda request: httpx2.Response(status, content=b"err"))
    with _fast_client(handler) as client:
        with pytest.raises(_FAILURES):
            client.fetch_series_data(series_id=1, period="all", frequency_acronym="D")


def test_daily_series_timeout_mid_walk_propagates():
    """A timeout in the middle of the walk is a failure, not the series start."""

    def boom(request: httpx2.Request) -> httpx2.Response:
        raise httpx2.ReadTimeout("timed out", request=request)

    handler = _walk_handler(boom)
    with _fast_client(handler) as client:
        with pytest.raises(_FAILURES):
            client.fetch_series_data(series_id=1, period="all", frequency_acronym="D")


def test_daily_series_invalid_json_mid_walk_propagates():
    """A 200 with an HTML/garbage body (e.g. a firewall page) is a failure."""
    handler = _walk_handler(
        lambda request: httpx2.Response(
            200,
            content=b"<html>blocked</html>",
            headers={"Content-Type": "application/json"},
        )
    )
    with _fast_client(handler) as client:
        with pytest.raises(_FAILURES):
            client.fetch_series_data(series_id=1, period="all", frequency_acronym="D")


def test_daily_series_unexpected_payload_mid_walk_propagates():
    """A 200 with a non-list body is not "no data": it raises."""
    handler = _walk_handler(
        lambda request: httpx2.Response(
            200,
            content=json.dumps({"error": "x"}).encode(),
            headers={"Content-Type": "application/json"},
        )
    )
    with SgsDataClient(transport=httpx2.MockTransport(handler)) as client:
        with pytest.raises(ValueError):
            client.fetch_series_data(series_id=1, period="all", frequency_acronym="D")


@pytest.mark.parametrize("status", [403, 500, 501, 503])
def test_non_daily_5xx_propagates(status):
    """Only 404 means "no data"; a 5xx must not become an empty series."""
    with _fast_client(
        lambda request: httpx2.Response(status, content=b"err")
    ) as client:
        with pytest.raises(_FAILURES):
            client.fetch_series_data(series_id=42, period="all")


def test_non_daily_timeout_propagates():

    def boom(request: httpx2.Request) -> httpx2.Response:
        raise httpx2.ReadTimeout("timed out", request=request)

    with _fast_client(boom) as client:
        with pytest.raises(_FAILURES):
            client.fetch_series_data(series_id=42, period="all")


def test_non_daily_unexpected_payload_propagates():
    transport = httpx2.MockTransport(_handler_json({"error": "x"}))
    with SgsDataClient(transport=transport) as client:
        with pytest.raises(ValueError):
            client.fetch_series_data(series_id=42, period="all")


def test_daily_series_404_on_initial_call_returns_empty():
    """A discontinued daily series (404 on /ultimos/20) has no data, not a failure."""
    calls: list[str] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        calls.append(str(request.url))
        return httpx2.Response(404, content=b"not found")

    with SgsDataClient(transport=httpx2.MockTransport(handler)) as client:
        points = client.fetch_series_data(
            series_id=1, period="all", frequency_acronym="D"
        )
    assert points == []
    assert len(calls) == 1


def test_daily_series_non_404_on_initial_call_propagates():
    handler = lambda request: httpx2.Response(403, content=b"blocked")  # noqa: E731
    with _fast_client(handler) as client:
        with pytest.raises(_FAILURES):
            client.fetch_series_data(series_id=1, period="all", frequency_acronym="D")


def test_non_daily_404_returns_empty():
    """A 404 on the plain ``/dados`` endpoint yields no points (not error)."""

    def handler(request: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(404, content=b"not found")

    transport = httpx2.MockTransport(handler)
    with SgsDataClient(transport=transport) as client:
        assert client.fetch_series_data(series_id=42, period="all") == []


def test_daily_series_stops_when_should_stop():
    """``should_stop`` halts the year-by-year walk after the anchor call."""
    calls: list[str] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        calls.append(str(request.url))
        payload = [
            {"data": "05/03/2024", "valor": "5.5"},
            {"data": "04/03/2024", "valor": "5.4"},
        ]
        return httpx2.Response(
            200,
            content=json.dumps(payload).encode(),
            headers={"Content-Type": "application/json"},
        )

    transport = httpx2.MockTransport(handler)
    with SgsDataClient(transport=transport) as client:
        points = client.fetch_series_data(
            series_id=1,
            period="all",
            frequency_acronym="D",
            should_stop=lambda: True,
        )

    assert len(points) == 2
    assert len(calls) == 1  # only /ultimos/20, no year windows


def test_invalid_date_in_record_is_skipped():
    payload = [
        {"data": "not-a-date", "valor": "1"},
        {"data": "01/01/2024", "valor": "2"},
    ]
    transport = httpx2.MockTransport(_handler_json(payload))
    with SgsDataClient(transport=transport) as client:
        points = client.fetch_series_data(series_id=1, period="latest")
    assert points == [
        SeriesPoint(series_id=1, date=dt.date(2024, 1, 1), value=Decimal("2"))
    ]


# --- FMD-13: pontos descartados são contados e avisados -------------------


def test_invalid_points_are_counted_and_warned_once_per_series(caplog):
    payload = [
        {"data": "not-a-date", "valor": "1"},
        {"data": "01/01/2024", "valor": "2"},
        {"data": "02/01/2024", "valor": "1.234,56"},  # valor ilegível
        {"data": None, "valor": "3"},
        {"data": "03/01/2024", "valor": "4"},
    ]
    transport = httpx2.MockTransport(_handler_json(payload))
    with SgsDataClient(transport=transport) as client:
        with caplog.at_level("WARNING"):
            points = client.fetch_series_data(series_id=77, period="latest")

    assert [p.date for p in points] == [dt.date(2024, 1, 1), dt.date(2024, 1, 3)]
    assert points.dropped == 3
    avisos = [r.getMessage() for r in caplog.records if r.levelname == "WARNING"]
    resumo = [m for m in avisos if "77" in m and "descartado" in m]
    assert len(resumo) == 1  # um aviso por série, não um por ponto
    assert "3" in resumo[0]
    assert "not-a-date" in resumo[0]  # exemplo


def test_valid_points_report_zero_dropped():
    payload = [{"data": "01/01/2024", "valor": "2"}]
    transport = httpx2.MockTransport(_handler_json(payload))
    with SgsDataClient(transport=transport) as client:
        points = client.fetch_series_data(series_id=1, period="latest")
    assert points.dropped == 0


def test_daily_series_counts_dropped_across_windows():
    def handler(request: httpx2.Request) -> httpx2.Response:
        url = str(request.url)
        if "/ultimos/20" in url:
            payload = [
                {"data": "05/03/2024", "valor": "5.5"},
                {"data": "xx", "valor": "5.4"},
            ]
        elif "dataInicial=01/01/2023" in url:
            payload = [{"data": "15/06/2023", "valor": "abc"}]
        else:
            return httpx2.Response(404, content=b"not found")
        return httpx2.Response(
            200,
            content=json.dumps(payload).encode(),
            headers={"Content-Type": "application/json"},
        )

    with _fast_client(handler) as client:
        points = client.fetch_series_data(
            series_id=1, period="all", frequency_acronym="D"
        )
    assert [p.date for p in points] == [dt.date(2024, 3, 5)]
    assert points.dropped == 2


# --- FMD-13: um ano vazio no meio não encerra a caminhada diária ----------


def _gap_handler(empty_years: set[int], first_year: int):
    """Pontos de ``first_year`` a 2023; os anos de ``empty_years`` vêm vazios."""

    def handler(request: httpx2.Request) -> httpx2.Response:
        url = str(request.url)
        if "/ultimos/20" in url:
            payload = [{"data": "05/03/2024", "valor": "5.5"}]
        else:
            year = int(url.split("dataInicial=01/01/")[1][:4])
            if year in empty_years or year < first_year:
                return httpx2.Response(
                    200, content=b"[]", headers={"Content-Type": "application/json"}
                )
            payload = [{"data": f"15/06/{year}", "valor": "1.0"}]
        return httpx2.Response(
            200,
            content=json.dumps(payload).encode(),
            headers={"Content-Type": "application/json"},
        )

    return handler


def test_daily_series_isolated_empty_year_does_not_cut_history():
    with _fast_client(_gap_handler({2022}, first_year=2020)) as client:
        points = client.fetch_series_data(
            series_id=1, period="all", frequency_acronym="D"
        )
    years = {p.date.year for p in points}
    assert years == {2024, 2023, 2021, 2020}


def test_daily_series_ended_series_stops_after_few_empty_years():
    """Série que começa em 2023: o resto da caminhada é curto, não 120 anos."""
    calls: list[str] = []
    inner = _gap_handler(set(), first_year=2023)

    def handler(request: httpx2.Request) -> httpx2.Response:
        calls.append(str(request.url))
        return inner(request)

    with _fast_client(handler) as client:
        points = client.fetch_series_data(
            series_id=1, period="all", frequency_acronym="D"
        )
    assert {p.date.year for p in points} == {2024, 2023}
    # âncora + 2023 + no máximo _MAX_EMPTY_YEARS janelas vazias
    assert len(calls) <= 2 + 3


def test_daily_series_404_years_also_count_as_empty_and_tolerate_gap():
    def handler(request: httpx2.Request) -> httpx2.Response:
        url = str(request.url)
        if "/ultimos/20" in url:
            payload = [{"data": "05/03/2024", "valor": "5.5"}]
        elif "dataInicial=01/01/2022" in url:
            return httpx2.Response(404, content=b"not found")
        elif "dataInicial=01/01/2021" in url:
            payload = [{"data": "15/06/2021", "valor": "1.0"}]
        elif "dataInicial=01/01/2023" in url:
            payload = [{"data": "15/06/2023", "valor": "1.0"}]
        else:
            return httpx2.Response(404, content=b"not found")
        return httpx2.Response(
            200,
            content=json.dumps(payload).encode(),
            headers={"Content-Type": "application/json"},
        )

    with _fast_client(handler) as client:
        points = client.fetch_series_data(
            series_id=1, period="all", frequency_acronym="D"
        )
    assert {p.date.year for p in points} == {2024, 2023, 2021}


# --- FMD-10: o cliente obedece a configuração comum (default_client) ------


def test_sgs_data_client_honors_quantilica_http_env(monkeypatch):
    monkeypatch.setenv("QUANTILICA_HTTP_ATTEMPTS", "7")
    monkeypatch.setenv("QUANTILICA_HTTP_RETRY_DELAY", "0.25")
    monkeypatch.setenv("QUANTILICA_SSL_VERIFY", "0")
    monkeypatch.delenv("QUANTILICA_CA_BUNDLE", raising=False)
    monkeypatch.delenv("QUANTILICA_HTTP_TIMEOUT", raising=False)
    with SgsDataClient() as client:
        assert client.client.attempts == 7
        assert client.client.retry_base_delay == 0.25
        assert client.client.verify is False
        assert client.client.emulate_browser is True
        # o prazo próprio do fetcher continua valendo sem QUANTILICA_HTTP_TIMEOUT
        assert client.client.timeout == 60


def test_sgs_data_client_timeout_env_and_argument(monkeypatch):
    monkeypatch.setenv("QUANTILICA_HTTP_TIMEOUT", "99")
    assert SgsDataClient().client.timeout == 99
    assert SgsDataClient(timeout=12).client.timeout == 12


def test_sgs_data_client_keeps_transport_and_min_interval():
    transport = httpx2.MockTransport(_handler_json([]))
    client = SgsDataClient(transport=transport, min_interval=0.5)
    assert client.client.transport is transport
    assert client.client.min_interval == 0.5


def test_sgs_data_client_without_cli_host_still_reads_ssl_env(monkeypatch):
    """Sem o host (quantilica.cli) instalado, cai no plano B do core."""
    monkeypatch.setitem(sys.modules, "quantilica.cli.sdk", None)
    monkeypatch.setenv("QUANTILICA_SSL_VERIFY", "0")
    monkeypatch.delenv("QUANTILICA_CA_BUNDLE", raising=False)
    client = SgsDataClient()
    assert client.client.verify is False
    assert client.client.emulate_browser is True
