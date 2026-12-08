import asyncio

import pytest
from sqlalchemy import select


def _msg(kind, event_id="e1", **data):
    return {"event_id": event_id, "type": kind, "occurred_at": "x", "data": data}


@pytest.fixture
def db(client):
    from app.db import SessionLocal

    with SessionLocal() as session:
        yield session


def _published(db, event_id="e1", title="Intro"):
    from app.events import apply_event

    return apply_event(
        db,
        "video.published",
        _msg("video.published", event_id, video_id="v1", title=title, channel_id="c1"),
    )


def test_published_upserts_ref(db):
    from app.models import VideoRef

    assert _published(db) == "applied"
    assert _published(db, "e2", title="Renamed") == "applied"
    ref = db.get(VideoRef, "v1")
    assert (ref.title, ref.channel_id) == ("Renamed", "c1")


def test_removed_deletes_ref_and_favorites(db):
    from app.events import apply_event
    from app.models import Favorite, VideoRef

    _published(db)
    db.add(Favorite(user_id=1, video_id="v1"))
    db.commit()
    assert apply_event(db, "video.removed", _msg("video.removed", "e2", video_id="v1")) == "applied"
    assert db.get(VideoRef, "v1") is None
    assert db.scalars(select(Favorite)).all() == []


def test_duplicate_event_ignored(db):
    from app.models import VideoRef

    _published(db)
    db.delete(db.get(VideoRef, "v1"))
    db.commit()
    assert _published(db) == "duplicate"
    assert db.get(VideoRef, "v1") is None


@pytest.mark.parametrize(
    "key,payload",
    [
        ("video.published", []),
        ("video.published", {"event_id": "e", "data": {"video_id": "v"}}),
        ("video.published", {"data": {"video_id": "v", "title": "t", "channel_id": "c"}}),
        ("video.removed", {"event_id": "e", "data": {}}),
        ("video.other", _msg("video.other", video_id="v")),
    ],
)
def test_bad_payload_rejected(db, key, payload):
    from app.events import BadEvent, apply_event

    with pytest.raises(BadEvent):
        apply_event(db, key, payload)


class FakeMessage:
    def __init__(self, body, routing_key="video.published"):
        self.body, self.routing_key, self.calls = body, routing_key, []

    async def ack(self):
        self.calls.append("ack")

    async def reject(self, requeue):
        self.calls.append(("reject", requeue))

    async def nack(self, requeue):
        self.calls.append(("nack", requeue))


def test_handler_acks_after_commit_and_rejects_garbage(client):
    from app import bus
    from app.db import SessionLocal
    from app.models import VideoRef

    good = FakeMessage(
        b'{"event_id":"e1","data":{"video_id":"v1","title":"t","channel_id":"c"}}'
    )
    bad = FakeMessage(b"not json")
    asyncio.run(bus.handle_message(good))
    asyncio.run(bus.handle_message(bad))
    assert good.calls == ["ack"]
    assert bad.calls == [("reject", False)]
    with SessionLocal() as db:
        assert db.get(VideoRef, "v1") is not None


def test_handler_rejects_data_and_integrity_errors_without_requeue(monkeypatch):
    from sqlalchemy.exc import DataError, IntegrityError

    from app import bus

    for exc in (DataError("s", {}, Exception()), IntegrityError("s", {}, Exception())):
        def boom(*_a, _exc=exc):
            raise _exc

        monkeypatch.setattr(bus, "_apply", boom)
        msg = FakeMessage(b"{}")
        asyncio.run(bus.handle_message(msg))
        assert msg.calls == [("reject", False)]


def test_handler_pauses_then_requeues_transient_errors(monkeypatch):
    from app import bus

    slept = []

    async def fake_sleep(s):
        slept.append(s)

    def boom(*_a):
        raise RuntimeError("db down")

    monkeypatch.setattr(bus, "_apply", boom)
    monkeypatch.setattr(bus.asyncio, "sleep", fake_sleep)
    msg = FakeMessage(b"{}")
    asyncio.run(bus.handle_message(msg))
    assert msg.calls == [("nack", True)]
    assert slept == [1]


def test_consumer_retries_failed_connect_and_closes_connection(monkeypatch):
    import aio_pika

    from app import bus

    attempts, sleeps = [], []

    class Conn:
        closed = False

        async def channel(self):
            raise RuntimeError("body error")

        async def close(self):
            self.closed = True

    conns = []

    async def fake_connect(url):
        attempts.append(url)
        if len(attempts) <= 2:
            raise ConnectionError("rabbit down")
        conns.append(Conn())
        return conns[0]

    async def fake_sleep(s):
        sleeps.append(s)
        if len(sleeps) == 3:
            raise asyncio.CancelledError

    monkeypatch.setenv("AUTH_AMQP_URL", "amqp://x")
    monkeypatch.setattr(aio_pika, "connect_robust", fake_connect)
    monkeypatch.setattr(bus.asyncio, "sleep", fake_sleep)
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(bus.consume_video_events())
    assert len(attempts) == 3 and sleeps == [5, 5, 5]
    assert conns[0].closed
