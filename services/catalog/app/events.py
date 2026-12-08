"""Traitement de video.uploaded. Le publisher (video.published / rejected) est injecté."""

import base64
import json
import logging
from collections.abc import Callable

from sqlalchemy.orm import Session

from .models import ProcessedEvent, Tag, Video

logger = logging.getLogger(__name__)

MAX_THUMBNAIL_BYTES = 256 * 1024
Publisher = Callable[[str, dict], None]


def ingest_uploaded(db: Session, message: dict, publish: Publisher) -> str:
    """Retourne published, rejected, ignored ou duplicate."""
    event_id = str(message.get("event_id") or "")
    data = message.get("data") or {}
    video_id = str(data.get("video_id") or "")
    if not event_id or not video_id:
        return "ignored"
    if db.get(ProcessedEvent, event_id) is not None:
        existing = db.get(Video, video_id)
        if existing is not None:
            publish(
                "video.published",
                {
                    "video_id": existing.id,
                    "channel_id": existing.channel_id,
                    "title": existing.title,
                },
            )
        elif data.get("origin") != "dataset":
            # le publish de video.rejected a pu échouer après le commit : on le rejoue.
            # Jamais pour un fichier du jeu de démonstration : Média le supprimerait.
            reason = _invalid_reason(data)
            if reason:
                publish("video.rejected", {"video_id": video_id, "reason": reason})
        return "duplicate"

    origin = data.get("origin")
    if origin == "dataset":
        video = db.get(Video, video_id)
        thumb = _decode_thumbnail(data.get("thumbnail_jpeg_base64"))
        if video is None:
            logger.info("video.uploaded dataset ignoré, vidéo inconnue: %s", video_id)
        else:
            if video.source != "upload" and thumb is not None:
                video.thumbnail_jpeg = thumb
            qualities = data.get("qualities")
            if _valid_qualities(qualities):
                video.qualities = json.dumps(qualities)
                video.stream_modes = '["hls"]'
        db.add(ProcessedEvent(event_id=event_id))
        db.commit()
        return "dataset"

    reason = _invalid_reason(data)
    if reason:
        publish("video.rejected", {"video_id": video_id, "reason": reason})
        db.add(ProcessedEvent(event_id=event_id))
        db.commit()
        return "rejected"

    thumb = _decode_thumbnail(data.get("thumbnail_jpeg_base64"))
    video = db.get(Video, video_id)
    qualities = json.dumps(data.get("qualities") or ["360p", "720p"])
    if video is None:
        video = Video(
            id=video_id,
            channel_id=str(data["channel_id"]),
            title=str(data["title"]),
            description=str(data.get("description") or ""),
            thumbnail_path="",
            duration_seconds=int(data["duration_seconds"]),
            featured=False,
            qualities=qualities,
            subtitle_langs="[]",
            stream_modes='["hls"]',
            subtitle_formats="[]",
            source="upload",
            thumbnail_jpeg=thumb,
        )
        db.add(video)
        db.flush()
    else:
        video.channel_id = str(data["channel_id"])
        video.title = str(data["title"])
        video.description = str(data.get("description") or "")
        video.duration_seconds = int(data["duration_seconds"])
        video.qualities = qualities
        video.source = "upload"
        video.thumbnail_jpeg = thumb
        video.tag_rows.clear()
    for tag in dict.fromkeys(str(t) for t in data.get("tags") or []):
        db.add(Tag(tag=tag, video_id=video_id))
    db.add(ProcessedEvent(event_id=event_id))
    db.commit()
    publish(
        "video.published",
        {
            "video_id": video_id,
            "channel_id": str(data["channel_id"]),
            "title": str(data["title"]),
        },
    )
    return "published"


def startup_messages(videos: list[Video], removed: list[dict]) -> list[tuple[str, dict]]:
    messages = [
        (
            "video.published",
            {"video_id": video.id, "channel_id": video.channel_id, "title": video.title},
        )
        for video in videos
    ]
    messages.extend(
        (
            "video.removed",
            {
                "video_id": item["video_id"],
                "channel_id": item["channel_id"],
                "title": item["title"],
            },
        )
        for item in removed
    )
    return messages


def _valid_qualities(value) -> bool:
    return isinstance(value, list) and bool(value) and set(value) <= {"360p", "720p"}


def _decode_thumbnail(raw) -> bytes | None:
    if not isinstance(raw, str) or not raw:
        return None
    try:
        blob = base64.b64decode(raw, validate=True)
    except (ValueError, TypeError):
        return None
    if len(blob) > MAX_THUMBNAIL_BYTES or not blob.startswith(b"\xff\xd8"):
        return None
    return blob


def _invalid_reason(data: dict) -> str | None:
    if not str(data.get("title") or "").strip() or not str(data.get("channel_id") or "").strip():
        return "invalid_metadata"
    if not isinstance(data.get("tags"), list):
        return "invalid_metadata"
    try:
        duration = int(data.get("duration_seconds"))
    except (TypeError, ValueError):
        return "invalid_duration"
    if duration < 1:
        return "invalid_duration"
    if _decode_thumbnail(data.get("thumbnail_jpeg_base64")) is None:
        return "invalid_thumbnail"
    return None
