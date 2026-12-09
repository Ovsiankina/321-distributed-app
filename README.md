# 321-distributed-app

Plateforme de streaming vidéo distribuée (SPA, Gateway, Auth, Catalog, Média,
RabbitMQ), déployée sur Kubernetes. Cible : [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).
API publique : [docs/API_GATEWAY.md](docs/API_GATEWAY.md) (`/api/v2`).
Détails du déploiement : [k8s/README.md](k8s/README.md).

## Prérequis

- Docker (kind fait tourner le cluster dans Docker et les images sont construites avec)
- [kind](https://kind.sigs.k8s.io/) et `kubectl`
- `openssl` (clés JWT et certificat TLS)
- Ports libres sur la machine : 80 et 8443

Node et Python ne sont nécessaires que pour développer hors du cluster : les
images embarquent leurs propres versions (Node 22 pour la SPA, Python 3.12 pour
les services).

## Lancer l'application (kind)

Toutes les commandes se lancent depuis la racine du dépôt. Le détail de chaque
étape est dans [k8s/README.md](k8s/README.md).

1. Construire les images :

   ```bash
   docker build -t stream321/spa:dev frontend
   docker build -t stream321/gateway:dev services/gateway
   docker build -t stream321/auth:dev services/auth
   docker build -t stream321/catalog:dev services/catalog
   docker build -t stream321/media:dev services/upload
   ```

2. Créer le secret : copier `k8s/config/secret.example.yaml` vers
   `k8s/secret.yaml` (non versionné), remplacer les mots de passe et les deux
   PEM (coller chaque PEM complet, lignes `BEGIN` et `END` comprises,
   indenté de 4 espaces sous le `|` YAML, comme dans le fichier d'exemple). La paire Ed25519 se génère avec `openssl genpkey -algorithm ed25519`
   puis `openssl pkey -pubout` (voir [services/auth/README.md](services/auth/README.md)) :
   la clé privée va dans `AUTH_JWT_PRIVATE_KEY`, la publique dans
   `GATEWAY_JWT_PUBLIC_KEY`. Le mot de passe AMQP ne doit pas contenir
   `@`, `:`, `/`, `#` ni `%`.

3. Générer le certificat TLS autosigné :

   ```bash
   mkdir -p k8s/tls
   openssl req -x509 -newkey rsa:2048 -nodes -days 365 \
     -keyout k8s/tls/tls.key -out k8s/tls/tls.crt \
     -subj "/CN=stream321.local" -addext "subjectAltName=DNS:stream321.local,IP:127.0.0.1"
   ```

4. Créer le cluster, charger les images et déployer :

   ```bash
   kind create cluster --config k8s/kind-config.yaml
   kind load docker-image --name stream321 stream321/spa:dev stream321/gateway:dev stream321/auth:dev stream321/catalog:dev stream321/media:dev
   kubectl apply -f k8s/namespace.yaml
   kubectl apply -f k8s/secret.yaml
   kubectl -n stream321 create secret tls stream321-tls --cert=k8s/tls/tls.crt --key=k8s/tls/tls.key
   kubectl apply -k deploy/kind
   kubectl -n stream321 rollout status deploy/traefik
   kubectl -n stream321 wait --for=condition=Ready pod --all --timeout=300s
   ```

   Au premier démarrage, `auth`, `catalog` et `rabbitmq-0` redémarrent
   quelques fois : c'est normal.

5. Observabilité (Prometheus, Grafana), dans son propre namespace :

   ```bash
   kubectl apply -f k8s/observability/namespace.yaml
   kubectl -n observability create secret generic observability-secrets \
     --from-literal=grafana-admin-password='<mot-de-passe>'
   kubectl apply -k k8s/observability
   ```

6. Vidéos de démonstration : sur un cluster neuf, le catalogue est vide
   jusqu'au chargement des MP4. Voir
   [Jeu de démonstration](k8s/README.md#jeu-de-démonstration).

## Utiliser l'application

- Application : <http://127.0.0.1> (port 80, via Traefik), ou
  <https://127.0.0.1:8443> (certificat autosigné, le navigateur avertit).
- API : <http://127.0.0.1/api/v2/catalog/videos>.
- Catalogue, recherche et lecture sont publics. Favoris et envoi de vidéo
  demandent une connexion. L'envoi demande en plus un compte créateur
  (un compte avec une chaîne), sinon la Gateway répond 403.

### Comptes de test

Définis dans [services/auth/fixtures/users.json](services/auth/fixtures/users.json)
et créés au démarrage de `auth`. Tous ont une chaîne, donc tous sont créateurs
et peuvent envoyer des vidéos. Il n'y a pas de rôle administrateur : un compte est créateur s'il a une
chaîne. Mot de passe commun :
`demo1234`. Un compte déjà existant garde son mot de passe d'origine.

| Email | Rôle | Mot de passe |
| --- | --- | --- |
| `cestpassorcierofficiel@stream321.local` | créateur | `demo1234` |
| `micode@stream321.local` | créateur | `demo1234` |
| `sylvqin@stream321.local` | créateur | `demo1234` |
| `underscore_@stream321.local` | créateur | `demo1234` |
| `questionsdhistoire@stream321.local` | créateur | `demo1234` |
| `defendoff@stream321.local` | créateur | `demo1234` |
| `justetry@stream321.local` | créateur | `demo1234` |
| `lafollehistoire@stream321.local` | créateur | `demo1234` |

Un compte créé par `POST /api/v2/auth/register` n'a pas de chaîne : il peut
lire et gérer ses favoris, pas envoyer de vidéo.

### Grafana et Prometheus

Ni l'un ni l'autre n'est exposé par Traefik : on passe par `kubectl port-forward`.

```bash
kubectl -n observability port-forward svc/grafana 3000:3000
```

Ouvrir <http://localhost:3000>, utilisateur `admin`, mot de passe celui choisi
à l'étape 5 (clé `grafana-admin-password` du Secret `observability-secrets`).

```bash
kubectl -n observability port-forward svc/prometheus 9090
```

Prometheus est alors sur <http://localhost:9090>.
