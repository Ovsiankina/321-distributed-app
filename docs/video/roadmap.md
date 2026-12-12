# Vidéo de présentation : feuille de route

Ordre de la partie architecture et critique de la vidéo. Les 5 premières
minutes (démonstration de l'interface) sont déjà enregistrées.

> **Statut : proposition.** Aucun arrêt n'est encore validé : le texte de
> [`script.md`](script.md) ne s'écrit que lorsque tous les arrêts sont
> `acquis`.

## Comment lire ce document

Chaque point porte sa source.

| Marque | Sens |
|--------|------|
| `(01, p.14)` | Vient du cours : support et page. Les supports sont 01 (architecture microservices), 02 (MOM), 06 (DB dans un système distribué), 09 (surveillance), Intro B, Projet 01, exercices 01 à 03. |
| `(lien 03, sujet)` | Le cours traite ce sujet par un lien externe (03, 04, 05, 07, 08, 10). Le contenu du lien n'a pas été lu : il justifie le sujet, pas le détail. |
| `[hors cours : Claude]` | Ce détail n'est ni demandé ni justifiable par le cours. Ajouté par Claude, d'après [`../ARCHITECTURE.md`](../ARCHITECTURE.md). La page citée sur la même ligne est le point du cours auquel il se rattache : elle ne justifie pas le détail. |
| `[hors cours : agent Opus A]`, `[hors cours : agent Opus B]` | Même sens, pour un avis d'un des deux sous-agents qui ont vérifié cette feuille de route contre les supports. Les deux ont tourné sur Opus 5.5 : le modèle `claude-opus-5-5` est inscrit dans le journal d'exécution de chacun. L'agent Opus A a contrôlé les supports 01, 02, Projet 01 et Intro B ; l'agent Opus B, les supports 06 et 09, les exercices et les programmes des semaines. |
| `[David]` | Décision de David. |

« R » renvoie aux règles de `ARCHITECTURE.md`.

## Ce que le cours demande

- **Trois consignes** : architecture microservice ; API gateway ; MOM entre au
  moins 2 microservices (Projet 01, p.4).
- **Contenu de la vidéo** : stack technique ; composants, services et rôles ;
  déploiement ; critique en trois parties : pertinence, améliorations,
  difficultés (Projet 01, p.7).
- **Critère d'évaluation** : « capacité à expliquer l'architecture et le
  processus de création d'une application distribuée » (Intro B, p.5).
- **Durée** : 20 minutes au plus pour la vidéo entière (Projet 01, p.7).
  15 minutes au plus pour cette partie, dont 2 au plus pour la critique
  `[David]`.

## Ordre

**On suit l'ordre du cours** : les supports dans l'ordre où ils ont été vus,
puis la critique, dernière partie de la consigne (Projet 01, p.7).

```mermaid
flowchart LR
    A0["0. Consignes, stack,<br/>services indépendants<br/>2 min 30"] --> A1["1. API Gateway<br/>2 min"]
    A1 --> A2["2. MOM<br/>1 min 45"]
    A2 --> A3["3. Données<br/>1 min"]
    A3 --> A4["4. Saga<br/>1 min 45"]
    A4 --> A5["5. Surveillance<br/>1 min 30"]
    A5 --> A6["6. Kubernetes<br/>2 min"]
    A6 --> A7["7. Critique<br/>2 min"]
```

| # | Arrêt | Pourquoi à cette place | Durée | À l'écran | Statut |
|---|-------|------------------------|-------|-----------|--------|
| 0 | Consignes, stack, services indépendants | Projet 01, p.4 et p.7 ; 01, p.7 et p.10 ; exercice 01 (semaine 1) | 2 min 30 | `tobe-k8s` | à voir |
| 1 | L'API Gateway | 01, p.12 à 14 : vient après les services dans le support ; lien 03 (semaine 4) | 2 min | `tobe-k8s` | à voir |
| 2 | Le MOM | 02 (semaine 3) ; liens 04 et 05 (semaine 4) | 1 min 45 | `tobe-k8s` | à voir |
| 3 | Les données | 06, p.3 à 9 (semaine 5) | 1 min | `tobe-k8s` | à voir |
| 4 | La saga : l'envoi d'une vidéo | 06, p.10 à 18 (semaine 5) ; après le MOM, car la chorégraphie repose sur la publication/abonnement (06, p.16) | 1 min 45 | `tobe-k8s` | à voir |
| 5 | La surveillance | 09 (semaine 13) | 1 min 30 | `tobe-k8s` | à voir |
| 6 | Le déploiement Kubernetes | lien 10 (semaine 15), dernier élément du cours ; « déploiement », dernier point d'architecture de Projet 01, p.7 | 2 min | `tobe-k8s` | à voir |
| 7 | La critique | dernière partie de Projet 01, p.7 | 2 min | liste des points | à voir |
| | **Total** | | **14 min 30, plus 30 s de marge** | | |

- Le cours ne fixe que le total de 20 minutes (Projet 01, p.7). La durée de
  chaque arrêt : `[hors cours : Claude]`.
- Le diagramme à l'écran est `tobe-k8s` pour tous les arrêts d'architecture :
  la vidéo doit montrer les composants externes `[David]`.
- Le JWT est traité à l'arrêt 1, avant l'exercice 02 (semaines 7 et 8), parce
  que le cours range la vérification des permissions parmi les tâches de la
  Gateway (01, p.14) `[hors cours : agent Opus A et agent Opus B]`.

Les diagrammes sont dans
[`../architecture/to-be/diagrams/`](../architecture/to-be/diagrams/).

## Détail des arrêts

### 0. Consignes, stack, services indépendants

- Les trois consignes, montrées une par une sur le diagramme (Projet 01, p.4).
- La liste des services et leurs dépendances sur un schéma (exercice 01, p.2 ;
  exercice 03, p.2).
- Des services indépendants et autonomes, sollicités par l'interface (01, p.7).
- Les six critères d'indépendance : stack, base, API, versionning,
  hébergement, pipeline (01, p.10). Un `Dockerfile`, une image et un stockage
  par service ; pas de code partagé (R8).
- **Aucun microservice n'appelle un autre microservice** (R2). Le cours le
  permet : « ils peuvent également communiquer entre eux directement »
  (01, p.7). La règle du projet est plus stricte, pour le découplage
  (02, p.31).
- La stack (Projet 01, p.7) : React et TypeScript, Python et FastAPI, MariaDB,
  RabbitMQ, ffmpeg. Seuls RabbitMQ et Docker sont nommés dans le cours
  (exercice 03, p.2) ; le reste : `[hors cours : Claude]`.
- Le cours demande de dresser la liste des microservices (exercice 01, p.2).
  Le nombre de quatre et la décision de ne pas en créer d'autres :
  `[hors cours : Claude]`.

### 1. L'API Gateway

- Le problème : sans Gateway, le client appelle chaque service dans le bon
  ordre et agrège lui-même (01, p.13).
- La Gateway est un proxy entre le client et les services (01, p.14) : le
  client n'appelle qu'elle (R1).
- Tâche commune : la vérification des permissions (01, p.14). La Gateway
  vérifie le JWT et transmet l'identité aux services (R7). Le cours demande
  de montrer les responsabilités et les relations entre les services dans
  l'authentification, avec avantages et inconvénients (exercice 02, p.2).
  Sa traduction ici, qui émet le jeton et qui le vérifie :
  `[hors cours : Claude]`.
- **Écart au cours** : la Gateway n'agrège pas les réponses (01, p.14).
- Un seul client, donc pas de Backends for frontends (01, p.17).
- Proxy ou API gateway : Traefik devant la Gateway (lien 03, sujet).
  L'exercice 03 (p.2) nomme Traefik et demande son utilité, sans la donner.
  Ce que fait chacun : `[hors cours : Claude]`.
- Processus de création (Intro B, p.5) : la Gateway a gardé l'ancienne API
  pendant la migration vers `/api/v2`, sur le principe du strangler pattern
  (01, p.24). Le cours parle d'un monolithe ; ici c'est une v1, l'analogie
  n'est pas littérale `[hors cours : agent Opus A]`.
- Le cours parle de « vérification des permissions » (01, p.14) et
  d'authentification (Intro B, p.2), sans nommer de technique. JWT signé en
  Ed25519, en-têtes `X-User-Id` et `X-Channel-Id` : `[hors cours : Claude]`.

### 2. Le MOM

- Définition : des microservices communiquent par messages, de façon
  asynchrone (02, p.3). Consigne : au moins 2 microservices (Projet 01, p.4) ;
  ici trois : Média, Catalog, Auth.
- Les mots du cours, appliqués au projet : Publisher (02, p.22), Subscriber
  (02, p.24), Broker (02, p.26), Message (02, p.28).
- Le message : un corps en JSON et des métadonnées (02, p.28). Les fichiers
  vidéo ne passent pas par le bus (R5) : `[hors cours : Claude]`.
- Mode Queue ou mode Topic pour chaque flux (02, p.12 et p.29 ; p.20 et p.30).
  À dire honnêtement : aujourd'hui chaque flux n'a qu'un service abonné, et
  les réplicas d'un service lisent la même queue. C'est le mode Queue au sens
  du cours (02, p.29), même si l'exchange est de type topic
  `[hors cours : agent Opus A]`.
- Avantages obtenus : découplage, asynchronisme, tolérance aux pannes, lissage
  de la charge (02, p.31).
- Inconvénients subis : un composant de plus, parcours d'une opération
  difficile à suivre, latence (02, p.32).
- RabbitMQ plutôt que Kafka (02, p.26 cite les deux ; liens 04 et 05, sujet ;
  exercice 03, p.2 demande les alternatives). **La raison du choix n'est
  écrite nulle part dans le dépôt : à donner par David.**
- Le cours dit que le message est supprimé une fois traité (02, p.9 et p.17)
  et qu'il attend dans la queue si le Consumer tombe (02, p.31). Ce qui le
  réalise ici, exchange topic, queues durables, livraison au moins une fois,
  Subscribers idempotents : `[hors cours : Claude]`.

### 3. Les données

- Chaque microservice a sa propre base (06, p.3 ; 01, p.10) : un seul
  propriétaire par stockage (R4).
- Une base de nature adaptée au besoin (06, p.4) : MariaDB pour les données
  structurées, un volume de fichiers pour la vidéo. Parallèle partiel : Auth
  et Catalog utilisent tous deux MariaDB `[hors cours : agent Opus B]`.
- Les données peuvent se partager entre les instances d'un même service
  (06, p.7) : le volume vidéo est monté par les réplicas de Média. Qu'aucun
  autre service ne le monte découle de « chaque microservice a sa propre DB »
  (06, p.3).
- Conséquence : Upload et Streaming forment un seul Service Média. La
  déduction s'appuie sur 06, p.3 et p.7 ; le cours ne le dit pas tel quel
  `[hors cours : Claude]`.
- Cohérence des données entre services : un défi cité par le cours
  (01, p.22). Dans le projet : Auth garde une copie locale des vidéos,
  `video_refs` `[hors cours : Claude]`.
- La base ne passe plus à l'échelle avec le service (06, p.8) ; le cours
  propose CQRS et des Read Replicas (06, p.9). **Écart** : les bases sont en
  une seule instance.

### 4. La saga : l'envoi d'une vidéo

- Une transaction sur plusieurs services se fait par transactions locales en
  série : c'est le SAGA pattern (06, p.12 et p.13).
- Orchestration ou chorégraphie (06, p.15). Le projet prend la chorégraphie :
  pas de coordinateur, chaque service agit puis publie un événement.
- Le critère du choix : un flux simple, de 3 à 4 étapes (06, p.16). Ici
  trois : Média, Catalog, Auth.
- L'action compensatoire (06, p.15) : sur `video.rejected`, Média supprime ses
  fichiers.
- Média répond sans attendre le Catalog : l'asynchronisme (02, p.31).
- Le prix de la chorégraphie : difficile à maintenir et à déboguer (06, p.18).
- La première transaction locale (06, p.12) est celle de Média, dont le rôle
  est à présenter (Projet 01, p.7). Son contenu, réponse `202`, réencodage
  HLS en 360p et 720p par ffmpeg, sans file de tâches :
  `[hors cours : Claude]`.

### 5. La surveillance

- Le projet fait du **monitoring**, pas de l'observabilité : il suit des
  indicateurs connus à l'avance (09, p.5). Le mot « observabilité » de
  `ARCHITECTURE.md` est plus large que ce qui est réalisé
  `[hors cours : agent Opus B]`.
- Trois catégories de données : logs, metrics, traces (09, p.6). Le projet
  couvre les metrics (09, p.12 à 16). Les logs (09, p.8 à 10) restent sur la
  sortie de chaque pod ; pas de traces (09, p.18 à 20).
- La chaîne d'outils : services, collecte, stockage, visualisation, alertes
  (09, p.27 à 31). **Écart** : pas d'alertes (09, p.22 et p.31), pas de SLA
  défini (09, p.23 et p.24).
- L'exercice 03 (p.2) nomme Prometheus et Grafana et demande leur utilité,
  sans la donner. Leur place sur la chaîne, Prometheus collecte et stocke,
  Grafana affiche : `[hors cours : Claude]`.
- Compétence du module : « utiliser des outils de surveillance »
  (Intro B, p.2).
- Le cours nomme l'étage « collecte » sans dire comment collecter (09, p.28).
  Collecte en pull, route `/metrics` non publique, Grafana non exposé :
  `[hors cours : Claude]`.

### 6. Le déploiement Kubernetes

- Le déploiement est demandé par la consigne (Projet 01, p.7).
- Kubernetes et Traefik (lien 10, sujet). L'exercice 03 (p.2) nomme les deux
  et demande leur utilité et leurs alternatives, sans les donner. Leur rôle,
  orchestrateur pour l'un, proxy inverse et répartiteur de charge pour
  l'autre : `[hors cours : Claude]`.
- Plusieurs instances d'un service (06, p.5 et p.6) : deux réplicas par
  service. Le scaling est l'avantage attendu des microservices (01, p.20) et
  la raison du contexte du projet (Projet 01, p.2).
- Les bases et le Broker restent en une seule instance : la base ne passe pas
  à l'échelle avec le service (06, p.8).
- Le volume vidéo partagé entre les réplicas de Média seulement (06, p.7).
- **Écart** : l'autoscaling est annoncé au programme (Intro B, p.3), le projet
  a des réplicas fixes. Tous les services en ont deux, alors que le cours
  parle de déployer « uniquement » les plus sollicités (01, p.20)
  `[hors cours : agent Opus A]`.
- L'exercice 03 (p.2) nomme Eureka et ZooKeeper, sans dire leur rôle. Que le
  projet les remplace par le DNS du cluster pour la découverte des services :
  `[hors cours : Claude]`.
- Le cours demande de présenter le déploiement (Projet 01, p.7) et traite
  Kubernetes par un lien (lien 10, sujet). Les objets utilisés, Deployment et
  StatefulSet, `ClusterIP` et `LoadBalancer`, PVC, ConfigMap, Secret, deux
  namespaces, n'ont aucune page du cours : `[hors cours : Claude]`.

### 7. La critique

Les trois parties sont demandées par la consigne (Projet 01, p.7).

- **Pertinence**
  - Les trois consignes sont tenues (Projet 01, p.4).
  - Le contexte demande de soutenir la croissance des utilisateurs
    (Projet 01, p.2) : c'est l'argument du scaling (01, p.20).
  - Le prix payé : complexité, tests, cohérence des données (01, p.22).
- **Améliorations**
  - Agréger à la Gateway (01, p.14) ; un BFF si un client mobile arrive
    (01, p.17).
  - Indépendance complète des services : version et pipeline par service
    (01, p.10).
  - Logs centralisés, traces, seuils et alertes, SLA (09, p.6, p.18 à 20,
    p.22 à 24).
  - Read Replicas (06, p.9) ; autoscaling (Intro B, p.3).
- **Difficultés**
  - La cohérence des données entre services (01, p.22).
  - Suivre une opération à travers le bus (02, p.32) ; déboguer une
    chorégraphie (06, p.18).
  - Le volume partagé de la première cible, corrigé par la fusion en Service
    Média (06, p.3 et p.7).
  - La consigne demande les « difficultés rencontrées » (Projet 01, p.7).
    Cette liste est une proposition `[hors cours : Claude]` : les difficultés
    réellement vécues sont à donner par David.

## Code à montrer

Le cours évalue la « mise en œuvre des concepts et patterns de systèmes
distribués » (Intro B, p.5) : montrer le code est une façon de la prouver. La
consigne de la vidéo ne le demande pas (Projet 01, p.7) : le choix de montrer
du code et le choix des fichiers sont `[hors cours : Claude]`. La section
prépare l'idée de David d'un bouton qui ouvre le fichier lié à chaque arrêt.
La colonne « Concept du cours » dit ce que chaque fichier met en œuvre.

| Arrêt | Concept du cours | Fichiers |
|-------|------------------|----------|
| 0 | composants, services et rôles (Projet 01, p.7) | `docs/ARCHITECTURE.md`, tableau « Composants » |
| 1 | API gateway : proxy, vérification des permissions (01, p.14) | `k8s/ingress/ingress.yaml` ; `services/gateway/app/routers/v2.py` ; `services/gateway/app/auth.py` (`require_jwt`) ; `services/gateway/app/proxy.py` (`forward_v2`) |
| 2 | Subscriber, message supprimé une fois traité (02, p.24, p.9) | `services/catalog/app/bus.py` (`handle_uploaded_message`) ; `services/auth/app/events.py` (`apply_event`) |
| 3 | une base par service, partage entre instances (06, p.3, p.7) | `k8s/storage/media-videos-pvc.yaml` ; `services/auth/app/models.py` (`VideoRef`) ; `services/catalog/app/models.py` |
| 4 | transaction locale, événement, action compensatoire (06, p.12, p.15) | `services/upload/app/routers/upload.py` (`process_upload`, `apply_rejection`) ; `services/upload/app/media.py` (`transcode`) ; `services/catalog/app/events.py` (`ingest_uploaded`) |
| 5 | collecte, stockage, visualisation (09, p.28 à 30) | `k8s/observability/prometheus.yaml` ; `services/catalog/app/metrics.py` ; le tableau de bord Grafana |
| 6 | déploiement (Projet 01, p.7) ; N instances (06, p.5 à 8) | `k8s/apps/gateway.yaml` ; `k8s/data/catalog-db.yaml` ; `k8s/config/configmap.yaml` |
| 7 | critique (Projet 01, p.7) | `docs/ARCHITECTURE.md`, section « Limites acceptées » ; `course/draft.md` (local, hors du dépôt) |

## Ce qui a été vérifié

- Chaque page citée a été relue par Claude dans le texte extrait des
  supports, après la dernière modification de ce fichier. Quatre points
  prêtaient au cours plus qu'il ne dit (rôles de Traefik, Kubernetes,
  Prometheus, Grafana, Eureka et ZooKeeper ; jeton d'authentification ;
  partage du volume) : ils sont reformulés et signés.
- Les chemins de la section « Code à montrer » existent tous dans le dépôt.

## Ce qui reste à vérifier

- Les six liens du cours (03, 04, 05, 07, 08, 10) ne sont pas dans l'export de
  Moodle : leur contenu n'a pas été lu. Les arrêts 1, 2 et 6 s'appuient sur
  leur sujet seulement.
- Support 06, p.18 : l'extraction du texte ne garde pas les titres des
  colonnes. L'attribution de chaque avantage à l'orchestration ou à la
  chorégraphie est une lecture de la mise en page, à contrôler dans le PDF
  (remarque de l'agent Opus B).

## Suite

1. Confirmer ou réordonner les arrêts.
2. Un tour de questions par arrêt, dans l'ordre. Un arrêt passe à `acquis`
   quand la décision, sa raison, son origine dans le cours et son coût sont
   expliqués sans aide.
3. Écrire [`script.md`](script.md).

L'analyse du cours qui a servi à cette feuille de route est dans
`docs/video/course/` : elle reste en local, hors du dépôt.
