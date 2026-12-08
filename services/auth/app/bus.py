"""Consommation de video.published / video.removed. Démarre seulement si AUTH_AMQP_URL est défini."""

import asyncio
import json
import os

from . import metrics
from .db import SessionLocal
from .events import HANDLED, BadEvent, apply_event

QUEUE = "auth.video-events"
# Créées à l'import : les deux séries valent 0 avant le premier message.
PROCESSED = metrics.MESSAGES_PROCESSED.labels(queue=QUEUE)
REJECTED = metrics.MESSAGES_REJECTED.labels(queue=QUEUE)


def amqp_url() -> str:
    return os.environ.get("AUTH_AMQP_URL", "").strip()


def _apply(routing_key: str, payload: dict) -> None:
    db = SessionLocal()
    try:
        apply_event(db, routing_key, payload)
    finally:
        db.close()


async def handle_message(message) -> None:
    """Ack après commit ; reject sans remise si illisible ; nack avec remise sinon."""
    try:
        payload = json.loads(message.body)
        await asyncio.to_thread(_apply, message.routing_key, payload)
    except (json.JSONDecodeError, UnicodeDecodeError, BadEvent):
        await message.reject(requeue=False)
        REJECTED.inc()
        return
    except Exception:
        await message.nack(requeue=True)
        return
    await message.ack()
    PROCESSED.inc()


async def consume_video_events() -> None:
    url = amqp_url()
    if not url:
        return
    import aio_pika

    connection = await aio_pika.connect_robust(url)
    channel = await connection.channel()
    await channel.set_qos(prefetch_count=5)
    exchange = await channel.declare_exchange(
        "stream321.events", aio_pika.ExchangeType.TOPIC, durable=True
    )
    queue = await channel.declare_queue(QUEUE, durable=True)
    for key in HANDLED:
        await queue.bind(exchange, routing_key=key)
    async with queue.iterator() as messages:
        async for message in messages:
            await handle_message(message)
