"""Consommation de catalog.video-uploaded. Démarre seulement si CATALOG_AMQP_URL est défini."""

import asyncio
import json
import logging
import os
import uuid
from datetime import datetime, timezone

from sqlalchemy.exc import DataError, IntegrityError

from . import metrics
from .db import SessionLocal
from .events import ingest_uploaded

logger = logging.getLogger(__name__)

QUEUE = "catalog.video-uploaded"
# Créées à l'import : les deux séries valent 0 avant le premier message.
PROCESSED = metrics.MESSAGES_PROCESSED.labels(queue=QUEUE)
REJECTED = metrics.MESSAGES_REJECTED.labels(queue=QUEUE)


def amqp_url() -> str:
    return os.environ.get("CATALOG_AMQP_URL", "").strip()


def _envelope(kind: str, data: dict) -> tuple[str, bytes]:
    event_id = str(uuid.uuid4())
    body = {
        "event_id": event_id,
        "type": kind,
        "occurred_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "data": data,
    }
    return event_id, json.dumps(body).encode()


async def retrying(task) -> None:
    """Relance task tant que le broker est injoignable (pod démarré avant RabbitMQ)."""
    while True:
        try:
            return await task()
        except Exception:
            logger.exception("bus indisponible, nouvel essai dans 5 s")
            await asyncio.sleep(5)


async def publish_messages(pairs: list[tuple[str, dict]]) -> None:
    url = amqp_url()
    if not url or not pairs:
        return
    import aio_pika

    connection = await aio_pika.connect_robust(url)
    try:
        channel = await connection.channel(
            publisher_confirms=True, on_return_raises=True
        )
        exchange = await channel.declare_exchange(
            "stream321.events", aio_pika.ExchangeType.TOPIC, durable=True
        )
        for kind, data in pairs:
            event_id, raw = _envelope(kind, data)
            await exchange.publish(
                aio_pika.Message(
                    body=raw,
                    content_type="application/json",
                    delivery_mode=aio_pika.DeliveryMode.PERSISTENT,
                    message_id=event_id,
                ),
                routing_key=kind,
            )
    finally:
        await connection.close()


async def handle_uploaded_message(message, publish) -> None:
    """Traite un message de la queue : ack, reject ou nack selon MIGRATION_V2 5.3."""
    try:
        payload = json.loads(message.body)
    except ValueError:  # JSON invalide ou octets non UTF-8
        payload = None
    if not isinstance(payload, dict) or not isinstance(payload.get("data") or {}, dict):
        await message.reject(requeue=False)
        REJECTED.inc()
        return
    pending: list[tuple[str, dict]] = []
    db = SessionLocal()
    try:
        await asyncio.to_thread(
            ingest_uploaded,
            db,
            payload,
            lambda kind, data: pending.append((kind, data)),
        )
        for kind, data in pending:
            await publish(kind, data)
        await message.ack()
        PROCESSED.inc()
    except (IntegrityError, DataError):  # rejouer ne changera rien
        await message.reject(requeue=False)
        REJECTED.inc()
    except Exception:
        await message.nack(requeue=True)
    finally:
        db.close()


async def consume_uploaded() -> None:
    url = amqp_url()
    if not url:
        return
    import aio_pika

    connection = await aio_pika.connect_robust(url)
    try:
        channel = await connection.channel()
        await channel.set_qos(prefetch_count=5)
        exchange = await channel.declare_exchange(
            "stream321.events", aio_pika.ExchangeType.TOPIC, durable=True
        )
        queue = await channel.declare_queue(QUEUE, durable=True)
        await queue.bind(exchange, routing_key="video.uploaded")

        confirm = await connection.channel(publisher_confirms=True)
        topic = await confirm.declare_exchange(
            "stream321.events", aio_pika.ExchangeType.TOPIC, durable=True
        )

        async def publish(kind: str, data: dict) -> None:
            event_id, raw = _envelope(kind, data)
            await topic.publish(
                aio_pika.Message(
                    body=raw,
                    content_type="application/json",
                    delivery_mode=aio_pika.DeliveryMode.PERSISTENT,
                    message_id=event_id,
                ),
                routing_key=kind,
            )

        async with queue.iterator() as messages:
            async for message in messages:
                await handle_uploaded_message(message, publish)
    finally:
        await connection.close()
