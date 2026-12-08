# Changelog

## [Unreleased]

### Changed

- Docs : streaming adaptatif HLS, compression à l'envoi et vraies qualités 360p/720p (#67, #68, #69). HLS et la conversion vidéo entrent dans le périmètre, dans le Service Média seul ; routes `/api/v2/stream/{video_id}/master.m3u8` et `/api/v2/stream/{video_id}/{quality}/{file}` à la place du MP4 progressif ; étapes 19 à 22 de la migration.
- Streaming adaptatif (étapes 19 à 22, #67, #68, #69) : Média réencode chaque envoi en HLS 360p/720p (H.264 + AAC, qualité constante plafonnée) en tâche de fond après le `202`, supprime la source, publie `video.uploaded` avec les qualités produites et sert playlists et segments ; la Gateway relaie les deux routes HLS ; le Catalog garde les qualités réelles et `stream_modes: ["hls"]` ; `announce` réencode le jeu de démonstration ; la SPA lit par hls.js avec un sélecteur « Auto » et les qualités réelles.
- SPA : favoris en cartes (#71), cartes de hauteur fixe (#72), marque « stream123 » (#73), recherche centrée (#74).
- Gateway (étape 14) : API v1 retirée. Routeurs `auth`, `catalog`, `streaming`, `subtitles`, `home`, en-tête `Deprecation`, `forward_request` et la config Subtitles supprimés ; `/api/*` hors `/api/v2` répond `404 Route inconnue`. Contrat OpenAPI et docs ramenés à la v2.
- Docs : spec v2 servie progressivement ; upload étape 9 confirmé (`API_GATEWAY.md`) ; décisions `channel_id` et formulaire d'envoi ; plan §8.1 (ordre 1/2-9, intégration backend, doc avant code) ; note R9 `bookworm`.

### Added

- Tests e2e Playwright en réseau dégradé (#70) : lecture et déplacement sur lien lent, reprise après coupure, changement de qualité.
- Métriques Prometheus (étape 17, #48) : `GET /metrics` (`prometheus-client`) dans la Gateway, Auth, Catalog et Média, hors du préfixe `/api`. `http_requests_total` et `http_request_duration_seconds` par `route`, `method` et `status` ; pour les Subscribers (Catalog, Média), `messages_processed_total` et `messages_rejected_total` par `queue`. `/health` et `/metrics` ne sont plus dans le journal d'accès.
- Kubernetes : `k8s/observability/`, namespace `observability` et Prometheus (StatefulSet, découverte des pods annotés de `stream321`, droits de lecture des pods par Role et RoleBinding).
- Gateway : routeur `/api/v2` (auth, catalog, stream, upload), `forward_v2` en flux, JWT EdDSA sur routes protégées, injection `X-User-Id` / `X-Channel-Id`, en-tête `Deprecation` sur v1.
- Catalog : consumer `video.uploaded` (queue `catalog.video-uploaded`), miniatures en base (`thumbnail_jpeg`), publications `video.published` / `video.rejected`, retrait ffmpeg et volumes vidéo.

- RabbitMQ local : `services/rabbitmq` (AMQP 5672 et console 15672 sur localhost, utilisateur `stream`). Auth, Catalog et Média déclarent l'exchange `stream321.events` quand leur `*_AMQP_URL` est défini.
- Kubernetes : manifestes `k8s/` du namespace `stream321` (étape 13) et image nginx de la SPA. Entrée du cluster par Traefik 3 : Deployment à 2 réplicas, Service `LoadBalancer` unique, Ingress de classe `traefik` avec `/api` vers la Gateway et `/` vers la SPA, TLS terminé par Traefik avec le Secret `stream321-tls`, métriques Prometheus sur une entrée interne. Tous les autres Services restent `ClusterIP`. Les Secrets réels ne sont pas versionnés.

- Microservice Auth (Python 3.12, port 8001) : `POST /api/auth/register`, `POST /api/auth/login` et `GET /api/auth/me` (E1-03). JWT signés en EdDSA et valables 1 h, mots de passe hachés en Argon2id, base MariaDB `auth-db`, 8 comptes créateurs seedés avec leur `channel_id`.
- Contrat Gateway 0.3.0 : `POST /api/auth/login` répond aussi 400 (corps invalide) et 429 (10 échecs en 60 s pour un même email, header `Retry-After`). Les exemples de `expires_in_hours` passent à 1.
- Microservice Gateway (Python 3.12) : port **8000** (E0-04), `GET /health`, stub `GET /api/home`, proxy `/api/subtitles/*` avec 502 si service cible injoignable (E0-05). Routes `/api/*` non couvertes : 404 `Route inconnue`.
- Gateway : proxy transparent `GET /api/catalog/*` vers le microservice catalog (E1-05), 502 si catalog injoignable.
- Gateway : proxy transparent `* /api/auth/*` et `GET /api/stream/*` vers auth (8001) et streaming (8003), 502 si service injoignable (E1-05).

### Fixed

- Gateway : un chemin proxifié qui sort de son préfixe, par exemple `/api/catalog/..%2F..%2Fmetrics`, répond 404. Il atteignait une autre route du service, dont `/metrics`.
- Média (`services/upload`) : upload conforme étape 9 (§6.4) : pas d'appel HTTP au Catalog (R2) ; `POST /api/upload/videos` → 202 après publication `video.uploaded` sur le broker, 503 si AMQP indisponible ; identité par `X-User-Id` / `X-Channel-Id` (R7) ; lecture `GET /api/stream/{id}` ; consumer `video.rejected` ; commande `python -m app.announce`.
- Auth : claim JWT `channel_id` pour les comptes créateurs (migration étape 3).
- Gateway v2 : routes auth limitées à register, login, me (favoris = étape 11).
- Auth, Catalog et Média rejoignent RabbitMQ par le réseau Docker `stream321` (`amqp://rabbitmq:5672`). Le port publié seulement sur `127.0.0.1` était injoignable depuis les conteneurs, et l'upload finissait en 502.
- Le catalog borne `ffmpeg` à 30 s lors de la génération des vignettes, pour qu'un MP4 bloquant ne fige plus le démarrage.
- `GET /health` interroge MariaDB et répond 503 quand la base est injoignable.
- Le pool SQLAlchemy MariaDB utilise `pool_pre_ping` pour écarter les connexions coupées après un redémarrage de `catalog-db`.
- Le CORS du catalog n'envoie plus `Access-Control-Allow-Credentials` avec une origine `*`.
- Le démarrage resynchronise le catalogue sous un verrou fichier. L'entrée `seed_if_empty`, qui synchronisait toujours malgré son nom, est retirée.
- Le handler d'upload est synchrone.
- Upload vérifie les JWT auth en EdDSA (`UPLOAD_JWT_PUBLIC_KEY`, `iss`, `aud`) au lieu d'un secret HS256 partagé.