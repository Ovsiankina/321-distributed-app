import base64

JPEG = base64.b64encode(b"\xff\xd8\xff\xd9").decode()


def _ingest():
    from app.db import SessionLocal
    from app.events import ingest_uploaded

    return SessionLocal, ingest_uploaded


def test_invalid_upload_is_rejected(client):
    SessionLocal, ingest_uploaded = _ingest()
    published = []

    def publish(kind, data):
        published.append((kind, data))

    db = SessionLocal()
    try:
        status = ingest_uploaded(
            db,
            {
                "event_id": "evt-bad",
                "type": "video.uploaded",
                "data": {
                    "origin": "upload",
                    "video_id": "abc",
                    "title": "",
                    "channel_id": "UC",
                    "tags": [],
                    "duration_seconds": 2,
                    "thumbnail_jpeg_base64": JPEG,
                },
            },
            publish,
        )
    finally:
        db.close()
    assert status == "rejected"
    assert published == [("video.rejected", {"video_id": "abc", "reason": "invalid_metadata"})]


def test_upload_is_idempotent_and_visible(client):
    SessionLocal, ingest_uploaded = _ingest()
    published = []

    def publish(kind, data):
        published.append((kind, data))

    message = {
        "event_id": "evt-ok",
        "type": "video.uploaded",
        "data": {
            "origin": "upload",
            "video_id": "newvideo01",
            "title": "Demo",
            "channel_id": "UC1",
            "description": "x",
            "tags": ["demo"],
            "duration_seconds": 12,
            "qualities": ["720p"],
            "thumbnail_jpeg_base64": JPEG,
        },
    }
    db = SessionLocal()
    try:
        assert ingest_uploaded(db, message, publish) == "published"
        assert ingest_uploaded(db, message, publish) == "duplicate"
    finally:
        db.close()
    assert published[0][0] == "video.published"
    assert published[1][0] == "video.published"

    listed = client.get("/api/catalog/videos")
    ids = [item["id"] for item in listed.json()["items"]]
    assert "newvideo01" in ids


def test_dataset_thumbnail_updates_only_a_fixture_row(client):
    SessionLocal, ingest_uploaded = _ingest()
    published = []
    db = SessionLocal()
    try:
        status = ingest_uploaded(
            db,
            {
                "event_id": "evt-dataset",
                "type": "video.uploaded",
                "data": {
                    "origin": "dataset",
                    "video_id": "test-video-one",
                    "thumbnail_jpeg_base64": JPEG,
                },
            },
            lambda kind, data: published.append((kind, data)),
        )
        from app.models import Video

        row = db.get(Video, "test-video-one")
        assert status == "dataset"
        assert published == []
        assert row.thumbnail_jpeg == base64.b64decode(JPEG)
        assert row.title == "Internet et réseaux"
    finally:
        db.close()


def test_dataset_message_sets_real_qualities_and_hls(client):
    from app.models import Video

    SessionLocal, ingest_uploaded = _ingest()
    db = SessionLocal()
    try:
        ingest_uploaded(
            db,
            {
                "event_id": "evt-q-fixture",
                "data": {"origin": "dataset", "video_id": "test-video-one", "qualities": ["360p"]},
            },
            lambda kind, data: None,
        )
        ingest_uploaded(
            db,
            {
                "event_id": "evt-q-bad",
                "data": {"origin": "dataset", "video_id": "test-video-two", "qualities": ["1080p"]},
            },
            lambda kind, data: None,
        )
        db.expire_all()
        assert db.get(Video, "test-video-one").qualities == '["360p"]'
        assert db.get(Video, "test-video-two").qualities == '["360p", "720p"]'
    finally:
        db.close()
    body = client.get("/api/catalog/videos/test-video-one").json()
    assert body["qualities"] == ["360p"]
    assert body["stream_modes"] == ["hls"]


def test_dataset_message_updates_an_upload_row_and_new_uploads_are_hls(client):
    from app.models import Video

    SessionLocal, ingest_uploaded = _ingest()
    db = SessionLocal()
    try:
        ingest_uploaded(
            db,
            {
                "event_id": "evt-up-q",
                "data": {
                    "origin": "upload",
                    "video_id": "upq0000001",
                    "title": "T",
                    "channel_id": "UC1",
                    "tags": [],
                    "duration_seconds": 5,
                    "qualities": ["360p", "720p"],
                    "thumbnail_jpeg_base64": JPEG,
                },
            },
            lambda kind, data: None,
        )
        assert db.get(Video, "upq0000001").stream_modes == '["hls"]'
        ingest_uploaded(
            db,
            {
                "event_id": "evt-up-q2",
                "data": {"origin": "dataset", "video_id": "upq0000001", "qualities": ["360p"]},
            },
            lambda kind, data: None,
        )
        db.expire_all()
        assert db.get(Video, "upq0000001").qualities == '["360p"]'
    finally:
        db.close()


def test_startup_messages_cover_remaining_and_removed_videos():
    from app.events import startup_messages
    from app.models import Video

    video = Video(id="kept", channel_id="UC1", title="Reste")
    messages = startup_messages(
        [video],
        [{"video_id": "gone", "channel_id": "UC2", "title": "Partie"}],
    )
    assert messages == [
        ("video.published", {"video_id": "kept", "channel_id": "UC1", "title": "Reste"}),
        ("video.removed", {"video_id": "gone", "channel_id": "UC2", "title": "Partie"}),
    ]


def test_startup_publication_retries_until_the_broker_answers(monkeypatch):
    import asyncio

    from app import bus

    calls = []

    async def flaky():
        calls.append(1)
        if len(calls) < 3:
            raise ConnectionError("broker down")

    async def no_sleep(_):
        pass

    monkeypatch.setattr(bus.asyncio, "sleep", no_sleep)
    asyncio.run(bus.retrying(flaky))
    assert len(calls) == 3


def test_thumbnail_url_uses_forwarded_prefix(client):
    response = client.get(
        "/api/catalog/videos/test-video-one",
        headers={"X-Forwarded-Prefix": "/api/v2"},
    )
    assert response.status_code == 200
    assert response.json()["thumbnail_url"].startswith("/api/v2/catalog/")


def test_duplicate_tags_create_the_video_once(client):
    SessionLocal, ingest_uploaded = _ingest()
    message = {
        "event_id": "evt-dup-tags",
        "type": "video.uploaded",
        "data": {
            "origin": "upload",
            "video_id": "duptags001",
            "title": "Demo",
            "channel_id": "UC1",
            "tags": ["a", "a"],
            "duration_seconds": 12,
            "qualities": ["720p"],
            "thumbnail_jpeg_base64": JPEG,
        },
    }
    db = SessionLocal()
    try:
        assert ingest_uploaded(db, message, lambda kind, data: None) == "published"
    finally:
        db.close()
    assert "duptags001" in [i["id"] for i in client.get("/api/catalog/videos").json()["items"]]


class _FakeMessage:
    body = b'{"event_id": "e", "type": "video.uploaded", "data": {}}'

    def __init__(self):
        self.settled = None

    async def reject(self, requeue):
        self.settled = f"reject({requeue})"

    async def nack(self, requeue):
        self.settled = f"nack({requeue})"

    async def ack(self):
        self.settled = "ack"


def test_integrity_error_is_rejected_without_requeue(monkeypatch):
    import asyncio

    from sqlalchemy.exc import IntegrityError

    from app import bus

    def boom(*_):
        raise IntegrityError("insert", {}, Exception("dup"))

    monkeypatch.setattr(bus, "ingest_uploaded", boom)
    message = _FakeMessage()
    asyncio.run(bus.handle_uploaded_message(message, None))
    assert message.settled == "reject(False)"


def test_unroutable_startup_batch_is_published_again(monkeypatch):
    import asyncio

    import aio_pika
    from aio_pika.exceptions import PublishError

    from app import bus

    sent = []
    channel_kwargs = {}

    class Exchange:
        async def publish(self, message, routing_key):
            if not sent and not Exchange.failed:
                Exchange.failed = True
                raise PublishError("unroutable", None)
            sent.append(routing_key)

    Exchange.failed = False

    class Channel:
        async def declare_exchange(self, *a, **k):
            return Exchange()

    class Connection:
        async def channel(self, **kwargs):
            channel_kwargs.update(kwargs)
            return Channel()

        async def close(self):
            pass

    async def connect(_):
        return Connection()

    async def no_sleep(_):
        pass

    monkeypatch.setenv("CATALOG_AMQP_URL", "amqp://x")
    monkeypatch.setattr(aio_pika, "connect_robust", connect)
    monkeypatch.setattr(bus.asyncio, "sleep", no_sleep)
    pairs = [("video.published", {"video_id": "v"})]
    asyncio.run(bus.retrying(lambda: bus.publish_messages(pairs)))
    assert sent == ["video.published"]
    assert channel_kwargs["on_return_raises"] is True


def test_consumer_closes_its_connection_when_the_body_raises(monkeypatch):
    import asyncio

    import aio_pika

    from app import bus

    closed = []

    class Connection:
        async def channel(self, **_):
            raise ConnectionError("boom")

        async def close(self):
            closed.append(1)

    async def connect(_):
        return Connection()

    monkeypatch.setenv("CATALOG_AMQP_URL", "amqp://x")
    monkeypatch.setattr(aio_pika, "connect_robust", connect)
    try:
        asyncio.run(bus.consume_uploaded())
    except ConnectionError:
        pass
    assert closed == [1]


def test_redelivery_republishes_rejection_when_no_video_exists(client):
    SessionLocal, ingest_uploaded = _ingest()
    message = {
        "event_id": "evt-lost",
        "type": "video.uploaded",
        "data": {
            "origin": "upload",
            "video_id": "lost",
            "title": "",
            "channel_id": "UC",
            "tags": [],
            "duration_seconds": 2,
            "thumbnail_jpeg_base64": JPEG,
        },
    }
    db = SessionLocal()
    try:
        assert ingest_uploaded(db, message, lambda kind, data: None) == "rejected"
        published = []
        status = ingest_uploaded(db, message, lambda kind, data: published.append((kind, data)))
    finally:
        db.close()
    assert status == "duplicate"
    assert published == [("video.rejected", {"video_id": "lost", "reason": "invalid_metadata"})]


def test_redelivered_unknown_dataset_file_is_never_rejected(client):
    SessionLocal, ingest_uploaded = _ingest()
    message = {
        "event_id": "evt-dataset-unknown",
        "type": "video.uploaded",
        "data": {"origin": "dataset", "video_id": "not-in-fixture", "thumbnail_jpeg_base64": JPEG},
    }
    db = SessionLocal()
    try:
        ingest_uploaded(db, message, lambda kind, data: None)
        published = []
        status = ingest_uploaded(db, message, lambda kind, data: published.append((kind, data)))
    finally:
        db.close()
    assert status == "duplicate"
    assert published == []
