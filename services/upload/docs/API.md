# API du service média

Le service sert l'envoi et la lecture. La Gateway est le seul client public. Ce service lit `X-User-Id` et `X-Channel-Id`. Il ne vérifie pas le JWT et n'appelle pas le catalog.

## Santé

### `GET /health`

Réponse `200` : `{ "status": "ok", "service": "media" }`.

## Envoi

### `POST /api/upload/videos`

`multipart/form-data` : `file` (MP4), `title`, `description`, `tags` (liste séparée par des virgules).

La requête écrit la source dans `{video_id}.upload`, mesure la durée et la hauteur, extrait la miniature, vérifie que le Broker répond, puis répond `202`. Le réencodage se fait ensuite en tâche de fond (voir plus bas).

| Code | Cas |
|------|-----|
| 202 | Source reçue et lisible, Broker joignable. Corps `{ "video_id", "status": "processing" }`. La vidéo n'est pas encore lisible. |
| 400 | Titre vide ou fichier vide |
| 401 | `X-User-Id` absent |
| 403 | `X-Channel-Id` absent |
| 413 | Fichier au-dessus de `UPLOAD_MAX_BYTES` |
| 415 | Contenu autre que `video/mp4` |
| 422 | Fichier illisible, sans piste vidéo, durée sous 1 s, ou miniature impossible. La source est supprimée. |
| 503 | Broker injoignable. La source est supprimée. |

### Traitement en tâche de fond

Un réencodage à la fois par réplica ; les suivants attendent. `ffmpeg` produit dans `{video_id}.hls.part/` :

| Qualité | Condition | Débit vidéo visé |
|---------|-----------|------------------|
| `360p` | toujours (une source plus petite est agrandie) | 800 kb/s |
| `720p` | hauteur de la source d'au moins 720 | 2,5 Mb/s |

H.264 (profil `main`) et AAC 128 kb/s, segments de 6 s, images clés alignées entre les qualités. Le dossier est renommé en `{video_id}/`, la source est supprimée, puis `video.uploaded` est publié avec les `qualities` réellement présentes dans le dossier. Délai : `UPLOAD_TRANSCODE_TIMEOUT_SECONDS`.

En cas d'échec (ffmpeg, délai, publication) : la source, le dossier partiel et le dossier final sont supprimés, rien n'est publié (ou rien ne reste lisible), l'erreur est journalisée. Il n'y a pas de route d'état : le créateur renvoie sa vidéo.

## Lecture

`GET` et `HEAD`, publiques. Fichier entier (`200`), `Range` n'est pas exploité.

| Route | Type de contenu |
|-------|-----------------|
| `/api/stream/{video_id}/master.m3u8` | `application/vnd.apple.mpegurl` |
| `/api/stream/{video_id}/{quality}/index.m3u8` | `application/vnd.apple.mpegurl` |
| `/api/stream/{video_id}/{quality}/seg_NNN.ts` | `video/mp2t` |

Chaque segment du chemin est validé avant tout accès au disque : `video_id` par `^[A-Za-z0-9_-]{1,64}$`, `quality` par `^(360p|720p)$`, fichier par `^(index\.m3u8|seg_[0-9]{3,5}\.ts)$`. Un motif refusé, une qualité non produite ou un fichier absent répondent le même `404 {"detail": "Vidéo introuvable"}`. L'ancienne route `/api/stream/{video_id}?quality=` n'existe plus.

## Compensation

Un message `video.rejected` supprime `{video_id}/`, `{video_id}.hls.part/`, `{video_id}.upload` (et `.upload.part`), ainsi que `{video_id}.mp4` pour les vidéos d'avant la migration. Un second message pour la même vidéo ne fait rien. Un `video_id` qui n'est pas un identifiant simple est ignoré.

Limite acceptée : un pod arrêté pendant un réencodage laisse la source et un dossier partiel sur le volume, et la vidéo n'est jamais annoncée. Ces restes ne sont pas nettoyés au démarrage (un autre réplica peut être en train de les écrire).
