# Observabilité (namespace `observability`)

Outils de la plateforme, hors de Stream321 : aucun service ne les appelle
([`ARCHITECTURE.md`, Observabilité](../../docs/ARCHITECTURE.md#observabilité) ;
[`MIGRATION_V2.md`, 7.6](../../docs/architecture/MIGRATION_V2.md#76-observabilité)).
Ce dossier contient Prometheus (collecte) et Grafana (tableau de bord, qui lit
Prometheus seul). Décision PO du 2026-12-08 : ni Kibana, ni Logstash, ni
Elasticsearch.

## Déployer

Le namespace `stream321` doit exister (manifestes de l'application, étape 13) :
le Role et le RoleBinding qui laissent Prometheus lister ses pods y sont créés.

Le mot de passe admin de Grafana vient du Secret `observability-secrets`, jamais
versionné (`secret.example.yaml` montre sa forme, `k8s/observability/secret.yaml`
est ignoré par git). Le créer avant le déploiement :

```sh
kubectl apply -f k8s/observability/namespace.yaml
kubectl -n observability create secret generic observability-secrets \
  --from-literal=grafana-admin-password='<mot-de-passe>'
```

```sh
kubectl apply -k k8s/observability/
kubectl -n observability rollout status statefulset/prometheus
kubectl -n observability rollout status deployment/grafana
```

`kubectl apply -f` ne convient pas à ce dossier : `kustomization.yaml` n'est pas
un objet Kubernetes. Après un changement de la ConfigMap :
`kubectl -n observability rollout restart statefulset/prometheus`.

Tout retirer ne touche pas à l'application : `kubectl delete -k k8s/observability/`
supprime le namespace et son volume, ainsi que le Role et le RoleBinding de
`stream321`.

## Vérifier les cibles

```sh
kubectl -n observability port-forward svc/prometheus 9090
```

Puis <http://localhost:9090/targets> : le job `stream321` liste une cible par
pod annoté, avec les étiquettes `app` (nom du composant) et `pod`.

## Grafana

Service `grafana` (`ClusterIP`, port 3000), non exposé par Traefik. Utilisateur
`admin`, mot de passe du Secret.

```sh
kubectl -n observability port-forward svc/grafana 3000:3000
```

Puis <http://localhost:3000>. La source de données Prometheus
(`http://prometheus:9090`) et deux tableaux de bord sont provisionnés par les ConfigMaps
`grafana-provisioning` et `grafana-dashboards` : rien à configurer dans
l'interface :

- « Stream321 : requêtes HTTP par route » : débit, latence p95, erreurs 4xx et 5xx ;
- « Stream321 : queues RabbitMQ » : messages prêts, non acquittés et
  consommateurs par queue.

Pour ajouter un tableau de bord, ajouter une clé JSON à
`grafana-dashboards.yaml`, puis
`kubectl -n observability rollout restart deployment/grafana`.

## Annoter un pod pour la collecte

Prometheus ne collecte que les pods de `stream321` dont le gabarit
(`spec.template.metadata.annotations`) porte `prometheus.io/scrape: "true"` et
le port de leurs métriques :

```yaml
spec:
  template:
    metadata:
      annotations:
        prometheus.io/scrape: "true"
        prometheus.io/port: "8000"
```

| Pod | `prometheus.io/port` | `prometheus.io/path` | Remarque |
|-----|----------------------|----------------------|----------|
| `gateway` | `"8000"` | | `/metrics` par défaut |
| `auth` | `"8001"` | | |
| `catalog` | `"8002"` | | |
| `media` | `"8003"` | | |
| `rabbitmq` | `"15692"` | `/metrics/per-object` | Plugin `rabbitmq_prometheus`, déjà actif dans l'image officielle. `/metrics` ne donne que des totaux ; `/metrics/per-object` donne la longueur de chaque queue (`catalog.video-uploaded`, `auth.video-events`, `media.video-rejected`). |
| `traefik` | port de ses métriques | | Option `--metrics.prometheus=true` (étape 13) |

## Métriques des services

| Métrique | Type | Étiquettes | Services |
|----------|------|------------|----------|
| `http_requests_total` | compteur | `route`, `method`, `status` | Gateway, Auth, Catalog, Média |
| `http_request_duration_seconds` | histogramme | `route`, `method`, `status` | Gateway, Auth, Catalog, Média |
| `messages_processed_total` | compteur | `queue` | Catalog, Média (Subscribers) |
| `messages_rejected_total` | compteur | `queue` | Catalog, Média (Subscribers) |

`route` est le gabarit de la route (`/api/v2/catalog/{path:path}`), jamais le
chemin reçu ; `unmatched` quand aucune route ne correspond. Exemples de requêtes
PromQL :

```text
sum by (app, route) (rate(http_requests_total[5m]))
sum by (app) (rate(http_requests_total{status=~"5.."}[5m]))
histogram_quantile(0.95, sum by (app, route, le) (rate(http_request_duration_seconds_bucket[5m])))
rabbitmq_queue_messages_ready{queue="catalog.video-uploaded"}
```
