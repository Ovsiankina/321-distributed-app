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
