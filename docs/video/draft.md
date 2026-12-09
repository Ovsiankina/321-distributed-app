# Vidéo de présentation : brouillon

Notes pour la vidéo du 13 décembre 2026 (20 minutes au plus). Le texte final
ira dans [`script.md`](script.md).

## Critique du travail réalisé : écarts à la théorie

Le projet respecte les trois consignes (architecture microservices, API
Gateway, MOM entre au moins deux microservices). Trois points du cours ne sont
pas appliqués en entier. Aucun n'est une consigne : ce sont des sujets pour la
partie « critique » et « améliorations ».

### 1. La Gateway n'agrège pas les réponses

- **Cours 01 (p.14) :** la Gateway « agrège les réponses des services pour
  faciliter l'utilisation du client ».
- **Projet :** la Gateway ne fait que transmettre, vérifier le JWT et router
  `/api/v2`. C'est un choix écrit dans `docs/ARCHITECTURE.md` (« N'agrège pas
  de réponses, ne contient pas de logique métier »).
- **À dire :** pourquoi ce choix, et ce qu'une agrégation apporterait.

### 2. L'indépendance des services est partielle

- **Cours 01 (p.10) :** chaque service a son propre versionnage et sa propre
  pipeline de déploiement.
- **Projet :** un seul dépôt, toutes les images portent le tag `:dev`, et il
  n'y a pas de pipeline de déploiement. Auth, Gateway et Catalog ont leurs
  tests en CI ; Média n'en a pas.
- **Ce qui est respecté :** chaque service a sa base ou son volume, son API,
  son image et son Deployment.

### 3. La surveillance ne couvre que les métriques

- **Cours 09 :** trois types de données (logs, metrics, traces), des seuils
  avec alertes, et des tableaux de bord.
- **Projet :** les métriques sont collectées par Prometheus et affichées dans
  Grafana. Les journaux restent sur la sortie standard des pods : leur
  centralisation est conçue, pas réalisée. Il n'y a ni traces distribuées, ni
  seuils, ni alertes.
- **Déjà écrit :** `docs/ARCHITECTURE.md`, section « Limites acceptées ».
