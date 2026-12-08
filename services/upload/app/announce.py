"""Réencode les MP4 du volume en HLS, puis publie `video.uploaded` (`origin=dataset`) pour chaque dossier HLS.

Usage : `python -m app.announce` (relançable : un dossier déjà réencodé n'est jamais réencodé)
"""

import asyncio
import base64

from .compensate import VIDEO_ID_RE
from .config import data_dir
from .media import make_thumbnail, probe_duration, qualities_in, transcode
from .messaging import publish_event


def dataset_message(video_id: str, duration: int, qualities: list[str], thumbnail: bytes) -> dict:
    return {
        "origin": "dataset",
        "video_id": video_id,
        "duration_seconds": duration,
        "qualities": qualities,
        "thumbnail_jpeg_base64": base64.b64encode(thumbnail).decode(),
    }


async def announce() -> int:
    directory = data_dir()
    if not directory.is_dir():
        return 0
    # Passe 1 : MP4 -> dossier HLS, puis suppression du MP4.
    for path in sorted(directory.glob("*.mp4")):
        video_id = path.name[: -len(".mp4")]
        if not VIDEO_ID_RE.match(video_id):
            continue
        if (directory / video_id).is_dir():  # reprise après une coupure entre le renommage et la suppression
            path.unlink()
            continue
        print(f"{video_id}: réencodage", flush=True)
        try:
            await asyncio.to_thread(transcode, path, directory, video_id)
        except Exception as error:
            print(f"{video_id}: échec, MP4 conservé ({error})", flush=True)
    # Passe 2 : annonce de chaque dossier HLS.
    published = 0
    for folder in sorted(p for p in directory.iterdir() if p.is_dir() and (p / "master.m3u8").is_file()):
        qualities = qualities_in(folder)
        if not VIDEO_ID_RE.match(folder.name) or not qualities:
            continue
        playlist = folder / qualities[-1] / "index.m3u8"  # la plus haute qualité
        duration = probe_duration(playlist)
        thumbnail = make_thumbnail(playlist) if duration else None
        if thumbnail is None:
            print(f"{folder.name}: illisible, ignorée", flush=True)
            continue
        await publish_event("video.uploaded", dataset_message(folder.name, duration, qualities, thumbnail))
        print(f"{folder.name}: annoncée ({', '.join(qualities)})", flush=True)
        published += 1
    return published


def main() -> int:
    print(asyncio.run(announce()))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
