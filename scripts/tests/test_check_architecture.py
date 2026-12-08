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
    ex = await ch.declare_exchange("{ex}", 1)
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
