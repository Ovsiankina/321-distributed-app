import asyncio
import json
import logging

from prometheus_client.parser import text_string_to_metric_families

QUEUE = {"queue": "media.video-rejected"}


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
    assert client.get("/api/stream/intro/master.m3u8").status_code == 404
    assert client.get("/api/stream/outro/master.m3u8").status_code == 404

    assert (
        _sample(
            client,
            "http_requests_total",
            route="/api/stream/{video_id}/master.m3u8",
            method="GET",
            status="404",
        )
        == 2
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
    assert access_log.filter(_access_log_record("/api/stream/intro/master.m3u8"))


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


def _handle(message: FakeMessage) -> None:
    from app.messaging import handle_rejected_message

    asyncio.run(handle_rejected_message(message))


def test_queue_series_exist_before_the_first_message(client):
    text = client.get("/metrics").text
    assert 'messages_processed_total{queue="media.video-rejected"} 0.0' in text
    assert 'messages_rejected_total{queue="media.video-rejected"} 0.0' in text


def test_unreadable_message_is_counted_as_rejected(client):
    message = FakeMessage(b"{pas du json")

    _handle(message)

    assert message.settled == "reject(requeue=False)"
    assert _sample(client, "messages_rejected_total", **QUEUE) == 1
    assert _sample(client, "messages_processed_total", **QUEUE) == 0


def test_handled_message_deletes_the_file_and_is_counted(client):
    from app.config import data_dir

    folder = data_dir()
    folder.mkdir(parents=True, exist_ok=True)
    video = folder / "intro.mp4"
    video.write_bytes(b"mp4")
    body = {
        "event_id": "evt-rejected",
        "type": "video.rejected",
        "data": {"video_id": "intro", "reason": "invalid_metadata"},
    }
    message = FakeMessage(json.dumps(body).encode())

    _handle(message)

    assert message.settled == "ack"
    assert not video.exists()
    assert _sample(client, "messages_processed_total", **QUEUE) == 1
    assert _sample(client, "messages_rejected_total", **QUEUE) == 0


def test_transient_failure_is_requeued_and_not_counted(client, monkeypatch):
    import app.messaging as messaging

    def disk_error(_payload):
        raise OSError("disque indisponible")

    monkeypatch.setattr(messaging, "handle_rejected_payload", disk_error)
    message = FakeMessage(b'{"data": {"video_id": "intro"}}')

    _handle(message)

    assert message.settled == "nack(requeue=True)"
    assert _sample(client, "messages_processed_total", **QUEUE) == 0
    assert _sample(client, "messages_rejected_total", **QUEUE) == 0


def test_non_utf8_message_is_rejected_without_requeue(client):
    message = FakeMessage(b"\xff\xfe")

    _handle(message)

    assert message.settled == "reject(requeue=False)"


def test_consumer_closes_its_connection_when_the_body_raises(client, monkeypatch):
    import aio_pika

    import app.messaging as messaging

    closed = []

    class Connection:
        async def channel(self, **_):
            raise ConnectionError("boom")

        async def close(self):
            closed.append(1)

    async def connect(_):
        return Connection()

    monkeypatch.setattr(messaging, "amqp_url", lambda: "amqp://x")
    monkeypatch.setattr(aio_pika, "connect_robust", connect)
    try:
        asyncio.run(messaging.consume_rejected())
    except ConnectionError:
        pass
    assert closed == [1]


def test_publish_fails_loudly_when_no_queue_is_bound(client, monkeypatch):
    import aio_pika

    import app.messaging as messaging

    seen = {}

    class Connection:
        async def channel(self, **kwargs):
            seen.update(kwargs)
            raise ConnectionError("stop after channel()")

        async def close(self):
            pass

    async def connect(_):
        return Connection()

    monkeypatch.setattr(messaging, "amqp_url", lambda: "amqp://x")
    monkeypatch.setattr(aio_pika, "connect_robust", connect)
    try:
        asyncio.run(messaging.publish_event("video.uploaded", {"video_id": "v"}))
    except ConnectionError:
        pass
    # an unroutable video.uploaded must raise (503), never vanish behind a 202
    assert seen.get("on_return_raises") is True
    assert seen.get("publisher_confirms") is True


def test_publish_ignores_a_failing_close_after_the_confirm(client, monkeypatch):
    import aio_pika

    import app.messaging as messaging

    class Exchange:
        async def publish(self, *_a, **_k):
            pass

    class Channel:
        async def declare_exchange(self, *_a, **_k):
            return Exchange()

    class Connection:
        async def channel(self, **_):
            return Channel()

        async def close(self):
            raise ConnectionError("close")

    async def connect(_):
        return Connection()

    monkeypatch.setattr(messaging, "amqp_url", lambda: "amqp://x")
    monkeypatch.setattr(aio_pika, "connect_robust", connect)
    asyncio.run(messaging.publish_event("video.uploaded", {"video_id": "v"}))
