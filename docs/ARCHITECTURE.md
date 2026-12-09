# Architecture

> **Statut : stable, contraignant.** Ce document décrit l'architecture cible de
> Stream321, décidée le 23 novembre 2026 et complétée le 30 novembre 2026
> (proxy inverse Traefik, observabilité). Toute
> contribution, humaine ou faite avec un agent IA, doit s'y conformer
> (voir [`CONTRIBUTING.md`](../CONTRIBUTING.md), règle 2). Un écart se discute
> et se corrige ici d'abord, dans une PR, avant tout code.
>
> **La cible n'est pas encore le code.** L'écart entre les deux est décrit en
> [État actuel et cible](#état-actuel-et-cible). On avance vers la cible par
> les étapes de [`architecture/MIGRATION_V2.md`](architecture/MIGRATION_V2.md),
> sans jamais casser l'API publique.
>
> **Décision du PO, 8 décembre 2026.** Le cache de la Gateway (Redis),
> l'exchange `stream321.logs`, Logstash, Elasticsearch et Kibana sont
> abandonnés. Les journaux restent sur la sortie standard des pods ;
> Prometheus collecte les métriques et Grafana les affiche (Prometheus est sa
> seule source de données). Toutes les décisions de
> [Questions ouvertes](#questions-ouvertes) sont confirmées comme proposées.
>
> **Décision du PO, 8 décembre 2026 (issues #67, #68, #69).** La lecture est
> en streaming adaptatif HLS, et Média réencode chaque vidéo à l'envoi en deux
> qualités réelles, 360p et 720p. HLS et la conversion vidéo entrent dans le
> périmètre, dans le Service Média seul : pas de nouveau service, pas de
> nouveau message, pas de volume partagé.

Documents liés :

| Document | Contenu | Fait foi pour |
|----------|---------|---------------|
| ce fichier | Règles, composants, communication, données, déploiement, observabilité | l'architecture |
| [`API_GATEWAY.md`](API_GATEWAY.md) et [`api/gateway.openapi.yaml`](api/gateway.openapi.yaml) | Routes publiques `/api/v2`, codes, schémas | l'API publique |
| [`architecture/MIGRATION_V2.md`](architecture/MIGRATION_V2.md) | Comment atteindre la cible, service par service, et dans quel ordre | le détail de mise en œuvre |
| [`architecture/`](architecture/README.md) | Modèles C4 (existant et cible) et diagrammes générés | les diagrammes |

En cas de contradiction : ce fichier l'emporte sur le guide de migration et sur
les diagrammes ; pour une route publique, le fichier OpenAPI l'emporte.
`architecture-321.drawio` est un schéma antérieur : il ne fait plus foi (il
séparait Upload et Streaming, voir [Composants](#composants)).

## Vue d'ensemble

Stream321 est une plateforme de streaming vidéo miniature, construite en
microservices pour le module 321. Un visiteur parcourt le catalogue, cherche
et regarde des vidéos ; un membre garde des favoris ; un créateur envoie des
vidéos.

Trois exigences du module structurent l'architecture :

1. une architecture en microservices ;
2. une API Gateway, point d'entrée unique ;
3. un MOM (middleware orienté messages) utilisé par au moins deux
   microservices.

![Conteneurs de la cible](architecture/to-be/diagrams/tobe-c2.svg)

## Règles

Ces règles sont les décisions d'architecture. Elles s'appliquent à tout
nouveau code. Le code existant qui les enfreint est listé en
[État actuel et cible](#état-actuel-et-cible) et se corrige par la migration.

| # | Règle | Origine |
|---|-------|---------|
| R1 | **Le client n'appelle que la Gateway.** Aucune URL de microservice n'est publique. La SPA n'appelle que `/api/v2`. | cours 01, API Gateway (p.14) |
| R2 | **Aucun microservice n'appelle un autre microservice.** Pas d'appel HTTP de service à service, même pour un contrôle de santé. Les seuls appels HTTP applicatifs vont du navigateur à la Gateway, puis de la Gateway à un service. Les sondes Kubernetes (`/health`) et la collecte des métriques par Prometheus (`/metrics`) sont des appels de la plateforme, pas d'un microservice : ils ne créent aucune dépendance entre services. | règle d'équipe, plus stricte que le cours |
| R3 | **Entre services, l'information passe par le bus de messages**, de façon asynchrone. Un service qui a besoin d'une donnée d'un autre en garde une copie locale, tenue à jour par les messages. | cours 02, MOM |
| R4 | **Chaque stockage a un seul service propriétaire.** Aucune base, aucun volume, aucun cache n'est lu ou monté par deux services différents. Seules les instances d'un même service partagent leur stockage. | cours 06 (p.3, p.7) |
| R5 | **Les fichiers vidéo ne passent jamais par le bus.** Un message porte des métadonnées et, au plus, une miniature JPEG de 256 ko. | décision d'équipe |
| R6 | **La v1 de l'API est retirée (étape 14) ; toute évolution se fait sous `/api/v2`.** Les services ne connaissent pas la version : la Gateway retire `/v2` avant de transmettre. | cours 01, strangler pattern (p.24) |
| R7 | **La Gateway vérifie le JWT en v2** et transmet l'identité aux services par `X-User-Id` et `X-Channel-Id`. Un en-tête d'identité envoyé par le client n'atteint jamais un service. | cours 01, tâches communes de la Gateway (p.14) |
| R8 | **Pas de code partagé entre services.** Chaque service garde sa propre copie des petits modules communs (le module du bus, `bus.py` ou `messaging.py`), sa propre image et ses propres dépendances : il reste déployable seul. | cours 01, indépendance des services (p.10) |
| R9 | **Tout outil, dépendance ou runtime s'installe et tourne dans un conteneur Docker basé sur Ubuntu**, sans réglage propre à une machine. | [`CONTRIBUTING.md`](../CONTRIBUTING.md), règle 1 |

**Conteneurs Python (R9).** Les microservices applicatifs utilisent l'image
officielle `python:3.12-slim-bookworm` (Debian). Cela reste conforme à C1 : les
dépendances (`pip`, `apt`) s'installent et la suite de tests passe dans
`ubuntu:24.04`, comme documenté pour Auth dans [`AUTH_SERVICE.md`](AUTH_SERVICE.md).

Ne pas ajouter : un service orchestrateur de saga, un appel HTTP entre
services « temporaire », un volume commun à deux services, une bibliothèque
Python partagée entre services, un nouveau microservice, un service ou une file de tâches pour la conversion vidéo, un outil d'observabilité appelé par le code d'un service
(les services ne connaissent que le bus et `/metrics`). Chacun de ces ajouts
demande d'abord une modification de ce fichier.

## Composants

Neuf conteneurs (au sens C4) forment Stream321.

| Conteneur | Rôle | Stack | Code | Port |
|-----------|------|-------|------|------|
| Application web | SPA : accueil, recherche, lecteur, connexion, favoris, envoi de vidéo | React, TypeScript, servie par nginx | `frontend/` | 80 |
| API Gateway | Point d'entrée unique. Sert `/api/v2`, vérifie le JWT, route vers les services, diffuse les corps en flux. N'agrège pas de réponses, ne contient pas de logique métier. | Python 3.12, FastAPI, httpx, PyJWT | `services/gateway/` | 8000 |
| Service Auth | Comptes, émission du JWT (Ed25519), favoris. Garde `video_refs`, sa copie locale des vidéos connues. | Python 3.12, FastAPI, SQLAlchemy, PyJWT, aio-pika | `services/auth/` | 8001 |
| Base Auth | Tables `users`, `favorites`, `video_refs`, `processed_events` | MariaDB 11 | | 3306 |
| Service Catalog | Métadonnées, recherche, miniatures servies depuis sa base. N'accède à aucun fichier vidéo. | Python 3.12, FastAPI, SQLAlchemy, aio-pika | `services/catalog/` | 8002 |
| Base Catalog | Tables `videos` (miniature en colonne BLOB), `tags`, `processed_events` | MariaDB 11 | | 3306 |
| Service Média | Reçoit les envois, crée la miniature, réencode la vidéo en HLS 360p et 720p (ffmpeg), publie `video.uploaded` une fois les fichiers écrits, sert les playlists et les segments. | Python 3.12, FastAPI, ffmpeg, aio-pika | `services/upload/` | 8003 |
| Stockage vidéo | Un dossier HLS par vidéo, `{video_id}/`. Privé au Service Média. | Volume (PVC `media-videos`) | | |
| Bus de messages | Le MOM : exchange topic `stream321.events`, une queue durable par service abonné | RabbitMQ 3 (AMQP 0-9-1) | | 5672 |

Le **Service Média** est le squelette `services/upload` étendu. Il n'existe
pas de service Upload ni de service Streaming séparés : le service qui stocke
les fichiers vidéo doit être celui qui les écrit et les lit (R4). Deux
services autour des mêmes fichiers demanderaient soit un volume partagé
(interdit par R4), soit un appel direct (interdit par R2), soit des vidéos
dans le bus (interdit par R5). Le dossier garde le nom `services/upload`.

**Traefik et Prometheus** ne sont pas des conteneurs de Stream321 : ce sont des outils de
la plateforme, comme Kubernetes. Aucun code de service ne les appelle. Ils
sont décrits en [Déploiement](#déploiement) et en
[Observabilité](#observabilité), et n'apparaissent que dans le diagramme de
déploiement.

Hors périmètre : services Subtitles et Recommendation, DASH, CDN. Ne pas les
créer. La conversion vidéo n'est pas un service : c'est le travail de ffmpeg
dans le Service Média, décrit en [Streaming adaptatif](#streaming-adaptatif-hls).

## Streaming adaptatif (HLS)

Le Service Média réencode la vidéo envoyée et la sert en HLS. Aucun autre
service ne touche aux fichiers (R4), et aucune vidéo ne passe par le bus (R5).

**Au dépôt.** Média écrit la source dans `{video_id}.upload`, mesure la durée et
la hauteur, extrait la miniature, répond `202`, puis, en tâche de fond :

1. produit les qualités de l'échelle : `360p` toujours (même pour une source
   plus petite), `720p` seulement si la hauteur de la source est d'au moins
   720 ; H.264 et AAC, segments d'environ 6 s, images clés alignées entre les
   qualités ;
2. écrit le résultat dans `{video_id}.hls.part/`, puis le renomme en
   `{video_id}/` : personne ne lit un dossier à moitié écrit ;
3. supprime la source : c'est la compression ;
4. publie `video.uploaded`, dont `qualities` liste les qualités réellement
   produites.

Une panne de ffmpeg supprime la source et le dossier partiel, et ne publie
rien : la vidéo n'apparaît jamais au catalogue.

**Fichiers** (dossier `{video_id}/` du Stockage vidéo) :

```text
master.m3u8          playlist maître : une entrée par qualité
360p/index.m3u8      playlist de la qualité
360p/seg_000.ts      segments, numérotés
720p/...             présent seulement si la source fait au moins 720 de haut
```

**Lecture.** La SPA charge `master.m3u8` avec hls.js (Chrome et Firefox ne
lisent pas HLS en natif ; Safari le lit sans bibliothèque). Le lecteur propose
« Auto » (le débit choisit la qualité) et les qualités de `qualities`.
Les routes sont publiques, sans JWT :

| Route (Gateway) | Réponse |
|-----------------|---------|
| `GET`, `HEAD /api/v2/stream/{video_id}/master.m3u8` | playlist maître, `application/vnd.apple.mpegurl` |
| `GET`, `HEAD /api/v2/stream/{video_id}/{quality}/{file}` | `index.m3u8` (`application/vnd.apple.mpegurl`) ou `seg_NNN.ts` (`video/mp2t`) |

Média valide chaque segment du chemin (identifiant de vidéo, qualité `360p` ou
`720p`, nom de fichier `index.m3u8` ou `seg_NNN.ts`) avant de construire un
chemin de fichier. Tout le reste répond `404`. L'ancienne route progressive
`/api/v2/stream/{video_id}?quality=` est supprimée.

**Vidéos du jeu de démonstration.** `python -m app.announce` réencode d'abord
les MP4 déjà présents dans le volume de la même façon, puis annonce chaque
dossier HLS.

## Communication

| Chemin | Nature | Protocole |
|--------|--------|-----------|
| Navigateur → Gateway → service | synchrone | JSON sur HTTP ; multipart pour l'envoi, HLS (playlists et segments) pour la lecture |
| Service → son propre stockage | synchrone, local | SQL (PyMySQL) ou système de fichiers |
| Service → bus → service | asynchrone | AMQP, messages JSON |
| Prometheus → `/metrics` des pods, de Traefik et de RabbitMQ | synchrone, plateforme | HTTP, à intervalle fixe |

### Synchrone : la Gateway

| Préfixe v2 | Service | JWT vérifié par la Gateway |
|------------|---------|----------------------------|
| `/api/v2/auth/*` | Auth | sur `me` et `favorites` |
| `/api/v2/catalog/*` | Catalog | non |
| `/api/v2/stream/{video_id}/master.m3u8` et `/api/v2/stream/{video_id}/{quality}/{file}` | Média | non |
| `/api/v2/upload/videos` | Média | oui, compte créateur |

Le contrat complet (méthodes, codes, schémas, en-têtes) est dans
[`API_GATEWAY.md`](API_GATEWAY.md). Ne pas le recopier ailleurs.

### Asynchrone : le bus de messages

![Flux asynchrone](architecture/to-be/diagrams/tobe-c2-mom.svg)

| Message (clé de routage) | Publisher | Queue | Subscriber | Effet |
|--------------------------|-----------|-------|------------|-------|
| `video.uploaded` | Média | `catalog.video-uploaded` | Catalog | crée la vidéo, range sa miniature et ses qualités ; publié une fois les fichiers HLS écrits |
| `video.published` | Catalog | `auth.video-events` | Auth | met à jour `video_refs` |
| `video.removed` | Catalog | `auth.video-events` | Auth | retire la vidéo de `video_refs` et des favoris |
| `video.rejected` | Catalog | `media.video-rejected` | Média | supprime le dossier HLS (compensation) |

- Enveloppe commune en JSON : `event_id` (UUID v4), `type`, `occurred_at`
  (ISO 8601, UTC), `data`. Le champ `type` est la clé de routage.
- Livraison au moins une fois : exchange et queues durables, messages
  persistants, confirmation côté Publisher, acquittement manuel après la
  transaction locale. **Tout Subscriber est idempotent** (table
  `processed_events`, écritures en upsert sur `video_id`).
- Chaque service déclare au démarrage l'exchange, ses queues et ses liaisons.
  L'ordre de démarrage des services n'a pas d'importance.
- Un nouveau besoin d'information entre services s'exprime par un nouveau
  message ou un nouvel abonnement, jamais par un appel HTTP.

Le contrat complet des messages (champs de `data`, garanties, cas d'erreur)
est dans [`MIGRATION_V2.md`, section 5](architecture/MIGRATION_V2.md#5-contrat-du-bus-de-messages).

### L'envoi d'une vidéo : une saga par chorégraphie

L'envoi traverse trois services sans transaction commune. Il est traité comme
une saga par chorégraphie (cours 06, p.13 à 18) : chaque service fait sa
transaction locale, puis publie un événement. **Il n'y a pas de service
orchestrateur.**

1. Média écrit la source, crée la miniature, répond `202 Accepted`, puis
   réencode en HLS en tâche de fond et publie `video.uploaded` (voir
   [Streaming adaptatif](#streaming-adaptatif-hls)).
2. Catalog crée la vidéo et sa miniature dans sa base, publie
   `video.published`.
3. Auth ajoute la vidéo à `video_refs` : elle peut être mise en favori.

Échec à l'étape 1 (ffmpeg échoue) : Média supprime ses fichiers et ne publie
rien. Échec à l'étape 2 (métadonnées, durée ou miniature invalides) : Catalog
publie `video.rejected`, Média supprime le dossier HLS.

## Données

| Stockage | Propriétaire, seul à y accéder | Contenu |
|----------|-------------------------------|---------|
| Base Auth | Service Auth | comptes, favoris, `video_refs` |
| Base Catalog | Service Catalog | vidéos, miniatures, tags |
| Stockage vidéo | Service Média | dossiers HLS (playlists et segments) |
| Queues RabbitMQ | le service abonné à la queue | messages en attente |

- **Source de vérité.** Le Catalog pour les métadonnées d'une vidéo, Média
  pour le fichier, Auth pour les comptes et les favoris.
- **Cohérence à terme.** `video_refs` dans Auth est une copie : une vidéo
  publiée devient ajoutable en favori après un court délai. Aucun traitement
  ne suppose un ordre global des messages entre services.
- **Le Catalog ne lit aucun fichier.** La miniature lui arrive dans
  `video.uploaded` ; il la range dans sa base et la sert lui-même.
- **Média ne demande rien au Catalog** pour servir une vidéo : l'emplacement
  des fichiers est fixé par convention, `{video_id}/`. Les qualités qu'il
  annonce sont celles qu'il a produites ; le Catalog les range et la SPA ne
  propose que celles-là.
- **Identité.** Le JWT est signé par Auth (clé privée Ed25519, algorithme
  `EdDSA`) et vérifié par la Gateway (clé publique). Les services font
  confiance aux en-têtes `X-User-Id` et `X-Channel-Id` parce qu'aucun service
  n'est joignable de l'extérieur : seule la Gateway leur transmet des requêtes
  d'API.

## Déploiement

Cible : un cluster Kubernetes et deux namespaces. `stream321` héberge les neuf
conteneurs et Traefik ; `observability` héberge Prometheus et Grafana. Kubernetes n'est pas un conteneur C4 : c'est l'environnement qui
héberge les conteneurs.

![Déploiement Kubernetes](architecture/to-be/diagrams/tobe-k8s.svg)

| Objet | Nom | Remarque |
|-------|-----|----------|
| Deployment + Service LoadBalancer, 2 réplicas | `traefik` | proxy inverse et répartiteur de charge : seule entrée externe, termine TLS |
| Ingress (classe `traefik`) | `stream321` | routes de l'entrée : `/api` vers `gateway`, `/` vers `spa` |
| Deployment + Service ClusterIP, 2 réplicas | `spa`, `gateway`, `auth`, `catalog`, `media` | sans état, sondes sur `/health` |
| StatefulSet + PVC + Service, 1 réplica | `auth-db`, `catalog-db`, `rabbitmq` | une base par service |
| PersistentVolumeClaim | `media-videos` | monté par le seul Deployment `media` (ReadWriteMany entre ses réplicas) |
| ConfigMap | `stream321-config` | URLs des services par DNS du cluster |
| Secret | `stream321-secrets` | clés JWT, mots de passe ; jamais versionné |

Namespace `observability` :

| Objet | Nom | Remarque |
|-------|-----|----------|
| StatefulSet + PVC + Service, 1 réplica | `prometheus` | collecte et garde les métriques |
| Deployment + Service ClusterIP, 1 réplica | `grafana` | tableau de bord, lit Prometheus ; sans volume |

- Le Service de Traefik est le seul de type `LoadBalancer`. Tous les autres
  sont `ClusterIP` ; aucun n'est de type `NodePort`.
- **Traefik et la Gateway ne font pas le même travail.** Traefik est un proxy
  inverse : il reçoit le trafic externe, termine TLS et répartit la charge
  entre les réplicas. La Gateway garde les tâches applicatives : JWT, routage
  `/api/v2`. Traefik n'envoie `/api` qu'à la Gateway (R1).
- Ni Prometheus ni Grafana ne sont exposés par Traefik : on y accède depuis le cluster
  (`kubectl port-forward`).
- Chaque service garde son `Dockerfile` et son `docker-compose.yml`, qui
  servent à le développer seul.
- Les manifestes iront dans `k8s/` à la racine du dépôt.

Détail des manifestes : [`MIGRATION_V2.md`, section 7](architecture/MIGRATION_V2.md#7-kubernetes).

## Observabilité

Prometheus (collecte) et Grafana (tableau de bord, qui lit Prometheus seul) sont
hors du code métier. Les journaux restent sur la sortie standard des pods (`kubectl logs`).

| Besoin | Chemin | Outils |
|--------|--------|--------|
| Métriques : débit, erreurs, durées, messages en attente | Prometheus interroge `/metrics` de chaque pod, à intervalle fixe (pull) ; Grafana les affiche | Prometheus, Grafana |
| Journaux : ce qui s'est passé, service par service | sortie standard de chaque pod | `kubectl logs` |

- **Métriques.** La Gateway, Auth, Catalog et Média exposent `/metrics`, hors
  du préfixe `/api` : la route n'est donc jamais publique. Prometheus découvre
  les pods par l'API Kubernetes ; il interroge aussi Traefik et RabbitMQ. Un
  service ne connaît pas Prometheus et n'envoie rien : il répond seulement.
- **Prometheus n'est pas un microservice.** R2 et R4 visent les services de
  Stream321 ; aucun service de Stream321 ne lit le stockage de Prometheus.
- Dans le diagramme de déploiement, seules trois collectes de métriques sont
  tracées (Traefik, Gateway, RabbitMQ). Celles des trois services existent
  aussi : elles ne sont pas tracées pour garder le diagramme lisible, comme
  les liens de la ConfigMap et du Secret vers chaque pod.

## État actuel et cible

Le code atteint la cible réduite par le PO (branche `feature/final-stretch`,
2026-12-08), streaming adaptatif compris (étapes 19 à 22 de la migration),
vérifiée sur un cluster kind.

- **API Gateway** : sert la v2 seule (la v1 est retirée), avec JWT.
- **Service Auth** : favoris, `video_refs` et abonnement au bus (`auth.video-events`).
- **Service Catalog** : consomme `video.uploaded`, publie `video.published`,
  `video.removed` et `video.rejected`, miniatures dans sa base.
- **Service Média** (`services/upload`) : envoi (202), miniature, réencodage
  HLS en tâche de fond, lecture des playlists et segments, consommation de
  `video.rejected`.
- **Bus** : RabbitMQ en place. **Kubernetes** : manifestes derrière Traefik,
  avec Prometheus.
- **Application web** : appelle uniquement la v2 ; lecteur hls.js avec
  sélecteur « Auto » et qualités réelles.

Aucun écart connu aux règles R1 à R9. Les anciens écarts (proxy Vite vers le Catalog,
lecture des fichiers par le Catalog, appel de l'envoi au Catalog) sont corrigés ;
`scripts/check_architecture.py` détecte leur retour sous leur forme connue
(tests de mutation) ; il ne remplace pas la revue.

L'ordre des travaux est le
[plan de migration](architecture/MIGRATION_V2.md#8-plan-de-migration) : vingt-deux
étapes (les étapes 15 et 16 sont abandonnées), chacune livrable seule, sauf les
étapes 19 à 22 qui se livrent ensemble.

## Limites acceptées

La cible n'est volontairement pas parfaite. Ces points sont connus et ne sont
pas à « corriger » sans décision d'équipe :

- Média cumule envoi, réencodage et lecture : les trois passent à l'échelle
  ensemble. ffmpeg occupe le processeur du pod ; un réplica ne réencode qu'une
  vidéo à la fois.
- Bases, Broker et Prometheus en une seule instance :
  pas de haute disponibilité.
- La miniature voyage dans le message (JPEG réduit, 256 ko au plus).
- Volume ReadWriteMany entre les réplicas de Média, plutôt qu'un stockage
  objet.
- Le fichier d'une vidéo retirée du catalogue reste dans le Stockage vidéo.
- Le réencodage tourne dans le processus de Média, sans file de tâches : si le
  pod s'arrête pendant le traitement, la vidéo n'est jamais annoncée et le
  créateur doit la renvoyer. Il n'existe pas de route d'état.
- La source est supprimée après le réencodage : on ne peut plus produire une
  autre qualité sans nouvel envoi. L'échelle se limite à 360p et 720p ; pas de
  1080p, pas de DASH, pas de CDN.
- Pas de journaux centralisés, pas de traces distribuées, pas d'alertes, pas de NetworkPolicy.
- **Faille de sécurité connue (développement seulement).** Les
  `docker-compose.yml` de Auth, Catalog et Média publient les ports 8001 à 8003
  sur toutes les interfaces de la machine, pour que la Gateway les atteigne.
  Les services font confiance à `X-User-Id` et `X-Channel-Id` (R7) : qui
  atteint ces ports peut donc se faire passer pour n'importe quel compte. Ne
  lancer ces fichiers que sur un réseau de confiance. La cible Kubernetes n'est
  pas concernée : les Services y sont de type `ClusterIP`.
- Limite très mineure : si Catalog n'a encore jamais démarré, sa queue
  n'existe pas. Le `video.uploaded` publié par Média est alors renvoyé par le
  Broker, et Média supprime la vidéo après avoir répondu `202`. Cela ne touche
  qu'un cluster neuf ; dès que chaque service a démarré une fois, l'ordre de
  démarrage n'a plus d'importance.

Liste complète et justifications :
[`MIGRATION_V2.md`, section 9](architecture/MIGRATION_V2.md#9-limites-acceptées-et-hors-périmètre).

## Questions ouvertes

Les règles, les composants, les messages et les routes ci-dessus sont décidés.
Les décisions de détail, proposées dans
[`MIGRATION_V2.md`, section 10](architecture/MIGRATION_V2.md#10-décisions-de-détail-à-valider)
sont confirmées par le PO (8 décembre 2026). Les principales :

| Point | Décision | Étape |
|-------|----------|-------|
| Source du `channel_id` d'un créateur | claim `channel_id` du JWT, transmis en `X-Channel-Id` (confirmé) | 3, 4 |
| Contenu de `GET /api/v2/auth/favorites` | `videos` réduit à `id`, `title`, `channel_id` (confirmé) | 11 |
| Formulaire d'envoi | multipart `file`, `title`, `description`, `tags` ; MP4 seulement en entrée (confirmé) | 9 |
| Nom du dossier du Service Média | garder `services/upload` (confirmé) | 6 |
| Bibliothèque de métriques | `prometheus-client`, compteurs et durées par route et par code (confirmé) | 17 |

Une décision confirmée est reportée ici et dans le guide de migration.
