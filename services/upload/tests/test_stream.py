import pytest

M3U8 = "application/vnd.apple.mpegurl"


@pytest.fixture
def hls(client):
    from app.config import data_dir

    folder = data_dir() / "intro"
    (folder / "360p").mkdir(parents=True)
    (folder / "master.m3u8").write_text("#EXTM3U\n360p/index.m3u8\n")
    (folder / "360p" / "index.m3u8").write_text("#EXTM3U\nseg_000.ts\n")
    (folder / "360p" / "seg_000.ts").write_bytes(b"\x47" * 188)
    (data_dir() / "secret.txt").write_text("secret")
    return folder


@pytest.mark.parametrize(
    ("path", "media_type", "size"),
    [
        ("/api/stream/intro/master.m3u8", M3U8, 24),
        ("/api/stream/intro/360p/index.m3u8", M3U8, 19),
        ("/api/stream/intro/360p/seg_000.ts", "video/mp2t", 188),
    ],
)
def test_get_and_head_serve_the_whole_file(client, hls, path, media_type, size):
    response = client.get(path)
    assert response.status_code == 200
    assert response.headers["content-type"].split(";")[0] == media_type
    assert len(response.content) == size

    head = client.head(path)
    assert head.status_code == 200
    assert head.headers["content-type"].split(";")[0] == media_type
    assert head.headers["content-length"] == str(size)
    assert head.content == b""


@pytest.mark.parametrize(
    "path",
    [
        "/api/stream/other/master.m3u8",
        "/api/stream/intro/720p/index.m3u8",  # qualité valide, non produite
        "/api/stream/intro/1080p/index.m3u8",
        "/api/stream/intro/360p/seg_999.ts",
        "/api/stream/intro/360p/seg_1.ts",
        "/api/stream/intro/360p/seg_000.ts.bak",
        "/api/stream/intro/360p/x.m3u8",
        "/api/stream/intro/360p/index.m3u8.bak",
        "/api/stream/intro/360p/master.m3u8",
        "/api/stream/intro/%2e%2e/360p/index.m3u8",
        "/api/stream/intro/360p/..%2F..%2Fsecret.txt",
        "/api/stream/..%2Fintro/master.m3u8",
        "/api/stream/intro/..%2F..%2Fmetrics",
        "/api/stream/intro",
        "/api/stream/intro?quality=720p",
    ],
)
def test_refused_paths_are_404(client, hls, path):
    assert client.get(path).status_code == 404
    assert client.head(path).status_code == 404


def test_refusal_message_is_the_same_everywhere(client, hls):
    response = client.get("/api/stream/intro/1080p/index.m3u8")
    assert response.json() == {"detail": "Vidéo introuvable"}


def test_rejected_event_deletes_everything_of_the_video(client, hls):
    from app.config import data_dir
    from app.messaging import handle_rejected_payload
    from app.routers.upload import apply_rejection

    folder = data_dir()
    (folder / "intro.upload").write_bytes(b"src")
    (folder / "intro.hls.part").mkdir()
    (folder / "intro.mp4").write_bytes(b"old")
    apply_rejection("intro")
    assert sorted(p.name for p in folder.iterdir()) == ["secret.txt"]

    other = folder / "other"
    other.mkdir()
    handle_rejected_payload({"data": {"video_id": "intro", "reason": "invalid_metadata"}})
    handle_rejected_payload({"data": {"video_id": "intro", "reason": "invalid_metadata"}})
    handle_rejected_payload({"data": {"video_id": "../other"}})
    assert other.exists()
    handle_rejected_payload({"data": {"video_id": "other"}})
    assert not other.exists()
