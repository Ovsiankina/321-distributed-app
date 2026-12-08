# Architecture lint

`python scripts/check_architecture.py [--root DIR] [--rule NAME]` prints `RULE path:line message`
per violation and exits 1 on any. Standard library only. Tests: `python -m pytest -q scripts/tests`.

- `R1-client`: SPA calls only `/api/v2/`; the Vite proxy targets the Gateway (8000).
- `R1-ingress`: only Traefik is a LoadBalancer, no NodePort, `/api` goes to `gateway`.
- `R2-no-http`: only the gateway imports an HTTP client or names another service's URL/port.
- `R4-one-owner`: each PVC, `*_DATABASE_URL` and DB secret key has one owner; no shared external volume.
- `R6-v2-in-gateway`: no `/api/v2` route declared outside `services/gateway`.
- `R8-no-shared-code`: no cross-service import, `sys.path` hack or copied top-level package.
- `CONTRACT-openapi`: `/api/v2` paths and methods match `services/gateway/app/routers/*.py`.
- `PO-no-dropped-tech`: no Redis, Logstash, Elasticsearch, Kibana, Grafana or Cloudflare.
- `BUS-contract`: only the four `video.*` routing keys and the `stream321.events` exchange (string literals).
