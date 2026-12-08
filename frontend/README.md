# Frontend 321-distributed-app

Interface React 19 + TypeScript, construite avec Vite. Toutes les routes appelées
suivent le contrat de la Gateway ([`docs/api/gateway.openapi.yaml`](../docs/api/gateway.openapi.yaml)).

## Lancer en local

Démarrer d'abord la Gateway (port 8000, voir `services/gateway`) et les services
qu'elle route, puis :

```sh
npm install
npm run dev
```

Le serveur de dev Vite redirige `/api` vers la Gateway sur `http://127.0.0.1:8000`
(voir `vite.config.ts`). L'application n'appelle que `/api/v2/*`. La page d'upload
(`/upload`) n'apparaît dans la barre du haut que pour un compte créateur.

## Scripts

| Commande        | Rôle                                   |
| --------------- | -------------------------------------- |
| `npm run dev`   | serveur de développement               |
| `npm test`      | tests unitaires (vitest) de `src/lib/` |
| `npm run e2e`   | tests de bout en bout (Playwright)     |
| `npm run lint`  | analyse oxlint                         |
| `npm run build` | vérification TypeScript + build        |

## Tests e2e en réseau dégradé

`e2e/degraded-network.spec.ts` pilote Chromium avec Playwright et limite le réseau par
les devtools (CDP, `Network.emulateNetworkConditions`) : lecture et déplacement dans la
vidéo sur un lien lent (250 Ko/s, 300 ms de latence), reprise après une coupure
(les requêtes de segments sont refusées, l'émulation `offline` de Chromium ne coupant pas les
chargements de hls.js), et changement de qualité (360p puis 720p) sans perdre la position ni la lecture, la
rendition étant lue dans les requêtes de segments. La vidéo vient de `GET /api/v2/catalog/videos` :
la plus longue qui propose 360p et 720p (au moins 60 s, sinon les tests sont ignorés).

Il faut une pile complète qui sert la SPA et `/api/v2`, par exemple le cluster kind de
[`k8s/README.md`](../k8s/README.md) avec son jeu de démonstration (`http://127.0.0.1`).

```sh
npx playwright install chromium        # une fois
npm run e2e                            # E2E_BASE_URL=http://127.0.0.1 par défaut
E2E_BASE_URL=http://127.0.0.1:5173 npm run e2e   # autre adresse
```

## Structure

- `src/components/` : composants réutilisables, chacun avec son CSS.
- `src/pages/` : une page par route.
- `src/auth/` : contexte de session (JWT stocké dans `localStorage`).
- `src/lib/` : logique pure et client de l'API, testée avec vitest.
