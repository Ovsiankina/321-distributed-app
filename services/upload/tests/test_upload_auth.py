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
    assert response.json() == {"detail": "Compte créateur requis"}


def test_upload_rejects_non_mp4(client, creator_headers):
    response = client.post(
        UPLOAD_PATH,
        headers=creator_headers,
        files={"file": ("clip.txt", b"hi", "text/plain")},
        data={"title": "Demo"},
    )
    assert response.status_code == 415
    assert response.json() == {"detail": "Format non pris en charge (MP4 seulement)"}


def test_upload_rejects_blank_title_and_empty_file(client, creator_headers):
    blank = client.post(UPLOAD_PATH, headers=creator_headers, files={"file": SAMPLE}, data={"title": " "})
    assert blank.status_code == 422
    assert blank.json() == {"detail": "Titre requis"}
    empty = client.post(
        UPLOAD_PATH, headers=creator_headers, files={"file": ("clip.mp4", b"", "video/mp4")}, data={"title": "Demo"}
    )
    assert empty.status_code == 422
    assert empty.json() == {"detail": "Fichier requis"}
