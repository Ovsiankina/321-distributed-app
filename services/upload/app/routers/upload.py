import asyncio
import base64
import logging
import os
import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, BackgroundTasks, File, Form, HTTPException, Request, UploadFile

from .. import messaging
from ..compensate import delete_video_file
from ..config import data_dir, max_upload_bytes
from ..identity import require_creator
from ..media import make_thumbnail, probe_duration, probe_height, transcode

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/upload", tags=["upload"])
# Un réencodage à la fois par réplica : les suivants attendent.
_ENCODING = asyncio.Semaphore(1)


async def process_upload(video_id: str, payload: dict) -> None:
    directory = data_dir()
    async with _ENCODING:
        try:
            source = directory / f"{video_id}.upload"
            payload["qualities"] = await asyncio.to_thread(transcode, source, directory, video_id)
            await messaging.publish_event("video.uploaded", payload)
        except Exception as exc:
            stderr = getattr(exc, "stderr", None) or b""
            logger.exception(
                "traitement de la vidéo %s échoué, fichiers supprimés : %s",
                video_id,
                stderr.decode(errors="replace")[-2000:] if isinstance(stderr, bytes) else stderr,
            )
            await asyncio.to_thread(delete_video_file, directory, video_id)


@router.post("/videos", status_code=202)
async def upload_video(
    request: Request,
    background: BackgroundTasks,
    file: UploadFile = File(...),
    title: str = Form(...),
    description: str = Form(""),
    tags: list[str] = Form(default=[]),
):
    _user_id, channel_id = require_creator(request)
    if (file.content_type or "").lower() != "video/mp4":
        raise HTTPException(status_code=415, detail="Format non pris en charge (MP4 seulement)")
    if not title.strip():
        raise HTTPException(status_code=422, detail="Titre requis")

    video_id = uuid.uuid4().hex
    directory = data_dir()
    directory.mkdir(parents=True, exist_ok=True)
    partial = directory / f"{video_id}.upload.part"
    source = directory / f"{video_id}.upload"
    written = 0
    limit = max_upload_bytes()
    try:
        with partial.open("wb") as handle:
            while True:
                chunk = await file.read(1024 * 1024)
                if not chunk:
                    break
                written += len(chunk)
                if written > limit:
                    raise HTTPException(status_code=413, detail="Fichier trop volumineux")
                handle.write(chunk)
        if written == 0:
            raise HTTPException(status_code=422, detail="Fichier requis")
        os.replace(partial, source)

        duration = await asyncio.to_thread(probe_duration, source)
        height = await asyncio.to_thread(probe_height, source)
        thumbnail = await asyncio.to_thread(make_thumbnail, source) if duration and height else None
        if thumbnail is None:
            raise HTTPException(status_code=422, detail="Vidéo illisible")
        try:
            await messaging.check_broker()
        except Exception:
            raise HTTPException(status_code=503, detail="Service indisponible") from None
    except HTTPException:
        partial.unlink(missing_ok=True)
        source.unlink(missing_ok=True)
        raise

    tag_list = list(dict.fromkeys(p.strip() for t in tags for p in t.split(",") if p.strip()))
    payload = {
        "origin": "upload",
        "video_id": video_id,
        "channel_id": channel_id,
        "title": title.strip(),
        "description": description,
        "tags": tag_list,
        "duration_seconds": duration,
        "thumbnail_jpeg_base64": base64.b64encode(thumbnail).decode(),
        "uploaded_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }
    background.add_task(process_upload, video_id, payload)
    return {"video_id": video_id, "status": "processing"}


def apply_rejection(video_id: str) -> None:
    delete_video_file(data_dir(), video_id)
