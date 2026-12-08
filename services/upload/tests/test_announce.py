import asyncio

import pytest


@pytest.fixture
def published(monkeypatch):
    messages = []

    async def fake_publish(event_type, data):
        messages.append((event_type, data))

    monkeypatch.setattr("app.announce.publish_event", fake_publish)
    return messages


def test_announce_transcodes_each_mp4_then_announces_every_folder(tmp_path, monkeypatch, clips, published):
    monkeypatch.setenv("UPLOAD_DATA_DIR", str(tmp_path))
    (tmp_path / "intro.mp4").write_bytes(clips["1080"].read_bytes())
    (tmp_path / "small.mp4").write_bytes(clips["480"].read_bytes())
    (tmp_path / "bad name.mp4").write_bytes(clips["480"].read_bytes())
    (tmp_path / "broken.mp4").write_bytes(b"x")
    (tmp_path / "mid.upload").write_bytes(b"upload en cours")

    from app.announce import announce

    assert asyncio.run(announce()) == 2

    assert sorted(p.name for p in tmp_path.iterdir()) == [
        "bad name.mp4",
        "broken.mp4",
        "intro",
        "mid.upload",
        "small",
    ]
    by_id = {data["video_id"]: data for _type, data in published}
    assert {event_type for event_type, _data in published} == {"video.uploaded"}
    assert by_id["intro"]["origin"] == "dataset"
    assert by_id["intro"]["qualities"] == ["360p", "720p"]
    assert by_id["small"]["qualities"] == ["360p"]
    assert by_id["intro"]["duration_seconds"] == 8
    assert by_id["intro"]["thumbnail_jpeg_base64"].startswith("/9j/")  # JPEG
    assert "title" not in by_id["intro"]


def test_rerun_announces_again_without_encoding(tmp_path, monkeypatch, clips, published):
    monkeypatch.setenv("UPLOAD_DATA_DIR", str(tmp_path))
    (tmp_path / "intro.mp4").write_bytes(clips["480"].read_bytes())

    from app.announce import announce

    assert asyncio.run(announce()) == 1

    def no_encoding(*_args):
        raise AssertionError("réencodage au second passage")

    monkeypatch.setattr("app.announce.transcode", no_encoding)
    assert asyncio.run(announce()) == 1
    assert [data["video_id"] for _t, data in published] == ["intro", "intro"]


def test_mp4_next_to_its_folder_is_only_deleted(tmp_path, monkeypatch, clips, published):
    """Reprise après une coupure entre le renommage et la suppression du MP4."""
    monkeypatch.setenv("UPLOAD_DATA_DIR", str(tmp_path))
    (tmp_path / "intro.mp4").write_bytes(clips["480"].read_bytes())

    from app.announce import announce

    assert asyncio.run(announce()) == 1
    (tmp_path / "intro.mp4").write_bytes(b"left over")
    monkeypatch.setattr("app.announce.transcode", lambda *_a: pytest.fail("réencodage"))

    assert asyncio.run(announce()) == 1
    assert not (tmp_path / "intro.mp4").exists()
