"""Métriques Prometheus du service Catalog (MIGRATION_V2 6.6, étape 17).

`GET /metrics` est hors du préfixe `/api` : la Gateway ne la route jamais, elle
n'est donc joignable que depuis le cluster. Le service ne connaît pas
Prometheus : il répond seulement quand il l'interroge (R2).
"""

import logging
import time

from fastapi import APIRouter, Response
from prometheus_client import (
    CONTENT_TYPE_LATEST,
    CollectorRegistry,
    Counter,
    Histogram,
    disable_created_metrics,
    generate_latest,
)
from starlette.routing import Match
from starlette.types import ASGIApp, Message, Receive, Scope, Send

# Pas de série `*_created` à côté de chaque compteur : rien ne la lit.
disable_created_metrics()

# Un registre propre à ce module plutôt que le registre global de
# prometheus-client : les tests réimportent `app` à chaque test, et le registre
# global refuserait d'enregistrer une seconde fois les mêmes noms.
registry = CollectorRegistry()

LABELS = ("route", "method", "status")
HTTP_REQUESTS = Counter(
    "http_requests_total",
    "Requêtes HTTP reçues, par route, méthode et code de réponse.",
    LABELS,
    registry=registry,
)
HTTP_DURATION = Histogram(
    "http_request_duration_seconds",
    "Durée des requêtes HTTP en secondes, jusqu'à la fin de la réponse.",
    LABELS,
    registry=registry,
)

# Subscriber (MIGRATION_V2 5.3) : un message acquitté est traité, même quand il
# fait échouer la saga (`video.rejected`) ; un message illisible est rejeté sans
# remise en queue. Après un `nack`, le message revient et sera compté à ce moment.
MESSAGES_PROCESSED = Counter(
    "messages_processed_total",
    "Messages du bus traités puis acquittés, par queue.",
    ["queue"],
    registry=registry,
)
MESSAGES_REJECTED = Counter(
    "messages_rejected_total",
    "Messages du bus illisibles, rejetés sans remise en queue, par queue.",
    ["queue"],
    registry=registry,
)

# Appelés en continu par les sondes Kubernetes et par Prometheus.
QUIET_PATHS = frozenset({"/health", "/metrics"})

router = APIRouter()


@router.get("/metrics", include_in_schema=False)
def expose_metrics() -> Response:
    return Response(generate_latest(registry), media_type=CONTENT_TYPE_LATEST)


def route_template(scope: Scope) -> str:
    """Gabarit de la route servie, par exemple `/api/v2/catalog/{path:path}`.

    Jamais le chemin reçu : un identifiant par étiquette créerait une série par
    vidéo. Aucune route ne correspond : `unmatched`.
    """
    partial = None
    for route in scope["app"].routes:
        match, _ = route.matches(scope)
        if match is Match.FULL:
            return route.path
        if match is Match.PARTIAL and partial is None:
            partial = route.path  # bon chemin, autre méthode : 405
    return partial or "unmatched"


class MetricsMiddleware:
    """Compte chaque requête HTTP et mesure sa durée, corps en flux compris."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        status = 500  # exception avant toute réponse : Starlette répond 500
        start = time.perf_counter()

        async def send_and_keep_status(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
            await send(message)

        try:
            await self.app(scope, receive, send_and_keep_status)
        finally:
            labels = (route_template(scope), scope["method"], str(status))
            HTTP_REQUESTS.labels(*labels).inc()
            HTTP_DURATION.labels(*labels).observe(time.perf_counter() - start)


class QuietPathsFilter(logging.Filter):
    """Retire `/health` et `/metrics` du journal d'accès d'uvicorn (6.6, point 4)."""

    def filter(self, record: logging.LogRecord) -> bool:
        # uvicorn journalise '%s - "%s %s HTTP/%s" %d' : client, méthode,
        # chemin avec sa query, version HTTP, code.
        args = record.args
        if isinstance(args, tuple) and len(args) >= 3:
            return str(args[2]).split("?", 1)[0] not in QUIET_PATHS
        return True
