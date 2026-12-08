UPLOAD_PATH = "/api/upload/videos"
SAMPLE = ("clip.mp4", b"\x00\x00\x00\x18ftyp", "video/mp4")


def test_upload_without_identity_returns_401(client):
    response = client.post(UPLOAD_PATH, files={"file": SAMPLE}, data={"title": "Demo"})
    assert response.status_code == 401


def test_upload_without_channel_returns_403(client):
    response = client.post(
        UPLOAD_PATH,
        headers={"X-User-Id": "1"},
        files={"file": SAMPLE},
        data={"title": "Demo"},
    )
    assert response.status_code == 403


def test_upload_rejects_non_mp4(client, creator_headers):
    response = client.post(
        UPLOAD_PATH,
        headers=creator_headers,
        files={"file": ("clip.txt", b"hi", "text/plain")},
        data={"title": "Demo"},
    )
    assert response.status_code == 415
