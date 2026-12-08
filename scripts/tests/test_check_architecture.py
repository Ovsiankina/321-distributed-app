import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import check_architecture as ca  # noqa: E402


def fake(tmp_path, files):
    for rel, text in files.items():
        p = tmp_path / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
    return tmp_path


def check(tmp_path, rule, files):
    return [v for v in ca.run(fake(tmp_path, files), rule) if v[0] == rule]


def bad_and_good(tmp_path, rule, bad, good):
    assert check(tmp_path / "bad", rule, bad), "violation not detected"
    assert check(tmp_path / "good", rule, good) == [], "clean repo flagged"


VITE_OK = "export default { server: { proxy: { '/api': 'http://127.0.0.1:8000' } } }"


def test_r1_client_source(tmp_path):
    bad_and_good(
        tmp_path, "R1-client",
        {"frontend/src/a.test.ts": "fetch('/api/catalog/videos')", "frontend/vite.config.ts": VITE_OK},
        {"frontend/src/a.ts": "fetch('/api/v2/catalog/videos')", "frontend/vite.config.ts": VITE_OK},
    )


def test_r1_client_base_constant(tmp_path):
    bad_and_good(
        tmp_path, "R1-client",
        {"frontend/src/a.ts": "const API_BASE = '/api/v2beta'", "frontend/vite.config.ts": VITE_OK},
        {"frontend/src/a.ts": "const API_BASE = '/api/v2'", "frontend/vite.config.ts": VITE_OK},
    )


def test_r1_client_vite_proxy(tmp_path):
    bad = "export default { server: { proxy: { '/api': 'http://127.0.0.1:8002' } } }"
    bad_and_good(
        tmp_path, "R1-client",
        {"frontend/vite.config.ts": bad},
        {"frontend/vite.config.ts": VITE_OK},
    )


SVC = "apiVersion: v1\nkind: Service\nmetadata:\n  name: {n}\nspec:\n  type: {t}\n"
INGRESS = """kind: Ingress
metadata:
  name: x
spec:
  rules:
    - http:
        paths:
          - path: /api
            backend:
              service:
                name: {svc}
          - path: /
            backend:
              service:
                name: spa
"""


def test_r1_client_stripper_and_new_url(tmp_path):
    bad = "const trim = (s: string) => s.replace(/\\/*$/, '')\nexport const v1 = () => fetch(trim('/api/catalog/videos'))\n"
    parse_only = "export const startAt = (href: string) => Number(new URL(href, 'https://placeholder.invalid').searchParams.get('t') ?? 0)\n"
    jsx = "export const Hint = () => (\n  <p>Aujourd'hui, rien. {/* en dev : http://localhost:5173 */}</p>\n)\n"
    bad_and_good(tmp_path, "R1-client", {"frontend/src/a.ts": bad, "frontend/vite.config.ts": VITE_OK},
                 {"frontend/src/a.ts": parse_only, "frontend/src/H.tsx": jsx, "frontend/vite.config.ts": VITE_OK})


def test_r1_ingress_loadbalancer_and_nodeport(tmp_path):
    good = {
        "k8s/traefik.yaml": SVC.format(n="traefik", t="LoadBalancer") + "---\n" + SVC.format(n="gateway", t="ClusterIP"),
        "k8s/ingress.yaml": INGRESS.format(svc="gateway"),
    }
    bad_and_good(tmp_path, "R1-ingress", {"k8s/s.yaml": SVC.format(n="gateway", t="LoadBalancer")}, good)
    assert check(tmp_path / "np", "R1-ingress", {"k8s/s.yaml": SVC.format(n="auth", t="NodePort")})


def test_r1_ingress_api_goes_to_gateway(tmp_path):
    bad_and_good(
        tmp_path, "R1-ingress",
        {"k8s/i.yaml": INGRESS.format(svc="catalog")},
        {"k8s/i.yaml": INGRESS.format(svc="gateway")},
    )


def test_r2_http_client_import(tmp_path):
    bad_and_good(
        tmp_path, "R2-no-http",
        {"services/catalog/app/x.py": "import httpx\n"},
        {"services/catalog/app/x.py": "import json\n", "services/gateway/app/p.py": "import httpx\n",
         "services/catalog/tests/test_x.py": "import requests\n"},
    )


def test_r2_urllib_request_import(tmp_path):
    assert check(tmp_path, "R2-no-http", {"services/auth/app/x.py": "from urllib import request\n"})


def test_r2_url_naming_another_service(tmp_path):
    bad_and_good(
        tmp_path, "R2-no-http",
        {"services/auth/app/config.py": 'URL = "http://catalog:8002"\n'},
        {"services/auth/app/config.py": 'URL = "http://127.0.0.1:8001"\nAMQP = "amqp://rabbitmq"\n',
         "services/gateway/app/config.py": 'URL = "http://127.0.0.1:8002"\n'},
    )
    assert check(tmp_path / "port", "R2-no-http", {"services/auth/docker-compose.yml": "E: http://host.docker.internal:8002/x\n"})


def test_r2_raw_tcp_and_socket_gethostname(tmp_path):
    bad_and_good(
        tmp_path, "R2-no-http",
        {"services/upload/app/p.py": "import asyncio\n\n\nasync def t():\n    return await asyncio.open_connection('catalog', 8002)\n"},
        {"services/auth/app/pod.py": "import socket\n\nPOD = socket.gethostname()\n",
         "services/auth/app/bus.py": "import aio_pika\n\n\nasync def b():\n    return await aio_pika.connect_robust('amqp://x')\n"},
    )


PVC = "      volumes:\n        - persistentVolumeClaim:\n            claimName: {c}\n"


def test_r4_pvc_single_owner(tmp_path):
    bad_and_good(
        tmp_path, "R4-one-owner",
        {"k8s/apps/media.yaml": PVC.format(c="vid"), "k8s/apps/catalog.yaml": PVC.format(c="vid")},
        {"k8s/apps/media.yaml": PVC.format(c="vid"), "k8s/apps/catalog.yaml": PVC.format(c="cat")},
    )


def test_r4_db_keys_single_owner(tmp_path):
    env = "- name: {k}\n  valueFrom:\n    secretKeyRef:\n      key: {s}\n"
    bad = {
        "k8s/apps/auth.yaml": env.format(k="AUTH_DATABASE_URL", s="AUTH_DB_PASSWORD"),
        "k8s/apps/catalog.yaml": env.format(k="AUTH_DATABASE_URL", s="CATALOG_DB_PASSWORD"),
    }
    good = {
        "k8s/apps/auth.yaml": env.format(k="AUTH_DATABASE_URL", s="AUTH_DB_PASSWORD"),
        "k8s/data/auth-db.yaml": env.format(k="X", s="AUTH_DB_PASSWORD"),  # same owner
        "k8s/apps/catalog.yaml": env.format(k="CATALOG_DATABASE_URL", s="CATALOG_DB_PASSWORD"),
    }
    bad_and_good(tmp_path, "R4-one-owner", bad, good)
    assert check(tmp_path / "key", "R4-one-owner", {
        "k8s/apps/auth.yaml": env.format(k="A", s="SHARED_DB_PASSWORD"),
        "k8s/apps/catalog.yaml": env.format(k="B", s="SHARED_DB_PASSWORD"),
    })


def test_r4_external_volume_shared_between_composes(tmp_path):
    vol = "volumes:\n  media:\n    external: true\n    name: {n}\n"
    bad_and_good(
        tmp_path, "R4-one-owner",
        {"services/upload/docker-compose.yml": vol.format(n="m"), "services/catalog/docker-compose.yml": vol.format(n="m")},
        {"services/upload/docker-compose.yml": vol.format(n="m"), "services/catalog/docker-compose.yml": vol.format(n="c")},
    )


def test_r6_v2_route_outside_gateway(tmp_path):
    bad_and_good(
        tmp_path, "R6-v2-in-gateway",
        {"services/catalog/app/main.py": 'r = APIRouter(prefix="/api/v2")\n'},
        {"services/catalog/app/main.py": 'r = APIRouter(prefix="/api/catalog")\n"""see /api/v2/x"""\n',
         "services/gateway/app/routers/v2.py": 'r = APIRouter(prefix="/api/v2")\n'},
    )


def test_r8_cross_service_import(tmp_path):
    bad_and_good(
        tmp_path, "R8-no-shared-code",
        {"services/auth/app/x.py": "from services.catalog.app import db\n"},
        {"services/auth/app/x.py": "from . import db\nfrom app import db\n"},
    )
    assert check(tmp_path / "bare", "R8-no-shared-code", {"services/auth/app/x.py": "import catalog.app\n"})


def test_r8_sys_path_hack(tmp_path):
    assert check(tmp_path, "R8-no-shared-code", {"services/auth/app/x.py": "sys.path.append('../catalog')\n"})


def test_r8_copied_top_level_package(tmp_path):
    bad_and_good(
        tmp_path, "R8-no-shared-code",
        {"services/auth/common/__init__.py": "", "services/catalog/common/__init__.py": ""},
        {"services/auth/app/__init__.py": "", "services/catalog/app/__init__.py": "",
         "services/auth/app/messaging.py": "x = 1\n", "services/catalog/app/messaging.py": "x = 1\n"},
    )


SPEC = """paths:
  /api/v2/auth/me:
    get:
      x: 1
  /api/v2/videos/{video_id}:
    delete:
      x: 1
"""
ROUTES = """router = APIRouter(prefix="/api/v2")

@router.get("/auth/me")
async def a(): ...

@router.delete("/videos/{id}")
async def b(): ...
"""


def test_contract_spec_path_without_route(tmp_path):
    bad_and_good(
        tmp_path, "CONTRACT-openapi",
        {"docs/api/gateway.openapi.yaml": SPEC, "services/gateway/app/routers/v2.py": ROUTES.split("@router.delete")[0]},
        {"docs/api/gateway.openapi.yaml": SPEC, "services/gateway/app/routers/v2.py": ROUTES},
    )


def test_contract_route_not_in_spec(tmp_path):
    extra = ROUTES + '\n@router.post("/secret")\nasync def c(): ...\n'
    assert check(tmp_path, "CONTRACT-openapi", {"docs/api/gateway.openapi.yaml": SPEC, "services/gateway/app/routers/v2.py": extra})


def test_contract_empty_security_is_public(tmp_path):
    spec = "paths:\n  /api/v2/auth/login:\n    post:\n      security: []\n"
    py = 'router = APIRouter(prefix="/api/v2")\n\n@router.post("/auth/login")\nasync def a(): ...\n'
    files = {"docs/api/gateway.openapi.yaml": spec, "services/gateway/app/routers/v2.py": py}
    assert check(tmp_path, "CONTRACT-openapi", files) == []
    assert check(tmp_path / "bad", "CONTRACT-openapi", {**files, "docs/api/gateway.openapi.yaml": spec.replace("[]", "\n        - bearer: []")})


def test_contract_helper_must_call_require_jwt(tmp_path):
    spec = "paths:\n  /api/v2/auth/me:\n    get:\n      security:\n        - bearer: []\n"
    py = ('router = APIRouter(prefix="/api/v2")\n\nasync def _fwd(*, needs_jwt):\n    {body}\n\n'
          '@router.get("/auth/me")\nasync def a():\n    return await _fwd(needs_jwt=True)\n')
    files = {"docs/api/gateway.openapi.yaml": spec}
    bad_and_good(tmp_path, "CONTRACT-openapi",
                 {**files, "services/gateway/app/routers/v2.py": py.format(body="identity = None")},
                 {**files, "services/gateway/app/routers/v2.py": py.format(body="identity = require_jwt(r) if needs_jwt else None")})


def test_contract_catch_all_proxy_covers_spec(tmp_path):
    spec = "paths:\n  /api/v2/catalog/videos:\n    get:\n      x: 1\n"
    py = 'router = APIRouter(prefix="/api/v2")\n\n@router.api_route("/catalog/{path:path}", methods=["GET", "HEAD"])\nasync def c(): ...\n'
    assert check(tmp_path, "CONTRACT-openapi", {"docs/api/gateway.openapi.yaml": spec, "services/gateway/app/routers/v2.py": py}) == []


@pytest.mark.parametrize("name,line", [
    ("requirements.txt", "redis==5\n"),
    ("package.json", '{"dependencies": {"ioredis": "1", "grafana": "1"}}\n'),
    ("Dockerfile", "RUN pip install elasticsearch\n"),
    ("docker-compose.yml", "image: kibana:8\n"),
    ("k8s/a.yaml", "image: logstash\n"),
])
def test_po_dropped_tech_in_files(tmp_path, name, line):
    bad_and_good(
        tmp_path, "PO-no-dropped-tech",
        {name: line},
        {name: '{"name": "x"}\n' if name.endswith("json") else "# no redis here, grafana neither\nfastapi\n",
         "docs/x.md": "redis cloudflare\n",
         "scripts/check.py": "redis\n"},
    )


def test_po_dropped_tech_import(tmp_path):
    bad_and_good(
        tmp_path, "PO-no-dropped-tech",
        {"services/auth/app/x.py": "import redis\n"},
        {"services/auth/app/x.py": "import json\n"},
    )


BUS = """async def f(ch, exchange, queue):
    ex = await ch.declare_exchange("{ex}", 1, durable=True)
    await queue.bind(ex, routing_key="{key}")
    await ex.publish(m, routing_key="{key}")
"""


def test_bus_routing_key(tmp_path):
    bad_and_good(
        tmp_path, "BUS-contract",
        {"services/catalog/app/b.py": BUS.format(ex="stream321.events", key="video.deleted")},
        {"services/catalog/app/b.py": BUS.format(ex="stream321.events", key="video.published")},
    )


def test_bus_exchange(tmp_path):
    bad_and_good(
        tmp_path, "BUS-contract",
        {"services/catalog/app/b.py": BUS.format(ex="stream321.logs", key="video.removed")},
        {"services/catalog/app/b.py": BUS.format(ex="stream321.events", key="video.removed")},
    )


def test_cli_exit_codes_and_output(tmp_path):
    fake(tmp_path, {"services/auth/app/x.py": "import httpx\n"})
    script = Path(ca.__file__)
    r = subprocess.run([sys.executable, str(script), "--root", str(tmp_path), "--rule", "R2-no-http"],
                       capture_output=True, text=True)
    assert r.returncode == 1
    assert r.stdout.startswith("R2-no-http services/auth/app/x.py:1 ")
    r = subprocess.run([sys.executable, str(script), "--root", str(tmp_path), "--rule", "BUS-contract"],
                       capture_output=True, text=True)
    assert (r.returncode, r.stdout) == (0, "")


# --- hardened checks: each has a violating fake repo and a clean one ---


def test_r1_host_exposure(tmp_path):
    dep = "kind: Deployment\nmetadata:\n  name: {n}\nspec:\n  ports:\n    - containerPort: 80\n      hostPort: 80\n"
    bad_and_good(
        tmp_path, "R1-ingress",
        {"k8s/c.yaml": dep.format(n="catalog")},
        {"k8s/t.yaml": dep.format(n="traefik"), "k8s/kind-config.yaml": "kind: Cluster\nnodes:\n  - hostPort: 80\n"},
    )
    assert check(tmp_path / "net", "R1-ingress", {"k8s/c.yaml": "kind: Deployment\nmetadata:\n  name: c\nspec:\n  hostNetwork: true\n"})
    patch = "patches:\n  - target:\n      kind: Service\n      name: catalog\n    patch: |-\n      - value: NodePort\n"
    assert check(tmp_path / "np", "R1-ingress", {"deploy/kind/kustomization.yaml": patch})


def test_r1_ingress_backend_allowlist(tmp_path):
    ing = INGRESS.replace("          - path: /\n", "          - path: /stream\n            backend:\n              service:\n                name: media\n          - path: /\n")
    bad_and_good(
        tmp_path, "R1-ingress",
        {"deploy/kind/i.yaml": ing.format(svc="gateway")},
        {"deploy/kind/i.yaml": INGRESS.format(svc="gateway")},
    )


def test_r1_client_absolute_url_and_port(tmp_path):
    ok = {"frontend/vite.config.ts": VITE_OK, "frontend/src/assets/logo.svg": '<svg xmlns="http://www.w3.org/2000/svg"/>'}
    for i, bad in enumerate(["fetch('http://localhost:8002/health')", "fetch('https://cdn.example/x.js')", "const p = ':8003'"]):
        assert check(tmp_path / f"b{i}", "R1-client", {**ok, "frontend/src/a.ts": bad}), bad
    assert check(tmp_path / "good", "R1-client", {**ok, "frontend/src/a.ts": "fetch('/api/v2/catalog/videos')"}) == []


def test_r1_client_external_link_is_not_flagged(tmp_path):
    ok = {"frontend/vite.config.ts": VITE_OK}
    bad = {**ok, "frontend/src/a.ts": "fetch('//media.stream321.local/api/stream/1')"}
    assert check(tmp_path / "bad", "R1-client", bad)
    good = {**ok, "frontend/src/a.ts": "export const REPO_URL = 'https://example.org/stream321'\n// see //media note\n"}
    assert check(tmp_path / "good", "R1-client", good) == []


def test_r1_client_link_href_and_comment_are_not_flagged(tmp_path):
    ok = {"frontend/vite.config.ts": VITE_OK}
    clean = '<a href="https://github.com/x"><img src="/github.svg"/></a>\n// docs: https://example.org/API/fetch\n'
    assert check(tmp_path / "good", "R1-client", {**ok, "frontend/src/a.tsx": clean}) == []
    for i, bad in enumerate(['<img src="https://cdn.example.org/x" />', "const ORIGIN = 'https://stream.example.org'\nfetch(`${ORIGIN}/api/v2/x`)"]):
        assert check(tmp_path / f"b{i}", "R1-client", {**ok, "frontend/src/a.tsx": bad}), bad


def test_r1_client_module_specifier_and_test_files_are_not_flagged(tmp_path):
    ok = {"frontend/vite.config.ts": VITE_OK}
    clean = {
        "frontend/src/api/videos.ts": "export const list = () => fetch('/api/v2/catalog/videos')\n",
        "frontend/src/pages/x.ts": "import { list } from '../api/videos'\nexport const y = list\n",
        "frontend/src/lib/note.ts": "export const CREDITS = ['https://github.com/video-dev/hls.js', 'https://github.com/vitejs/vite/blob/main/config.ts']\n",
        "frontend/src/lib/url.test.ts": "new URL('/api/v2/catalog/videos', 'http://localhost')\n",
    }
    assert check(tmp_path / "good", "R1-client", {**ok, **clean}) == []
    for i, bad in enumerate(["fetch('/api/catalog/videos')", "fetch('http://localhost/api/v2/x')"]):
        assert check(tmp_path / f"b{i}", "R1-client", {**ok, "frontend/src/a.ts": bad}), bad
    assert check(tmp_path / "bt", "R1-client", {**ok, "frontend/src/a.test.ts": "fetch('/api/catalog/videos')"})


def test_r1_client_legit_origins_and_module_specifiers(tmp_path):
    ok = {"frontend/vite.config.ts": VITE_OK}
    legit = [
        "export const Footer = () => <a href=\"https://github.com/x\"><img src=\"/github.svg\" alt=\"\" /></a>\n",
        "// see https://developer.mozilla.org/en-US/docs/Web/API/fetch\nexport const x = 1\n",
        "export const live = () => new WebSocket(`${location.protocol === 'https:' ? 'wss:' : 'ws:'}//${location.host}/api/v2/live`)\n",
        "export const live = () => new WebSocket(`wss://${location.host}/api/v2/live`)\n",
        "export const u = (p: string) => fetch(`${location.origin}/api/v2/${p}`)\n",
        "export const u = (p: string) => fetch(location.protocol + '//' + location.host + '/api/v2/' + p)\n",
        "import '../api/videos'\nexport * from '../api/videos'\nexport const l = () => import('../api/videos')\n",
        "import {\n  get,\n} from '../api/videos'\nexport const z = [get]\n",
        "export const shareLink = (id: string) => `${window.location.protocol}//${window.location.host}/watch/${id}`\n",
        "// en dev, Vite sert http://localhost:5173 et relaie vers la Gateway\n/* ancien: http://localhost:8000\n   http://localhost:8002 */\nexport const x = 1\n",
        "export const p = (s: string) => s.replace('//', '/')\nexport const u = 'see https://example.org/a' // http://localhost:8002\n",
    ]
    for i, text in enumerate(legit):
        assert check(tmp_path / f"g{i}", "R1-client", {**ok, "frontend/src/a.ts": text}) == [], text
    test = "import { vi } from 'vitest'\nvi.mock('../api/videos')\nvi.stubGlobal('location', new URL('http://localhost/'))\n"
    assert check(tmp_path / "t", "R1-client", {**ok, "frontend/src/test/setup.test.ts": test}) == []
    css = "@import url('https://fonts.googleapis.com/css2?family=Inter&display=swap');\n"
    assert check(tmp_path / "css", "R1-client", {**ok, "frontend/src/index.css": css}) == []


def test_r1_client_origin_in_property_or_new_url(tmp_path):
    ok = {"frontend/vite.config.ts": VITE_OK}
    bad = [
        "const cfg = { origin: 'https://stream.example.org' }\nexport const d = (id: string) => fetch(`${cfg.origin}/api/v2/stream/${id}`)\n",
        "export const d = (id: string) => {\n  const u = new URL(`/api/v2/stream/${id}`, 'https://stream.example.org')\n  return fetch(u)\n}\n",
        "/* c */ const ORIGIN = 'https://stream.example.org' // x\nexport const d = () => fetch(ORIGIN + '/api/v2/x')\n",
    ]
    for i, text in enumerate(bad):
        assert check(tmp_path / f"b{i}", "R1-client", {**ok, "frontend/src/a.ts": text}), text


def test_r1_client_nginx_proxy_pass(tmp_path):
    conf = "server {{\n  location /x/ {{ proxy_pass {t}; }}\n}}\n"
    bad_and_good(
        tmp_path, "R1-client",
        {"frontend/nginx.conf": conf.format(t="http://catalog:8002")},
        {"frontend/nginx.conf": conf.format(t="http://gateway:8000") + "# proxy_pass http://catalog;\n"},
    )


@pytest.mark.parametrize("code", [
    "import http.client\n", "from http import client\n", "import urllib\n", "import urllib.request\n",
    "import socket\nsocket.socket()\n", "import httpx\n", "import requests\n", "import aiohttp\n",
    "import urllib3\n", "import importlib\nimportlib.import_module('httpx')\n", "__import__('requests')\n",
])
def test_r2_forbidden_imports(tmp_path, code):
    bad_and_good(
        tmp_path, "R2-no-http",
        {"services/upload/app/x.py": code},
        {"services/upload/app/x.py": "import http\nimport json\nfrom urllib.parse import quote\n", "services/gateway/app/g.py": code,
         "services/upload/tests/test_x.py": code},
    )


def test_r4_db_host_belongs_to_its_service(tmp_path):
    cat = "kind: Deployment\nmetadata:\n  name: catalog\nspec:\n  env:\n    - value: mariadb://{h}:3306/x\n"
    bad_and_good(
        tmp_path, "R4-one-owner",
        {"k8s/apps/catalog.yaml": cat.format(h="auth-db")},
        {"k8s/apps/catalog.yaml": cat.format(h="catalog-db")},
    )


def test_r4_compose_other_service_dir_and_dsn(tmp_path):
    comp = "services/auth/docker-compose.yml"
    for i, bad in enumerate(["    volumes:\n      - ../upload/data:/v:ro\n", "    environment:\n      DSN: mariadb://catalog:x@host.docker.internal:3306/catalog\n"]):
        assert check(tmp_path / f"bad{i}", "R4-one-owner", {comp: bad})
    ok = "    volumes:\n      - ./data:/v\n      - ../auth/data:/w\n    environment:\n      DSN: mariadb://auth@auth-db:3306/auth\n"
    assert check(tmp_path / "ok", "R4-one-owner", {comp: ok}) == []


def test_r4_network_policy_is_not_a_consumer(tmp_path):
    db = "kind: {k}\nmetadata:\n  name: {n}\nspec:\n  env:\n    - name: AUTH_DATABASE_URL\n"
    bad_and_good(
        tmp_path, "R4-one-owner",
        {"k8s/apps/auth.yaml": db.format(k="Deployment", n="auth"), "k8s/data/auth-db-netpol.yaml": db.format(k="Deployment", n="db-only-from-auth")},
        {"k8s/apps/auth.yaml": db.format(k="Deployment", n="auth"), "k8s/data/auth-db-netpol.yaml": db.format(k="NetworkPolicy", n="db-only-from-auth")},
    )


def test_r4_code_reads_another_services_database_url(tmp_path):
    src = "import os\nurl = os.environ['{v}']\n"
    bad_and_good(
        tmp_path, "R4-one-owner",
        {"services/catalog/app/r.py": src.format(v="AUTH_DATABASE_URL")},
        {"services/catalog/app/r.py": src.format(v="CATALOG_DATABASE_URL"),
         "services/upload/app/r.py": src.format(v="MEDIA_DATABASE_URL")},
    )


def test_r4_pvc_second_workload_in_one_file(tmp_path):
    wl = "---\nkind: Deployment\nmetadata:\n  name: {n}\nspec:\n  volumes:\n    - persistentVolumeClaim:\n        claimName: media-videos\n"
    bad_and_good(
        tmp_path, "R4-one-owner",
        {"k8s/apps/media.yaml": wl.format(n="media") + wl.format(n="thumbnailer")},
        {"k8s/apps/media.yaml": wl.format(n="media") + wl.format(n="media")},
    )


def test_r4_compose_volume_matches_on_resolved_name(tmp_path):
    vol = "volumes:\n  {k}:\n    name: {n}\n"
    bad_and_good(
        tmp_path, "R4-one-owner",
        {"services/upload/docker-compose.yml": vol.format(k="a", n="shared"), "services/catalog/docker-compose.yml": vol.format(k="b", n="shared")},
        {"services/upload/docker-compose.yml": "volumes:\n  data:\n", "services/catalog/docker-compose.yml": "volumes:\n  data:\n"},
    )
    assert check(tmp_path / "prefixed", "R4-one-owner", {
        "services/upload/docker-compose.yml": "volumes:\n  media:\n",
        "services/catalog/docker-compose.yml": "volumes:\n  media:\n    name: upload_media\n"})


def test_r6_gateway_routes_stay_under_v2(tmp_path):
    gw = 'router = APIRouter(prefix="/api/v2")\n\n@router.get("/x")\ndef a(): ...\n\n@router.get("/health")\ndef h(): ...\n'
    v1 = 'r2 = APIRouter()\n\n@r2.get("/api/catalog/videos")\ndef old(): ...\n'
    ok = '\n@router.api_route("/api/{path:path}", methods=["GET"])\ndef fb(path): ...\n'
    bad_and_good(
        tmp_path, "R6-v2-in-gateway",
        {"services/gateway/app/routers/f.py": gw + v1},
        {"services/gateway/app/routers/f.py": gw + ok},
    )


def test_r6_split_prefix_outside_gateway(tmp_path):
    bad_and_good(
        tmp_path, "R6-v2-in-gateway",
        {"services/catalog/app/r.py": 'v2 = APIRouter(prefix="/api")\n\n@v2.get("/v2/x")\ndef f(): ...\n'},
        {"services/catalog/app/r.py": 'r = APIRouter(prefix="/api")\n\n@r.get("/catalog/x")\ndef f(): ...\n'},
    )


def test_r6_prefix_under_api_is_not_v2(tmp_path):
    mount = lambda pre: {"services/catalog/app/r.py": f'r = APIRouter(prefix="{pre}")\n\n@r.get("/x")\ndef f(): ...\n',
                         "services/catalog/app/main.py": "from .r import r\napp.include_router(r, prefix=\"/api\")\n"}
    bad_and_good(tmp_path, "R6-v2-in-gateway", mount("/v2"), mount("/catalog"))
    assert check(tmp_path / "v2", "R6-v2-in-gateway", {"services/catalog/app/main.py": 'app.include_router(r, prefix="/api/v2")\n'})


def test_contract_secured_operation_needs_jwt(tmp_path):
    spec = "paths:\n  /api/v2/auth/me:\n    get:\n      security:\n        - bearer: []\n"
    py = 'router = APIRouter(prefix="/api/v2")\n\n@router.get("/auth/me")\nasync def me(request):\n    {body}\n'
    bad = {"docs/api/gateway.openapi.yaml": spec, "services/gateway/app/routers/v2.py": py.format(body='return await fwd("me", needs_jwt=False)')}
    helper = "def fwd(name, needs_jwt=False):\n    return require_jwt() if needs_jwt else None\n"  # a helper outside routers/ is looked up
    good = {"docs/api/gateway.openapi.yaml": spec, "services/gateway/app/proxy.py": helper, "services/gateway/app/routers/v2.py": py.format(body='return await fwd("me", needs_jwt=True)')}
    bad_and_good(tmp_path, "CONTRACT-openapi", bad, good)
    assert check(tmp_path / "unknown", "CONTRACT-openapi", {k: v for k, v in good.items() if "proxy" not in k}), "unknown helper must not count as checking"
    assert check(tmp_path / "direct", "CONTRACT-openapi", {**good, "services/gateway/app/routers/v2.py": py.format(body="require_jwt(request)")}) == []


def test_contract_depends_require_jwt_and_mounted_prefix(tmp_path):
    spec = "paths:\n  /api/v2/auth/me:\n    get:\n      security:\n        - bearer: []\n"
    py = ('router = APIRouter()\n\n@router.get("/auth/me"{dep})\nasync def me(request, identity: dict = {default}):\n    return 1\n')
    main = 'app.include_router(v2.router, prefix="/api/v2")\n'
    f = lambda **kw: {"docs/api/gateway.openapi.yaml": spec, "services/gateway/app/main.py": main,
                      "services/gateway/app/routers/v2.py": py.format(**kw)}
    bad_and_good(tmp_path, "CONTRACT-openapi", f(dep="", default="None"), f(dep="", default="Depends(require_jwt)"))
    assert check(tmp_path / "dep", "CONTRACT-openapi", f(dep=", dependencies=[Depends(require_jwt)]", default="None")) == []


R6_LEGIT = {
    "constant mount": {"services/catalog/app/routers/c.py": 'router = APIRouter(prefix="/catalog")\n\n@router.get("/x")\ndef f(): ...\n',
                       "services/catalog/app/main.py": 'from .routers import c\nAPI = "/api"\napp.include_router(c.router, prefix=API)\n'},
    "versioned internal router": {"services/catalog/app/c.py": 'v = APIRouter(prefix="/api/catalog/v2")\n\n@v.get("/ping")\ndef f(): ...\n'},
    "gateway /v2 router under /api": {"services/gateway/app/routers/v2.py": 'router = APIRouter(prefix="/v2")\n\n@router.get("/x")\ndef f(): ...\n',
                                      "services/gateway/app/main.py": 'from .routers import v2\napp.include_router(v2.router, prefix="/api")\n'},
    "default header value /api/v2": {"services/catalog/app/c.py": 'def f(request):\n    return request.headers.get("x-forwarded-prefix", "/api/v2")\n'},
    "public /api/v2 link in a call": {"services/catalog/app/links.py": 'def links(i):\n    return dict(stream_url=f"/api/v2/stream/{i}")\n'},
}


@pytest.mark.parametrize("files", R6_LEGIT.values(), ids=R6_LEGIT)
def test_r6_legit_mounts_are_not_flagged(tmp_path, files):
    assert check(tmp_path, "R6-v2-in-gateway", files) == []


JWT_SPEC = "paths:\n  /api/v2/auth/me:\n    get:\n      security:\n        - bearer: []\n"
JWT_HEAD = "from typing import Annotated\nfrom fastapi import Depends, Security\nrouter = APIRouter(prefix=\"/api/v2\"{rargs})\n{pre}\n"
JWT_ROUTE = '@router.get("/auth/me"{dec})\nasync def me(request{sig}):\n{body}\n'
JWT_CASES = {
    "decorator dependencies": dict(dec=", dependencies=[Depends(require_jwt)]"),
    "Annotated in the signature": dict(sig=", i: Annotated[dict, Depends(require_jwt)]"),
    "Annotated alias": dict(pre="Identity = Annotated[dict, Depends(require_jwt)]", sig=", i: Identity"),
    "router dependencies": dict(rargs=", dependencies=[Depends(require_jwt)]"),
    "Security": dict(sig=", i: dict = Security(require_jwt)"),
    "dependency wrapping require_jwt": dict(pre="def cur(request):\n    return require_jwt(request)", sig=", i: dict = Depends(cur)"),
    "called nested def": dict(body="    def chk():\n        require_jwt(request)\n    chk()\n    return 1"),
    "try that re-raises": dict(body="    try:\n        require_jwt(request)\n    except HTTPException:\n        raise\n    return 1"),
    "except that returns an error response": dict(body="    try:\n        require_jwt(request)\n    except HTTPException:\n        return JSONResponse(status_code=401, content={})\n    return 1"),
    "class dependency instance": dict(pre="class Guard:\n    def __call__(self, request):\n        return require_jwt(request)", sig=", i: dict = Depends(Guard())"),
    "module-level guard instance": dict(pre="class Guard:\n    def __call__(self, request):\n        return require_jwt(request)\nguard = Guard()", sig=", i: dict = Depends(guard)"),
    "dependency of a dependency": dict(pre="def creator(i: dict = Depends(require_jwt)):\n    return i", sig=", i: dict = Depends(creator)"),
    "helper flag of any name, true": dict(pre="def fwd(r, secure):\n    return require_jwt(r) if secure else None", body="    return fwd(request, secure=True)"),
    "except that returns an error helper": dict(pre="def _problem(exc):\n    return JSONResponse({}, status_code=exc.status_code)", body="    try:\n        require_jwt(request)\n    except HTTPException as exc:\n        return _problem(exc)\n    return 1"),
    "helper flag defaulting to true": dict(pre="def fwd(r, strict=True):\n    return require_jwt(r) if strict else None", body="    return fwd(request)"),
    "except that returns a two-level error helper": dict(
        pre="def _problem(s):\n    return JSONResponse({}, status_code=s)\ndef _unauth():\n    return _problem(401)",
        body="    try:\n        require_jwt(request)\n    except HTTPException:\n        return _unauth()\n    return 1"),
    "except that calls a raising helper": dict(
        pre="def _reject(exc):\n    raise HTTPException(status_code=exc.status_code, headers={})",
        body="    try:\n        require_jwt(request)\n    except HTTPException as exc:\n        _reject(exc)\n    return 1"),
    "method dispatch, every branch protected, 405 otherwise": dict(
        body="    if request.method == 'POST':\n        return require_jwt(request)\n    if request.method == 'DELETE':\n        return require_jwt(request)\n    raise HTTPException(405)"),
    "method dispatch, else branch": dict(body="    if request.method == 'POST':\n        return require_jwt(request)\n    else:\n        return require_jwt(request)"),
    "guard clause raising before the check": dict(body="    if not request.url:\n        raise HTTPException(404)\n    return require_jwt(request)"),
    "check in one branch, error in the other": dict(body="    if request.method != 'X':\n        require_jwt(request)\n    else:\n        raise HTTPException(401)\n    return 1"),
    "local flag assigned true": dict(pre="def fwd(r, secure):\n    return require_jwt(r) if secure else None", body="    secure = True\n    return fwd(request, secure=secure)"),
}
JWT_BAD = {
    "unused nested def": dict(body="    def _u(i: dict = Depends(require_jwt)):\n        return i\n    return 1"),
    "swallowed 401": dict(body="    try:\n        require_jwt(request)\n    except HTTPException:\n        pass\n    return 1"),
    "dead branch": dict(body="    if needs and False:\n        require_jwt(request)\n    return 1"),
    "constant-false if": dict(body="    if False:\n        require_jwt(request)\n    return 1"),
    "helper flag of any name, false": dict(pre="def fwd(r, secure):\n    return require_jwt(r) if secure else None", body="    return fwd(request, secure=False)"),
    "helper flag defaulting to false": dict(pre="def fwd(r, strict=False):\n    return require_jwt(r) if strict else None", body="    return fwd(request)"),
    "short-circuit and, flag false": dict(pre="def fwd(r, secure):\n    return (secure and require_jwt(r)) or None", body="    return fwd(request, secure=False)"),
    "flag from a module constant set to false": dict(pre="OFF = False\ndef fwd(r, secure):\n    return require_jwt(r) if secure else None", body="    return fwd(request, secure=OFF)"),
    "suppress(HTTPException)": dict(pre="import contextlib", body="    with contextlib.suppress(HTTPException):\n        require_jwt(request)\n    return 1"),
    "after the return": dict(body="    return 1\n    require_jwt(request)"),
    "conditional re-raise": dict(body="    try:\n        require_jwt(request)\n    except HTTPException as e:\n        if e.status_code > 500:\n            raise\n    return 1"),
    "early forward before the check": dict(
        pre="async def fwd(r): ...", body="    if 'authorization' not in request.headers:\n        return await fwd(request)\n    require_jwt(request)\n    return 1"),
    "method dispatch, one branch unprotected": dict(
        pre="async def fwd(r): ...", body="    if request.method == 'POST':\n        return require_jwt(request)\n    if request.method == 'DELETE':\n        return await fwd(request)\n    raise HTTPException(405)"),
    "optional auth, if": dict(body="    if 'authorization' in request.headers:\n        require_jwt(request)\n    return 1"),
    "optional auth, ternary": dict(body="    i = require_jwt(request) if request.headers.get('authorization') else None\n    return 1"),
    "optional auth, and": dict(body="    request.headers.get('authorization') and require_jwt(request)\n    return 1"),
    "local flag assigned false": dict(pre="def fwd(r, secure):\n    return require_jwt(r) if secure else None", body="    protect = False\n    return fwd(request, secure=protect)"),
    "flag from config.X set to false": dict(pre="def fwd(r, secure):\n    return require_jwt(r) if secure else None\nNEEDS_JWT = False", body="    return fwd(request, secure=config.NEEDS_JWT)"),
    "except that forwards": dict(pre="async def fwd(r): ...", body="    try:\n        require_jwt(request)\n    except HTTPException:\n        return await fwd(request)\n    return 1"),
    "except that continues": dict(body="    try:\n        require_jwt(request)\n    except HTTPException:\n        log()\n    return 1"),
}


def jwt_files(**kw):
    kw = {"rargs": "", "pre": "", "dec": "", "sig": "", "body": "    return 1", **kw}
    py = JWT_HEAD.format(**kw) + JWT_ROUTE.format(**kw)
    return {"docs/api/gateway.openapi.yaml": JWT_SPEC, "services/gateway/app/routers/v2.py": py}


@pytest.mark.parametrize("kw", JWT_CASES.values(), ids=JWT_CASES)
def test_contract_jwt_dependency_forms_count(tmp_path, kw):
    assert check(tmp_path, "CONTRACT-openapi", jwt_files(**kw)) == []


@pytest.mark.parametrize("kw", JWT_BAD.values(), ids=JWT_BAD)
def test_contract_jwt_that_cannot_run_does_not_count(tmp_path, kw):
    assert check(tmp_path, "CONTRACT-openapi", jwt_files(**kw))


GW_ROUTES = {
    "on app in main.py": {"services/gateway/app/main.py": '@app.get("/api/v2/admin")\ndef f(): ...\n'},
    "router in a module outside routers/": {"services/gateway/app/admin.py": 'r = APIRouter(prefix="/api/v2")\n\n@r.get("/admin")\ndef f(): ...\n',
                                           "services/gateway/app/main.py": "from . import admin\napp.include_router(admin.r)\n"},
    "add_api_route": {"services/gateway/app/main.py": 'def f(): ...\napp.add_api_route("/api/v2/admin", f)\n'},
    "methods in a constant": {"services/gateway/app/main.py": 'M = ["GET"]\n\n@app.api_route("/api/v2/admin", methods=M)\ndef f(): ...\n'},
}


@pytest.mark.parametrize("files", GW_ROUTES.values(), ids=GW_ROUTES)
def test_contract_gateway_route_anywhere_must_be_in_spec(tmp_path, files):
    spec = {"docs/api/gateway.openapi.yaml": "paths:\n  /api/v2/x:\n    get:\n      x: 1\n"}
    assert check(tmp_path, "CONTRACT-openapi", {**spec, **files})
    spec = {"docs/api/gateway.openapi.yaml": "paths:\n  /api/v2/admin:\n    get:\n      x: 1\n"}
    assert check(tmp_path / "ok", "CONTRACT-openapi", {**spec, **files}) == []


R6_BAD = {
    "methods in a constant": 'M = ["GET"]\nv = APIRouter(prefix="/api")\n\n@v.api_route("/v2/x", methods=M)\ndef f(): ...\n',
    "add_api_route": 'v = APIRouter(prefix="/api")\ndef f(): ...\nv.add_api_route("/v2/x", f)\n',
    "str.format prefix": 'v = APIRouter(prefix="/api/{}/x".format("v2"))\n\n@v.get("/y")\ndef f(): ...\n',
    "app.add_route": 'async def f(r): ...\napp.add_route("/api/v2/x", f)\n',
    "websocket": '@app.websocket("/api/v2/x")\nasync def f(ws): ...\n',
    "function-local prefix": 'r = APIRouter()\n\n@r.get("/x")\ndef f(): ...\n\ndef mount(app):\n    base = "/api/v2"\n    app.include_router(r, prefix=base)\n',
}


@pytest.mark.parametrize("py", R6_BAD.values(), ids=R6_BAD)
def test_r6_v2_declared_by_any_route_form(tmp_path, py):
    assert check(tmp_path, "R6-v2-in-gateway", {"services/catalog/app/c.py": py})


def test_contract_earlier_catch_all_shadows_specific_route(tmp_path):
    spec = "paths:\n  /api/v2/auth/me:\n    get:\n      x: 1\n"
    catch = '@router.api_route("/auth/{path:path}", methods=["GET"])\nasync def a(path): ...\n\n'
    me = '@router.get("/auth/me")\nasync def me(): ...\n'
    head = 'router = APIRouter(prefix="/api/v2")\n\n'
    f = lambda body: {"docs/api/gateway.openapi.yaml": spec, "services/gateway/app/routers/v2.py": head + body}
    bad_and_good(tmp_path, "CONTRACT-openapi", f(catch + me), f(me + catch))


def test_contract_unknown_route_fallbacks_are_not_shadows_and_catch_alls_are_judged_alone(tmp_path):
    spec = "paths:\n  /api/v2/upload/videos:\n    post:\n      security:\n        - bearer: []\n  /api/v2/auth/me:\n    get:\n      x: 1\n"
    h404 = '    raise HTTPException(status_code=404)\n'
    fb = f'from fastapi import APIRouter\nrouter = APIRouter()\n\n@router.api_route("/api/{{path:path}}", methods=["GET", "POST"])\ndef unknown(path):\n{h404}'
    v2 = lambda up, top="": ('router = APIRouter(prefix="/api/v2")\n\n' + top + '@router.get("/auth/me")\nasync def me(): ...\n\n'
                             f'@router.api_route("/upload/{{path:path}}", methods=["POST"])\nasync def up(path, request):\n{up}\n')
    main = "from .routers import fallback, v2\napp.include_router(fallback.router)\napp.include_router(v2.router)\n"
    f = lambda **kw: {"docs/api/gateway.openapi.yaml": spec, "services/gateway/app/routers/fallback.py": fb,
                      "services/gateway/app/routers/v2.py": v2(**kw), "services/gateway/app/main.py": main}
    # the `/api/{path:path}` fallback is neither the handler of a secured spec path nor a shadow, even when included first
    bad_and_good(tmp_path, "CONTRACT-openapi", f(up="    return 1"), f(up="    require_jwt(request)\n    return 1"))
    fb2 = f'@router.api_route("/{{path:path}}", methods=["GET"])\ndef unknown_v2(path):\n{h404}\n\n'
    ok = "    require_jwt(request)\n    return 1"
    # the v2 fallback shadows what its own router declares after it, and nothing when it is last
    first = f(up=ok, top=fb2)
    last = {**first, "services/gateway/app/routers/v2.py": v2(up=ok) + "\n\n" + fb2.replace("def unknown_v2", "def unknown_v2")}
    bad_and_good(tmp_path / "own", "CONTRACT-openapi", first, last)


def test_contract_catch_all_gate_evaluated_for_the_spec_path(tmp_path):
    spec = "paths:\n  /api/v2/auth/me:\n    get:\n      security:\n        - bearer: []\n"
    py = ('PUBLIC = frozenset({"register", "login"})\nrouter = APIRouter(prefix="/api/v2")\n\n'
          'def fwd(p, request, *, secure):\n    return require_jwt(request) if secure else None\n\n'
          '@router.api_route("/auth/{path:path}", methods=["GET"])\nasync def a(path, request):\n    return fwd(path, request, secure={gate})\n')
    f = lambda gate: {"docs/api/gateway.openapi.yaml": spec, "services/gateway/app/routers/v2.py": py.replace("{gate}", gate)}
    assert check(tmp_path, "CONTRACT-openapi", f("path not in PUBLIC")) == []
    assert check(tmp_path / "eq", "CONTRACT-openapi", f('path != "login"')) == []
    assert check(tmp_path / "unknown", "CONTRACT-openapi", f("path not in other()"))
    assert check(tmp_path / "public", "CONTRACT-openapi", f('path in PUBLIC'))
    assert check(tmp_path / "me", "CONTRACT-openapi", f('path == "me"')) == []
    assert check(tmp_path / "off", "CONTRACT-openapi", f('path == "login"'))


def test_contract_single_segment_param_does_not_shadow_deeper_spec_route(tmp_path):
    spec = "paths:\n  /api/v2/c/v/{id}:\n    get:\n      x: 1\n  /api/v2/c/v/{id}/t:\n    get:\n      x: 1\n"
    head = 'router = APIRouter(prefix="/api/v2")\n\n'
    one = '@router.get("/c/v/{id}")\nasync def a(id): ...\n\n'
    deep = '@router.get("/c/v/{id}/t")\nasync def b(id): ...\n'
    f = lambda body: {"docs/api/gateway.openapi.yaml": spec, "services/gateway/app/routers/v2.py": head + body}
    bad = one.replace("{id}", "{id:path}") + deep
    bad_and_good(tmp_path, "CONTRACT-openapi", f(bad), f(one + deep))


def test_contract_catch_all_in_a_router_included_first_shadows(tmp_path):
    spec = "paths:\n  /api/v2/auth/me:\n    get:\n      x: 1\n"
    mk = lambda name, route: f'from fastapi import APIRouter\nrouter = APIRouter(prefix="/api/v2")\n\n@router.get("{route}")\nasync def {name}(): ...\n'
    main = "from .routers import open, v2\napp.include_router({0}.router)\napp.include_router({1}.router)\n"
    f = lambda order: {"docs/api/gateway.openapi.yaml": spec, "services/gateway/app/routers/open.py": mk("a", "/auth/{path:path}"),
                       "services/gateway/app/routers/v2.py": mk("me", "/auth/me"), "services/gateway/app/main.py": main.format(*order)}
    bad_and_good(tmp_path, "CONTRACT-openapi", f(("open", "v2")), f(("v2", "open")))
    root = f(("open", "v2"))  # the 404 fallback `/api/v2/{path:path}` of another router, included first, is not a shadow
    root["services/gateway/app/routers/open.py"] = mk("a", "/{path:path}")
    assert check(tmp_path / "root", "CONTRACT-openapi", root) == []


def test_contract_router_mounted_by_alias_and_constant(tmp_path):
    spec = JWT_SPEC.replace("security:\n        - bearer: []", "x: 1")
    py = 'router = APIRouter()\n\n@router.get("/auth/me")\nasync def me(): ...\n'
    main = 'from .routers.v2 import router as r\nAPI_V2 = "/api/v2"\napp.include_router(r, prefix=API_V2)\n'
    files = {"docs/api/gateway.openapi.yaml": spec, "services/gateway/app/routers/v2.py": py, "services/gateway/app/main.py": main}
    assert check(tmp_path, "CONTRACT-openapi", files) == []
    assert check(tmp_path / "bad", "CONTRACT-openapi", {**files, "services/gateway/app/main.py": main.replace('= "/api/v2"', '= "/api/v2/x"')})


def test_r8_root_level_package(tmp_path):
    bad_and_good(
        tmp_path, "R8-no-shared-code",
        {"common321/__init__.py": "", "services/auth/app/x.py": "import common321\n"},
        {"services/auth/app/x.py": "import json\n"},  # any package outside services/* is shared code
    )


def test_r8_requirements_comment_is_not_a_source(tmp_path):
    bad_and_good(
        tmp_path, "R8-no-shared-code",
        {"services/auth/requirements.txt": "-e ../../libs/common\n"},
        {"services/auth/requirements.txt": "# Dockerfile: installs requirements.txt only\nfastapi\n"},
    )


def test_r8_root_tests_dir_is_not_shared_code(tmp_path):
    bad_and_good(
        tmp_path, "R8-no-shared-code",
        {"common321/__init__.py": ""},
        {"tests/integration/__init__.py": ""},
    )


def test_bus_event_type_through_a_variable(tmp_path):
    src = 'kind = "{k}"\nawait publish_event(kind, {{}})\n'
    bad_and_good(
        tmp_path, "BUS-contract",
        {"services/upload/app/x.py": src.format(k="video.deleted")},
        {"services/upload/app/x.py": src.format(k="video.uploaded")},
    )


def test_bus_queue_belongs_to_its_service(tmp_path):
    src = 'QUEUE = "{q}"\nq = await ch.declare_queue(QUEUE, durable=True)\n'
    bad_and_good(
        tmp_path, "BUS-contract",
        {"services/auth/app/b.py": src.format(q="catalog.video-uploaded")},
        {"services/auth/app/b.py": src.format(q="auth.video-events"), "services/upload/app/b.py": src.format(q="media.video-rejected")},
    )
    assert check(tmp_path / "lit", "BUS-contract", {"services/auth/app/b.py": 'x = "media.video-rejected"\n'})


@pytest.mark.parametrize("call", ["declare_queue(Q)", "declare_queue(Q, durable=False)", 'declare_exchange("stream321.events", 1)'])
def test_bus_durable_required(tmp_path, call):
    bad_and_good(
        tmp_path, "BUS-contract",
        {"services/auth/app/b.py": f'Q = "auth.q-x"\nawait ch.{call}\n'},
        {"services/auth/app/b.py": f'Q = "auth.q-x"\nawait ch.{call[:-1]}, durable=True)\n' if "durable" not in call else
         'Q = "auth.q-x"\nawait ch.declare_queue(Q, durable=True)\n'},
    )


def test_po_deploy_dir_and_logs_exchange(tmp_path):
    bad_and_good(
        tmp_path, "PO-no-dropped-tech",
        {"deploy/kind/g.yaml": "image: grafana/grafana:11\n"},
        {"deploy/kind/g.yaml": "image: prom/prometheus\n"},
    )
    assert check(tmp_path / "logs", "PO-no-dropped-tech", {"services/auth/app/x.py": "ex = get_exchange('stream321.logs')\n"})


@pytest.mark.parametrize("code", [
    "CACHE: dict = {}\n", "_cache = {}\n", "from functools import lru_cache\n", "import functools\n@functools.cache\ndef f(): ...\n",
    "import cachetools\n",
])
def test_po_gateway_cache(tmp_path, code):
    bad_and_good(
        tmp_path, "PO-no-dropped-tech",
        {"services/gateway/app/x.py": code},
        {"services/gateway/app/x.py": "headers = {'Cache-Control': 'no-store'}\n", "services/catalog/app/x.py": code},
    )


def test_po_gateway_cache_ignores_cache_control(tmp_path):
    bad_and_good(
        tmp_path, "PO-no-dropped-tech",
        {"services/gateway/app/x.py": "cache = 'no-store'\n"},
        {"services/gateway/app/x.py": "cache_control = 'no-store'\nCache_Control = 'x'\n"},
    )


def test_po_gateway_filled_module_dict(tmp_path):
    bad = "_responses: dict = {}\n\n\ndef put(k, v):\n    _responses[k] = v\n"
    bad_and_good(
        tmp_path, "PO-no-dropped-tech",
        {"services/gateway/app/x.py": bad},
        {"services/gateway/app/x.py": "ROUTES = {}\n\n\ndef get(k):\n    return ROUTES.get(k)\n\n\ndef f():\n    local = {}\n    local['a'] = 1\n",
         "services/catalog/app/x.py": bad},
    )
    assert check(tmp_path / "u", "PO-no-dropped-tech", {"services/gateway/app/x.py": "from collections import OrderedDict\n_seen = OrderedDict()\n\n\ndef f():\n    _seen.setdefault('a', 1)\n"})


def test_po_gateway_registry_dict_is_not_a_cache(tmp_path):
    reg = "_UPSTREAMS: dict = {}\n\n\ndef register(k, v):\n    _UPSTREAMS[k] = v\n"
    assert check(tmp_path / "good", "PO-no-dropped-tech", {"services/gateway/app/x.py": reg}) == []
    assert check(tmp_path / "bad", "PO-no-dropped-tech", {"services/gateway/app/x.py": reg.replace("_UPSTREAMS", "_seen")})


def test_po_gauge_and_upstream_registry_are_not_caches(tmp_path):
    gauge = "_inflight: dict[str, int] = {}\n\n\ndef enter(r):\n    _inflight[r] = _inflight.get(r, 0) + 1\n\n\ndef leave(r):\n    _inflight[r] -= 1\n"
    reg = "_UPSTREAMS: dict[str, str] = {}\n\n\ndef register(name, url):\n    _UPSTREAMS[name] = url\n\n\ndef resolve(name):\n    return _UPSTREAMS[name]\n"
    assert check(tmp_path / "g", "PO-no-dropped-tech", {"services/gateway/app/x.py": gauge}) == []
    assert check(tmp_path / "r", "PO-no-dropped-tech", {"services/gateway/app/x.py": reg}) == []
    bad = "_bodies: dict = {}\n\n\ndef put(key, body):\n    _bodies[key] = body\n\n\ndef get(key):\n    return _bodies.get(key)\n"
    assert check(tmp_path / "b", "PO-no-dropped-tech", {"services/gateway/app/x.py": bad})


def test_po_dropped_tech_substring(tmp_path):
    bad_and_good(
        tmp_path, "PO-no-dropped-tech",
        {"services/gateway/requirements.txt": "aioredis==2.0.1\n", "services/gateway/app/x.py": "import aioredis\n"},
        {"services/gateway/requirements.txt": "fastapi\n", "services/gateway/app/x.py": "import json\n"},
    )

@pytest.mark.parametrize("bad", [
    "_bodies: dict = {}\n\n\ndef put(k, v):\n    _bodies[k] = v\n\n\ndef get(k):\n    return _bodies.get(k)\n",
    "class M:\n    def __init__(self):\n        self.items = {}\n\n    def put(self, k, v):\n        self.items[k] = v\n\n    def get(self, k):\n        return self.items.get(k)\n",
    "def put(r, k, v):\n    r.app.state.responses[k] = v\n\n\ndef get(r, k):\n    return r.app.state.responses.get(k)\n",
])
def test_po_gateway_cache_by_shape(tmp_path, bad):
    inflight = "_inflight: dict = {}\n\n\ndef enter(r):\n    _inflight[r] = _inflight.get(r, 0) + 1\n"
    bad_and_good(tmp_path, "PO-no-dropped-tech", {"services/gateway/app/x.py": bad}, {"services/gateway/app/x.py": inflight})


def test_po_local_state_is_not_a_response_cache(tmp_path):
    breaker = "import time\n_down_since: dict = {}\n\n\ndef allow(u):\n    s = _down_since.get(u)\n    return s is None\n\n\ndef fail(u):\n    _down_since[u] = time.monotonic()\n"
    keys = "_keys: dict = {}\n\n\ndef public_key(pem):\n    if pem not in _keys:\n        _keys[pem] = load_pem_public_key(pem.encode())\n    return _keys[pem]\n"
    memo = keys.replace("load_pem_public_key(pem.encode())", "await fetch(pem)").replace("def public", "async def public")
    assert check(tmp_path / "b", "PO-no-dropped-tech", {"services/gateway/app/x.py": breaker}) == []
    bad_and_good(tmp_path, "PO-no-dropped-tech", {"services/gateway/app/x.py": memo}, {"services/gateway/app/x.py": keys})

def test_po_stored_calls_on_a_response_are_caches_but_gates_are_not(tmp_path):
    memo = "_pages: dict = {}\n\n\ndef peek(key):\n    return _pages.get(key)\n\n\nasync def g(key, fetch):\n    value = await fetch()\n    _pages[key] = %s\n    return value\n"
    gates = "import asyncio\n\n\nclass G:\n    def __init__(self):\n        self._gates = {}\n\n    def gate(self, k):\n        gate = self._gates.get(k)\n        if gate is None:\n            gate = asyncio.Semaphore(3)\n            self._gates[k] = gate\n        return gate\n"
    for i, v in enumerate(("Entry(value, 30)", "bytes(value)")):
        assert check(tmp_path / str(i), "PO-no-dropped-tech", {"services/gateway/app/x.py": memo % v})
    assert check(tmp_path / "g", "PO-no-dropped-tech", {"services/gateway/app/x.py": gates}) == []


def test_po_memcached_is_dropped(tmp_path):
    bad_and_good(
        tmp_path, "PO-no-dropped-tech",
        {"services/gateway/requirements.txt": "pymemcache==4.0.0\n", "services/gateway/app/x.py": "from pymemcache.client.base import Client\n"},
        {"services/gateway/requirements.txt": "fastapi\n", "services/gateway/app/x.py": "import json\n"},
    )


def test_po_memo_in_one_function(tmp_path):
    memo = "_bodies: dict = {}\n\n\nasync def get(k, fetch):\n    if k not in _bodies:\n        _bodies[k] = await fetch()\n    return _bodies[k]\n"
    clients = "import httpx\n_clients: dict = {}\n\n\ndef client(n):\n    if n not in _clients:\n        _clients[n] = httpx.AsyncClient()\n    return _clients[n]\n"
    inflight = "_n: dict = {}\n\n\ndef f(r):\n    if r not in _n:\n        _n[r] = 0\n    _n[r] = _n.get(r, 0) + 1\n"
    bad_and_good(tmp_path, "PO-no-dropped-tech", {"services/gateway/app/x.py": memo}, {"services/gateway/app/x.py": clients + inflight})


@pytest.mark.parametrize("src", [
    "from async_lru import alru_cache\n", "import aiocache\n", "@alru_cache(maxsize=1)\nasync def f(): ...\n",
    "URL = 'redis://kv:6379/0'\n", "import os\nos.environ['REDIS_URL']\n", "redis_url: str = ''\n",
])
def test_po_dropped_names_in_code(tmp_path, src):
    ok = 'def f():\n    """Redis was dropped."""\n    return "predicted unredistributed"\n'
    bad_and_good(tmp_path, "PO-no-dropped-tech", {"services/gateway/app/x.py": src}, {"services/gateway/app/x.py": ok})


@pytest.mark.parametrize("path", ["docker-compose.yaml", "compose.yaml", "docker-compose.override.yml"])
def test_po_redis_in_compose_and_manifests(tmp_path, path):
    bad_and_good(
        tmp_path, "PO-no-dropped-tech",
        {f"services/gateway/{path}": "services:\n  kv:\n    image: redis:7\n", "k8s/apps/g.yaml": "env:\n  - name: REDIS_URL\n    value: x\n"},
        {f"services/gateway/{path}": "services:\n  gw:\n    image: gateway\n", "k8s/apps/g.yaml": "env:\n  - name: LOG_LEVEL\n    value: x\n"},
    )


def test_no_new_service(tmp_path):
    wl = "kind: Deployment\nmetadata:\n  name: {n}\n"
    bad_and_good(
        tmp_path / "dir", "NO-NEW-SERVICE",
        {"services/recommendation/app/main.py": ""},
        {"services/auth/app/main.py": "", "services/rabbitmq/docker-compose.yml": ""},
    )
    bad_and_good(
        tmp_path / "wl", "NO-NEW-SERVICE",
        {"deploy/kind/g.yaml": wl.format(n="grafana")},
        {"k8s/apps/media.yaml": wl.format(n="media")},
    )
    pod = "kind: Deployment\nmetadata:\n  name: catalog\nspec:\n  template:\n    spec:\n      {k}:\n        - name: {c}\n          ports:\n            - name: http\n"
    for k in ("containers", "initContainers"):
        bad_and_good(
            tmp_path / k, "NO-NEW-SERVICE",
            {"k8s/apps/catalog.yaml": pod.format(k=k, c="recommender")},
            {"k8s/apps/catalog.yaml": pod.format(k=k, c="catalog")},
        )


POD = "kind: Deployment\nmetadata:\n  name: catalog\nspec:\n  template:\n    spec:\n"
SP = "apiVersion: apps/v1\n" + POD
KUST = "resources:\n  - ../../k8s\npatches:\n  - target:\n      kind: {kind}\n      name: {name}\n    patch: |-\n{body}"


@pytest.mark.parametrize("kind,name,body", [
    ("Deployment", "catalog", SP + "      volumes:\n        - name: tmp\n          emptyDir: {}\n      containers:\n        - name: catalog\n          resources:\n            limits:\n              memory: 256Mi\n          ports:\n            - name: http\n              containerPort: 8002\n          volumeMounts:\n            - name: tmp\n              mountPath: /tmp"),
    ("Deployment", "catalog", "- op: replace\n  path: /spec/template/spec/containers/0/image\n  value: stream321/catalog:kind"),
    ("Deployment", "catalog", "- op: add\n  path: /spec/template/spec/containers/0/volumeMounts\n  value:\n    - name: tmp\n      mountPath: /tmp"),
    ("Deployment", "catalog", SP + "      containers:\n      - name: catalog\n        env:\n        - name: LOG_LEVEL\n          value: debug"),
    ("Deployment", "catalog", "- op: replace\n  path: /spec/template/spec/containers/0\n  value:\n    name: catalog\n    image: stream321/catalog:kind"),
    ("StatefulSet", "rabbitmq", "apiVersion: apps/v1\nkind: StatefulSet\nmetadata:\n  name: rabbitmq\nspec:\n  template:\n    spec:\n      containers:\n        - name: rabbitmq\n          env:\n            - name: RABBITMQ_LOGS\n              value: '-'"),
    ("Deployment", "traefik", "- op: add\n  path: /spec/template/spec/containers/0/ports/0/hostPort\n  value: 80"),
])
def test_legit_kustomize_patches(tmp_path, kind, name, body):
    patch = KUST.format(kind=kind, name=name, body="".join("      " + l + "\n" for l in body.splitlines()))
    for rule in ("NO-NEW-SERVICE", "R1-ingress"):
        assert check(tmp_path / rule, rule, {"deploy/kind/kustomization.yaml": patch}) == []


TRAEFIK_JSON = '[\n  {"op": "replace", "path": "/spec/replicas", "value": 1},\n  {"op": "add", "path": "/spec/template/spec/containers/0/ports/0/hostPort", "value": 80}\n]\n'
CATALOG_JSON = '{"apiVersion": "apps/v1", "kind": "Deployment", "metadata": {"name": "catalog"}, "spec": {"template": {"spec": {"containers": [{"name": "catalog", "resources": {"limits": {"memory": "256Mi"}}}]}}}}\n'
FILE_PATCH = KUST.format(kind="Deployment", name="traefik", body="").replace("    patch: |-\n", "    path: t.{}\n")


@pytest.mark.parametrize("files", [
    {"deploy/kind/kustomization.yaml": FILE_PATCH.format("json"), "deploy/kind/t.json": TRAEFIK_JSON},
    {"deploy/kind/kustomization.yaml": FILE_PATCH.format("yaml"), "deploy/kind/t.yaml": "- op: add\n  path: /spec/template/spec/containers/0/ports/0/hostPort\n  value: 80\n"},
    {"deploy/kind/kustomization.yaml": "patches:\n  - path: c.json\n", "deploy/kind/c.json": CATALOG_JSON},
])
def test_legit_json_patch_files(tmp_path, files):
    for rule in ("NO-NEW-SERVICE", "R1-ingress"):
        assert check(tmp_path / rule, rule, files) == []


def test_hostport_patch_file_is_for_traefik_only(tmp_path):
    files = {"deploy/kind/kustomization.yaml": FILE_PATCH.format("json").replace("traefik", "media"), "deploy/kind/t.json": TRAEFIK_JSON}
    assert check(tmp_path, "R1-ingress", files)


def test_json_document_after_a_yaml_one(tmp_path):
    two = "kind: ConfigMap\nmetadata:\n  name: c\n---\n" + CATALOG_JSON.replace("catalog", "recommender")
    assert check(tmp_path / "bad", "NO-NEW-SERVICE", {"k8s/apps/r.yaml": two})
    assert check(tmp_path / "ok", "NO-NEW-SERVICE", {"k8s/apps/r.yaml": two.replace("recommender", "catalog")}) == []


def test_legit_k8s_scale_and_overlay_extras(tmp_path):
    hpa = "apiVersion: autoscaling/v2\nkind: HorizontalPodAutoscaler\nmetadata:\n  name: catalog\nspec:\n  scaleTargetRef:\n    kind: Deployment\n    name: catalog\n  minReplicas: 2\n  maxReplicas: 4\n---\napiVersion: policy/v1\nkind: PodDisruptionBudget\nmetadata:\n  name: catalog\nspec:\n  minAvailable: 1\n  selector:\n    matchLabels:\n      app: catalog\n"
    extras = "resources:\n  - ../../k8s\nimages:\n  - name: stream321/catalog\n    newTag: kind\nreplicas:\n  - name: catalog\n    count: 1\nconfigMapGenerator:\n  - name: kind-extra\n    literals:\n      - LOG_LEVEL=debug\n"
    for rule in ("NO-NEW-SERVICE", "R1-ingress"):
        assert check(tmp_path / rule, rule, {"k8s/apps/catalog-scale.yaml": hpa, "deploy/kind/kustomization.yaml": extras}) == []


def test_kustomize_patch_entries_and_lists(tmp_path):
    side = SP + "      containers:\n        - name: recommender\n"
    ind = lambda t, n: "".join(" " * n + l + "\n" for l in t.splitlines())
    bad = {
        "inline": {"deploy/kind/kustomization.yaml": "patchesStrategicMerge:\n  - |-\n" + ind(side, 4)},
        "file": {"deploy/kind/kustomization.yaml": "patchesStrategicMerge:\n  - s.yaml\n", "deploy/kind/s.yaml": side},
        "notarget": {"deploy/kind/kustomization.yaml": KUST.format(kind="Deployment", name="catalog", body="      - op: replace\n        path: /spec/replicas\n        value: 1\n") + "  - patch: |-\n" + ind(side, 6)},
        "list": {"deploy/kind/r.yaml": "kind: List\nitems:\n  - kind: Deployment\n    metadata:\n      name: recommender\n"},
        "remote": {"deploy/kind/kustomization.yaml": "resources:\n  - ../../k8s\n  - https://github.com/example/r//deploy?ref=v1\n"},
    }
    for k, files in bad.items():
        assert check(tmp_path / k, "NO-NEW-SERVICE", files), k
    ok = {"deploy/kind/kustomization.yaml": "patchesStrategicMerge:\n  - |-\n" + ind(SP + "      containers:\n        - name: catalog\n          imagePullPolicy: Never\n", 4)
          + "resources:\n  - ../../k8s\n", "deploy/kind/l.yaml": "kind: List\nitems:\n  - kind: Deployment\n    metadata:\n      name: catalog\n"}
    assert check(tmp_path / "ok", "NO-NEW-SERVICE", ok) == []


def test_kustomize_each_patch_has_its_own_target_and_no_helm(tmp_path):
    ind = lambda t, n: "".join(" " * n + l + "\n" for l in t.splitlines())
    gw = SP.replace("catalog", "gateway") + "      containers:\n        - name: gateway\n"
    two = KUST.format(kind="Deployment", name="catalog", body="      - op: replace\n        path: /spec/replicas\n        value: 3\n") + "  - target:\n      kind: Deployment\n      name: gateway\n    patch: |-\n" + ind(gw, 6)
    assert check(tmp_path / "ok", "NO-NEW-SERVICE", {"deploy/staging/kustomization.yaml": two}) == []
    retarget = "  - target:\n      kind: Ingress\n      name: stream321\n    patch: |-\n      - op: replace\n        path: /spec/rules/0/http/paths/0/backend/service/name\n        value: {}\n"
    assert check(tmp_path / "bad", "R1-ingress", {"deploy/kind/kustomization.yaml": "patches:\n" + retarget.format("media")})
    assert check(tmp_path / "gw", "R1-ingress", {"deploy/kind/kustomization.yaml": "patches:\n" + retarget.format("gateway")}) == []
    assert check(tmp_path / "helm", "NO-NEW-SERVICE", {"deploy/kind/kustomization.yaml": "helmCharts:\n  - name: r\n    repo: https://c.example.org\n"})
    quoted = 'kind: "Deployment"\nmetadata:\n  name: recommender\n'
    assert check(tmp_path / "quoted", "NO-NEW-SERVICE", {"k8s/apps/r.yaml": quoted})


def test_r1_ingress_gateway_api_route(tmp_path):
    route = "apiVersion: gateway.networking.k8s.io/v1\nkind: HTTPRoute\nspec:\n  rules:\n    - backendRefs:\n        - name: {n}\n          port: 8000\n"
    bad_and_good(tmp_path, "R1-ingress", {"k8s/r.yaml": route.format(n="media")}, {"k8s/r.yaml": route.format(n="gateway")})


def test_legit_container_list_forms(tmp_path):
    flow = POD + "      volumes: [{name: tmp, emptyDir: {}}]\n      containers: [{name: catalog, image: x, ports: [{name: http}]}]\n"
    unind = POD + "      containers:\n      - name: catalog\n        image: x\n        ports:\n        - name: http\n"
    for k, text in {"flow": flow, "unind": unind}.items():
        assert check(tmp_path / k, "NO-NEW-SERVICE", {"k8s/apps/catalog.yaml": text}) == []


def test_r1_ingress_traefik_route_and_external_ips(tmp_path):
    route = "apiVersion: traefik.io/v1alpha1\nkind: IngressRoute\nspec:\n  routes:\n    - services:\n        - name: {n}\n          port: 8000\n"
    bad_and_good(tmp_path / "rt", "R1-ingress", {"k8s/r.yaml": route.format(n="media")}, {"k8s/r.yaml": route.format(n="gateway")})
    ext = "kind: Service\nmetadata:\n  name: {n}\nspec:\n  externalIPs:\n    - 10.0.0.1\n"
    bad_and_good(tmp_path / "ext", "R1-ingress", {"k8s/s.yaml": ext.format(n="catalog")}, {"k8s/s.yaml": ext.format(n="traefik")})


def test_r5_no_video_key_in_payload(tmp_path):
    bad_and_good(
        tmp_path, "R5-no-video-on-bus",
        {"services/upload/app/x.py": 'await publish_event("video.uploaded", {"video_id": v, "file": data})\n'},
        {"services/upload/app/x.py": 'await publish_event("video.uploaded", {"video_id": v, "title": t})\n'},
    )
    assert check(tmp_path / "kw", "R5-no-video-on-bus", {"services/upload/app/x.py": "publish(video_bytes=b)\n"})
    assert not check(tmp_path / "print", "R5-no-video-on-bus", {"services/upload/app/x.py": "print(e, file=sys.stderr)\n"})


def test_r5_other_video_key_names(tmp_path):
    src = 'await publish_event("video.uploaded", {{"video_id": v, "{k}": data}})\n'
    bad_and_good(
        tmp_path, "R5-no-video-on-bus",
        {"services/upload/app/x.py": src.format(k="mp4_base64")},
        {"services/upload/app/x.py": src.format(k="thumbnail_jpeg_base64")},
    )


def test_r5_mime_map_and_video_metadata_are_not_payloads(tmp_path):
    bad_and_good(
        tmp_path, "R5-no-video-on-bus",
        {"services/upload/app/x.py": 'await publish_event("video.uploaded", {"video_data": d})\n'},
        {"services/upload/app/x.py": 'MIME = {".mp4": "video/mp4"}\nawait publish_event("video.uploaded", {"video_metadata": m})\n'},
    )


def test_r5_mime_type_key_and_size_metadata_are_not_payloads(tmp_path):
    bad_and_good(
        tmp_path, "R5-no-video-on-bus",
        {"services/upload/app/x.py": 'await publish_event("video.uploaded", {"video_content": d})\n'},
        {"services/upload/app/x.py": 'T = {"video/mp4": ".mp4"}\nlog = {"video_size_bytes": n}\n'},
    )

@pytest.mark.parametrize("key,val", [
    ("payload", "base64.b64encode(f.read_bytes()).decode()"), ("video_file_bytes", "f.read_bytes().hex()"),
    ("video_binary", "d"), ("video_raw_content", "d"),
])
def test_r5_file_content_under_any_key(tmp_path, key, val):
    src = 'await publish_event("video.uploaded", {{"video_id": v, "{k}": {v}}})\n'
    bad_and_good(
        tmp_path, "R5-no-video-on-bus",
        {"services/upload/app/x.py": src.format(k=key, v=val)},
        {"services/upload/app/x.py": src.format(k="video_title", v="1")},
    )


def test_r5_metadata_keys_are_not_payloads(tmp_path):
    assert check(tmp_path, "R5-no-video-on-bus", {"services/upload/app/x.py": (
        'a = {"video_id": v, "video_content_type": "video/mp4"}\nb = {"mp4_path": str(p)}\n'
        'c = {"file": name, "status": "received"}\nd = {"video_count": n, "video_duration_seconds": d, "video_title": "x"}\n')}) == []


@pytest.mark.parametrize("body", [
    'payload["video"] = b64(f.read_bytes())\n', "payload.update(video_bytes=b64(f.read_bytes()))\n",
    "payload = dict(payload, video_bytes=b64(f.read_bytes()))\n",
])
def test_r5_payload_extended_before_publish(tmp_path, body):
    tail = 'await publish_event("video.uploaded", payload)\n'
    bad_and_good(
        tmp_path, "R5-no-video-on-bus",
        {"services/upload/app/x.py": "payload = {}\n" + body + tail},
        {"services/upload/app/x.py": "payload = {}\n" + body.replace("payload", "other") + tail},
    )


def test_r5_sniffed_header_is_not_the_video(tmp_path):
    sniff = ("with f.open('rb') as fh:\n    head = fh.read(12)\n"
             "container = 'mp4' if head[4:8] == b'ftyp' else 'inconnu'\npayload['container'] = container\n")
    tail = 'await publish_event("video.uploaded", payload)\n'
    bad_and_good(
        tmp_path, "R5-no-video-on-bus",
        {"services/upload/app/x.py": "payload = {}\n" + sniff.replace("read(12)", "read()") + "payload['clip'] = head\n" + tail},
        {"services/upload/app/x.py": "payload = {}\n" + sniff + tail},
    )


@pytest.mark.parametrize("body", [
    "async def up(file: UploadFile):\n    payload['clip'] = (await file.read()).hex()\n",
    "def enc(p):\n    return b64(p.read_bytes())\n\n\ndef f(p):\n    payload['clip'] = enc(p)\n",
    "def f(p):\n    if (clip := p.read_bytes()):\n        payload['clip'] = clip.hex()\n",
])
def test_r5_upload_helper_and_walrus_reach_the_payload(tmp_path, body):
    src = "payload = {}\n" + body + 'await publish_event("video.uploaded", payload)\n'
    bad_and_good(
        tmp_path, "R5-no-video-on-bus",
        {"services/upload/app/x.py": src},
        {"services/upload/app/x.py": src.replace("payload['clip']", "other['clip']")},
    )


def test_r5_amqp_message_body_is_the_file(tmp_path):
    bad_and_good(
        tmp_path, "R5-no-video-on-bus",
        {"services/upload/app/x.py": 'await ex.publish(aio_pika.Message(body=f.read_bytes()), routing_key="video.uploaded")\n'},
        {"services/upload/app/x.py": 'await ex.publish(aio_pika.Message(body=json.dumps(m).encode()), routing_key="video.uploaded")\n'},
    )


def test_r5_file_reads_that_are_not_published(tmp_path):
    assert check(tmp_path, "R5-no-video-on-bus", {
        "services/upload/app/x.py": 'import hashlib\nawait publish_event("video.uploaded", {"video_id": v, "sha256": hashlib.sha256(f.read_bytes()).hexdigest()})\n',
        "services/auth/app/keys.py": 'def public_key(path):\n    with open(path) as h:\n        return {"algorithm": "EdDSA", "public_key": h.read()}\n',
        "services/upload/app/meta.py": 'def head(path):\n    return {"content-length": str(path.stat().st_size), "accept-ranges": "bytes"}\n',
    }) == []


@pytest.mark.parametrize("body", [
    "d = f.read_bytes()\npayload['video'] = d\n", "e = b64(f.read_bytes())\npayload = {'clip': e}\n",
    "payload |= {'clip': b64(f.read_bytes())}\n", "payload.setdefault('clip', b64(f.read_bytes()))\n",
    "with open(p, 'rb') as h:\n    d = h.read()\npayload['clip'] = d.hex()\n",
])
def test_r5_file_content_reaches_the_payload_through_a_variable(tmp_path, body):
    tail = 'await publish_event("video.uploaded", payload)\n'
    bad_and_good(
        tmp_path, "R5-no-video-on-bus",
        {"services/upload/app/x.py": "payload = {}\n" + body + tail},
        {"services/upload/app/x.py": "payload = {}\n" + body.replace("payload", "other") + tail},
    )
    bad_and_good(
        tmp_path / "msg", "R5-no-video-on-bus",
        {"services/upload/app/x.py": "body = f.read_bytes()\nawait ex.publish(aio_pika.Message(body=body))\n"},
        {"services/upload/app/x.py": "body = json.dumps(m).encode()\nawait ex.publish(aio_pika.Message(body=body))\n"},
    )


def test_r5_subprocess_output_is_not_the_video(tmp_path):
    assert check(tmp_path, "R5-no-video-on-bus", {"services/upload/app/x.py": (
        'payload = {}\npayload["duration_seconds"] = float(os.popen(f"ffprobe {final}").read())\n'
        'out = subprocess.run(["ffprobe", str(final)], capture_output=True).stdout.read()\npayload["probe"] = out\n'
        'await publish_event("video.uploaded", payload)\n')}) == []

@pytest.mark.parametrize("body", [
    "def f(p):\n    fh = open(p, 'rb')\n    c = fh.read(65536)\n    payload['p'] = c.hex()\n",
    "def f(p):\n    fh = open(p, 'rb')\n    while True:\n        c = fh.read(65536)\n        publish_event('x', {'part': c.hex()})\n",
    "def f(p):\n    fh = open(p, 'rb')\n    h = fh.read(12)\n    payload['h'] = h.hex()\n",
])
def test_r5_big_or_raw_reads_are_content(tmp_path, body):
    assert check(tmp_path, "R5-no-video-on-bus", {"services/upload/app/x.py": body + "publish_event('video.uploaded', payload)\n"})


@pytest.mark.parametrize("body", [
    "def _kind(h):\n    return 'mp4' if h[4:8] == b'ftyp' else 'x'\n\n\nasync def f(file):\n    c = await file.read(1024 * 1024)\n    payload['container'] = _kind(c)\n",
    "async def f(file):\n    c = await file.read(1024 * 1024)\n    payload['brand'] = c[8:12].decode('ascii', 'replace')\n    payload['ok'] = c.startswith(b'x')\n",
])
def test_r5_classifying_a_chunk_is_metadata(tmp_path, body):
    assert check(tmp_path, "R5-no-video-on-bus", {"services/upload/app/x.py": body + "publish_event('video.uploaded', payload)\n"}) == []


def test_bus_video_dot_noun_is_not_an_event_type(tmp_path):
    assert check(tmp_path, "BUS-contract", {"services/upload/app/x.py": "KIND = 'video.part'\n"}) == []


def test_bus_video_file_name_is_not_an_event_type(tmp_path):
    bad_and_good(
        tmp_path, "BUS-contract",
        {"services/upload/app/x.py": 'kind = "video.deleted"\nawait publish_event(kind, {})\n'},
        {"services/upload/app/x.py": "DEFAULT_NAME = 'video.mp4'\n"},
    )

def test_bus_video_ready_through_publish_event(tmp_path):
    bad_and_good(
        tmp_path, "BUS-contract",
        {"services/upload/app/x.py": 'await messaging.publish_event("video.ready", payload)\n'},
        {"services/upload/app/x.py": 'await messaging.publish_event("video.uploaded", payload)\nA = "video.part"\n'},
    )


def test_r7_authorization_header_outside_gateway(tmp_path):
    bad_and_good(
        tmp_path, "R7-identity",
        {"services/catalog/app/x.py": 'tok = request.headers.get("Authorization")\n'},
        {"services/catalog/app/x.py": 'uid = request.headers.get("x-user-id")\n',
         "services/gateway/app/auth.py": 'h = request.headers.get("authorization")\n',
         "services/auth/app/routers/auth.py": "from fastapi.security import HTTPBearer\n_b = HTTPBearer()\n"},
    )
    assert check(tmp_path / "auth", "R7-identity", {"services/auth/app/other.py": "from fastapi.security import HTTPBearer\n"})


def test_r7_gateway_forwards_a_whitelist(tmp_path):
    bad_and_good(
        tmp_path, "R7-identity",
        {"services/gateway/app/proxy.py": "headers = dict(request.headers)\n"},
        {"services/gateway/app/proxy.py": "headers = {n: request.headers[n] for n in KEEP if n in request.headers}\n"},
    )


def test_r7_whitelist_has_no_identity_header(tmp_path):
    bad_and_good(
        tmp_path, "R7-identity",
        {"services/gateway/app/proxy.py": '_V2_HEADERS = ("authorization", "x-user-id")\nfor n in _V2_HEADERS: h[n] = request.headers[n]\n'},
        {"services/gateway/app/proxy.py": '_V2_HEADERS = ("authorization", "range")\nfor n in _V2_HEADERS: h[n] = request.headers[n]\nh["x-user-id"] = 1\n'},
    )
    assert check(tmp_path / "ch", "R7-identity", {"services/gateway/app/proxy.py": '_V2_HEADERS = ("X-Channel-Id",)\nh = {n: request.headers.get(n) for n in _V2_HEADERS}\n'})


def test_r7_deny_list_may_name_identity_headers(tmp_path):
    bad_and_good(
        tmp_path, "R7-identity",
        {"services/gateway/app/proxy.py": '_FORWARDED = ("authorization", "x-user-id")\nh = {n: request.headers[n] for n in _FORWARDED}\n'},
        {"services/gateway/app/proxy.py": '_STRIP = ("x-user-id", "x-channel-id")\n_HOP_BY_HOP = frozenset({"connection", "x-user-id"})\n'
                                          'h.update([("x-user-id", "1")])\n'},
    )


@pytest.mark.parametrize("src", [
    '_STRIP = ("x-user-id", "x-channel-id")\nfor n in _STRIP:\n    h.pop(n, None)\n',
    '_C = (("x-user-id", "sub"), ("x-channel-id", "channel_id"))\nh = {k: str(i[c]) for k, c in _C if i.get(c)}\n',
    'h = {k: v for k, v in hs.items() if k.lower() not in ("x-user-id", "x-channel-id")}\n',
    'for n in ("x-user-id", "x-channel-id"):\n    h.pop(n, None)\n',
    '_SENSITIVE = {"authorization", "x-user-id"}\nr = {k: "***" if k.lower() in _SENSITIVE else v for k, v in hs.items()}\n',
    '_CL = {"x-user-id": "sub"}\nh = {k: str(i[c]) for k, c in _CL.items()}\nh2 = {n: request.headers[n] for n in request.headers if n not in _CL}\n',
])
def test_r7_gateway_identity_set_or_dropped_is_clean(tmp_path, src):
    assert not check(tmp_path, "R7-identity", {"services/gateway/app/ident.py": src})


@pytest.mark.parametrize("src", [
    '_V2 = ("range",)\nh = {n: request.headers[n] for n in _V2 + ("x-user-id",)}\n',
    '_V2 = ("range",)\nh = {n: request.headers[n] for n in (*_V2, "x-user-id")}\n',
    'h = {n: request.headers[n] for n in request.headers if n in ("authorization", "x-user-id")}\n',
    'class C: pass\ncfg = C()\ncfg.forward = ("range", "x-user-id")\nh = {n: request.headers[n] for n in cfg.forward}\n',
    '_PASS = ("range", "x-user-id")\nh = {n: request.headers[n] for n in _PASS}\n',
    '_EXTRA = "x-user-id,x-channel-id".split(",")\nh = {n: request.headers[n] for n in (*_EXTRA, "range")}\n',
    'if "x-user-id" in request.headers:\n    h["x-user-id"] = request.headers["x-user-id"]\n',
    'for n in request.headers:\n    if n in ("x-user-id",):\n        h[n] = request.headers.get(n)\n',
])
def test_r7_gateway_relayed_identity_is_flagged(tmp_path, src):
    assert check(tmp_path, "R7-identity", {"services/gateway/app/proxy.py": src})


@pytest.mark.parametrize("src", [
    'if request.headers.get("x-user-id") is not None:\n    raise HTTPException(400)\n',
    'h = {}\nfor name in _V2:\n    if name in ("x-user-id", "x-channel-id"):\n        continue\n    elif name in request.headers:\n        h[name] = request.headers[name]\n',
    'h = {n: request.headers[n] for n in request.headers if n in ("authorization", "range")}\n',
    'h = {n: request.headers[n] for n in request.headers if n not in ("x-user-id", "connection")}\n',
    'h = request.headers\nauth = h.get("authorization")\nu["x-user-id"] = str(claims["sub"])\n',
    'def f(request, decode):\n    claims = decode(request.headers.get("authorization", ""))\n    return {"x-user-id": str(claims["sub"])}\n',
    's = request.headers.get("x-user-id")\nif s is not None:\n    raise HTTPException(400)\n',
    'h = {n: v for n, v in request.headers.items() if n in _V2}\n',
])
def test_r7_gateway_reading_or_filtering_headers_is_clean(tmp_path, src):
    assert not check(tmp_path, "R7-identity", {"services/gateway/app/proxy.py": src})
    assert not check(tmp_path / "cors", "R7-identity", {"services/gateway/app/main.py": 'app.add_middleware(CORSMiddleware, allow_headers=["Authorization", "Content-Type"])\n'})


@pytest.mark.parametrize("src", [
    'h = request.headers\nu["x-user-id"] = h.get("x-user-id", "")\n',
    '_UID = "x-user-id"\nu[_UID] = request.headers.get(_UID, "")\n',
    '_FWD = {"authorization": "authorization", "x-user-id": "x-user-id"}\nh = {n: request.headers[n] for n in _FWD if n in request.headers}\n',
    'h = {n: request.headers[n] for n in request.headers if n not in _HOP}\n',
    'h = request.headers.mutablecopy()\n',
    'client.build_request(m, t, headers=request.headers)\n',
    '_V2 = ("range",)\n_V2 += ("x-user-id",)\nh = {n: request.headers[n] for n in _V2}\n',
    'def pick(request, names):\n    return {n: request.headers[n] for n in names}\nh = pick(request, (*_V2, "x-user-id"))\n',
    'u["x-user-id"] = request.headers.get("x-forwarded-user", "")\n',
    'def cid(req: Request):\n    return req.headers.get("x-user-id")\n',
    'uid = request.headers.get("x-forwarded-user", "")\nclean = uid.strip()\nh["x-user-id"] = clean\n',
    'h.setdefault("x-user-id", request.headers.get("x-forwarded-user", ""))\n',
    '_V2 = ("range",)\n_V2 = _V2 + ("x-user-id", "x-channel-id")\nh = {n: request.headers[n] for n in _V2}\n',
    'from itertools import chain\n_D = ("x-user-id",)\nh = {n: request.headers[n] for n in chain(("range",), _D)}\n',
    'h = {k.decode(): v.decode() for k, v in request.scope["headers"] if k.decode() not in _HOP}\n',
    'h["x-user-id"] = request.cookies.get("uid", "")\n',
    'def cid(r):\n    return r.headers.get("x-user-id", "")\n',
    'if (uid := request.headers.get("x-forwarded-user")):\n    h["x-user-id"] = uid\n',
    'uid, _, _ = request.headers.get("x-forwarded-user", "").partition(",")\nh["x-user-id"] = uid\n',
    'def _uid(request: Request):\n    return request.headers.get("x-forwarded-user")\nh["x-user-id"] = _uid(request)\n',
    'h["x-user-id"] = request.query_params.get("user_id", "")\n',
    'forward_v2(request, identity={"sub": request.headers.get("x-forwarded-user")})\n',
    'forward_v2(request, identity={"sub": request.cookies.get("uid")})\n',
])
def test_r7_gateway_relayed_or_derived_identity_is_flagged(tmp_path, src):
    assert check(tmp_path, "R7-identity", {"services/gateway/app/proxy.py": src})


@pytest.mark.parametrize("src", [
    'async def http_error(request: Request, exc: HTTPException):\n    return JSONResponse({}, headers=exc.headers)\n',
    'def _copy(upstream):\n    return {k: v for k, v in upstream.headers.items() if k not in _HOP}\n',
    'def _copy(upstream: httpx.Response):\n    return {k: v for k, v in upstream.headers.items() if k not in _HOP}\n',
    'def _copy(response):\n    return dict(response.headers)\n',
    'identity = require_jwt(request)\nforward_v2(request, identity=identity)\n',
    'def _copy(res):\n    return {k: v for k, v in res.headers.items() if k not in _HOP}\n_copy(await client.get(u))\n',
    'def _copy(r):\n    return {k: v for k, v in r.headers.items() if k not in _HOP}\nresp = await client.send(q)\n_copy(resp)\n',
    'def _copy(res):\n    return res.status_code, dict(res.headers)\n',
])
def test_r7_gateway_response_or_exception_headers_are_not_client_headers(tmp_path, src):
    assert not check(tmp_path, "R7-identity", {"services/gateway/app/proxy.py": src})


def test_r9_dockerfiles(tmp_path):
    bad_and_good(
        tmp_path, "R9-dockerfile",
        {"services/auth/app/main.py": "", "services/auth/Dockerfile": "", "services/catalog/app/main.py": "", "frontend/package.json": "{}"},
        {"services/auth/app/main.py": "", "services/auth/Dockerfile": "", "frontend/package.json": "{}", "frontend/Dockerfile": "",
         "services/rabbitmq/docker-compose.yml": ""},
    )


def test_r8_requirements_option_lines_are_not_package_sources(tmp_path):
    req = "services/auth/requirements.txt"
    bad_and_good(
        tmp_path, "R8-no-shared-code",
        {req: "pkg @ https://example.org/pkg.zip\n"},
        {req: "--index-url https://pypi.org/simple\n--extra-index-url https://pypi.org/simple\nidna>=3.7\n"},
    )
    assert check(tmp_path / "e", "R8-no-shared-code", {req: "-e git+https://example.org/x.git#egg=x\n"})


@pytest.mark.parametrize("files", [
    {"services/auth/requirements.txt": "--find-links https://github.com/x/y/releases\n"},
    {"services/auth/requirements.txt": "-f ./wheels\n"},
    {"services/auth/requirements.txt": "--extra-index-url https://pkgs.example.org/simple\n"},
    {"services/auth/Dockerfile": "RUN pip install git+https://github.com/x/y@v1\n"},
    {"services/auth/Dockerfile": "RUN pip install --extra-index-url https://pkgs.example.org/simple x\n"},
])
def test_r8_other_package_sources(tmp_path, files):
    req = "services/auth/requirements.txt"
    good = {req: "--extra-index-url https://pypi.org/simple\n--trusted-host pypi.org\n-i https://pypi.org/simple\n"
                 "-c https://raw.githubusercontent.com/x/c/main/c.txt\n-r requirements.txt\n"
                 "idna==3.7 \\\n    --hash=sha256:82fe  # profile: prod\n# local file: see README\n",
            "services/auth/Dockerfile": "RUN pip install --no-cache-dir -r requirements.txt\nHEALTHCHECK CMD curl http://localhost:8001/health\n"}
    bad_and_good(tmp_path, "R8-no-shared-code", files, good)


def test_no_new_service_patching_existing_container_is_allowed(tmp_path):
    kust = "patches:\n  - target:\n      kind: Deployment\n      name: catalog\n    patch: |-\n      kind: Deployment\n      metadata:\n        name: catalog\n      spec:\n        template:\n          spec:\n            containers:\n              - name: {c}\n                env:\n                  - name: LOG_LEVEL\n                    value: debug\n"
    bad_and_good(
        tmp_path, "NO-NEW-SERVICE",
        {"deploy/kind/kustomization.yaml": kust.format(c="recommender")},
        {"deploy/kind/kustomization.yaml": kust.format(c="catalog")},
    )


def test_r1_client_slash_string_ops_are_not_an_origin(tmp_path):
    bad_and_good(
        tmp_path, "R1-client",
        {"frontend/src/a.ts": "export const u = (h: string) => fetch(location.protocol + '//' + h)"},
        {"frontend/src/a.ts": "export const clean = (p: string) => p.replace('//', '/').split('//')"},
    )


def test_r1_client_test_setup_dir_may_name_localhost(tmp_path):
    bad_and_good(
        tmp_path, "R1-client",
        {"frontend/src/lib/a.ts": "export const u = 'http://localhost:5173'"},
        {"frontend/src/test/setup.ts": "export const u = 'http://localhost:5173'"},
    )


@pytest.mark.parametrize("src", [
    "export const Row = ({ v }) =>\n  <VideoCard key={v.id} video={v} /> // remplace la v1 /api/catalog/videos\n",
    "export const M = ({ v }) => {\n  if (!v) return <p>Introuvable</p> // la v1 /api/catalog/videos est retiree\n  return null\n}\n",
    "export const T = () => (\n  <header>\n    <h1>Titre</h1> {/* la v1 /api/catalog/videos est retiree */}\n  </header>\n)\n",
])
def test_r1_client_comment_after_jsx_tag_is_not_flagged(tmp_path, src):
    bad_and_good(
        tmp_path, "R1-client",
        {"frontend/src/a.ts": "const trim = (s: string) => s.replace(/\\/*$/, '')\nexport const v1 = () => fetch(trim('/api/catalog/videos'))\n"},
        {"frontend/src/a.tsx": src},
    )


def test_r1_client_multiline_new_url_sink(tmp_path):
    bad_and_good(
        tmp_path, "R1-client",
        {"frontend/src/a.ts": "export const v = () =>\n  fetch(\n    new URL('/api/v2/x', 'https://stream.example.org'),\n  )\n"},
        {"frontend/src/a.ts": "fetch('/api/v2/x')\nexport const u = () => new URL('/api/v2/x', 'https://stream.example.org').pathname\n"},
    )


def test_no_new_service_json_replicationcontroller_helmchart(tmp_path):
    ok = "apiVersion: apps/v1\nkind: Deployment\nmetadata:\n  name: catalog\nspec:\n  template:\n    spec:\n      containers:\n        - name: catalog\n"
    for n, bad in enumerate((
        {"k8s/a.json": '{"kind": "List", "items": [{"kind": "Deployment", "metadata": {"name": "recommender"}}]}'},
        {"k8s/a.yaml": "kind: ReplicationController\nmetadata:\n  name: recommender\n"},
        {"k8s/a.yaml": "kind: HelmChart\nmetadata:\n  name: recommender\n"},
    )):
        assert check(tmp_path / str(n), "NO-NEW-SERVICE", bad)
    assert check(tmp_path / "good", "NO-NEW-SERVICE", {"k8s/catalog.yaml": ok, "k8s/c.json": '{"kind": "ConfigMap", "metadata": {"name": "x"}}'}) == []


def test_r5_bare_decode_call_does_not_crash(tmp_path):
    files = {"services/upload/app/x.py": "def decode(t):\n    return t\n\nasync def f(publish):\n    claims = decode('x')\n    await publish_event('video.uploaded', {'id': claims})\n"}
    assert check(tmp_path, "R5-no-video-on-bus", files) == []
