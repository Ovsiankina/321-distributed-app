import time

import httpx
import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from app import proxy as proxy_module

_KEY = Ed25519PrivateKey.generate()


def _pem() -> str:
    return _KEY.public_key().public_bytes(
        serialization.Encoding.PEM,
        serialization.PublicFormat.SubjectPublicKeyInfo,
    ).decode()


class _Upstream:
    def __init__(self, status_code, headers, chunks):
        self.status_code = status_code
        self.headers = headers
        self._chunks = chunks
        self.closed = False

    async def aiter_raw(self):
        for chunk in self._chunks:
            yield chunk

    async def aclose(self):
        self.closed = True


class _Client:
    def __init__(self, captured, upstream):
        self.captured = captured
        self.upstream = upstream

    def build_request(self, method, url, headers=None, content=None, timeout=None):
        self.captured.update(
            method=method,
            url=url,
            headers=headers or {},
            content=content,
            timeout=timeout,
        )
        return object()

    async def send(self, _request, stream=False):
        self.captured["stream"] = stream
        return self.upstream


def _install(client, captured, upstream):
    client.app.state.http_client = _Client(captured, upstream)


def test_v2_catalog_strips_version_and_ignores_client_identity(client):
    captured = {}
    upstream = _Upstream(200, {"content-type": "application/json"}, [b'{"items":[]}'])
    _install(client, captured, upstream)
    response = client.get(
        "/api/v2/catalog/videos",
        headers={"X-User-Id": "1", "X-Channel-Id": "spoof"},
    )
    assert response.status_code == 200
    assert response.content == b'{"items":[]}'
    assert captured["url"] == "http://catalog.test/api/catalog/videos"
    assert captured["stream"] is True
    assert not isinstance(captured["content"], (bytes, bytearray))
    assert "x-user-id" not in {name.lower() for name in captured["headers"]}
    assert captured["headers"]["x-forwarded-prefix"] == "/api/v2"
    assert upstream.closed is True


def test_v2_stream_forwards_chunks_and_range_headers(client):
    captured = {}
    upstream = _Upstream(
        206,
        {
            "content-type": "video/mp4",
            "content-length": "5",
            "content-range": "bytes 0-4/9",
            "accept-ranges": "bytes",
        },
        [b"ab", b"cde"],
    )
    _install(client, captured, upstream)
    response = client.get("/api/v2/stream/intro", headers={"Range": "bytes=0-4"})
    assert response.status_code == 206
    assert response.content == b"abcde"
    assert response.headers["content-range"] == "bytes 0-4/9"
    assert response.headers["accept-ranges"] == "bytes"
    assert captured["headers"]["range"] == "bytes=0-4"
    assert captured["timeout"] == 30.0
    assert upstream.closed is True


def test_v2_upload_requires_jwt(client):
    response = client.post("/api/v2/upload/videos")
    assert response.status_code == 401


def test_v2_unknown_route(client):
    response = client.get("/api/v2/subtitles/fr")
    assert response.status_code == 404


def _token(sub="42"):
    now = int(time.time())
    claims = {
        "iss": "stream321-auth",
        "aud": "stream321-api",
        "sub": sub,
        "iat": now,
        "exp": now + 600,
    }
    return jwt.encode(claims, _KEY, algorithm="EdDSA")


def test_v2_auth_favorites_require_jwt(client):
    assert client.get("/api/v2/auth/favorites").status_code == 401
    assert client.post("/api/v2/auth/favorites/intro").status_code == 401
    assert client.delete("/api/v2/auth/favorites/intro").status_code == 401


def test_v2_auth_favorites_forward_identity(client, monkeypatch):
    monkeypatch.setenv("GATEWAY_JWT_PUBLIC_KEY", _pem())
    for method, path, status in (
        ("GET", "favorites", 200),
        ("POST", "favorites/intro", 201),
        ("DELETE", "favorites/intro", 204),
    ):
        captured = {}
        _install(client, captured, _Upstream(status, {}, []))
        response = client.request(
            method,
            f"/api/v2/auth/{path}",
            headers={"Authorization": f"Bearer {_token()}", "X-User-Id": "spoof"},
        )
        assert response.status_code == status
        assert captured["method"] == method
        assert captured["url"] == f"http://auth.test/api/auth/{path}"
        assert captured["headers"]["x-user-id"] == "42"


def test_v1_catalog_is_marked_deprecated(client, monkeypatch):
    class Broken:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return None

        async def request(self, *_args, **_kwargs):
            raise httpx.ConnectError("down")

    monkeypatch.setattr(proxy_module.httpx, "AsyncClient", lambda **_kw: Broken())
    response = client.get("/api/catalog/videos")
    assert response.status_code == 502
    assert response.headers.get("deprecation") == "true"
