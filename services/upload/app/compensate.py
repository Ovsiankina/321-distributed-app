import re
import shutil
from pathlib import Path

VIDEO_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


def delete_video_file(directory: Path, video_id: str) -> bool:
    """Supprime le dossier HLS, le dossier partiel et la source de la vidéo (idempotent)."""
    if not VIDEO_ID_RE.match(video_id):
        return False
    removed = False
    for name in (video_id, f"{video_id}.hls.part"):
        if (directory / name).is_dir():
            shutil.rmtree(directory / name, ignore_errors=True)
            removed = True
    # `.mp4` : vidéos d'avant la migration, tant que `announce` ne les a pas converties.
    for name in (f"{video_id}.upload", f"{video_id}.upload.part", f"{video_id}.mp4", f"{video_id}.mp4.part"):
        path = directory / name
        if path.is_file():
            path.unlink()
            removed = True
    return removed
