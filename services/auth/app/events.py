"""Traitement de video.published et video.removed (MIGRATION_V2 5.3), sans accès au bus."""

from sqlalchemy import delete
from sqlalchemy.orm import Session

from .models import Favorite, ProcessedEvent, VideoRef


class BadEvent(ValueError):
    """Message lisible mais inutilisable : à rejeter sans remise en queue."""


def apply_event(db: Session, routing_key: str, message: dict) -> str:
    """Retourne applied ou duplicate. Lève BadEvent si le message est inutilisable."""
    if not isinstance(message, dict) or not isinstance(message.get("data"), dict):
        raise BadEvent("enveloppe invalide")
    event_id = str(message.get("event_id") or "")
    video_id = str(message["data"].get("video_id") or "")
    if not event_id or not video_id or routing_key not in HANDLED:
        raise BadEvent("champs manquants")
    if db.get(ProcessedEvent, event_id) is not None:
        return "duplicate"
    if routing_key == "video.published":
        data = message["data"]
        title, channel_id = data.get("title"), data.get("channel_id")
        if not title or not channel_id:
            raise BadEvent("video.published incomplet")
        db.merge(VideoRef(video_id=video_id, title=str(title), channel_id=str(channel_id)))
    else:
        db.execute(delete(Favorite).where(Favorite.video_id == video_id))
        db.execute(delete(VideoRef).where(VideoRef.video_id == video_id))
    db.add(ProcessedEvent(event_id=event_id))
    db.commit()
    return "applied"


HANDLED = ("video.published", "video.removed")
