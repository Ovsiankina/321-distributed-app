import logging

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
    assert client.get("/api/auth/me").status_code == 401
    assert client.get("/page-inconnue").status_code == 404

    assert (
        _sample(
            client,
            "http_requests_total",
            route="/api/auth/me",
            method="GET",
            status="401",
        )
        == 1
    )
    assert (
        _sample(
            client, "http_requests_total", route="unmatched", method="GET", status="404"
        )
        == 1
    )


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
    assert access_log.filter(_access_log_record("/api/auth/me"))
