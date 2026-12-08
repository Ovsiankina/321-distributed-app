from datetime import datetime

from sqlalchemy import DateTime, Integer, String, UniqueConstraint, func
from sqlalchemy.dialects.mysql import VARCHAR
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


def _exact_string(length: int) -> String:
    # MariaDB compare par défaut sans tenir compte de la casse (et, selon la
    # collation, des accents). SQLite compare octet par octet. La collation
    # binaire donne la même égalité sur les deux bases.
    return String(length).with_variant(
        VARCHAR(length, collation="utf8mb4_bin"), "mysql", "mariadb"
    )


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    email: Mapped[str] = mapped_column(_exact_string(255), unique=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    # Égal à videos.channel_id du service Catalog, sans clé étrangère.
    # NULL pour les comptes qui ne sont pas des créateurs.
    channel_id: Mapped[str | None] = mapped_column(_exact_string(64), unique=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class Favorite(Base):
    __tablename__ = "favorites"
    __table_args__ = (UniqueConstraint("user_id", "video_id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    # Sans clé étrangère vers users : les favoris sont rattachés par identifiant.
    user_id: Mapped[int] = mapped_column(Integer, index=True)
    video_id: Mapped[str] = mapped_column(_exact_string(128), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class VideoRef(Base):
    """Copie locale des vidéos connues, remplie par video.published (R3)."""

    __tablename__ = "video_refs"

    video_id: Mapped[str] = mapped_column(_exact_string(128), primary_key=True)
    title: Mapped[str] = mapped_column(String(512))
    channel_id: Mapped[str] = mapped_column(_exact_string(64))


class ProcessedEvent(Base):
    __tablename__ = "processed_events"

    event_id: Mapped[str] = mapped_column(String(64), primary_key=True)
