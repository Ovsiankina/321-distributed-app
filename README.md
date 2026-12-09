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

## Outils de développement

Traefik n'expose que l'application et `/api`. Le reste s'atteint par
`kubectl port-forward` (la commande reste au premier plan : un terminal par
outil, `Ctrl+C` pour fermer).

| Outil | Commande | Adresse | Identifiants |
| --- | --- | --- | --- |
| Grafana | `kubectl -n observability port-forward svc/grafana 3000:3000` | <http://localhost:3000> | `admin` / mot de passe choisi à l'étape 5 |
| Prometheus | `kubectl -n observability port-forward svc/prometheus 9090` | <http://localhost:9090> (cibles : `/targets`) | aucun |
| RabbitMQ (console) | `kubectl -n stream321 port-forward pod/rabbitmq-0 15672` | <http://localhost:15672> | `AMQP_USER` / `AMQP_PASSWORD` de `k8s/secret.yaml` |
| Base Auth | `kubectl -n stream321 exec -it auth-db-0 -- sh -c 'mariadb -u"$MARIADB_USER" -p"$MARIADB_PASSWORD" "$MARIADB_DATABASE"'` | client `mariadb` dans le pod | lus dans le pod, rien à saisir |
| Base Catalog | même commande avec `catalog-db-0` | client `mariadb` dans le pod | lus dans le pod, rien à saisir |

- Grafana a déjà sa source Prometheus et ses tableaux de bord : rien à
  configurer. Mot de passe oublié :
  `kubectl -n observability get secret observability-secrets -o jsonpath='{.data.grafana-admin-password}' | base64 -d`.
- La console RabbitMQ n'est pas publiée par le Service `rabbitmq` (ports 5672
  et 15692 seulement) : le port-forward vise donc le pod `rabbitmq-0`.
- Journaux d'un service : `kubectl -n stream321 logs -f deploy/<service>`
  (`gateway`, `auth`, `catalog`, `media`, `spa`, `traefik`).
- Métriques, tableaux de bord et requêtes PromQL :
  [k8s/observability/README.md](k8s/observability/README.md).

## Redéployer après un changement de code

kind ne voit pas les images de la machine : il faut les reconstruire, les
recharger dans le cluster, puis redémarrer les pods (le tag `:dev` ne change
pas, Kubernetes ne relance donc rien de lui-même).

```bash
docker build -t stream321/catalog:dev services/catalog   # le ou les services modifiés
kind load docker-image --name stream321 stream321/catalog:dev
kubectl -n stream321 rollout restart deploy/catalog
kubectl -n stream321 rollout status deploy/catalog
```

Correspondance image / dossier : `spa` ← `frontend`, `gateway`, `auth`,
`catalog` ← `services/<nom>`, `media` ← `services/upload`. Après un changement
des manifestes : `kubectl apply -k deploy/kind` (ou `kubectl apply -k
k8s/observability` pour Prometheus et Grafana).

## Arrêter

```bash
kind delete cluster --name stream321
```

Le cluster, les bases, la file RabbitMQ, les vidéos et le Secret Grafana sont
supprimés. Pour relancer, reprendre à l'étape 4 : les images,
`k8s/secret.yaml` et `k8s/tls/` restent sur la machine.

## Dépannage

| Symptôme | Cause et solution |
| --- | --- |
| `kind create cluster` échoue sur le port 80 ou 8443 | Un autre programme l'occupe (`ss -ltnp \| grep -E ':(80\|8443) '`). L'arrêter, ou changer `hostPort` dans `k8s/kind-config.yaml`. |
| Pod en `ErrImagePull` ou `ImagePullBackOff` | Image absente du cluster : refaire `kind load docker-image --name stream321 ...`. |
| `auth` ou `catalog` en `CrashLoopBackOff` au démarrage | Leur base démarre encore ; attendre `kubectl -n stream321 wait --for=condition=Ready pod --all --timeout=300s`. Sinon : `kubectl -n stream321 logs deploy/<service>`. |
| Pod `grafana` en `CreateContainerConfigError` | Secret `observability-secrets` absent : le créer (étape 5), puis `kubectl -n observability rollout restart deploy/grafana`. |
| Connexion impossible avec un compte de test | Un compte déjà existant garde son mot de passe d'origine : repartir d'un cluster neuf (voir *Arrêter*). |
| Mot de passe changé dans `k8s/secret.yaml` sans effet | MariaDB et RabbitMQ ne le lisent qu'à la création du volume : repartir d'un cluster neuf. |
| Catalogue vide | Normal sur un cluster neuf : charger le [jeu de démonstration](k8s/README.md#jeu-de-démonstration). |
| Code modifié, application inchangée | Voir [Redéployer après un changement de code](#redéployer-après-un-changement-de-code). |
