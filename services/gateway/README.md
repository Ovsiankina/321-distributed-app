# Microservice API Gateway

Point d'entrée public (E0-04 / E0-05). Les clients n'appellent pas les autres microservices directement.

Contrat : [`docs/API_GATEWAY.md`](../../docs/API_GATEWAY.md), [`docs/api/gateway.openapi.yaml`](../../docs/api/gateway.openapi.yaml).

## Périmètre actuel

| Route | Comportement |
|-------|----------------|
| `GET /health` | `{"status":"ok","service":"gateway"}` |
| `GET /metrics` | Métriques Prometheus de la Gateway (voir [Métriques](#métriques)) |
| `GET /api/home` | Stub `{"sections":[]}` |
| `GET /api/catalog/*` | Proxy transparent vers `GATEWAY_CATALOG_URL` (E1-05 catalog) |
| `* /api/auth/*` | Proxy transparent vers `GATEWAY_AUTH_URL` (E1-05 auth) |
| `GET /api/stream/*` | Proxy transparent vers `GATEWAY_STREAMING_URL` (E1-05 streaming MP4) |
| `* /api/subtitles/*` | Proxy transparent vers `GATEWAY_SUBTITLES_URL` |
| `/api/v2/auth/*`, `/api/v2/catalog/*`, `/api/v2/stream/*` | Proxy v2 (`forward_v2`, corps en flux, `X-Forwarded-Prefix`) |
| `POST /api/v2/upload/videos` | JWT vérifié, en-têtes `X-User-Id` / `X-Channel-Id` vers Média (403 si pas créateur) |
| Autre `/api/*` | **404** `Route inconnue` ; v1 reçoit `Deprecation: true` |

## Port (E0-04)

| Environnement | URL |
|---------------|-----|
| Local (uvicorn) | `http://127.0.0.1:8000` |
| Docker (compose) | `http://127.0.0.1:${GATEWAY_PORT:-8000}` |

Référence microservices internes : catalog **8002**, Média (upload + stream) **8003**, auth **8001**, subtitles **8004**.

## Développement local

```bash
cd services/gateway
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
export GATEWAY_CATALOG_URL=http://127.0.0.1:8002
export GATEWAY_AUTH_URL=http://127.0.0.1:8001
export GATEWAY_STREAMING_URL=http://127.0.0.1:8003
export GATEWAY_UPLOAD_URL=http://127.0.0.1:8003
export GATEWAY_SUBTITLES_URL=http://127.0.0.1:8004
export GATEWAY_JWT_PUBLIC_KEY="$(openssl pkey -in /chemin/auth-private.pem -pubout)"
uvicorn app.main:app --reload --port 8000
```

Tests :

```bash
pytest
```

### Smoke auth / streaming (POC Docker)

Les conteneurs `poc-gateway-auth-1` et `poc-gateway-streaming-1` n'exposent pas `8001`/`8003` sur l'hôte : utiliser leur IP bridge (ou publier les ports dans un compose local).

Avec le gateway sur `127.0.0.1:8000` et le catalog lab sur `8002` :

```bash
# terminal 1 : exporter GATEWAY_AUTH_URL / GATEWAY_STREAMING_URL (voir script)
./scripts/smoke_proxies_poc.sh
```

Le script résout les IP Docker, prend une `video_id` du catalog POC, attend **401** sur `GET /api/auth/me` (proxy OK) et **200** sur le streaming MP4.

## Docker

```bash
docker compose up --build
```

## Métriques

`GET /metrics` répond au format texte de Prometheus (`prometheus-client`) : `http_requests_total` et `http_request_duration_seconds`, par `route` (gabarit de la route, par exemple `/api/v2/catalog/{path:path}`), `method` et `status`. La route est hors du préfixe `/api` : Traefik n'envoie que `/api` à la Gateway, seul Prometheus l'appelle, depuis le cluster. `/health` et `/metrics` n'apparaissent pas dans le journal d'accès.

La Gateway ne route jamais le `/metrics` d'un service : `/api/metrics` et `/api/v2/metrics` répondent 404, et un chemin proxifié qui sort de son préfixe (`/api/catalog/..%2F..%2Fmetrics`) aussi.

```bash
curl -s http://127.0.0.1:8000/metrics | grep '^http_requests_total'
```

Collecte dans Kubernetes : [`k8s/observability/README.md`](../../k8s/observability/README.md).

## Variables d'environnement

| Variable | Défaut | Rôle |
|----------|--------|------|
| `GATEWAY_PORT` | `8000` | Port d'écoute (E0-04) |
| `GATEWAY_CATALOG_URL` | `http://127.0.0.1:8002` | Base URL du service Catalog |
| `GATEWAY_CATALOG_TIMEOUT_SECONDS` | `5.0` | Timeout HTTP vers Catalog |
| `GATEWAY_AUTH_URL` | `http://127.0.0.1:8001` | Base URL du service Auth |
| `GATEWAY_AUTH_TIMEOUT_SECONDS` | `5.0` | Timeout HTTP vers Auth |
| `GATEWAY_STREAMING_URL` | `http://127.0.0.1:8003` | Base URL du service Streaming |
| `GATEWAY_STREAMING_TIMEOUT_SECONDS` | `30.0` | Timeout HTTP vers Streaming (fichiers plus longs) |
| `GATEWAY_SUBTITLES_URL` | `http://127.0.0.1:8004` | Base URL du service Subtitles |
| `GATEWAY_SUBTITLES_TIMEOUT_SECONDS` | `5.0` | Timeout HTTP vers Subtitles |
| `GATEWAY_UPLOAD_URL` | `http://127.0.0.1:8003` | Base URL du service Média (upload) |
| `GATEWAY_UPLOAD_TIMEOUT_SECONDS` | `120.0` | Timeout HTTP vers Média |
| `GATEWAY_JWT_PUBLIC_KEY` | vide | PEM Ed25519 (Auth) ; requis pour les routes v2 protégées |
| `GATEWAY_JWT_ISSUER` / `GATEWAY_JWT_AUDIENCE` | `stream321-auth` / `stream321-api` | Claims JWT (R7) |
