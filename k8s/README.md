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

## Secret

Copier `k8s/config/secret.example.yaml` vers `k8s/secret.yaml`, remplir les mots de passe et les PEM, puis :

```bash
kubectl apply -f k8s/secret.yaml
kubectl apply -k k8s/
```

`k8s/secret.yaml` n'est pas versionné. MariaDB et RabbitMQ lisent le mot de passe seulement à la création du volume. Le changer ensuite ne met pas à jour le compte déjà créé.

Le mot de passe AMQP ne doit pas contenir `@`, `:`, `/` ni `#` : il est placé dans l'URL `amqp://`.

## Entrée du cluster : Traefik

`ingress/traefik.yaml` : IngressClass `traefik`, ServiceAccount avec droits de
lecture des Ingress, Deployment à 2 réplicas, Service `LoadBalancer`.
`ingress/ingress.yaml` : les deux seules routes, `/api` et `/`.

- Traefik ne remplace pas la Gateway : il route selon le préfixe du chemin, la
  Gateway garde le JWT, le routage `/api/v2` et le cache.
- Le middleware `buffering` n'est pas activé : les corps traversent Traefik en
  flux. `respondingTimeouts.readTimeout` est relevé à `3600s` pour couvrir un
  envoi de 2 Go, le défaut de 60 s coupant l'envoi.
- Les métriques Prometheus sont servies par l'entrée `metrics` (port 9100), qui
  n'est pas publiée par le Service `LoadBalancer` : `/metrics` et `/ping` ne
  sont joignables que depuis le cluster.
- **TLS n'est pas terminé par Traefik dans ces manifestes.** L'issue
  [#50](https://github.com/Ovsiankina/321-distributed-app/issues/50) marque le
  certificat autosigné et le Secret `stream321-tls` « à confirmer en équipe » :
  rien n'est implémenté avant cette décision. Il reste à ajouter une entrée
  `websecure`, le Secret, et le droit de lecture des `secrets` au ClusterRole.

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
kind load docker-image stream321/spa:dev stream321/gateway:dev stream321/auth:dev stream321/catalog:dev stream321/media:dev
kubectl apply -f k8s/secret.yaml
kubectl apply -k deploy/kind
kubectl -n stream321 rollout status deploy/traefik
```

L'application répond alors sur `http://127.0.0.1` (port 80). Le port 443 n'est
pas publié : aucune entrée TLS n'est déclarée.

Vérifications de l'étape 13 :

```bash
curl -i http://127.0.0.1/api/catalog/videos          # passe par Traefik puis la Gateway
curl -i http://127.0.0.1/                            # la SPA
kubectl -n stream321 get svc                         # un seul LoadBalancer, le reste en ClusterIP
kubectl -n stream321 delete pod -l app.kubernetes.io/name=catalog --wait=false
curl -i http://127.0.0.1/api/catalog/videos          # le service répond toujours
```
