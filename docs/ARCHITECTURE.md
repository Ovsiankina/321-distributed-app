# Architecture

> **Statut : stable, contraignant.** Ce document décrit l'architecture cible de
> Stream321, décidée le 23 novembre 2026 et complétée le 30 novembre 2026
> (cache de la Gateway, proxy inverse Traefik, observabilité). Toute
> contribution, humaine ou faite avec un agent IA, doit s'y conformer
> (voir [`CONTRIBUTING.md`](../CONTRIBUTING.md), règle 2). Un écart se discute
> et se corrige ici d'abord, dans une PR, avant tout code.
>
> **La cible n'est pas encore le code.** L'écart entre les deux est décrit en
> [État actuel et cible](#état-actuel-et-cible). On avance vers la cible par
> les étapes de [`architecture/MIGRATION_V2.md`](architecture/MIGRATION_V2.md),
> sans jamais casser l'API v1.

Documents liés :

| Document | Contenu | Fait foi pour |
|----------|---------|---------------|
| ce fichier | Règles, composants, communication, données, déploiement, observabilité | l'architecture |
| [`API_GATEWAY.md`](API_GATEWAY.md) et [`api/gateway.openapi.yaml`](api/gateway.openapi.yaml) | Routes publiques v1 et v2, codes, schémas | l'API publique |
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
| R6 | **La v1 de l'API (`/api/*`) ne change pas.** Toute évolution se fait sous `/api/v2`. Les services ne connaissent pas la version : la Gateway retire `/v2` avant de transmettre. | cours 01, strangler pattern (p.24) |
| R7 | **La Gateway vérifie le JWT en v2** et transmet l'identité aux services par `X-User-Id` et `X-Channel-Id`. Un en-tête d'identité envoyé par le client n'atteint jamais un service. | cours 01, tâches communes de la Gateway (p.14) |
| R8 | **Pas de code partagé entre services.** Chaque service garde sa propre copie des petits modules communs (`messaging.py`), sa propre image et ses propres dépendances : il reste déployable seul. | cours 01, indépendance des services (p.10) |
| R9 | **Tout outil, dépendance ou runtime s'installe et tourne dans un conteneur Docker basé sur Ubuntu**, sans réglage propre à une machine. | [`CONTRIBUTING.md`](../CONTRIBUTING.md), règle 1 |

**Conteneurs Python (R9).** Les microservices applicatifs utilisent l'image
officielle `python:3.12-slim-bookworm` (Debian). Cela reste conforme à C1 : les
dépendances (`pip`, `apt`) s'installent et la suite de tests passe dans
`ubuntu:24.04`, comme documenté pour Auth dans [`AUTH_SERVICE.md`](AUTH_SERVICE.md).

Ne pas ajouter : un service orchestrateur de saga, un appel HTTP entre
services « temporaire », un volume commun à deux services, une bibliothèque
Python partagée entre services, un nouveau microservice, un cache commun à
plusieurs services, un outil d'observabilité appelé par le code d'un service
(les services ne connaissent que le bus et `/metrics`). Chacun de ces ajouts
demande d'abord une modification de ce fichier.

## Composants

Dix conteneurs (au sens C4) forment Stream321.

| Conteneur | Rôle | Stack | Code | Port |
|-----------|------|-------|------|------|
| Application web | SPA : accueil, recherche, lecteur, connexion, favoris, envoi de vidéo | React, TypeScript, servie par nginx | `frontend/` | 80 |
| API Gateway | Point d'entrée unique. Sert `/api` (v1) et `/api/v2`, vérifie le JWT, route vers les services, transmet `Range`, diffuse les corps en flux. Met en cache les lectures publiques du Catalog et publie ses journaux d'accès sur le bus. N'agrège pas de réponses, ne contient pas de logique métier. | Python 3.12, FastAPI, httpx, redis, aio-pika | `services/gateway/` | 8000 |
| Cache de la Gateway | Copies temporaires des réponses publiques du Catalog, avec expiration (TTL). Privé à la Gateway, partagé par ses réplicas. Jamais une source de vérité. | Redis 7 | | 6379 |
| Service Auth | Comptes, émission du JWT (Ed25519), favoris. Garde `video_refs`, sa copie locale des vidéos connues. | Python 3.12, FastAPI, SQLAlchemy, PyJWT, aio-pika | `services/auth/` | 8001 |
| Base Auth | Tables `users`, `favorites`, `video_refs`, `processed_events` | MariaDB 11 | | 3306 |
| Service Catalog | Métadonnées, recherche, miniatures servies depuis sa base. N'accède à aucun fichier vidéo. | Python 3.12, FastAPI, SQLAlchemy, aio-pika | `services/catalog/` | 8002 |
| Base Catalog | Tables `videos` (miniature en colonne BLOB), `tags`, `processed_events` | MariaDB 11 | | 3306 |
| Service Média | Reçoit les envois, écrit le MP4, crée la miniature (ffmpeg), sert la lecture avec `Range` (206). | Python 3.12, FastAPI, ffmpeg, aio-pika | `services/upload/` | 8003 |
| Stockage vidéo | Fichiers `{video_id}.mp4`. Privé au Service Média. | Volume (PVC `media-videos`) | | |
| Bus de messages | Le MOM : exchange topic `stream321.events`, une queue durable par service abonné ; exchange `stream321.logs` pour les journaux, une queue bornée | RabbitMQ 3 (AMQP 0-9-1) | | 5672 |

Le **Service Média** est le squelette `services/upload` étendu. Il n'existe
pas de service Upload ni de service Streaming séparés : le service qui stocke
les fichiers vidéo doit être celui qui les écrit et les lit (R4). Deux
services autour des mêmes fichiers demanderaient soit un volume partagé
(interdit par R4), soit un appel direct (interdit par R2), soit des vidéos
dans le bus (interdit par R5). Le dossier garde le nom `services/upload`.

**Traefik et les outils d'observabilité** (Prometheus, Grafana, Logstash,
Elasticsearch) ne sont pas des conteneurs de Stream321 : ce sont des outils de
la plateforme, comme Kubernetes. Aucun code de service ne les appelle. Ils
sont décrits en [Déploiement](#déploiement) et en
[Observabilité](#observabilité), et n'apparaissent que dans le diagramme de
déploiement.

Hors périmètre : services Subtitles et Recommendation, HLS, conversion vidéo.
Ne pas les créer.

## Communication

| Chemin | Nature | Protocole |
|--------|--------|-----------|
| Navigateur → Gateway → service | synchrone | JSON sur HTTP ; multipart pour l'envoi, `Range` pour la lecture |
| Service → son propre stockage | synchrone, local | SQL (PyMySQL) ou système de fichiers |
| Gateway → son cache | synchrone, local | RESP (Redis) |
| Service → bus → service | asynchrone | AMQP, messages JSON |
| Gateway et services → bus → Logstash | asynchrone | AMQP, journaux en JSON |
| Prometheus → `/metrics` de chaque pod | synchrone, plateforme | HTTP, à intervalle fixe |

### Synchrone : la Gateway

| Préfixe v2 | Service | JWT vérifié par la Gateway |
|------------|---------|----------------------------|
| `/api/v2/auth/*` | Auth | sur `me` et `favorites` |
| `/api/v2/catalog/*` | Catalog | non |
| `/api/v2/stream/{video_id}` | Média | non |
| `/api/v2/upload/videos` | Média | oui, compte créateur |

Le contrat complet (méthodes, codes, schémas, en-têtes) est dans
[`API_GATEWAY.md`](API_GATEWAY.md). Ne pas le recopier ailleurs.

**Cache de la Gateway.** Le cours cite le cache parmi les tâches communes
d'une Gateway (cours 01, p.14).

- Mis en cache : les réponses `200` en JSON de `GET /api/v2/catalog/*`,
  pendant une durée courte (TTL).
- Jamais mis en cache : la v1, `/api/v2/auth/*`, `/api/v2/stream/*`,
  `/api/v2/upload/*`, toute requête qui porte un JWT, toute méthode autre que
  `GET`.
- Le cache est facultatif : si Redis ne répond pas, la Gateway appelle le
  Catalog comme avant. Aucune route ne dépend de Redis.
- Pas d'invalidation par message : une réponse expire seule, à la fin de son
  TTL.

### Asynchrone : le bus de messages

![Flux asynchrone](architecture/to-be/diagrams/tobe-c2-mom.svg)

| Message (clé de routage) | Publisher | Queue | Subscriber | Effet |
|--------------------------|-----------|-------|------------|-------|
| `video.uploaded` | Média | `catalog.video-uploaded` | Catalog | crée la vidéo et range sa miniature |
| `video.published` | Catalog | `auth.video-events` | Auth | met à jour `video_refs` |
| `video.removed` | Catalog | `auth.video-events` | Auth | retire la vidéo de `video_refs` et des favoris |
| `video.rejected` | Catalog | `media.video-rejected` | Média | supprime le fichier (compensation) |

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

### Asynchrone : les journaux

La Gateway et les trois services publient leurs journaux sur le bus, dans un
exchange séparé des événements. Logstash, hors de Stream321, est le seul
Subscriber (voir [Observabilité](#observabilité)).

| Exchange | Publisher | Queue | Subscriber | Mode |
|----------|-----------|-------|------------|------|
| `stream321.logs` | Gateway, Auth, Catalog, Média | `logstash.logs` | Logstash | Queue (point à point) |

- Le bus joue ici ses rôles du cours 02 (p.31) : découplage (un service ne
  connaît pas Logstash), tolérance aux pannes (Logstash arrêté, les journaux
  attendent dans la queue) et lissage de la charge.
- **Un journal n'est pas un événement métier.** Ses garanties sont
  volontairement plus faibles : message non persistant, pas de confirmation
  côté Publisher, queue bornée qui abandonne les plus anciens journaux quand
  elle est pleine. Un retard de Logstash ne doit jamais bloquer
  `stream321.events`.
- Publier un journal ne doit jamais faire échouer une requête : si le bus ne
  répond pas, le journal reste sur la sortie standard du pod.
- Aucun service ne consomme `stream321.logs`.

### L'envoi d'une vidéo : une saga par chorégraphie

L'envoi traverse trois services sans transaction commune. Il est traité comme
une saga par chorégraphie (cours 06, p.13 à 18) : chaque service fait sa
transaction locale, puis publie un événement. **Il n'y a pas de service
orchestrateur.**

1. Média écrit le fichier, crée la miniature, publie `video.uploaded`, répond
   `202 Accepted`.
2. Catalog crée la vidéo et sa miniature dans sa base, publie
   `video.published`.
3. Auth ajoute la vidéo à `video_refs` : elle peut être mise en favori.

Échec à l'étape 2 (métadonnées, durée ou miniature invalides) : Catalog
publie `video.rejected`, Média supprime le fichier.

## Données

| Stockage | Propriétaire, seul à y accéder | Contenu |
|----------|-------------------------------|---------|
| Base Auth | Service Auth | comptes, favoris, `video_refs` |
| Base Catalog | Service Catalog | vidéos, miniatures, tags |
| Stockage vidéo | Service Média | fichiers MP4 |
| Cache de la Gateway | API Gateway | copies temporaires de réponses publiques du Catalog |
| Queues RabbitMQ | le service abonné à la queue | messages en attente |

- **Source de vérité.** Le Catalog pour les métadonnées d'une vidéo, Média
  pour le fichier, Auth pour les comptes et les favoris.
- **Cohérence à terme.** `video_refs` dans Auth est une copie : une vidéo
  publiée devient ajoutable en favori après un court délai. Aucun traitement
  ne suppose un ordre global des messages entre services.
- **Le cache n'est qu'une copie.** Une vidéo publiée ou retirée apparaît dans
  les réponses en cache au plus tard à la fin du TTL. Le Catalog reste la
  source de vérité, et vider Redis ne perd aucune donnée.
- **Le Catalog ne lit aucun fichier.** La miniature lui arrive dans
  `video.uploaded` ; il la range dans sa base et la sert lui-même.
- **Média ne demande rien au Catalog** pour servir une vidéo : le nom du
  fichier est fixé par convention, `{video_id}.mp4`.
- **Identité.** Le JWT est signé par Auth (clé privée Ed25519, algorithme
  `EdDSA`) et vérifié par la Gateway (clé publique). Les services font
  confiance aux en-têtes `X-User-Id` et `X-Channel-Id` parce qu'aucun service
  n'est joignable de l'extérieur : seule la Gateway leur transmet des requêtes
  d'API.

## Déploiement

Cible : un cluster Kubernetes et deux namespaces. `stream321` héberge les dix
conteneurs et Traefik ; `observability` héberge les outils de métriques et de
journaux. Kubernetes n'est pas un conteneur C4 : c'est l'environnement qui
héberge les conteneurs.

![Déploiement Kubernetes](architecture/to-be/diagrams/tobe-k8s.svg)

| Objet | Nom | Remarque |
|-------|-----|----------|
| Deployment + Service LoadBalancer, 2 réplicas | `traefik` | proxy inverse et répartiteur de charge : seule entrée externe, termine TLS |
| Ingress (classe `traefik`) | `stream321` | routes de l'entrée : `/api` vers `gateway`, `/` vers `spa` |
| Deployment + Service ClusterIP, 2 réplicas | `spa`, `gateway`, `auth`, `catalog`, `media` | sans état, sondes sur `/health` |
| Deployment + Service ClusterIP, 1 réplica | `redis` | cache de la Gateway ; aucun PVC, son contenu est jetable |
| StatefulSet + PVC + Service, 1 réplica | `auth-db`, `catalog-db`, `rabbitmq` | une base par service |
| PersistentVolumeClaim | `media-videos` | monté par le seul Deployment `media` (ReadWriteMany entre ses réplicas) |
| ConfigMap | `stream321-config` | URLs des services par DNS du cluster |
| Secret | `stream321-secrets` | clés JWT, mots de passe ; jamais versionné |

Namespace `observability` :

| Objet | Nom | Remarque |
|-------|-----|----------|
| StatefulSet + PVC + Service, 1 réplica | `prometheus` | collecte et garde les métriques |
| Deployment + Service ClusterIP, 1 réplica | `logstash` | consomme la queue de journaux du bus |
| StatefulSet + PVC + Service, 1 réplica | `elasticsearch` | index des journaux |
| Deployment + Service ClusterIP, 1 réplica | `grafana` | tableaux de bord ; sources et tableaux fournis par ConfigMap |
| Secret | `observability-secrets` | identifiants propres à ce namespace ; jamais versionné |

- Le Service de Traefik est le seul de type `LoadBalancer`. Tous les autres
  sont `ClusterIP` ; aucun n'est de type `NodePort`.
- **Traefik et la Gateway ne font pas le même travail.** Traefik est un proxy
  inverse : il reçoit le trafic externe, termine TLS et répartit la charge
  entre les réplicas. La Gateway garde les tâches applicatives : JWT, routage
  `/api/v2`, cache. Traefik n'envoie `/api` qu'à la Gateway (R1).
- Grafana n'est pas exposé par Traefik : on y accède depuis le cluster
  (`kubectl port-forward`).
- Chaque service garde son `Dockerfile` et son `docker-compose.yml`, qui
  servent à le développer seul.
- Les manifestes iront dans `k8s/` à la racine du dépôt.

Détail des manifestes : [`MIGRATION_V2.md`, section 7](architecture/MIGRATION_V2.md#7-kubernetes).

## Observabilité

Deux flux séparés, tous deux hors du code métier.

| Besoin | Chemin | Outils |
|--------|--------|--------|
| Métriques : débit, erreurs, durées, messages en attente | Prometheus interroge `/metrics` de chaque pod, à intervalle fixe (pull) | Prometheus, puis Grafana |
| Journaux : ce qui s'est passé, service par service | Gateway et services → bus (`stream321.logs`) → Logstash → Elasticsearch | RabbitMQ, Logstash, Elasticsearch, puis Grafana |

- **Métriques.** La Gateway, Auth, Catalog et Média exposent `/metrics`, hors
  du préfixe `/api` : la route n'est donc jamais publique. Prometheus découvre
  les pods par l'API Kubernetes ; il interroge aussi Traefik et RabbitMQ. Un
  service ne connaît pas Prometheus et n'envoie rien : il répond seulement.
- **Journaux.** Voir [Asynchrone : les journaux](#asynchrone--les-journaux).
  Chaque journal est aussi écrit sur la sortie standard du pod.
- **Grafana** lit Prometheus et Elasticsearch : un seul outil pour les
  métriques et les journaux, donc pas de Kibana.
- **Ces outils ne sont pas des microservices.** R2 et R4 visent les services
  de Stream321. Grafana interroge Prometheus et Elasticsearch par leur API,
  comme un client ; aucun service de Stream321 ne lit ces stockages.
- Dans le diagramme de déploiement, seules trois collectes de métriques sont
  tracées (Traefik, Gateway, RabbitMQ). Celles des trois services existent
  aussi : elles ne sont pas tracées pour garder le diagramme lisible, comme
  les liens de la ConfigMap et du Secret vers chaque pod.

## État actuel et cible

Le code n'est pas encore à la cible. Avant de modifier un service, vérifier
ce qui existe sur la branche de travail.

| Élément | `main` | `dev` | Cible |
|---------|--------|-------|-------|
| Application web | oui, appelle le Catalog directement | idem | n'appelle que `/api/v2` |
| Service Catalog et sa base | oui, lit les fichiers vidéo | idem | ne lit aucun fichier |
| API Gateway | non | oui, v1 seulement | v1 et v2 |
| Service Auth et sa base | non | oui, sans favoris | avec favoris et `video_refs` |
| Service Média | non | squelette Upload, sans lecture | envoi et lecture |
| Bus de messages | non | non | RabbitMQ |
| Cache de la Gateway | non | non | Redis |
| Journaux centralisés | non | non | bus, Logstash, Elasticsearch |
| Métriques | non | non | `/metrics`, Prometheus, Grafana |
| Kubernetes | non | non | manifestes `k8s/`, entrée par Traefik |

Écarts connus aux règles, à corriger par la migration et à ne pas reproduire :

| Écart | Où | Règle | Étape de migration |
|-------|----|-------|--------------------|
| La SPA contourne la Gateway | `frontend/vite.config.ts`, proxy `/api` vers le port 8002 | R1 | 1 |
| Upload appelle le Catalog (`GET /health`) | `services/upload/app/catalog_client.py` (sur `dev`) | R2 | 9 |
| Le Catalog lit les fichiers vidéo et crée les miniatures | `services/catalog/app/media.py` | R4 | 10 |

L'ordre des travaux est le
[plan de migration](architecture/MIGRATION_V2.md#8-plan-de-migration) : dix-huit
étapes, chacune livrable seule, la v1 restant fonctionnelle après chacune.

## Limites acceptées

La cible n'est volontairement pas parfaite. Ces points sont connus et ne sont
pas à « corriger » sans décision d'équipe :

- Média cumule envoi et lecture : les deux passent à l'échelle ensemble.
- Bases, Broker, Redis, Prometheus et Elasticsearch en une seule instance :
  pas de haute disponibilité.
- La miniature voyage dans le message (JPEG réduit, 256 ko au plus).
- Volume ReadWriteMany entre les réplicas de Média, plutôt qu'un stockage
  objet.
- Le fichier d'une vidéo retirée du catalogue reste dans le Stockage vidéo.
- Une réponse en cache peut dater : une vidéo retirée reste visible jusqu'à la
  fin du TTL.
- Les journaux sont perdus si le bus est arrêté ou si leur queue est pleine :
  c'est le prix pour ne jamais bloquer les événements métier.
- Seuls les journaux de la Gateway et des trois services sont centralisés.
  Ceux de Traefik, de la SPA, des bases et du Broker restent sur la sortie
  standard des pods.
- Pas de traces distribuées, pas d'alertes, pas de NetworkPolicy, pas de
  conversion vidéo.

Liste complète et justifications :
[`MIGRATION_V2.md`, section 9](architecture/MIGRATION_V2.md#9-limites-acceptées-et-hors-périmètre).

## Questions ouvertes

Les règles, les composants, les messages et les routes ci-dessus sont décidés.
Restent des décisions de détail, proposées dans
[`MIGRATION_V2.md`, section 10](architecture/MIGRATION_V2.md#10-décisions-de-détail-à-valider)
et à confirmer en équipe avant l'étape qui les utilise. Les principales :

| Point | Proposition | Bloque l'étape |
|-------|-------------|----------------|
| Source du `channel_id` d'un créateur | claim `channel_id` du JWT, transmis en `X-Channel-Id` (confirmé, étape 3) | 3, 4 |
| Contenu de `GET /api/v2/auth/favorites` | `videos` réduit à `id`, `title`, `channel_id` | 11 |
| Formulaire d'envoi | multipart `file`, `title`, `description`, `tags` ; MP4 seulement (confirmé, `API_GATEWAY.md` + OpenAPI) | 9 |
| Nom du dossier du Service Média | garder `services/upload` | 6 |
| Durée de vie d'une réponse en cache | TTL de 30 secondes, réglable par variable d'environnement | 15 |
| Format et taille de la queue des journaux | JSON (`timestamp`, `service`, `level`, `message`, `request_id`), 100 000 messages au plus | 16 |
| Bibliothèque de métriques | `prometheus-client`, compteurs et durées par route et par code | 17 |

Tant qu'un point n'est pas confirmé, ne pas implémenter l'étape qu'il bloque.
Une décision confirmée est reportée ici et dans le guide de migration.
