# Déploiement Kubernetes

Namespace `stream321`. Seul l'Ingress est joignable de l'extérieur : `/api` vers la Gateway, `/` vers la SPA. Aucun Service n'est `NodePort` ni `LoadBalancer`.

## Images locales

Les noms sont `stream321/<service>:dev`. `imagePullPolicy` vaut `IfNotPresent`.

```bash
docker build -t stream321/spa:dev frontend
docker build -t stream321/gateway:dev services/gateway
docker build -t stream321/auth:dev services/auth
docker build -t stream321/catalog:dev services/catalog
docker build -t stream321/media:dev services/media
```

## Secret

Copier `k8s/config/secret.example.yaml` vers `k8s/secret.yaml`, remplir les mots de passe et les PEM, puis :

```bash
kubectl apply -f k8s/secret.yaml
kubectl apply -k k8s/
```

`k8s/secret.yaml` n'est pas versionné. MariaDB et RabbitMQ lisent le mot de passe seulement à la création du volume. Le changer ensuite ne met pas à jour le compte déjà créé.

Le mot de passe AMQP ne doit pas contenir `@`, `:`, `/` ni `#` : il est placé dans l'URL `amqp://`.

## Volume vidéo

`media-videos` est `ReadWriteMany` et n'est monté que par `apps/media.yaml`. Un cluster d'un seul nœud a souvent une classe de stockage qui refuse ce mode. Dans ce cas, passer le PVC en `ReadWriteOnce` et le Média à un réplica.

Les fichiers compose de chaque service restent le moyen de le lancer seul, hors du cluster.

## Essai local avec kind

kind fait tourner le cluster dans Docker. Sur un seul nœud, `ReadWriteMany` n'existe pas : `deploy/kind` passe le volume en `ReadWriteOnce` et le Média à un réplica. Les manifestes de `k8s/` restent la cible du cours.

```bash
kind create cluster --config k8s/kind-config.yaml
# L'Ingress HTTP répond sur http://127.0.0.1 (port 80). Le port 443 de la machine est déjà pris, il n'est pas publié.
kubectl apply -f https://raw.githubusercontent.com/kubernetes/ingress-nginx/main/deploy/static/provider/kind/deploy.yaml
# kind installe déjà la classe de stockage standard (local-path).
kind load docker-image stream321/spa:dev stream321/gateway:dev stream321/auth:dev stream321/catalog:dev stream321/media:dev
kubectl apply -f k8s/secret.yaml
kubectl apply -k deploy/kind
```
