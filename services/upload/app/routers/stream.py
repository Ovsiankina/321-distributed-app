import re

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import Response

from ..compensate import VIDEO_ID_RE
from ..config import data_dir

router = APIRouter(prefix="/api/stream", tags=["streaming"])

QUALITY_RE = re.compile(r"^(360p|720p)$")
FILE_RE = re.compile(r"^(index\.m3u8|seg_[0-9]{3,5}\.ts)$")
MEDIA_TYPES = {".m3u8": "application/vnd.apple.mpegurl", ".ts": "video/mp2t"}


def _serve(request: Request, video_id: str, quality: str | None, name: str) -> Response:
    # Chaque segment du chemin est validé avant de construire un chemin : ni `/`, ni `..`, ni nom libre.
    valid = VIDEO_ID_RE.match(video_id) and (
        (QUALITY_RE.match(quality) and FILE_RE.match(name)) if quality else name == "master.m3u8"
    )
    path = data_dir() / video_id / (quality or "") / name
    if not valid or not path.is_file():
        raise HTTPException(status_code=404, detail="Vidéo introuvable")
    media_type = MEDIA_TYPES[path.suffix]
    if request.method == "HEAD":
        return Response(headers={"Content-Length": str(path.stat().st_size)}, media_type=media_type)
    # Pas de Range : fichier entier. Un segment pèse quelques Mo, la lecture en mémoire suffit.
    return Response(path.read_bytes(), media_type=media_type)


@router.api_route("/{video_id}/master.m3u8", methods=["GET", "HEAD"])
def stream_master(video_id: str, request: Request):
    return _serve(request, video_id, None, "master.m3u8")


@router.api_route("/{video_id}/{quality}/{file}", methods=["GET", "HEAD"])
def stream_file(video_id: str, quality: str, file: str, request: Request):
    return _serve(request, video_id, quality, file)
