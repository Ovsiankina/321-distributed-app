from conftest import bearer, register

PATH = "/api/auth/favorites"


def _seed(video_id="intro", title="Intro", channel_id="UC-demo"):
    from app.db import SessionLocal
    from app.models import VideoRef

    with SessionLocal() as db:
        db.merge(VideoRef(video_id=video_id, title=title, channel_id=channel_id))
        db.commit()


def _auth(client, email="alice@example.com"):
    return bearer(register(client, email=email).json()["token"])


def test_requires_identity(client):
    assert client.get(PATH).status_code == 401
    assert client.post(f"{PATH}/intro").status_code == 401
    assert client.delete(f"{PATH}/intro").status_code == 401
    assert client.get(PATH, headers={"X-User-Id": "abc"}).status_code == 401


def test_post_unknown_video_is_404(client):
    response = client.post(f"{PATH}/ghost", headers=_auth(client))
    assert response.status_code == 404
    assert response.json() == {"detail": "Vidéo introuvable"}


def test_post_is_201_and_idempotent(client):
    _seed()
    headers = _auth(client)
    for _ in range(2):
        response = client.post(f"{PATH}/intro", headers=headers)
        assert response.status_code == 201
        assert response.json() == {"ok": True, "video_id": "intro"}
    assert client.get(PATH, headers=headers).json()["video_ids"] == ["intro"]


def test_get_body_shape(client):
    _seed()
    headers = _auth(client)
    assert client.get(PATH, headers=headers).json() == {"video_ids": [], "videos": []}
    client.post(f"{PATH}/intro", headers=headers)
    assert client.get(PATH, headers=headers).json() == {
        "video_ids": ["intro"],
        "videos": [{"id": "intro", "title": "Intro", "channel_id": "UC-demo"}],
    }


def test_delete_then_absent_is_204(client):
    _seed()
    headers = _auth(client)
    client.post(f"{PATH}/intro", headers=headers)
    assert client.delete(f"{PATH}/intro", headers=headers).status_code == 204
    assert client.delete(f"{PATH}/intro", headers=headers).status_code == 204
    assert client.get(PATH, headers=headers).json()["video_ids"] == []


def test_x_user_id_header_and_isolation(client):
    _seed()
    client.post(f"{PATH}/intro", headers={"X-User-Id": "7"})
    assert client.get(PATH, headers={"X-User-Id": "7"}).json()["video_ids"] == ["intro"]
    assert client.get(PATH, headers={"X-User-Id": "8"}).json()["video_ids"] == []
