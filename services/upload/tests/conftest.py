import importlib
import subprocess
import sys

import pytest
from fastapi.testclient import TestClient


def _purge_app_modules() -> None:
    for name in list(sys.modules):
        if name == "app" or name.startswith("app."):
            del sys.modules[name]


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("UPLOAD_DATA_DIR", str(tmp_path / "videos"))
    _purge_app_modules()
    main = importlib.import_module("app.main")
    with TestClient(main.app) as test_client:
        yield test_client


@pytest.fixture
def creator_headers() -> dict[str, str]:
    return {"X-User-Id": "7", "X-Channel-Id": "UC-demo"}


def _clip(path, size: str, audio: bool = True):
    cmd = ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"testsrc=size={size}:rate=10:duration=8"]
    if audio:
        cmd += ["-f", "lavfi", "-i", "sine=duration=8", "-c:a", "aac", "-shortest"]
    subprocess.run(cmd + ["-c:v", "libx264", "-pix_fmt", "yuv420p", str(path)], check=True)
    return path


@pytest.fixture(scope="session")
def clips(tmp_path_factory):
    """Clips générés avec ffmpeg : 1080p avec audio, 480p avec audio, 720p sans audio."""
    folder = tmp_path_factory.mktemp("clips")
    return {
        "1080": _clip(folder / "1080.mp4", "1920x1080"),
        "480": _clip(folder / "480.mp4", "854x480"),
        "720-silent": _clip(folder / "720.mp4", "1280x720", audio=False),
    }
