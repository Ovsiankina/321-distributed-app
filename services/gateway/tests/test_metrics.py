import logging

import httpx
from prometheus_client.parser import text_string_to_metric_families


def _sample(client, name: str, **labels: str) -> float:
    """Valeur d'une série lue dans /metrics ; 0 si elle n'existe pas encore."""
    response = client.get("/metrics")
    assert response.status_code == 200
    for family in text_string_to_metric_families(response.text):
        for sample in family.samples:
            if sample.name == name and sample.labels == labels:
                return sample.value
    return 0.0


def test_metrics_is_served_in_prometheus_text_format(client):
    response = client.get("/metrics")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/plain")
    assert "# TYPE http_requests_total counter" in response.text
    assert "# TYPE http_request_duration_seconds histogram" in response.text


def test_metrics_counts_a_request(client):
    labels = {"route": "/health", "method": "GET", "status": "200"}
    requests_before = _sample(client, "http_requests_total", **labels)
    durations_before = _sample(client, "http_request_duration_seconds_count", **labels)

    assert client.get("/health").status_code == 200

    assert _sample(client, "http_requests_total", **labels) == requests_before + 1
    assert (
        _sample(client, "http_request_duration_seconds_count", **labels)
        == durations_before + 1
    )


def test_route_label_is_the_route_template_not_the_path(client):
    client.get("/api/v2/subtitles/fr")
    client.get("/page-inconnue")

    assert (
        _sample(
            client,
            "http_requests_total",
            route="/api/v2/{path:path}",
            method="GET",
            status="404",
        )
        == 1
    )
    assert (
        _sample(
            client, "http_requests_total", route="unmatched", method="GET", status="404"
        )
        == 1
    )


def test_gateway_has_no_public_metrics_route(client):
    for path in ("/api/metrics", "/api/v2/metrics"):
        response = client.get(path)
        assert response.status_code == 404
        assert response.json() == {"detail": "Route inconnue"}


class _Recorder:
    """Remplace les clients httpx de la Gateway et note chaque appel sortant."""

    def __init__(self, calls):
        self.calls = calls

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_args):
        return None

    async def request(self, method, url, **_kwargs):
        self.calls.append(url)
        return httpx.Response(200)

    def build_request(self, method, url, **_kwargs):
        self.calls.append(url)
        return httpx.Request(method, url)

    async def send(self, _request, stream=False):
        return httpx.Response(200, stream=httpx.ByteStream(b""))


def test_dot_segments_never_reach_a_service_metrics(client, monkeypatch):
    calls = []
    monkeypatch.setattr(httpx, "AsyncClient", lambda **_kwargs: _Recorder(calls))
    client.app.state.http_client = _Recorder(calls)

    for path in (
        "/api/catalog/%2E%2E/%2E%2E/metrics",
        "/api/auth/..%2F..%2Fmetrics",
        "/api/v2/catalog/%2E%2E/%2E%2E/metrics",
        "/api/v2/stream/%2E%2E",
    ):
        response = client.get(path)
        assert response.status_code == 404, path
        assert response.json() == {"detail": "Route inconnue"}
    assert calls == []


def test_a_proxied_path_still_reaches_its_service(client, monkeypatch):
    calls = []
    monkeypatch.setattr(httpx, "AsyncClient", lambda **_kwargs: _Recorder(calls))

    assert client.get("/api/catalog/videos?q=a").status_code == 200
    assert calls == ["http://catalog.test/api/catalog/videos?q=a"]


def test_a_service_url_with_a_path_keeps_its_prefix(client, monkeypatch):
    calls = []
    monkeypatch.setattr(httpx, "AsyncClient", lambda **_kwargs: _Recorder(calls))
    client.app.state.http_client = _Recorder(calls)
    monkeypatch.setenv("GATEWAY_CATALOG_URL", "http://edge.test/catalog")

    assert client.get("/api/catalog/videos?q=a").status_code == 200
    assert client.get("/api/v2/catalog/videos").status_code == 200
    assert client.get("/api/catalog/..%2F..%2Fmetrics").status_code == 404
    assert calls == [
        "http://edge.test/catalog/api/catalog/videos?q=a",
        "http://edge.test/catalog/api/catalog/videos",
    ]


def _access_log_record(path: str) -> logging.LogRecord:
    # Mêmes format et arguments que le journal d'accès d'uvicorn.
    return logging.LogRecord(
        "uvicorn.access",
        logging.INFO,
        __file__,
        0,
        '%s - "%s %s HTTP/%s" %d',
        ("10.0.0.7:51000", "GET", path, "1.1", 200),
        None,
    )


def test_health_and_metrics_are_not_logged(client):
    access_log = logging.getLogger("uvicorn.access")

    assert not access_log.filter(_access_log_record("/health"))
    assert not access_log.filter(_access_log_record("/metrics"))
    assert access_log.filter(_access_log_record("/api/v2/catalog/videos?q=/health"))
