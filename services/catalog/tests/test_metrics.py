import asyncio
import base64
import json
import logging

import pytest

from prometheus_client.parser import text_string_to_metric_families

JPEG = base64.b64encode(b"\xff\xd8\xff\xd9").decode()
QUEUE = {"queue": "catalog.video-uploaded"}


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
    assert client.get("/api/catalog/videos/test-video-one").status_code == 200
    assert client.get("/api/catalog/videos/video-inconnue").status_code == 404

    route = "/api/catalog/videos/{video_id}"
    for status in ("200", "404"):
        assert (
            _sample(
                client, "http_requests_total", route=route, method="GET", status=status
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
    assert access_log.filter(_access_log_record("/api/catalog/videos"))


class FakeMessage:
    """Ce que le Subscriber utilise d'un message aio-pika."""

    def __init__(self, body: bytes) -> None:
        self.body = body
        self.settled = None

    async def ack(self) -> None:
        self.settled = "ack"

    async def reject(self, requeue: bool = False) -> None:
        self.settled = f"reject(requeue={requeue})"

    async def nack(self, requeue: bool = True) -> None:
        self.settled = f"nack(requeue={requeue})"


def _handle(message: FakeMessage) -> list[tuple[str, dict]]:
    from app.bus import handle_uploaded_message

    published = []

    async def publish(kind: str, data: dict) -> None:
        published.append((kind, data))

    asyncio.run(handle_uploaded_message(message, publish))
    return published


def test_queue_series_exist_before_the_first_message(client):
    assert _sample(client, "messages_processed_total", **QUEUE) == 0
    text = client.get("/metrics").text
    assert 'messages_processed_total{queue="catalog.video-uploaded"} 0.0' in text
    assert 'messages_rejected_total{queue="catalog.video-uploaded"} 0.0' in text


def test_unreadable_message_is_counted_as_rejected(client):
    message = FakeMessage(b"{pas du json")

    assert _handle(message) == []

    assert message.settled == "reject(requeue=False)"
    assert _sample(client, "messages_rejected_total", **QUEUE) == 1
    assert _sample(client, "messages_processed_total", **QUEUE) == 0


def test_handled_message_is_counted_as_processed(client):
    body = {
        "event_id": "evt-metrics",
        "type": "video.uploaded",
        "data": {
            "origin": "upload",
            "video_id": "metricsvideo01",
            "title": "Demo",
            "channel_id": "UC1",
            "description": "x",
            "tags": ["demo"],
            "duration_seconds": 12,
            "qualities": ["720p"],
            "thumbnail_jpeg_base64": JPEG,
        },
    }
    message = FakeMessage(json.dumps(body).encode())

    published = _handle(message)

    assert message.settled == "ack"
    assert [kind for kind, _data in published] == ["video.published"]
    assert _sample(client, "messages_processed_total", **QUEUE) == 1
    assert _sample(client, "messages_rejected_total", **QUEUE) == 0


def test_transient_failure_is_requeued_and_not_counted(client, monkeypatch):
    import app.bus as bus

    def database_down(*_args, **_kwargs):
        raise RuntimeError("base indisponible")

    monkeypatch.setattr(bus, "ingest_uploaded", database_down)
    message = FakeMessage(b'{"event_id": "evt-retry", "data": {}}')

    _handle(message)

    assert message.settled == "nack(requeue=True)"
    assert _sample(client, "messages_processed_total", **QUEUE) == 0
    assert _sample(client, "messages_rejected_total", **QUEUE) == 0


@pytest.mark.parametrize("body", [b"\xff\xfe", b"[1]", b'{"data": "x"}'])
def test_unreadable_shapes_are_rejected_without_requeue(client, body):
    message = FakeMessage(body)

    assert _handle(message) == []

    assert message.settled == "reject(requeue=False)"
