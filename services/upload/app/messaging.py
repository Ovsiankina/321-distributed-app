"""Publication et consommation AMQP. Les tests remplacent publish_event."""

import asyncio
import json
import logging
import uuid
from datetime import datetime, timezone

from . import metrics
from .compensate import delete_video_file
from .config import amqp_url, data_dir

logger = logging.getLogger(__name__)

QUEUE = "media.video-rejected"
# Créées à l'import : les deux séries valent 0 avant le premier message.
PROCESSED = metrics.MESSAGES_PROCESSED.labels(queue=QUEUE)
REJECTED = metrics.MESSAGES_REJECTED.labels(queue=QUEUE)


class BrokerError(RuntimeError):
    pass


async def check_broker() -> None:
    """Lève si le Broker n'accepte pas une connexion : l'envoi répond 503 avant le 202."""
    url = amqp_url()
    if not url:
        raise BrokerError("UPLOAD_AMQP_URL absent")
    import aio_pika

    connection = await aio_pika.connect_robust(url, timeout=5)
    await connection.close()


async def publish_event(event_type: str, data: dict) -> None:
    url = amqp_url()
    if not url:
        raise BrokerError("UPLOAD_AMQP_URL absent")
    import aio_pika

    event_id = str(uuid.uuid4())
    body = {
        "event_id": event_id,
        "type": event_type,
        "occurred_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "data": data,
    }
    connection = await aio_pika.connect_robust(url)
    try:
        channel = await connection.channel(publisher_confirms=True, on_return_raises=True)
        exchange = await channel.declare_exchange(
            "stream321.events", aio_pika.ExchangeType.TOPIC, durable=True
        )
        await exchange.publish(
            aio_pika.Message(
                body=json.dumps(body).encode(),
                content_type="application/json",
                delivery_mode=aio_pika.DeliveryMode.PERSISTENT,
                message_id=event_id,
            ),
            routing_key=event_type,
        )
    finally:
        # Publication déjà confirmée : un échec de fermeture ne doit pas la faire passer pour un échec.
        try:
            await connection.close()
        except Exception:
            logger.warning("fermeture de la connexion AMQP échouée", exc_info=True)


def handle_rejected_payload(payload: dict) -> None:
    data = payload.get("data") if isinstance(payload, dict) else None
    video_id = data.get("video_id") if isinstance(data, dict) else None
    if isinstance(video_id, str):
        delete_video_file(data_dir(), video_id)


async def handle_rejected_message(message) -> None:
    """Traite un message de la queue : ack, reject ou nack selon MIGRATION_V2 5.3."""
    try:
        payload = json.loads(message.body)
    except ValueError:  # JSON invalide ou octets non UTF-8
        await message.reject(requeue=False)
        REJECTED.inc()
        return
    try:
        handle_rejected_payload(payload)
        await message.ack()
        PROCESSED.inc()
    except Exception:
        await message.nack(requeue=True)


async def retrying(task) -> None:
    """Relance task tant que le broker est injoignable (pod démarré avant RabbitMQ)."""
    while True:
        try:
            return await task()
        except Exception:
            logger.exception("bus indisponible, nouvel essai dans 5 s")
            await asyncio.sleep(5)


async def consume_rejected() -> None:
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
        await queue.bind(exchange, routing_key="video.rejected")
        async with queue.iterator() as messages:
            async for message in messages:
                await handle_rejected_message(message)
    finally:
        await connection.close()
