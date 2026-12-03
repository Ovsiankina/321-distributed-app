"""
Upload (Média) : identité par en-têtes Gateway (R7), pas de JWT direct.

Appel direct au service (port 8003) : `X-User-Id` et `X-Channel-Id` obligatoires
pour un créateur. Sans broker (`UPLOAD_AMQP_URL`), la publication échoue en 503
une fois le fichier validé.
"""

from __future__ import annotations

import httpx
import pytest

from http_env import upload_http

pytestmark = pytest.mark.integration

UPLOAD_PATH = "/api/upload/videos"
SAMPLE_MP4 = ("clip.mp4", b"\x00\x00\x00\x18ftyp", "video/mp4")


def test_upload_without_identity_returns_401(upload_http: httpx.Client):
    response = upload_http.post(
        UPLOAD_PATH,
        files={"file": SAMPLE_MP4},
        data={"title": "integration"},
    )
    assert response.status_code == 401, response.text


def test_upload_without_channel_returns_403(upload_http: httpx.Client):
    response = upload_http.post(
        UPLOAD_PATH,
        headers={"X-User-Id": "1"},
        files={"file": SAMPLE_MP4},
        data={"title": "integration"},
    )
    assert response.status_code == 403, response.text