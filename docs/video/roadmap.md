# Vidéo de présentation : feuille de route

Ordre de la partie architecture et critique : **15 minutes au plus**, dont
2 au plus pour la critique. Les 5 premières minutes de la vidéo (démonstration
de l'interface) sont déjà enregistrées.

> **Statut : proposition.** L'ordre et les durées sont à confirmer. Aucun
> arrêt n'est encore validé : le texte de [`script.md`](script.md) ne s'écrit
> que lorsque tous les arrêts sont `acquis`.

Ce que la consigne demande (Projet 01, p.7) : stack technique ; composants,
services et rôles ; déploiement ; critique (pertinence, améliorations,
difficultés). Chaque point a son arrêt ci-dessous.

## Ordre

On suit une requête de l'extérieur vers l'intérieur, puis on prend du recul.

```mermaid
flowchart LR
    A0["0. Consignes<br/>et conteneurs<br/>1 min 30"] --> A1["1. Entrée :<br/>Traefik, Gateway, JWT<br/>2 min"]
    A1 --> A2["2. Services<br/>et données<br/>2 min"]
    A2 --> A3["3. MOM :<br/>RabbitMQ<br/>2 min"]
    A3 --> A4["4. Saga :<br/>envoi d'une vidéo<br/>2 min 30"]
    A4 --> A5["5. Kubernetes<br/>2 min"]
    A5 --> A6["6. Observabilité<br/>1 min"]
    A6 --> A7["7. Critique<br/>2 min"]
```

| # | Arrêt | Durée | À l'écran | Statut |
|---|-------|-------|-----------|--------|
| 0 | Les trois consignes, la stack, les neuf conteneurs | 1 min 30 | `tobe-c2` | à voir |
| 1 | L'entrée : Traefik, puis la Gateway et le JWT | 2 min | `tobe-k8s` | à voir |
| 2 | Les services et leurs données | 2 min | `tobe-c2` | à voir |
| 3 | Le MOM : RabbitMQ | 2 min | `tobe-c2-mom` | à voir |
| 4 | L'envoi d'une vidéo : saga par chorégraphie, HLS | 2 min 30 | `tobe-c2-mom` | à voir |
| 5 | Le déploiement Kubernetes | 2 min | `tobe-k8s` | à voir |
| 6 | L'observabilité | 1 min | `tobe-k8s` | à voir |
| 7 | La critique | 2 min | liste des trois points | à voir |
| | **Total** | **15 min** | | |

Les diagrammes sont dans
[`../architecture/to-be/diagrams/`](../architecture/to-be/diagrams/).

## Détail des arrêts

Pour chaque arrêt : les décisions à justifier, la référence au cours, le code
à montrer. « R » renvoie aux règles de
[`../ARCHITECTURE.md`](../ARCHITECTURE.md).

### 0. Les trois consignes, la stack, les neuf conteneurs

- **À dire :** les trois consignes (microservices, API Gateway, MOM entre au
  moins deux services) et où chacune se voit sur le diagramme. La stack :
  React et TypeScript ; Python 3.12 et FastAPI ; MariaDB ; RabbitMQ ; ffmpeg.
- **Décisions :** quatre services seulement ; aucun nouveau service.
- **Cours :** Projet 01, p.4 ; 01, p.7 (définition), p.10 (indépendance).
- **À montrer :** `docs/ARCHITECTURE.md`, tableau « Composants ».

### 1. L'entrée : Traefik, puis la Gateway et le JWT

- **Décisions :**
  - le client n'appelle que la Gateway (R1) ;
  - Traefik et la Gateway ne font pas le même travail : proxy inverse d'un
    côté, tâches applicatives de l'autre ;
  - la Gateway vérifie le JWT et transmet `X-User-Id` et `X-Channel-Id` (R7) ;
  - Auth signe avec une clé privée Ed25519, la Gateway vérifie avec la clé
    publique ;
  - la Gateway n'agrège pas de réponses ;
  - `/api/v2` seule, la v1 retirée (R6).
- **Cours :** 01, p.14 (API gateway), p.24 (strangler pattern) ; lien 03
  (proxy ou API gateway) ; exercice 02 (authentification).
- **À montrer :** `k8s/ingress/ingress.yaml` ;
  `services/gateway/app/routers/v2.py` ; `services/gateway/app/auth.py`
  (`require_jwt`) ; `services/gateway/app/proxy.py` (`forward_v2`).

### 2. Les services et leurs données

- **Décisions :**
  - aucun microservice n'appelle un autre microservice (R2), plus strict que
    le cours ;
  - un seul propriétaire par stockage (R4) ;
  - pas de code partagé (R8) ;
  - Upload et Streaming forment un seul Service Média ;
  - Auth garde `video_refs`, une copie locale : cohérence à terme ;
  - la miniature est rangée dans la base du Catalog.
- **Cours :** 01, p.7 et p.10 ; 06, p.3, p.4 et p.7.
- **À montrer :** `k8s/storage/media-videos-pvc.yaml` ;
  `services/auth/app/models.py` (`VideoRef`) ;
  `services/catalog/app/models.py`.

### 3. Le MOM : RabbitMQ

- **Décisions :**
  - entre services, tout passe par le bus (R3) ;
  - un exchange de type topic, une queue durable par service abonné ;
  - quel flux est en mode Queue, lequel en mode Topic ;
  - livraison au moins une fois, donc Subscribers idempotents
    (`processed_events`) ;
  - les fichiers vidéo ne passent jamais par le bus (R5).
- **Cours :** 02, p.3, p.22 à 30 (terminologie), p.31 et p.32.
- **À montrer :** `services/catalog/app/bus.py` (déclaration de l'exchange et
  de la queue, `handle_uploaded_message`) ; `services/auth/app/events.py`
  (`apply_event`).
- **Question ouverte :** pourquoi RabbitMQ plutôt que Kafka. La réponse n'est
  écrite nulle part dans le dépôt.

### 4. L'envoi d'une vidéo : saga par chorégraphie, HLS

- **Décisions :**
  - chorégraphie, sans service orchestrateur ;
  - Média répond `202`, réencode en tâche de fond, puis publie
    `video.uploaded` ;
  - compensation : `video.rejected`, Média supprime le dossier HLS ;
  - HLS en 360p et 720p, dans le Service Média seul, sans file de tâches.
- **Cours :** 06, p.12 à 18.
- **À montrer :** `services/upload/app/routers/upload.py` (`process_upload`,
  `apply_rejection`) ; `services/upload/app/media.py` (`transcode`) ;
  `services/catalog/app/events.py` (`ingest_uploaded`).

### 5. Le déploiement Kubernetes

- **Décisions :**
  - Deployment pour ce qui est sans état, StatefulSet et PVC pour les bases
    et RabbitMQ ;
  - deux réplicas pour les services, un seul pour les bases et le Broker ;
  - seul le Service de Traefik est de type `LoadBalancer`, les autres sont
    `ClusterIP` ;
  - PVC `media-videos` en ReadWriteMany, monté par `media` seul ;
  - ConfigMap et Secret ; découverte des services par le DNS du cluster ;
  - deux namespaces.
- **Cours :** lien 10 (Kubernetes) ; exercice 03 ; 06, p.7 ; 01, p.20
  (scaling).
- **À montrer :** `k8s/apps/gateway.yaml` ; `k8s/data/catalog-db.yaml` ;
  `k8s/config/configmap.yaml`.

### 6. L'observabilité

- **Décisions :**
  - Prometheus interroge `/metrics` (pull) : un service ne connaît pas
    Prometheus ;
  - `/metrics` est hors de `/api`, donc jamais public ;
  - Grafana lit Prometheus seul ; ni l'un ni l'autre n'est exposé par
    Traefik ;
  - les journaux restent sur la sortie standard.
- **Cours :** 09, p.5, p.6, p.22, p.27 à 31.
- **À montrer :** `k8s/observability/prometheus.yaml` ;
  `services/catalog/app/metrics.py` ; le tableau de bord Grafana.

### 7. La critique

Deux minutes au plus, trois parties demandées par la consigne.

- **Pertinence :** les trois consignes sont tenues ; ce que les microservices
  ont coûté et rapporté (01, p.20 et p.22).
- **Améliorations :** les trois écarts de [`draft.md`](draft.md) (la Gateway
  n'agrège pas ; indépendance partielle des services ; métriques seules, sans
  journaux centralisés, traces ni alertes).
- **Difficultés :** à donner par l'équipe. Pistes : cohérence des données
  entre services ; suivre une saga sans traces ; le volume partagé de la
  première cible, corrigé par la fusion en Service Média.
- **À montrer :** `docs/ARCHITECTURE.md`, section « Limites acceptées ».

## Suite

1. Confirmer ou réordonner les arrêts.
2. Un tour de questions par arrêt, dans l'ordre. Un arrêt passe à `acquis`
   quand la décision, sa raison, son origine dans le cours et son coût sont
   expliqués sans aide.
3. Écrire [`script.md`](script.md).

L'analyse du cours qui a servi à cette feuille de route est dans
`docs/video/course/` : elle reste en local, hors du dépôt.
