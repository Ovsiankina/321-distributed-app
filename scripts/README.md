# Architecture lint

`python scripts/check_architecture.py [--root DIR] [--rule NAME]` prints `RULE path:line message`
per violation and exits 1 on any. Standard library only. Tests: `python -m pytest -q scripts/tests`.

- `R1-client`: SPA sources request no absolute (`http(s)`, `ws(s)`) or protocol-relative (`//host`) URL (a plain link is allowed), name no service host and no port 8000-8003, and call only `/api/v2/`; the Vite proxy targets the Gateway (8000); `frontend/nginx.conf` proxies only to the Gateway.
- `R1-ingress` (`k8s/` and `deploy/`): only Traefik is a LoadBalancer; no NodePort, `hostNetwork` or `hostPort` (Traefik's `hostPort` in the kind overlay is the one exception); Ingress backends, `defaultBackend` and kustomize patches included, are `gateway` or `spa` only, and `/api` goes to `gateway`.
- `R2-no-http`: outside the Gateway, no import of `http.client`, `urllib` (except `urllib.parse`), `httpx`, `requests` or `aiohttp`, no raw TCP (`open_connection`, `create_connection`, `socket.socket()` under any import form, `connect_tcp`, `open_tcp_stream`), and no URL or port naming another service. `socket.gethostname()` stays allowed.
- `R4-one-owner`: DB hosts (`auth-db`, `catalog-db`) are used only by their own service; each PVC claim, `*_DATABASE_URL` and DB secret key belongs to one workload (not one file); compose volumes match on their resolved name (`name:` or `<service>_<key>`); service code names only its own `<SVC>_DATABASE_URL` and its own DB host. A NetworkPolicy is not a consumer.
- `R5-no-video-on-bus`: no payload key that carries a video (`file`, `*mp4*`, `video*bytes|data|content`, any `*base64*`/`*b64*` key except `thumbnail_*`; best effort, keys only).
- `R6-v2-in-gateway`: no `/api/v2` route outside `services/gateway` (router prefix + path resolved, module-level string constants, annotated or concatenated, included; outside the Gateway no `include_router(prefix="/api...")` and no `/v2...` prefix); the Gateway serves nothing outside `/api/v2`, `/health`, `/metrics` and the `/api/{path}` 404 fallback.
- `R7-identity`: outside the Gateway, nobody reads the Authorization header (except Auth's `routers/auth.py` login/me flow); the Gateway never copies `request.headers` wholesale, and no header list literal in the Gateway holds `x-user-*` or `x-channel-id`.
- `R8-no-shared-code`: no cross-service import, `sys.path` hack, copied top-level package, or package outside `services/`, `frontend/` and `scripts/`; no local-path, editable or URL (`-e`, `../`, `file:`, `git+`, `http(s)://`) line in a service's requirements.
- `R9-dockerfile`: every service with an `app/` and the frontend has a `Dockerfile`.
- `NO-NEW-SERVICE`: `services/*` and the k8s workloads (Deployment, StatefulSet, ...) equal an allowlist (`SERVICE_DIRS`, `WORKLOADS`), and each workload runs only its allowlisted containers, kustomize patches included; extend it in the same PR as the architecture doc.
- `CONTRACT-openapi`: `/api/v2` paths and methods match the Gateway routes; every operation with `security` in the spec has a handler that calls `require_jwt` or passes `needs_jwt=True` to a helper whose body calls `require_jwt`; `security: []` means public.
- `PO-no-dropped-tech` (also `deploy/`): no Redis (and Valkey), Logstash, Elasticsearch, Kibana, Grafana, Cloudflare or `stream321.logs` (imports and requirements match on substring, so `aioredis` counts); no Gateway cache (`lru_cache`, `functools.cache`, `cachetools`, a `cache*` variable other than `cache_control`, a module-level dict or `defaultdict` with a cache-like name filled from a function).
- `BUS-contract`: every `video.*` string literal (only past-tense names such as `video.deleted`; `video.mp4` or `video.part` are not event types) is one of the four contract keys; the exchange is `stream321.events`; queue names start with their own service prefix (`auth.`, `catalog.`, `media.`); `declare_queue` and `declare_exchange` pass `durable=True`. Consumers never pass `no_ack=True`. Only literals are checked, not types built at run time.

Known limits: dataflow is not followed (a header copied in code, a constant imported from another module, a cache on an object attribute or `app.state`, a `require_jwt` whose 401 is swallowed, an absolute URL built by concatenation). Flow-style YAML lists and JSON6902 patch files are only partly read. The Gateway unit tests, run by `unit-gateway.yml`, cover the identity and JWT cases.

Not checked: R3 (covered in practice by R2 + `BUS-contract`; no meaningful static test).

`tests/test_mutations.py` applies 63 violations, one at a time, to a temp copy of the real repo and asserts the
lint reports each by its own rule (skipped when the repo root is not found). Run standalone with
`python scripts/tests/test_mutations.py`.
