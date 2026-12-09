# Déploiement Kubernetes

Namespace `stream321`. Traefik est la seule entrée externe : `/api` vers la
Gateway, `/` vers la SPA. Son Service est le seul `LoadBalancer` de la cible ;
tous les autres sont `ClusterIP`, aucun n'est `NodePort`.

## Images locales

Les noms sont `stream321/<service>:dev`. `imagePullPolicy` vaut `IfNotPresent`.
Le déploiement `media` est construit depuis `services/upload`.

```bash
docker build -t stream321/spa:dev frontend
docker build -t stream321/gateway:dev services/gateway
docker build -t stream321/auth:dev services/auth
docker build -t stream321/catalog:dev services/catalog
docker build -t stream321/media:dev services/upload
```

## Jeu de démonstration vidéo

Sur un cluster neuf, `media-videos` est vide : charger les MP4 et les annoncer
au Catalog comme décrit en [Jeu de démonstration](#jeu-de-démonstration).

## Secret

Copier `k8s/config/secret.example.yaml` vers `k8s/secret.yaml`, remplir les mots de passe et les PEM, puis :

```bash
kubectl apply -f k8s/secret.yaml
kubectl apply -k k8s/
kubectl apply -f k8s/observability/namespace.yaml
kubectl -n observability create secret generic observability-secrets \
  --from-literal=grafana-admin-password='<mot-de-passe>'
kubectl apply -k k8s/observability/
```

`k8s/observability/` est un kustomize à part (namespace `observability`, Prometheus et Grafana) : `kubectl apply -k k8s/` ne l'installe pas.

La paire Ed25519 du JWT se génère comme dans `services/auth/README.md` (`openssl genpkey -algorithm ed25519`, puis `openssl pkey -pubout`). La clé privée va dans `AUTH_JWT_PRIVATE_KEY`, la publique dans `GATEWAY_JWT_PUBLIC_KEY`.

`k8s/secret.yaml` n'est pas versionné. MariaDB et RabbitMQ lisent le mot de passe seulement à la création du volume. Le changer ensuite ne met pas à jour le compte déjà créé.

Le mot de passe AMQP ne doit pas contenir `@`, `:`, `/` ni `#` : il est placé dans l'URL `amqp://`.

### Certificat TLS

Le Secret `stream321-tls` n'est pas versionné. `k8s/tls/` est ignoré par git.

```bash
mkdir -p k8s/tls
openssl req -x509 -newkey rsa:2048 -nodes -days 365 \
  -keyout k8s/tls/tls.key -out k8s/tls/tls.crt \
  -subj "/CN=stream321.local" -addext "subjectAltName=DNS:stream321.local,IP:127.0.0.1"
kubectl -n stream321 create secret tls stream321-tls \
  --cert=k8s/tls/tls.crt --key=k8s/tls/tls.key
```

Le namespace doit exister avant cette commande : `kubectl apply -f k8s/namespace.yaml`.

## Entrée du cluster : Traefik

`ingress/traefik.yaml` : IngressClass `traefik`, ServiceAccount avec droits de
lecture des Ingress, Deployment à 2 réplicas, Service `LoadBalancer`.
`ingress/ingress.yaml` : les deux seules routes, `/api` et `/`.

- Traefik ne remplace pas la Gateway : il route selon le préfixe du chemin, la
  Gateway garde le JWT et le routage `/api/v2`.
- Le middleware `buffering` n'est pas activé : les corps traversent Traefik en
  flux. `respondingTimeouts.readTimeout` est relevé à `3600s` pour couvrir un
  envoi de 2 Go, le défaut de 60 s coupant l'envoi.
- Les métriques Prometheus sont servies par l'entrée `metrics` (port 9100), qui
  n'est pas publiée par le Service `LoadBalancer` : `/metrics` et `/ping` ne
  sont joignables que depuis le cluster.
- Prometheus collecte Traefik sur le port 9100 (annotation `prometheus.io/port`),
  par la même découverte de pods que les services de `stream321`.
- Prometheus collecte RabbitMQ sur le port 15692, servi par le plugin
  `rabbitmq_prometheus` activé par le ConfigMap `rabbitmq-plugins`.
- Traefik termine TLS sur l'entrée `websecure` (443), avec le certificat du
  Secret `stream321-tls`. Le certificat est autosigné : le navigateur avertit,
  et l'équipe reste libre de remplacer le Secret par un certificat signé sans
  toucher aux manifestes. Le port 80 reste ouvert ; aucune redirection
  automatique vers HTTPS n'est déclarée, l'issue #50 n'en demande pas.
- Prometheus n'est pas exposé par Traefik : l'Ingress n'a que les deux routes
  ci-dessus, et Prometheus s'atteint par `kubectl port-forward`.

## Volume vidéo

`media-videos` est `ReadWriteMany` et n'est monté que par `apps/media.yaml`. Un cluster d'un seul nœud a souvent une classe de stockage qui refuse ce mode. Dans ce cas, passer le PVC en `ReadWriteOnce` et le Média à un réplica.

Les fichiers compose de chaque service restent le moyen de le lancer seul, hors du cluster.

## Essai local avec kind

kind fait tourner le cluster dans Docker. Deux écarts avec la cible, portés par
l'overlay `deploy/kind` : sur un seul nœud `ReadWriteMany` n'existe pas, donc le
volume passe en `ReadWriteOnce` et le Média à un réplica ; et kind n'a pas de
contrôleur de LoadBalancer, donc Traefik passe à un réplica qui écoute le port
80 du nœud. Les manifestes de `k8s/` restent la cible du cours.

```bash
kind create cluster --config k8s/kind-config.yaml
# kind installe déjà la classe de stockage standard (local-path).
kind load docker-image --name stream321 stream321/spa:dev stream321/gateway:dev stream321/auth:dev stream321/catalog:dev stream321/media:dev
kubectl apply -f k8s/namespace.yaml
kubectl apply -f k8s/secret.yaml
kubectl -n stream321 create secret tls stream321-tls --cert=k8s/tls/tls.crt --key=k8s/tls/tls.key
kubectl apply -k deploy/kind
kubectl apply -f k8s/observability/namespace.yaml
kubectl -n observability create secret generic observability-secrets \
  --from-literal=grafana-admin-password='<mot-de-passe>'
kubectl apply -k k8s/observability/
kubectl -n stream321 rollout status deploy/traefik
```

Au premier démarrage, `auth` et `catalog` redémarrent quelques fois tant que
leur base n'est pas prête, et `rabbitmq-0` peut redémarrer une fois : c'est
normal. `kubectl -n stream321 wait --for=condition=Ready pod --all` attend la
fin.

### Jeu de démonstration

`datasets/` n'est pas versionné : y mettre les MP4, nommés `<id>.mp4` avec les
`id` de `services/catalog/fixtures/catalog.json` (11 caractères parmi
`A-Za-z0-9_-`). Les fichiers sont copiés dans le volume `media-videos`, que
seul un pod de Média monte, puis `announce` réencode chaque MP4 en HLS (360p,
et 720p si la source l'atteint), supprime le MP4 et publie un `video.uploaded`
(`origin=dataset`) par dossier HLS : le Catalog en retient la miniature et les
qualités. Le réencodage prend environ un cinquième de la durée de chaque
vidéo ; `announce` se relance sans rien réencoder. À faire une fois, après le
déploiement :

```bash
POD=$(kubectl -n stream321 get pod -l app.kubernetes.io/name=media -o name | head -1 | cut -d/ -f2)
kubectl -n stream321 cp datasets/videos/. "$POD":/data/videos/
kubectl -n stream321 exec deploy/media -- python -m app.announce   # affiche le nombre de fichiers publiés
curl -s http://127.0.0.1/api/v2/catalog/videos                     # total: 10
```

Sans fichier, n'importe quel MP4 court fait l'affaire :
`ffmpeg -f lavfi -i testsrc=duration=5:size=320x180:rate=15 -pix_fmt yuv420p <id>.mp4`.

L'application répond alors sur `http://127.0.0.1` (port 80) et sur
`https://127.0.0.1:8443`. Le 443 de la machine étant souvent déjà pris,
`kind-config.yaml` publie le 443 du nœud sur le 8443 de l'hôte. Le certificat
est autosigné : `curl` a besoin de `-k`.

Vérifications de l'étape 13 :

```bash
curl -i http://127.0.0.1/api/v2/catalog/videos          # passe par Traefik puis la Gateway
curl -i http://127.0.0.1/                            # la SPA
curl -ik https://127.0.0.1:8443/api/v2/catalog/videos   # TLS terminé par Traefik
kubectl -n stream321 get svc                         # un seul LoadBalancer, le reste en ClusterIP
kubectl -n stream321 delete "$(kubectl -n stream321 get pod -l app.kubernetes.io/name=catalog -o name | head -1)" --wait=false   # un seul pod
curl -i http://127.0.0.1/api/v2/catalog/videos          # le service répond toujours
```
