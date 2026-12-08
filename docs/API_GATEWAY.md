# API Gateway

> **Statut : partiel (E0-05, E1-05, E0-09, v2).** Les sections remplies ci-dessous sont stables.
> Tout ce qui reste en _TODO_ n'est pas défini.
>
> **Une seule version.** La v1 (`/api/*` hors `/api/v2`) est retirée (étape 14
> de la migration) : la Gateway répond `404`. Le contrat en service est la v2
> (`/api/v2/*`), décrite en [Version 2](#version-2-apiv2).
>
> **Ne pas implémenter une section en _TODO_. Ça cassera.** Attendre qu'elle
> soit finalisée et marquée stable.
>
> Dès qu'une section est stable, toute API doit s'y conformer, ainsi qu'à
> [`api/gateway.openapi.yaml`](api/gateway.openapi.yaml). Les schémas et les
> exemples vivent dans le fichier OpenAPI. En cas d'écart, le YAML fait foi
> et ce fichier est mis à jour dans la même PR
> (voir [`CONTRIBUTING.md`](../CONTRIBUTING.md)).

## Conventions

- Préfixe public : `/api/v2`. Exception : `GET /health`.
- Erreur produite par la Gateway : `Content-Type: application/json`, corps `{ "detail": "<message>" }`.
- `Authorization: Bearer <JWT>` est requis sur `GET /api/v2/auth/me`, sur `/api/v2/auth/favorites*` et sur `POST /api/v2/upload/videos`. Il est émis par `POST /api/v2/auth/register` et `POST /api/v2/auth/login`. Catalogue, recherche et streaming n'exigent pas de JWT.
- Le client n'appelle aucun microservice directement.

**Port d'écoute (E0-04) :** `8000` en local et en Docker (`GATEWAY_PORT`). Origine client : `http://127.0.0.1:8000/`. Implémentation : `services/gateway/`.

### Versions

- La version est dans le chemin : `/api/v2/...`. `GET /health` n'est pas versionné. Tout `/api/...` hors `/api/v2` répond `404 Route inconnue` (v1 retirée).
- Les microservices ne connaissent pas la version. La Gateway retire le segment `/v2` avant de transmettre : `/api/v2/catalog/videos` arrive au Catalog sous la forme `/api/catalog/videos`. Un microservice ne déclare jamais de route `/api/v2/...`.
- Une modification incompatible de la v2 demandera une `/api/v3`.

## Version 2 (`/api/v2`)

La v2 est l'API de l'architecture cible ([`ARCHITECTURE.md`](ARCHITECTURE.md)). 
**État : contrat stable ; la Gateway sert progressivement `/api/v2` selon le [plan de migration](architecture/MIGRATION_V2.md#8-plan-de-migration).** Chaque route s'implémente à l'étape indiquée dans le tableau ci-dessous, pas avant et pas dans un autre ordre. Toutes les décisions de détail sont confirmées (PO, 8 décembre 2026).

### Particularités de la v2

- **La Gateway vérifie le JWT.** Sur les routes « JWT requis », elle contrôle `Authorization: Bearer <JWT>` (signature Ed25519, algorithme `EdDSA` seulement, `iss`, `aud`, `exp`, tolérance d'horloge de 30 s). JWT absent ou invalide : la Gateway répond `401 Authentification requise` sans appeler le microservice.
- **En-têtes d'identité.** Après vérification, la Gateway transmet au microservice `X-User-Id` (claim `sub`) et, si le claim existe, `X-Channel-Id` (claim `channel_id`). Un `X-User-Id` ou un `X-Channel-Id` envoyé par le client est toujours retiré. `Authorization` reste transmis.
- **En-têtes transmis au microservice** (liste fermée) : `Authorization`, `Content-Type`, `Content-Length`, `Range`, `If-Range`, les deux en-têtes d'identité, et `X-Forwarded-Prefix: /api/v2`.
- **Corps en flux.** La Gateway ne charge en mémoire ni le corps de la requête, ni celui de la réponse. Les en-têtes de réponse du service et son code passent tels quels. Les routes de lecture HLS ne prennent pas en charge `Range` : elles répondent le fichier entier.
- **Chemins des réponses.** `thumbnail_url` commence par `/api/v2`.
- **Envoi asynchrone.** `POST /api/v2/upload/videos` répond `202` : la vidéo est acceptée, elle apparaît au catalogue plus tard. Il n'existe pas de route d'état ; le client consulte le catalogue.

### Points d'entrée v2

| Méthode | Chemin | Service, chemin reçu | JWT requis | Codes | Étape |
|---------|--------|----------------------|------------|-------|-------|
| POST | `/api/v2/auth/register` | Auth, `/api/auth/register` | non | 201, 400, 409, 502 | 2 |
| POST | `/api/v2/auth/login` | Auth, `/api/auth/login` | non | 200, 400, 401, 429, 502 | 2 |
| GET | `/api/v2/auth/me` | Auth, `/api/auth/me` | oui | 200, 401, 502 | 2, 4 |
| GET | `/api/v2/auth/favorites` | Auth, `/api/auth/favorites` | oui | 200, 401, 502 | 11 |
| POST | `/api/v2/auth/favorites/{video_id}` | Auth, `/api/auth/favorites/{video_id}` | oui | 201, 401, 404, 502 | 11 |
| DELETE | `/api/v2/auth/favorites/{video_id}` | Auth, `/api/auth/favorites/{video_id}` | oui | 204, 401, 502 | 11 |
| GET | `/api/v2/catalog/videos` | Catalog, `/api/catalog/videos` | non | 200, 502 | 2 |
| GET | `/api/v2/catalog/featured` | Catalog, `/api/catalog/featured` | non | 200, 502 | 2 |
| GET | `/api/v2/catalog/search` | Catalog, `/api/catalog/search` | non | 200, 502 | 2 |
| GET | `/api/v2/catalog/videos/{video_id}` | Catalog, `/api/catalog/videos/{video_id}` | non | 200, 404, 502 | 2 |
| GET | `/api/v2/catalog/videos/{video_id}/thumbnail` | Catalog, `/api/catalog/videos/{video_id}/thumbnail` | non | 200, 404, 502 | 2 |
| GET, HEAD | `/api/v2/stream/{video_id}/master.m3u8` | Média, `/api/stream/{video_id}/master.m3u8` | non | 200, 404, 502 | 20 |
| GET, HEAD | `/api/v2/stream/{video_id}/{quality}/{file}` | Média, `/api/stream/{video_id}/{quality}/{file}` | non | 200, 404, 502 | 20 |
| POST | `/api/v2/upload/videos` | Média, `/api/upload/videos` | oui, compte créateur | 202, 400, 401, 403, 413, 415, 422, 502, 503 | 5, 9 |

Hors de ces chemins, sous `/api/v2` : `404 Route inconnue`.

Particularités de corps (schémas dans le fichier OpenAPI) :

| Route | Différence |
|-------|------------|
| `GET /api/v2/auth/favorites` | `videos` ne contient que `id`, `title`, `channel_id`. Le client charge le reste depuis le catalogue. |
| `POST /api/v2/auth/favorites/{video_id}` | Même corps. Auth valide la vidéo dans sa propre table, sans appeler le Catalog. |
| `GET /api/v2/catalog/*` | Même corps. `thumbnail_url` commence par `/api/v2`. |
| `POST /api/v2/upload/videos` | Corps et codes selon [`api/gateway.openapi.yaml`](api/gateway.openapi.yaml) et [`MIGRATION_V2.md`](architecture/MIGRATION_V2.md) §6.4 (étape 9). |
| `GET /api/v2/stream/{video_id}/master.m3u8` | `Content-Type: application/vnd.apple.mpegurl`. Liste les qualités produites pour la vidéo. |
| `GET /api/v2/stream/{video_id}/{quality}/{file}` | `quality` vaut `360p` ou `720p` ; `file` vaut `index.m3u8` (`application/vnd.apple.mpegurl`) ou `seg_NNN.ts` (`video/mp2t`). Tout autre chemin répond `404 Vidéo introuvable`. |
| `GET /api/v2/catalog/videos/{video_id}` | `qualities` ne contient que les qualités produites ; `stream_modes` vaut `["hls"]`. |

### Retrait de la v1

Étape 14 faite : les routes v1 et l'en-tête `Deprecation` sont supprimés de la Gateway et du contrat OpenAPI.

## Erreurs

| Code | `detail` | Cas |
|------|----------|-----|
| 400 | `Email invalide` | Champ `email` invalide ou absent (inscription, login) |
| 400 | `Mot de passe invalide` | Champ `password` invalide ou absent (inscription, login) |
| 400 | `Requête invalide` | JSON illisible ou champ inconnu (inscription, login) |
| 401 | `Authentification requise` | JWT absent ou invalide sur `/me` et les favoris |
| 401 | `Identifiants incorrects` | Login |
| 404 | `Route inconnue` | Préfixe non géré par la Gateway |
| 404 | `Vidéo introuvable` | Vidéo, vignette, playlist ou segment inconnu, y compris une qualité non produite ou un nom de fichier hors motif |
| 409 | `Cet email est déjà utilisé` | Inscription |
| 429 | `Trop de tentatives, réessayez plus tard` | Login : 10 échecs en 60 s pour un même email, header `Retry-After` |
| 502 | `Service indisponible` | Microservice injoignable |

Erreurs propres à la v2 :

| Code | `detail` | Cas |
|------|----------|-----|
| 401 | `Authentification requise` | JWT absent ou invalide sur une route « JWT requis ». Répondu par la Gateway. |
| 400 | `Titre requis`, `Fichier requis` | Envoi avec un titre vide ou un fichier vide |
| 403 | `Compte créateur requis` | Envoi avec un JWT sans `channel_id` |
| 413 | `Fichier trop volumineux` | Envoi au-delà de la taille maximale |
| 415 | `Format non pris en charge (MP4 seulement)` | Envoi d'un fichier qui n'est pas `video/mp4` |
| 422 | `Vidéo illisible` | Envoi d'un fichier illisible ou de moins d'une seconde |
| 503 | `Service indisponible` | Envoi alors que le bus de messages est injoignable : rien n'est gardé, le client peut réessayer |

Il n'y a plus de `400` sur la lecture : l'ancienne route progressive `/api/v2/stream/{video_id}?quality=` est supprimée (étape 20) et répond `404 Route inconnue`.

## Tests

_TODO : décrire les tests de conformité que toute implémentation doit passer._

Tests attendus pour la v2, à livrer avec la route (`services/gateway/tests/`) :

- le microservice reçoit le chemin sans `/v2` ;
- une route « JWT requis » sans JWT, ou avec un JWT expiré, répond `401` sans appel au microservice ;
- un `X-User-Id` envoyé par le client n'atteint pas le microservice ;
- les deux routes de lecture HLS transmettent au service le chemin sans `/v2`, avec l'identifiant, la qualité et le nom de fichier ;
- `/api/v2/stream/{video_id}` seul, avec ou sans `?quality=`, répond `404 Route inconnue` ;
- un chemin inconnu sous `/api/v2`, ou sous `/api` hors `/api/v2`, répond `404 Route inconnue`.
