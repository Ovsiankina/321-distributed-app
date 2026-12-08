import pytest

UPLOAD_PATH = "/api/upload/videos"


@pytest.fixture
def broker(monkeypatch):
    """Faux Broker : enregistre les messages et l'état du disque au moment de la publication."""
    published = []

    async def check_broker():
        pass

    async def publish_event(event_type, data):
        from app.config import data_dir

        folder = data_dir() / data["video_id"]
        published.append(
            {
                "type": event_type,
                "data": data,
                "folder_existed": (folder / "master.m3u8").is_file(),
                "source_existed": (data_dir() / f"{data['video_id']}.upload").exists(),
            }
        )

    monkeypatch.setattr("app.routers.upload.messaging.check_broker", check_broker)
    monkeypatch.setattr("app.routers.upload.messaging.publish_event", publish_event)
    return published


def _post(client, headers, content, **form):
    return client.post(
        UPLOAD_PATH,
        headers=headers,
        files={"file": ("clip.mp4", content, "video/mp4")},
        data={"title": "Demo", **form},
    )


def _leftovers():
    from app.config import data_dir

    return sorted(p.name for p in data_dir().iterdir())


@pytest.mark.parametrize(("clip", "qualities"), [("1080", ["360p", "720p"]), ("480", ["360p"])])
def test_upload_answers_202_then_publishes_the_produced_qualities(
    client, creator_headers, broker, clips, clip, qualities
):
    response = _post(client, creator_headers, clips[clip].read_bytes(), tags="a, b")

    assert response.status_code == 202, response.text
    video_id = response.json()["video_id"]
    assert response.json()["status"] == "processing"
    assert _leftovers() == [video_id]  # ni .upload ni .hls.part
    [message] = broker
    assert message["type"] == "video.uploaded"
    assert message["folder_existed"] and not message["source_existed"]
    assert message["data"]["qualities"] == qualities
    assert message["data"]["channel_id"] == "UC-demo"
    assert message["data"]["tags"] == ["a", "b"]
    assert message["data"]["duration_seconds"] == 8


def test_repeated_tag_fields_publish_every_tag(client, creator_headers, broker, clips):
    response = _post(client, creator_headers, clips["480"].read_bytes(), tags=["x", "y", "z", "x"])
    assert response.status_code == 202, response.text
    assert broker[0]["data"]["tags"] == ["x", "y", "z"]


def test_ffmpeg_failure_leaves_nothing_and_publishes_nothing(client, creator_headers, broker, clips, monkeypatch):
    def failing_ladder(_source, directory, _qualities):
        (directory / "360p").mkdir()
        (directory / "360p" / "seg_000.ts").write_bytes(b"half")
        raise RuntimeError("ffmpeg a échoué")

    monkeypatch.setattr("app.media.build_ladder", failing_ladder)

    response = _post(client, creator_headers, clips["480"].read_bytes())

    assert response.status_code == 202
    assert _leftovers() == []
    assert broker == []


def test_publish_failure_removes_the_folder(client, creator_headers, broker, clips, monkeypatch):
    async def failing_publish(_event_type, _data):
        raise ConnectionError("broker tombé")

    monkeypatch.setattr("app.routers.upload.messaging.publish_event", failing_publish)

    assert _post(client, creator_headers, clips["480"].read_bytes()).status_code == 202
    assert _leftovers() == []


def test_unreadable_file_is_422_and_deleted(client, creator_headers, broker):
    response = _post(client, creator_headers, b"not a video")
    assert response.status_code == 422
    assert _leftovers() == []


def test_unreachable_broker_is_503_and_nothing_is_kept(client, creator_headers, clips, monkeypatch):
    async def down():
        raise ConnectionError("pas de broker")

    monkeypatch.setattr("app.routers.upload.messaging.check_broker", down)
    response = _post(client, creator_headers, clips["480"].read_bytes())
    assert response.status_code == 503
    assert _leftovers() == []


def test_oversized_file_is_413_and_deleted(client, creator_headers, broker, monkeypatch):
    monkeypatch.setenv("UPLOAD_MAX_BYTES", "10")
    assert _post(client, creator_headers, b"x" * 100).status_code == 413
    assert _leftovers() == []
