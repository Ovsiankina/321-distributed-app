# API Gateway

Point d'entrée unique. Le client n'appelle pas les microservices. La v1 (`/api`) reste en place. La v2 (`/api/v2`) est routée vers Auth, Catalog et le Service Média. Le JWT est vérifié sur `me`, les favoris et l'envoi. `Range` est relayé vers Média.

Contrat : [`docs/API_GATEWAY.md`](../../docs/API_GATEWAY.md), [`docs/api/gateway.openapi.yaml`](../../docs/api/gateway.openapi.yaml).

## Périmètre

| Route | Comportement |
|-------|----------------|
| `GET /health` | `{"status":"ok","service":"gateway"}` |
| `GET /api/home` | Stub `{"sections":[]}` |
| `/api/v2/auth/*` | Auth. JWT sur `me` et `favorites` |
| `/api/v2/catalog/*` | Catalog, lecture publique |
| `POST /api/v2/upload/videos` | Service Média, JWT créateur requis |
| `GET /api/v2/stream/{id}` | Service Média, `Range` relayé |
| `/api/*` hors `/api/v2` | Même services, en-tête `Deprecation: true` |
| Autre `/api/*` | **404** `Route inconnue` |

## Port (E0-04)

| Environnement | URL |
|---------------|-----|
| Local (uvicorn) | `http://127.0.0.1:8000` |
| Docker (compose) | `http://127.0.0.1:${GATEWAY_PORT:-8000}` |

Référence interne : Auth **8001**, Catalog **8002**, Service Média **8003** (envoi et lecture). `GATEWAY_UPLOAD_URL` et `GATEWAY_STREAMING_URL` visent toutes les deux ce service.

## Développement local

```bash
cd services/gateway
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
export GATEWAY_CATALOG_URL=http://127.0.0.1:8002
export GATEWAY_AUTH_URL=http://127.0.0.1:8001
export GATEWAY_STREAMING_URL=http://127.0.0.1:8003
export GATEWAY_SUBTITLES_URL=http://127.0.0.1:8004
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
