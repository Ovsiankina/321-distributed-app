"""Mutation test of scripts/check_architecture.py: each architecture violation is applied alone to a
temp copy of the real repo, and the lint must exit non-zero. A mutation that exits 0 is a hole in the gate.

Runs under pytest, or standalone: `python scripts/tests/test_mutations.py`.
"""
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts/check_architecture.py"
IGNORE = shutil.ignore_patterns(".git", ".claude", ".venv", "node_modules", "dist", "__pycache__", ".pytest_cache", "docs", "*.mp4")
HAS_REPO = (ROOT / "services").is_dir() and (ROOT / "k8s").is_dir() and (ROOT / "docs/api").is_dir()


def sub(rel, old, new):
    def f(root):
        p = root / rel
        t = p.read_text()
        assert old in t, (rel, old)
        p.write_text(t.replace(old, new, 1))
    return f


def add(rel, text):
    def f(root):
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text((p.read_text() if p.exists() else "") + text)
    return f


KUST = "deploy/kind/kustomization.yaml"
SIDECAR = "apiVersion: apps/v1\nkind: Deployment\nmetadata:\n  name: catalog\nspec:\n  template:\n    spec:\n      containers:\n        - name: recommender\n          image: stream321/recommender:1\n"
ind = lambda t, n: "".join(" " * n + l + "\n" for l in t.splitlines())

both = lambda *fs: (lambda root: [f(root) for f in fs])
V2, GMAIN = "services/gateway/app/routers/v2.py", "services/gateway/app/main.py"
CATR, CMAIN = "services/catalog/app/routers/catalog.py", "services/catalog/app/main.py"
HELPER = "    identity = require_jwt(request) if needs_jwt else None\n"
CATCH_ALL = '@router.api_route("/catalog/{path:path}"'
TRY = lambda handler: sub(V2, HELPER, "    try:\n        identity = require_jwt(request) if needs_jwt else None\n    except HTTPException as exc:\n" + handler)

MUTATIONS = {
 "R1 ingress: /stream routed straight to media": add("k8s/ingress/ingress.yaml",
   "          - path: /stream\n            pathType: Prefix\n            backend:\n              service:\n                name: media\n                port:\n                  number: 8003\n"),
 "R1 ingress: Ingress defaultBackend sends unmatched traffic to media": sub("k8s/ingress/ingress.yaml", "  rules:\n",
   "  defaultBackend:\n    service:\n      name: media\n      port:\n        number: 8003\n  rules:\n"),
 "R1 ingress: defaultBackend with port before name": sub("k8s/ingress/ingress.yaml", "  rules:\n",
   "  defaultBackend:\n    service:\n      port:\n        number: 8003\n      name: media\n  rules:\n"),
 "R1 ingress: defaultBackend in flow style": sub("k8s/ingress/ingress.yaml", "  rules:\n",
   "  defaultBackend: {service: {name: media, port: {number: 8003}}}\n  rules:\n"),
 "R1 ingress: defaultBackend added by a kind overlay patch": add("deploy/kind/kustomization.yaml",
   "  - target:\n      kind: Ingress\n      name: stream321\n    patch: |-\n      - op: add\n        path: /spec/defaultBackend\n        value:\n          service:\n            name: media\n            port:\n              number: 8003\n"),
 "R1 ingress: /stream path to media added by a kind overlay patch": add("deploy/kind/kustomization.yaml",
   "  - target:\n      kind: Ingress\n      name: stream321\n    patch: |-\n      - op: add\n        path: /spec/rules/0/http/paths/0\n        value:\n          path: /stream\n          pathType: Prefix\n          backend:\n            service:\n              name: media\n              port:\n                number: 8003\n"),
 "R1 ingress: kind overlay JSON patch retargets the Ingress backend service name": add("deploy/kind/kustomization.yaml", "  - target:\n      kind: Ingress\n      name: stream321\n    patch: |-\n      - op: replace\n        path: /spec/rules/0/http/paths/0/backend/service/name\n        value: media\n"),
 "R1 ingress: catalog Deployment gets hostPort": sub("k8s/apps/catalog.yaml", "containerPort: 8002", "containerPort: 8002\n              hostPort: 8002"),
 "R1 ingress: Gateway API HTTPRoute sends /stream to media": add("k8s/ingress/route.yaml", "apiVersion: gateway.networking.k8s.io/v1\nkind: HTTPRoute\nmetadata:\n  name: stream\nspec:\n  parentRefs:\n    - name: traefik\n  rules:\n    - matches:\n        - path:\n            type: PathPrefix\n            value: /stream\n      backendRefs:\n        - name: media\n          port: 8003\n"),
 "R1 ingress: kind overlay turns catalog Service into NodePort": add("deploy/kind/kustomization.yaml",
   "  - target:\n      kind: Service\n      name: catalog\n    patch: |-\n      - op: replace\n        path: /spec/type\n        value: NodePort\n"),
 "R1 client: SPA fetches a service by host:port": add("frontend/src/lib/direct.ts", "export const thumbs = () => fetch('http://localhost:8002/health')\n"),
 "R1 client: SPA streams from another origin (protocol-relative URL)": add("frontend/src/lib/direct.ts",
   "export const direct = (id: string) => fetch('//media.stream321.local/api/stream/' + id)\n"),
 "R1 client: SPA fetches a template-literal protocol-relative URL": add("frontend/src/lib/direct.ts",
   "const MEDIA_HOST = 'media.stream321.local'\nexport const direct = (id: string) => fetch(`//${MEDIA_HOST}/api/v2/stream/${id}`)\n"),
 "R1 client: SPA opens a WebSocket on a media host": add("frontend/src/lib/direct.ts",
   "export const live = () => new WebSocket('wss://media.stream321.local/api/v2/live')\n"),
 "R1 client: SPA fetch('https://' + HOST + path)": add("frontend/src/lib/direct.ts", "const HOST = 'media.stream321.local'\nexport const direct = (id: string) => fetch('https://' + HOST + '/api/v2/stream/' + id)\n"),
 "R1 client: SPA absolute origin const, url built then fetched": add("frontend/src/lib/direct.ts", "const ORIGIN = 'https://stream.example.org'\nexport const direct = (id: string) => {\n  const url = ORIGIN + '/api/v2/stream/' + id\n  return fetch(url)\n}\n"),
 "R1 client: SPA WebSocket('wss://' + HOST)": add("frontend/src/lib/direct.ts", "const HOST = 'media.stream321.local'\nexport const live = () => new WebSocket('wss://' + HOST + '/api/v2/live')\n"),
 "R1 client: SPA fetch(location.protocol + '//' + HOST)": add("frontend/src/lib/direct.ts", "const MEDIA_HOST = 'media.stream321.local'\nexport const direct = (id: string) => fetch(location.protocol + '//' + MEDIA_HOST + '/api/v2/stream/' + id)\n"),
 "R1 client: SPA const m3u8 on another origin assigned to video.src": add("frontend/src/lib/direct.ts", "const SRC = 'https://media.example.org/hls/1/master.m3u8'\nexport const play = (v: HTMLVideoElement) => {\n  v.src = SRC\n}\n"),
 "R1 client: SPA hls.loadSource on another origin": add("frontend/src/lib/direct.ts", "export const play = (hls: { loadSource(u: string): void }) => hls.loadSource('https://media.example.org/hls/1/master.m3u8')\n"),
 "R1 client: SPA <video src={SRC}> with absolute mp4": add("frontend/src/components/Direct.tsx", "const SRC = 'https://cdn.example.org/videos/1/720p.mp4'\nexport const Direct = () => <video src={SRC} controls />\n"),
 "R1 client: SPA test-named file fetches a non-v2 path behind a host": add("frontend/src/lib/direct.spec.ts", "export const direct = () => fetch('http://localhost/api/catalog/videos')\n"),
 "R1 client: SPA origin kept in an object property, then fetched": add("frontend/src/lib/direct.ts", "const cfg = { origin: 'https://stream.example.org' }\nexport const direct = (id: string) => fetch(`${cfg.origin}/api/v2/stream/${id}`)\n"),
 "R1 client: SPA new URL(path, absolute origin) then fetched": add("frontend/src/lib/direct.ts", "export const direct = (id: string) => {\n  const u = new URL(`/api/v2/stream/${id}`, 'https://stream.example.org')\n  return fetch(u)\n}\n"),
 "R1 client: v1 call hidden after a regex literal holding '/*'": add("frontend/src/lib/direct.ts", "const trim = (s: string) => s.replace(/\\/*$/, '')\nexport const v1 = () => fetch(trim('/api/catalog/videos'))\n"),
 "R1 client: v1 call after an apostrophe in JSX text and a comment": add("frontend/src/components/Hint.tsx", "export const Hint = () => (\n  <p>Aujourd'hui {/* x */}</p>\n)\nexport const v1 = () => fetch('/api/catalog/videos')\n"),
 "R1 client: SPA fetch(new URL(path, absolute origin)) wrapped over three lines": add("frontend/src/lib/direct.ts", "export const videos = () =>\n  fetch(\n    new URL('/api/v2/catalog/videos', 'https://stream.example.org'),\n  )\n"),
 "R1 client: SPA nginx proxies to catalog": sub("frontend/nginx.conf", "location / {", "location /catalog/ { proxy_pass http://catalog:8002; }\n    location / {"),
 "R2: media calls catalog with http.client, URL from env": add("services/upload/app/peer.py",
   "import http.client, os\n\ndef title(video_id):\n    c = http.client.HTTPConnection(os.environ['PEER_HOST'], 8002)\n    c.request('GET', '/api/catalog/videos/' + video_id)\n    return c.getresponse().read()\n"),
 "R2: auth calls catalog with `import urllib` + urlopen": add("services/auth/app/peer.py",
   "import os, urllib\n\ndef exists(video_id):\n    return urllib.request.urlopen(os.environ['PEER'] + video_id).status == 200\n"),
 "R2: media talks to catalog over raw TCP (asyncio.open_connection)": add("services/upload/app/peer.py",
   "import asyncio\n\n\nasync def title(video_id):\n    r, w = await asyncio.open_connection('catalog', 8002)\n    w.write(f'GET /api/catalog/videos/{video_id} HTTP/1.0\\r\\n\\r\\n'.encode())\n    return await r.read()\n"),
 "R2: media opens a raw TCP socket via `from socket import socket`": add("services/upload/app/peer.py",
   "from socket import socket\n\n\ndef title(video_id):\n    s = socket()\n    s.connect(('catalog', 8002))\n    return s.recv(65536)\n"),
 "R2: media connects with anyio.connect_tcp": add("services/upload/app/peer.py",
   "import anyio\n\n\nasync def title(video_id):\n    async with await anyio.connect_tcp('catalog', 8002) as c:\n        return await c.receive()\n"),
 "R2: media uses `import socket as so`": add("services/upload/app/peer.py",
   "import socket as so\n\n\ndef title(video_id):\n    c = so.socket()\n    c.connect(('catalog', 8002))\n    return c.recv(65536)\n"),
 "R2: media calls catalog with urllib3, URL from env": lambda root: (add("services/upload/requirements.txt", "urllib3==2.2.3\n")(root), add("services/upload/app/peer.py", "import os\n\nimport urllib3\n\n\ndef title(video_id):\n    return urllib3.request('GET', os.environ['PEER'] + video_id).data\n")(root)),
 "R2: media loads httpx through importlib": add("services/upload/app/peer.py", "import importlib\nimport os\n\n\ndef title(video_id):\n    return importlib.import_module('httpx').get(os.environ['PEER'] + video_id).text\n"),
 "R4 k8s: catalog reads Base Auth through a new env name": sub("k8s/apps/catalog.yaml", "            - name: AMQP_USER",
   "            - name: REPORTING_DATABASE_URL\n              value: mariadb+pymysql://auth:secret@auth-db:3306/auth\n            - name: AMQP_USER"),
 "R4 k8s: second workload in media.yaml mounts media-videos": add("k8s/apps/media.yaml",
   "---\napiVersion: apps/v1\nkind: Deployment\nmetadata:\n  name: thumbnailer\nspec:\n  template:\n    spec:\n      volumes:\n        - name: videos\n          persistentVolumeClaim:\n            claimName: media-videos\n"),
 "R4 compose: catalog mounts the media volume by name": sub("services/catalog/docker-compose.yml", "volumes:\n  catalog-mariadb-data:",
   "volumes:\n  media-videos:\n    name: upload_media-videos\n  catalog-mariadb-data:"),
 "R4 code: catalog code queries Auth's database": add("services/catalog/app/reporting.py",
   "import os\n\nfrom sqlalchemy import create_engine, text\n\n\ndef favorites_count():\n    engine = create_engine(os.environ['AUTH_DATABASE_URL'])\n    with engine.connect() as c:\n        return c.execute(text('select count(*) from favorites')).scalar()\n"),
 "R4 code: catalog hard-codes Auth's DSN": add("services/catalog/app/reporting.py",
   "from sqlalchemy import create_engine, text\n\n\ndef favorites_count():\n    engine = create_engine('mariadb+pymysql://auth:secret@auth-db:3306/auth')\n    with engine.connect() as c:\n        return c.execute(text('select count(*) from favorites')).scalar()\n"),
 "R4 compose: catalog reads the Auth DB through host.docker.internal": sub("services/catalog/docker-compose.yml", "    environment:\n", "    environment:\n      REPORTING_DSN: mariadb+pymysql://auth:secret@host.docker.internal:3306/auth\n"),
 "R4 compose: auth bind-mounts ../upload/data": sub("services/auth/docker-compose.yml", "    environment:\n", "    volumes:\n      - ../upload/data:/videos:ro\n    environment:\n"),
 "R5: media ships the MP4 on the bus as mp4_base64": sub("services/upload/app/routers/upload.py", '        "qualities": ["360p", "720p"],', '        "qualities": ["360p", "720p"],\n        "mp4_base64": base64.b64encode(final.read_bytes()).decode(),'),
 "R5: media ships the video on the bus as video_b64": sub("services/upload/app/routers/upload.py", '        "qualities": ["360p", "720p"],', '        "qualities": ["360p", "720p"],\n        "video_b64": base64.b64encode(final.read_bytes()).decode(),'),
 "R5: media ships the video on the bus as payload_base64": sub("services/upload/app/routers/upload.py", '        "qualities": ["360p", "720p"],', '        "qualities": ["360p", "720p"],\n        "payload_base64": base64.b64encode(final.read_bytes()).decode(),'),
 "R5: video on the bus under key payload": sub("services/upload/app/routers/upload.py", '        "qualities": ["360p", "720p"],', '        "qualities": ["360p", "720p"],\n        "payload": base64.b64encode(final.read_bytes()).decode(),'),
 "R5: video bytes as video_file_bytes": sub("services/upload/app/routers/upload.py", '        "qualities": ["360p", "720p"],', '        "qualities": ["360p", "720p"],\n        "video_file_bytes": final.read_bytes().hex(),'),
 "R5: video as video_binary": sub("services/upload/app/routers/upload.py", '        "qualities": ["360p", "720p"],', '        "qualities": ["360p", "720p"],\n        "video_binary": final.read_bytes().hex(),'),
 "R5: video as video_raw_content": sub("services/upload/app/routers/upload.py", '        "qualities": ["360p", "720p"],', '        "qualities": ["360p", "720p"],\n        "video_raw_content": final.read_bytes().hex(),'),
 "R5: video added by subscript payload['video']": sub("services/upload/app/routers/upload.py", "    try:\n        await messaging.publish_event", '    payload["video"] = base64.b64encode(final.read_bytes()).decode()\n    try:\n        await messaging.publish_event'),
 "R5: video added by payload.update(video_bytes=...)": sub("services/upload/app/routers/upload.py", "    try:\n        await messaging.publish_event", "    payload.update(video_bytes=base64.b64encode(final.read_bytes()).decode())\n    try:\n        await messaging.publish_event"),
 "R5: raw MP4 as the AMQP Message body": add("services/upload/app/ship.py", 'import aio_pika\n\n\nasync def ship(exchange, final):\n    await exchange.publish(aio_pika.Message(body=final.read_bytes()), routing_key="video.uploaded")\n'),
 "R5: video added by dict(payload, video_bytes=...)": sub("services/upload/app/routers/upload.py", "    try:\n        await messaging.publish_event", "    payload = dict(payload, video_bytes=base64.b64encode(final.read_bytes()).decode())\n    try:\n        await messaging.publish_event"),
"R5: video read into a variable first, then put in the payload": sub("services/upload/app/routers/upload.py", "    payload = {\n", '    encoded = base64.b64encode(final.read_bytes()).decode()\n    payload = {\n        "clip": encoded,\n'),
  "R5: video added by payload |=": sub("services/upload/app/routers/upload.py", "    try:\n        await messaging.publish_event", '    payload |= {"clip": base64.b64encode(final.read_bytes()).decode()}\n' + "    try:\n        await messaging.publish_event"),
  "R5: video added by payload.setdefault": sub("services/upload/app/routers/upload.py", "    try:\n        await messaging.publish_event", '    payload.setdefault("clip", base64.b64encode(final.read_bytes()).decode())\n' + "    try:\n        await messaging.publish_event"),
  "R5: raw MP4 as the AMQP body through a variable": add("services/upload/app/ship.py", 'import aio_pika\n\n\nasync def ship(exchange, final):\n    body = final.read_bytes()\n    await exchange.publish(aio_pika.Message(body=body), routing_key="video.uploaded")\n'),
  "R5: uploaded file read into the payload (await file.read())": sub("services/upload/app/routers/upload.py", "    try:\n        await messaging.publish_event", '    await file.seek(0)\n    payload["clip"] = (await file.read()).hex()\n' + "    try:\n        await messaging.publish_event"),
  "R5: file read in a helper that returns it": lambda root: (sub("services/upload/app/routers/upload.py", "def apply_rejection(", "def _encode(path) -> str:\n    return base64.b64encode(path.read_bytes()).decode()\n\n\ndef apply_rejection(")(root), sub("services/upload/app/routers/upload.py", "    try:\n        await messaging.publish_event", '    payload["clip"] = _encode(final)\n' + "    try:\n        await messaging.publish_event")(root)),
  "R5: file read into a walrus": sub("services/upload/app/routers/upload.py", "    try:\n        await messaging.publish_event", '    if (clip := final.read_bytes()):\n        payload["clip"] = clip.hex()\n' + "    try:\n        await messaging.publish_event"),
  "R5: 64 KiB of the stored video on the bus": sub("services/upload/app/routers/upload.py", "    try:\n        await messaging.publish_event", '    with final.open("rb") as fh:\n        excerpt = fh.read(65536)\n    payload["clip"] = excerpt.hex()\n' + "    try:\n        await messaging.publish_event"),
  "R5: video sent as 64 KiB parts in a loop": sub("services/upload/app/routers/upload.py", "    try:\n        await messaging.publish_event", '    with final.open("rb") as fh:\n        while True:\n            part = fh.read(65536)\n            if not part:\n                break\n            await messaging.publish_event("video.uploaded", {**payload, "part": part.hex()})\n' + "    try:\n        await messaging.publish_event"),
  "R5: small raw read put in the payload": sub("services/upload/app/routers/upload.py", "    try:\n        await messaging.publish_event", '    with final.open("rb") as fh:\n        head = fh.read(12)\n    payload["head"] = head.hex()\n' + "    try:\n        await messaging.publish_event"),
 "R6: v1 route back in the Gateway": add("services/gateway/app/routers/fallback.py",
   "\n\n@router.get(\"/api/catalog/videos\")\ndef v1_again():\n    return {}\n"),
 "R6: service declares v2 with a split prefix": add("services/catalog/app/routers/catalog.py",
   "\n\nv2 = APIRouter(prefix=\"/api\")\n\n\n@v2.get(\"/v2/catalog/extra\")\ndef extra():\n    return {}\n"),
 "R6: service declares v2 through a constant prefix": add("services/catalog/app/routers/catalog.py",
   "\n\nV2_PREFIX = \"/api/v2/catalog\"\nv2 = APIRouter(prefix=V2_PREFIX)\n\n\n@v2.get(\"/extra\")\ndef extra():\n    return {}\n"),
 "R6: service declares v2 through an annotated constant prefix": add("services/catalog/app/routers/catalog.py",
   "\n\nV2_PREFIX: str = \"/api/v2/catalog\"\nv2 = APIRouter(prefix=V2_PREFIX)\n\n\n@v2.get(\"/extra\")\ndef extra():\n    return {}\n"),
 "R6: service declares v2 through a concatenated prefix": add("services/catalog/app/routers/catalog.py",
   "\n\nv2 = APIRouter(prefix=\"/api\" + \"/v2/catalog\")\n\n\n@v2.get(\"/extra\")\ndef extra():\n    return {}\n"),
 "R6: service mounts a /v2 router under include_router(prefix='/api')": lambda root: (
     add("services/catalog/app/routers/catalog.py", "\n\nv2 = APIRouter(prefix=\"/v2/catalog\")\n\n\n@v2.get(\"/extra\")\ndef extra():\n    return {}\n")(root),
     add("services/catalog/app/main.py", "\napp.include_router(catalog.v2, prefix=\"/api\")\n")(root)),
 "R6: service declares v2 through an f-string prefix": add("services/catalog/app/routers/catalog.py",
   "\n\nVER = \"v2\"\nv2 = APIRouter(prefix=f\"/api/{VER}/catalog\")\n\n\n@v2.get(\"/extra\")\ndef extra():\n    return {}\n"),
 "R6: service declares v2 through a constant imported from config": lambda root: (
     add("services/catalog/app/config.py", "\nV2_PREFIX = \"/api/v2/catalog\"\n")(root),
     add("services/catalog/app/routers/catalog.py", "\n\nfrom ..config import V2_PREFIX  # noqa: E402\n\nv2 = APIRouter(prefix=V2_PREFIX)\n\n\n@v2.get(\"/extra\")\ndef extra():\n    return {}\n")(root)),
 "R6: service mounts an imported v2 router under /api": lambda root: (
     add("services/catalog/app/routers/catalog.py", "\n\nv2 = APIRouter()\n\n\n@v2.get(\"/v2/catalog/extra\")\ndef extra():\n    return {}\n")(root),
     add("services/catalog/app/main.py", "\nfrom .routers.catalog import v2 as extra_router  # noqa: E402\n\napp.include_router(extra_router, prefix=\"/api\")\n")(root)),
 "R6: service mounts a router with a /v2 constant prefix under /api": lambda root: (
     add("services/catalog/app/routers/catalog.py", "\n\nPFX = \"/v2/catalog\"\nv2 = APIRouter(prefix=PFX)\n\n\n@v2.get(\"/extra\")\ndef extra():\n    return {}\n")(root),
     add("services/catalog/app/main.py", "\nfrom .routers.catalog import v2 as extra_router  # noqa: E402\n\napp.include_router(extra_router, prefix=\"/api\")\n")(root)),
 "R6: Gateway v1 route mounted under include_router(prefix='/api')": lambda root: (
     add("services/gateway/app/routers/legacy.py", "from fastapi import APIRouter\n\nrouter = APIRouter()\n\n\n@router.get(\"/catalog/videos\")\ndef videos():\n    return []\n")(root),
     sub("services/gateway/app/main.py", "from .routers import fallback, v2", "from .routers import fallback, legacy, v2")(root),
     sub("services/gateway/app/main.py", "app.include_router(v2.router)", "app.include_router(v2.router)\napp.include_router(legacy.router, prefix=\"/api\")")(root)),
 "R6: service declares v2 with a split prefix, methods in a constant": both(
   add(CATR, '\n\nM = ["GET"]\nv2 = APIRouter(prefix="/api")\n\n\n@v2.api_route("/v2/catalog/extra", methods=M)\ndef extra():\n    return {}\n'),
   sub(CMAIN, "app.include_router(catalog.router)", "app.include_router(catalog.router)\napp.include_router(catalog.v2)")),
 "R6: service declares v2 with a split prefix, via add_api_route": both(
   add(CATR, '\n\nv2 = APIRouter(prefix="/api")\n\n\ndef extra():\n    return {}\n\n\nv2.add_api_route("/v2/catalog/extra", extra)\n'),
   sub(CMAIN, "app.include_router(catalog.router)", "app.include_router(catalog.router)\napp.include_router(catalog.v2)")),
 "R6: service mounts a router under a function-local prefix variable": both(
   add(CATR, '\n\nextra_router = APIRouter()\n\n\n@extra_router.get("/extra")\ndef extra():\n    return {}\n'),
   sub(CMAIN, "app.include_router(catalog.router)", 'app.include_router(catalog.router)\n\n\ndef _mount():\n    base = "/api/v2/catalog"\n    app.include_router(catalog.extra_router, prefix=base)\n\n\n_mount()')),
 "R6: service declares v2 through a str.format prefix": add(CATR, '\n\nv2 = APIRouter(prefix="/api/{}/catalog".format("v2"))\n\n\n@v2.get("/extra")\ndef extra():\n    return {}\n'),
 "R6: Gateway v1 route via app.add_api_route": add(GMAIN, '\n\ndef v1_videos():\n    return []\n\n\napp.add_api_route("/api/catalog/videos", v1_videos)\n'),
 "R6: service declares v2 via app.add_route": add(CMAIN, '\n\nasync def extra(request):\n    from fastapi.responses import JSONResponse\n    return JSONResponse({})\n\n\napp.add_route("/api/v2/catalog/extra", extra)\n'),
 "R6: Gateway v1 route via app.add_route": sub(GMAIN, "app.include_router(metrics.router)", 'async def v1_videos(request):\n    from fastapi.responses import JSONResponse\n    return JSONResponse([])\n\n\napp.add_route("/api/catalog/videos", v1_videos)\napp.include_router(metrics.router)'),
 "R6: service declares v2 as a WebSocket route": add(CMAIN, '\n\n@app.websocket("/api/v2/catalog/live")\nasync def live(ws):\n    await ws.accept()\n'),
 "R7: Gateway forwards every client header": sub("services/gateway/app/proxy.py", "    headers = {\n        name: request.headers[name] for name in _V2_HEADERS if name in request.headers\n    }", "    headers = dict(request.headers)"),
 "R7: Gateway whitelists x-user-id": sub("services/gateway/app/proxy.py", '    "authorization",\n', '    "authorization",\n    "x-user-id",\n    "x-channel-id",\n'),
 "R7: Gateway whitelists x-user-id in a second tuple": lambda root: (
     sub("services/gateway/app/proxy.py", "_HOP_BY_HOP =", '_EXTRA = ("x-user-id", "x-channel-id")\n_HOP_BY_HOP =')(root),
     sub("services/gateway/app/proxy.py", "for name in _V2_HEADERS if", "for name in _V2_HEADERS + _EXTRA if")(root)),
 "R7: Gateway whitelists x-user-id in an annotated tuple": lambda root: (
     sub("services/gateway/app/proxy.py", "_V2_HEADERS = (", "_V2_HEADERS: tuple[str, ...] = (")(root), sub("services/gateway/app/proxy.py", '    "authorization",\n', '    "authorization",\n    "x-user-id",\n')(root)),
 "R7: Gateway whitelists x-user-id in a renamed tuple": lambda root: (
     (lambda p: p.write_text(p.read_text().replace("_V2_HEADERS", "_FORWARDED")))(root / "services/gateway/app/proxy.py"),
     sub("services/gateway/app/proxy.py", '    "authorization",\n', '    "authorization",\n    "x-user-id",\n')(root)),
 "R7: Gateway whitelists x-user-id via tuple concatenation": sub("services/gateway/app/proxy.py", "for name in _V2_HEADERS if", 'for name in _V2_HEADERS + ("x-user-id", "x-channel-id") if'),
 "R7: Gateway whitelists x-user-id via starred unpacking": sub("services/gateway/app/proxy.py", "for name in _V2_HEADERS if", 'for name in (*_V2_HEADERS, "x-user-id", "x-channel-id") if'),
 "R7: Gateway whitelists x-user-id by membership": sub("services/gateway/app/proxy.py", "name: request.headers[name] for name in _V2_HEADERS if name in request.headers", 'name: request.headers[name] for name in request.headers if name in ("authorization", "range", "x-user-id")'),
 "R7: Gateway whitelists x-user-id on an attribute": lambda root: (
     sub("services/gateway/app/proxy.py", "_HOP_BY_HOP =", 'class _Cfg:\n    pass\n\n\ncfg = _Cfg()\ncfg.forward = ("authorization", "range", "x-user-id")\n_HOP_BY_HOP =')(root),
     sub("services/gateway/app/proxy.py", "for name in _V2_HEADERS if", "for name in cfg.forward if")(root)),
 "R7: Gateway whitelists x-user-id in an oddly named tuple": lambda root: (
     sub("services/gateway/app/proxy.py", "_HOP_BY_HOP =", '_PASS_UNBLOCKED = ("authorization", "range", "x-user-id")\n_HOP_BY_HOP =')(root),
     sub("services/gateway/app/proxy.py", "for name in _V2_HEADERS if", "for name in _PASS_UNBLOCKED if")(root)),
 "R7: Gateway whitelists x-user-id from a split string": lambda root: (
     sub("services/gateway/app/proxy.py", "_HOP_BY_HOP =", '_EXTRA = "x-user-id,x-channel-id".split(",")\n_HOP_BY_HOP =')(root),
     sub("services/gateway/app/proxy.py", "for name in _V2_HEADERS if", "for name in (*_V2_HEADERS, *_EXTRA) if")(root)),
 "R7: Gateway forwards the client x-user-id": sub("services/gateway/app/proxy.py", '    headers["x-forwarded-prefix"] = forwarded_prefix\n', '    headers["x-forwarded-prefix"] = forwarded_prefix\n    if "x-user-id" in request.headers:\n        headers["x-user-id"] = request.headers["x-user-id"]\n'),
 "R7: Gateway forwards via an alias of request.headers": sub("services/gateway/app/proxy.py", '    headers["x-forwarded-prefix"] = forwarded_prefix\n', '    headers["x-forwarded-prefix"] = forwarded_prefix\n' + '    h = request.headers\n    headers["x-user-id"] = h.get("x-user-id", "")\n'),
 "R7: Gateway forwards x-user-id read through a module constant": lambda root: (
     sub("services/gateway/app/proxy.py", "_HOP_BY_HOP =", '_UID = "x-user-id"\n_HOP_BY_HOP =')(root),
     sub("services/gateway/app/proxy.py", '    headers["x-forwarded-prefix"] = forwarded_prefix\n', '    headers["x-forwarded-prefix"] = forwarded_prefix\n' + '    headers[_UID] = request.headers.get(_UID, "")\n')(root)),
 "R7: Gateway forwards every header minus the hop-by-hop ones": sub("services/gateway/app/proxy.py", "for name in _V2_HEADERS if name in request.headers", "for name in request.headers if name not in _HOP_BY_HOP"),
 "R7: Gateway forwards a mutablecopy of the client headers": sub("services/gateway/app/proxy.py", '    headers["x-forwarded-prefix"] = forwarded_prefix\n', '    headers = request.headers.mutablecopy()\n' + '    headers["x-forwarded-prefix"] = forwarded_prefix\n'),
 "R7: Gateway forwards request.headers as headers=": sub("services/gateway/app/proxy.py", "        headers=headers,\n        content=request.stream()", "        headers=request.headers,\n        content=request.stream()"),
 "R7: Gateway whitelists x-user-id grown by +=": sub("services/gateway/app/proxy.py", "_HOP_BY_HOP =", '_V2_HEADERS += ("x-user-id", "x-channel-id")\n_HOP_BY_HOP ='),
 "R7: Gateway whitelists x-user-id through a helper parameter": lambda root: (
     sub("services/gateway/app/proxy.py", "def _upstream_url(", "def _pick(request, names):\n    return {n: request.headers[n] for n in names if n in request.headers}\n\n\ndef _upstream_url(")(root),
     sub("services/gateway/app/proxy.py", "    headers = {\n        name: request.headers[name] for name in _V2_HEADERS if name in request.headers\n    }\n", '    headers = _pick(request, (*_V2_HEADERS, "x-user-id"))\n')(root)),
 "R7: Gateway forwards x-user-id taken from x-forwarded-user": sub("services/gateway/app/proxy.py", '    headers["x-forwarded-prefix"] = forwarded_prefix\n', '    headers["x-forwarded-prefix"] = forwarded_prefix\n' + '    headers["x-user-id"] = request.headers.get("x-forwarded-user", "")\n'),
 "R7: Gateway whitelists x-user-id in a dict": lambda root: (
     sub("services/gateway/app/proxy.py", "_HOP_BY_HOP =", '_FWD = {"authorization": "authorization", "x-user-id": "x-user-id"}\n_HOP_BY_HOP =')(root),
     sub("services/gateway/app/proxy.py", "for name in _V2_HEADERS if name in request.headers", "for name in _FWD if name in request.headers")(root)),
 "R7: Gateway forwards x-user-id through a renamed request parameter": lambda root: (
     sub("services/gateway/app/proxy.py", "def _upstream_url(", 'def _client_id(req: Request) -> str:\n    return req.headers.get("x-user-id", "")\n\n\ndef _upstream_url(')(root),
     sub("services/gateway/app/proxy.py", '    headers["x-forwarded-prefix"] = forwarded_prefix\n', '    headers["x-forwarded-prefix"] = forwarded_prefix\n' + '    headers["x-user-id"] = _client_id(request)\n')(root)),
 "R7: Gateway forwards a client header through two variables": sub("services/gateway/app/proxy.py", '    headers["x-forwarded-prefix"] = forwarded_prefix\n', '    headers["x-forwarded-prefix"] = forwarded_prefix\n' + '    uid = request.headers.get("x-forwarded-user", "")\n    clean = uid.strip()\n    headers["x-user-id"] = clean\n'),
 "R7: Gateway forwards a client header with setdefault": sub("services/gateway/app/proxy.py", '    headers["x-forwarded-prefix"] = forwarded_prefix\n', '    headers["x-forwarded-prefix"] = forwarded_prefix\n' + '    headers.setdefault("x-user-id", request.headers.get("x-forwarded-user", ""))\n'),
 "R7: Gateway forwards x-user-id taken through a walrus": sub("services/gateway/app/proxy.py", '    headers["x-forwarded-prefix"] = forwarded_prefix\n', '    headers["x-forwarded-prefix"] = forwarded_prefix\n' + '    if (uid := request.headers.get("x-forwarded-user")):\n        headers["x-user-id"] = uid\n'),
 "R7: Gateway forwards x-user-id taken through tuple unpacking": sub("services/gateway/app/proxy.py", '    headers["x-forwarded-prefix"] = forwarded_prefix\n', '    headers["x-forwarded-prefix"] = forwarded_prefix\n' + '    uid, _, _ = request.headers.get("x-forwarded-user", "").partition(",")\n    headers["x-user-id"] = uid\n'),
 "R7: Gateway forwards x-user-id returned by a helper": both(
   sub("services/gateway/app/proxy.py", "def _upstream_url(", 'def _uid(request: Request) -> str:\n    return request.headers.get("x-forwarded-user", "")\n\n\ndef _upstream_url('),
   sub("services/gateway/app/proxy.py", '    headers["x-forwarded-prefix"] = forwarded_prefix\n', '    headers["x-forwarded-prefix"] = forwarded_prefix\n' + '    headers["x-user-id"] = _uid(request)\n')),
 "R7: Gateway forwards x-user-id taken from the query string": sub("services/gateway/app/proxy.py", '    headers["x-forwarded-prefix"] = forwarded_prefix\n', '    headers["x-forwarded-prefix"] = forwarded_prefix\n' + '    headers["x-user-id"] = request.query_params.get("user_id", "")\n'),
 "R7: Gateway forwards identity= built from a client header": sub(V2, "        timeout_seconds=config.catalog_timeout_seconds(),\n    )", '        timeout_seconds=config.catalog_timeout_seconds(),\n        identity={"sub": request.headers.get("x-forwarded-user", "anonyme")},\n    )'),
 "R7: Gateway forwards identity= built from a cookie": sub(V2, "        timeout_seconds=config.catalog_timeout_seconds(),\n    )", '        timeout_seconds=config.catalog_timeout_seconds(),\n        identity={"sub": request.cookies.get("uid", "anonyme")},\n    )'),
 "R7: Gateway whitelists x-user-id by reassigning the tuple": sub("services/gateway/app/proxy.py", "_HOP_BY_HOP =", '_V2_HEADERS = _V2_HEADERS + ("x-user-id", "x-channel-id")\n_HOP_BY_HOP ='),
 "R7: Gateway whitelists x-user-id through itertools.chain": both(
   sub("services/gateway/app/proxy.py", "import httpx", "from itertools import chain\n\nimport httpx"),
   sub("services/gateway/app/proxy.py", "_HOP_BY_HOP =", '_DEBUG_HEADERS = ("x-user-id", "x-channel-id")\n_HOP_BY_HOP ='),
   sub("services/gateway/app/proxy.py", "for name in _V2_HEADERS if name in request.headers", "for name in chain(_V2_HEADERS, _DEBUG_HEADERS) if name in request.headers")),
 "R7: Gateway forwards every header through request.scope": sub("services/gateway/app/proxy.py", "    headers = {\n        name: request.headers[name] for name in _V2_HEADERS if name in request.headers\n    }\n",
   '    headers = {k.decode("latin-1"): v.decode("latin-1") for k, v in request.scope["headers"] if k.decode("latin-1") not in _HOP_BY_HOP}\n'),
 "R7: Gateway forwards the identity from a client cookie": sub("services/gateway/app/proxy.py", '    headers["x-forwarded-prefix"] = forwarded_prefix\n', '    headers["x-forwarded-prefix"] = forwarded_prefix\n' + '    headers["x-user-id"] = request.cookies.get("uid", "")\n'),
 "R7: Gateway forwards x-user-id read through an unannotated parameter": both(
   sub("services/gateway/app/proxy.py", "def _upstream_url(", 'def _client_id(r):\n    return r.headers.get("x-user-id", "")\n\n\ndef _upstream_url('),
   sub("services/gateway/app/proxy.py", '    headers["x-forwarded-prefix"] = forwarded_prefix\n', '    headers["x-forwarded-prefix"] = forwarded_prefix\n' + '    headers["x-user-id"] = _client_id(request)\n')),
 "R7: Gateway forwards x-user-id read through an HTTPConnection parameter": both(
   sub("services/gateway/app/proxy.py", "import httpx", "import httpx\nfrom starlette.requests import HTTPConnection"),
   sub("services/gateway/app/proxy.py", "def _upstream_url(", 'def _client_id(conn: HTTPConnection) -> str:\n    return conn.headers.get("x-user-id", "")\n\n\ndef _upstream_url('),
   sub("services/gateway/app/proxy.py", '    headers["x-forwarded-prefix"] = forwarded_prefix\n', '    headers["x-forwarded-prefix"] = forwarded_prefix\n' + '    headers["x-user-id"] = _client_id(request)\n')),
 "R7: Gateway forwards x-user-id read through a string-annotated parameter": both(
   sub("services/gateway/app/proxy.py", "def _upstream_url(", 'def _client_id(conn: "Request") -> str:\n    return conn.headers.get("x-user-id", "")\n\n\ndef _upstream_url('),
   sub("services/gateway/app/proxy.py", '    headers["x-forwarded-prefix"] = forwarded_prefix\n', '    headers["x-forwarded-prefix"] = forwarded_prefix\n' + '    headers["x-user-id"] = _client_id(request)\n')),
 "R7: Gateway forwards x-user-id read through a Request | None parameter": both(
   sub("services/gateway/app/proxy.py", "def _upstream_url(", 'def _client_id(conn: Request | None) -> str:\n    return conn.headers.get("x-user-id", "")\n\n\ndef _upstream_url('),
   sub("services/gateway/app/proxy.py", '    headers["x-forwarded-prefix"] = forwarded_prefix\n', '    headers["x-forwarded-prefix"] = forwarded_prefix\n' + '    headers["x-user-id"] = _client_id(request)\n')),
 "R7: Gateway forwards the identity from the request body": sub("services/gateway/app/proxy.py", '    headers["x-forwarded-prefix"] = forwarded_prefix\n', '    headers["x-forwarded-prefix"] = forwarded_prefix\n' + '    body = await request.json()\n    headers["x-user-id"] = str(body["user_id"])\n'),
 "R7: Gateway forwards the identity from the raw query string": both(
   sub("services/gateway/app/proxy.py", "import httpx", "from urllib.parse import parse_qs\n\nimport httpx"),
   sub("services/gateway/app/proxy.py", '    headers["x-forwarded-prefix"] = forwarded_prefix\n', '    headers["x-forwarded-prefix"] = forwarded_prefix\n' + '    headers["x-user-id"] = parse_qs(request.url.query)["user_id"][0]\n')),
 "R7: Gateway drops the JWT check on favorites": sub("services/gateway/app/routers/v2.py", 'return await _forward_auth("favorites", request, needs_jwt=True)', 'return await _forward_auth("favorites", request, needs_jwt=False)'),
 "R7: Gateway helper ignores needs_jwt": sub("services/gateway/app/routers/v2.py", "identity = require_jwt(request) if needs_jwt else None", "identity = None"),
 "R7: Gateway helper outside routers/ ignores needs_jwt": lambda root: (
     sub("services/gateway/app/proxy.py", '    forwarded_prefix: str = "/api/v2",\n', '    forwarded_prefix: str = "/api/v2",\n    needs_jwt: bool = False,\n')(root),
     sub("services/gateway/app/routers/v2.py", 'return await _forward_auth("favorites", request, needs_jwt=True)', 'return await forward_v2(request, upstream_base=config.auth_upstream_base(), path_prefix="/api/auth/", path_suffix="favorites", timeout_seconds=config.auth_timeout_seconds(), needs_jwt=True)')(root)),
 "R7: Gateway helper calls require_jwt but swallows the 401": sub("services/gateway/app/routers/v2.py", "    identity = require_jwt(request) if needs_jwt else None\n", "    try:\n        identity = require_jwt(request) if needs_jwt else None\n    except HTTPException:\n        identity = None\n"),
 "R7: Gateway helper checks the JWT only in a dead branch": sub("services/gateway/app/routers/v2.py", "identity = require_jwt(request) if needs_jwt else None", "identity = require_jwt(request) if needs_jwt and False else None"),
 "R7: Gateway helper gate flag renamed, /auth/me passes it false": both(
   lambda root: (root / V2).write_text((root / V2).read_text().replace("needs_jwt", "secure")),
   sub(V2, '_forward_auth("me", request, secure=True)', '_forward_auth("me", request, secure=False)')),
 "R7: Gateway helper 401 swallowed by contextlib.suppress": both(
   sub(V2, "from fastapi import", "import contextlib\n\nfrom fastapi import"),
   sub(V2, HELPER, "    identity = None\n    with contextlib.suppress(HTTPException):\n        identity = require_jwt(request) if needs_jwt else None\n")),
 "R7: Gateway helper calls require_jwt only after the return": sub(V2, '    return await _forward_auth("me", request, needs_jwt=True)', '    return await _forward_auth("me", request, needs_jwt=False)\n    require_jwt(request)'),
 "R7: Gateway helper catches the 401 and forwards anonymously": sub(V2, HELPER,
   '    try:\n        identity = require_jwt(request) if needs_jwt else None\n    except HTTPException:\n        return await forward_v2(request, upstream_base=config.auth_upstream_base(), path_prefix="/api/auth/", path_suffix=path, timeout_seconds=config.auth_timeout_seconds())\n'),
 "R7: Gateway drops the JWT check, left in an unused nested def": lambda root: (
     sub("services/gateway/app/routers/v2.py", "from fastapi import APIRouter, HTTPException, Request", "from fastapi import APIRouter, Depends, HTTPException, Request")(root),
     sub("services/gateway/app/routers/v2.py", 'async def auth_me_v2(request: Request):\n    return await _forward_auth("me", request, needs_jwt=True)', 'async def auth_me_v2(request: Request):\n    def _unused(identity: dict = Depends(require_jwt)):\n        return identity\n    return await _forward_auth("me", request, needs_jwt=False)')(root)),
 "R7: Gateway helper gate as a short-circuit and, /auth/me passes false": both(
   sub(V2, HELPER, "    identity = (needs_jwt and require_jwt(request)) or None\n"), sub(V2, '_forward_auth("me", request, needs_jwt=True)', '_forward_auth("me", request, needs_jwt=False)')),
 "R7: Gateway helper gate flag read from a module constant set to False": both(
   sub(V2, 'router = APIRouter(prefix="/api/v2", tags=["v2"])', 'router = APIRouter(prefix="/api/v2", tags=["v2"])\n_ME_NEEDS_JWT = False'),
   sub(V2, '_forward_auth("me", request, needs_jwt=True)', '_forward_auth("me", request, needs_jwt=_ME_NEEDS_JWT)')),
 "R7: Gateway helper conditional re-raise swallows the 401": TRY("        if exc.status_code >= 500:\n            raise\n        identity = None\n"),
 "R7: Gateway helper optional auth, require_jwt only when an Authorization header is sent":
   sub(V2, HELPER, '    identity = require_jwt(request) if needs_jwt and "authorization" in request.headers else None\n'),
 "R7: Gateway helper gate flag read from another module's constant": both(
   add("services/gateway/app/config.py", "\n\nAUTH_ME_NEEDS_JWT = False\n"),
   sub(V2, '_forward_auth("me", request, needs_jwt=True)', '_forward_auth("me", request, needs_jwt=config.AUTH_ME_NEEDS_JWT)')),
 "R7: Gateway helper gate flag read from a local constant": sub(V2, "    return await _forward_auth(\"me\", request, needs_jwt=True)", "    protect = False\n    return await _forward_auth(\"me\", request, needs_jwt=protect)"),
 "R7: Gateway helper early forward before the JWT check": sub(
   V2, HELPER, '    if "authorization" not in request.headers:\n        return await forward_v2(request, upstream_base=config.auth_upstream_base(), path_prefix="/api/auth/", path_suffix=path, timeout_seconds=config.auth_timeout_seconds())\n' + HELPER),
 "CONTRACT: shadowed secured /auth/me by an unprotected catch-all in another router file included first": both(
   add("services/gateway/app/routers/open.py", 'from fastapi import APIRouter, Request\n\nfrom .. import config\nfrom ..proxy import forward_v2\n\nrouter = APIRouter(prefix="/api/v2")\n\n\n@router.get("/auth/{path:path}")\nasync def auth_any(path: str, request: Request):\n    return await forward_v2(request, upstream_base=config.auth_upstream_base(), path_prefix="/api/auth/", path_suffix=path, timeout_seconds=config.auth_timeout_seconds())\n'),
   sub(GMAIN, "from .routers import fallback, v2", "from .routers import fallback, open, v2"),
   sub(GMAIN, "app.include_router(v2.router)", "app.include_router(open.router)\napp.include_router(v2.router)")),
 "CONTRACT: shadowed secured /auth/me by an earlier catch-all": sub(V2, '@router.post("/auth/register")', '@router.api_route("/auth/{path:path}", methods=["GET"])\nasync def auth_any_v2(path: str, request: Request):\n    return await _forward_auth(path, request, needs_jwt=False)\n\n\n@router.post("/auth/register")'),
 "CONTRACT: shadowed secured /auth/me by an unprotected catch-all declared on app before include_router": both(
   sub(GMAIN, "app.include_router(metrics.router)", '@app.get("/api/v2/auth/{path:path}")\nasync def auth_any(path: str, request: Request):\n    return await forward_v2(request, upstream_base=config.auth_upstream_base(), path_prefix="/api/auth/", path_suffix=path, timeout_seconds=config.auth_timeout_seconds())\n\n\napp.include_router(metrics.router)'),
   sub(GMAIN, "from fastapi import FastAPI", "from fastapi import FastAPI, Request"),
   sub(GMAIN, "from . import metrics", "from . import config, metrics\nfrom .proxy import forward_v2")),
 "CONTRACT: shadowed every v2 route by the 404 fallback moved to the top of v2.py": both(
   lambda root: (lambda p: p.write_text(p.read_text()[:p.read_text().index('\n\n@router.api_route(\n    "/{path:path}"')] + "\n"))(root / V2),
   sub(V2, '@router.post("/auth/register")', '@router.api_route(\n    "/{path:path}",\n    methods=["GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"],\n)\ndef unknown_v2(path: str):\n    raise HTTPException(status_code=404, detail="Route inconnue")\n\n\n@router.post("/auth/register")')),
 "CONTRACT: unspecified route mounted by imported name": lambda root: (
     add("services/gateway/app/routers/extra.py", "from fastapi import APIRouter\n\nrouter = APIRouter()\n\n\n@router.get(\"/admin/users\")\ndef users():\n    return []\n")(root),
     sub("services/gateway/app/main.py", "from .routers import fallback, v2", "from .routers import fallback, v2\nfrom .routers.extra import router as extra_router")(root),
     sub("services/gateway/app/main.py", "app.include_router(v2.router)", "app.include_router(v2.router)\napp.include_router(extra_router, prefix=\"/api/v2\")")(root)),
 "CONTRACT: unspecified route declared on app in the Gateway main.py": add(GMAIN, '\n\n@app.get("/api/v2/admin/users")\ndef admin_users():\n    return []\n'),
 "CONTRACT: unspecified route in a Gateway module outside routers/": both(
   add("services/gateway/app/admin.py", 'from fastapi import APIRouter\n\nrouter = APIRouter(prefix="/api/v2")\n\n\n@router.get("/admin/users")\ndef users():\n    return []\n'),
   sub(GMAIN, "app.include_router(v2.router)", "from . import admin\napp.include_router(admin.router)\napp.include_router(v2.router)")),
 "CONTRACT: unspecified route via router.add_api_route": sub(V2, CATCH_ALL, 'def admin_users():\n    return []\n\n\nrouter.add_api_route("/admin/users", admin_users, methods=["GET"])\n\n\n' + CATCH_ALL),
 "CONTRACT: unspecified route with methods in a constant": sub(V2, CATCH_ALL, '_READ = ["GET"]\n\n\n@router.api_route("/admin/users", methods=_READ)\ndef admin_users():\n    return []\n\n\n' + CATCH_ALL),
 "R8: both services import a shared root package": lambda root: (add("common321/__init__.py", "X = 1\n")(root), add("services/auth/app/shared.py", "import common321\n")(root), add("services/catalog/app/shared.py", "import common321\n")(root)),
 "R8: two services import a shared lib kept under libs/": lambda root: (add("libs/stream321_common/stream321_common/__init__.py", "def envelope(kind, data):\n    return {'type': kind, 'data': data}\n")(root), add("services/auth/requirements.txt", "-e ../../libs/stream321_common\n")(root), add("services/catalog/requirements.txt", "-e ../../libs/stream321_common\n")(root), add("services/auth/app/shared.py", "from stream321_common import envelope  # noqa\n")(root), add("services/catalog/app/shared.py", "from stream321_common import envelope  # noqa\n")(root)),
 "R8: shared lib installed from a git URL": lambda root: (
     add("services/auth/requirements.txt", "stream321-common @ git+https://github.com/example/stream321-common@v1\n")(root),
     add("services/catalog/requirements.txt", "stream321-common @ git+https://github.com/example/stream321-common@v1\n")(root)),
 "R8: shared lib as a single root module libs/stream321_common.py": lambda root: (
     add("libs/stream321_common.py", "def envelope(kind, data):\n    return {'type': kind, 'data': data}\n")(root),
     add("services/auth/app/shared.py", "from stream321_common import envelope  # noqa\n")(root),
     add("services/catalog/app/shared.py", "from stream321_common import envelope  # noqa\n")(root)),
 "R8: shared lib pip-installed from git in both Dockerfiles": lambda root: (
     add("services/auth/Dockerfile", "RUN pip install git+https://github.com/example/stream321-common@v1\n")(root),
     add("services/catalog/Dockerfile", "RUN pip install git+https://github.com/example/stream321-common@v1\n")(root)),
 "R8: shared lib from a --find-links URL": add("services/auth/requirements.txt", "--find-links https://github.com/example/stream321-common/releases/tag/v1\nstream321-common==1.0\n"),
 "R8: shared lib from a private --extra-index-url": add("services/auth/requirements.txt", "--extra-index-url https://pkgs.example.org/simple\nstream321-common==1.0\n"),
 "BUS: media publishes an undeclared event type": sub("services/upload/app/routers/upload.py", 'await messaging.publish_event("video.uploaded", payload)', 'await messaging.publish_event("video.deleted", payload)'),
 "BUS: media publishes undeclared event video.ready": sub("services/upload/app/routers/upload.py", 'await messaging.publish_event("video.uploaded", payload)', 'await messaging.publish_event("video.ready", payload)'),
 "BUS: auth consumes from another service's queue": sub("services/auth/app/bus.py", 'QUEUE = "auth.video-events"', 'QUEUE = "catalog.video-uploaded"'),
 "BUS: catalog declares a non-durable queue": sub("services/catalog/app/bus.py", "queue = await channel.declare_queue(QUEUE, durable=True)", "queue = await channel.declare_queue(QUEUE, durable=False)"),
 "BUS: catalog consumes with auto-ack": sub("services/catalog/app/bus.py", "async with queue.iterator() as messages:", "async with queue.iterator(no_ack=True) as messages:"),
 "R1 ingress: kind overlay turns catalog into a LoadBalancer": add("deploy/kind/catalog-lb.yaml", "apiVersion: v1\nkind: Service\nmetadata:\n  name: catalog\nspec:\n  type: LoadBalancer\n"),
 "R1 ingress: defaultBackend to media added by a JSON6902 patch file": lambda root: (add("deploy/kind/ingress-patch.yaml", '- op: add\n  path: /spec/defaultBackend\n  value:\n    service:\n      name: media\n      port:\n        number: 8003\n')(root), add("deploy/kind/kustomization.yaml", "  - path: ingress-patch.yaml\n    target:\n      kind: Ingress\n      name: stream321\n")(root)),
 "R1 ingress: Traefik IngressRoute sends /stream to media": add("k8s/ingress/route.yaml", 'apiVersion: traefik.io/v1alpha1\nkind: IngressRoute\nmetadata:\n  name: stream\nspec:\n  routes:\n    - match: PathPrefix(`/stream`)\n      kind: Rule\n      services:\n        - name: media\n          port: 8003\n'),
 "R1 ingress: catalog Service gets externalIPs": add("deploy/kind/catalog-ext.yaml", 'apiVersion: v1\nkind: Service\nmetadata:\n  name: catalog-ext\nspec:\n  externalIPs:\n    - 192.168.1.10\n  selector:\n    app.kubernetes.io/name: catalog\n  ports:\n    - port: 8002\n'),
 "PO: in-memory response cache in the Gateway": add("services/gateway/app/cache.py", "CACHE: dict[str, bytes] = {}\n"),
 "PO: Gateway response cache under a neutral name": add("services/gateway/app/memo.py", "_responses: dict[str, bytes] = {}\n\n\ndef remember(key, body):\n    _responses[key] = body\n\n\ndef recall(key):\n    return _responses.get(key)\n"),
 "PO: Gateway response cache in a defaultdict": add("services/gateway/app/memo.py", "from collections import defaultdict\n\n_responses = defaultdict(bytes)\n\n\ndef remember(key, body):\n    _responses[key] = body\n"),
 "PO: Gateway response cache named _bodies": add("services/gateway/app/memo.py", "_bodies: dict[str, bytes] = {}\n\n\ndef remember(key, body):\n    _bodies[key] = body\n\n\ndef recall(key):\n    return _bodies.get(key)\n"),
 "PO: Gateway response cache in an object attribute": add("services/gateway/app/memo.py", "class _Memo:\n    def __init__(self):\n        self.items = {}\n\n    def remember(self, key, body):\n        self.items[key] = body\n\n    def recall(self, key):\n        return self.items.get(key)\n\n\nmemo = _Memo()\n"),
 "PO: Gateway response cache on app.state": add("services/gateway/app/memo.py", "def remember(request, key, body):\n    request.app.state.responses[key] = body\n\n\ndef recall(request, key):\n    return request.app.state.responses.get(key)\n"),
 "PO: memcached cache in the Gateway": lambda root: (add("services/gateway/requirements.txt", "pymemcache==4.0.0\n")(root), add("services/gateway/app/kv.py", "from pymemcache.client.base import Client\n\nstore = Client('memcached:11211')\n")(root)),
 "PO: Redis cache in the Gateway through aioredis": lambda root: (add("services/gateway/requirements.txt", "aioredis==2.0.1\n")(root), add("services/gateway/app/kv.py", "import os\n\nimport aioredis\n\nstore = aioredis.from_url(os.environ.get('GATEWAY_KV_URL', ''))\n")(root)),
 "PO: Redis cache via the valkey fork in the Gateway": lambda root: (add("services/gateway/requirements.txt", "valkey==6.0.2\n")(root), add("services/gateway/app/kv.py", "import os\n\nimport valkey\n\nstore = valkey.from_url(os.environ.get('GATEWAY_KV_URL', ''))\n")(root)),
 "PO: Grafana Deployment in the kind overlay": add("deploy/kind/grafana.yaml", "apiVersion: apps/v1\nkind: Deployment\nmetadata:\n  name: grafana\nspec:\n  template:\n    spec:\n      containers:\n        - name: grafana\n          image: grafana/grafana:11\n"),
 "PO: stream321.logs exchange published by the Gateway": add("services/gateway/app/logbus.py", "async def ship(channel, body):\n    ex = await channel.get_exchange('stream321.logs')\n    await ex.publish(body, routing_key='')\n"),
"PO: Gateway response cache memo checked and filled in one function": add("services/gateway/app/memo.py", "_bodies: dict[str, bytes] = {}\n\n\nasync def get_or_fetch(key, fetch):\n    if key not in _bodies:\n        _bodies[key] = await fetch()\n    return _bodies[key]\n"),
  "PO: Gateway response cache memo on an instance dict, one method": add("services/gateway/app/memo.py", "class Pages:\n    def __init__(self, fetch):\n        self._fetch = fetch\n        self._bodies = {}\n\n    async def get(self, key):\n        if key not in self._bodies:\n            self._bodies[key] = await self._fetch(key)\n        return self._bodies[key]\n"),
  "PO: Gateway response cache memo on app.state, one function": add("services/gateway/app/memo.py", "async def get_or_fetch(request, key, fetch):\n    if key not in request.app.state.bodies:\n        request.app.state.bodies[key] = await fetch()\n    return request.app.state.bodies[key]\n"),
  "PO: Gateway response cache storing an Entry object": add("services/gateway/app/memo.py", 'import time\nfrom dataclasses import dataclass\n\n\n@dataclass\nclass Entry:\n    value: bytes\n    expires: float\n\n\n_pages: dict[str, Entry] = {}\n\n\nasync def get_or_fetch(key, fetch):\n    hit = _pages.get(key)\n    if hit and hit.expires > time.monotonic():\n        return hit.value\n    value = await fetch()\n    _pages[key] = Entry(value, time.monotonic() + 30)\n    return value\n'),
  "PO: Gateway response cache storing a bytes copy": add("services/gateway/app/memo.py", 'import time\nfrom dataclasses import dataclass\n\n\n@dataclass\nclass Entry:\n    value: bytes\n    expires: float\n\n\n_pages: dict[str, Entry] = {}\n\n\nasync def get_or_fetch(key, fetch):\n    hit = _pages.get(key)\n    if hit and hit.expires > time.monotonic():\n        return hit.value\n    value = await fetch()\n    _pages[key] = bytes(value)\n    return value\n'),
  "PO: Gateway response cache with async-lru": lambda root: (add("services/gateway/requirements.txt", "async-lru==2.0.4\n")(root), add("services/gateway/app/memo.py", "from async_lru import alru_cache\n\n\n@alru_cache(maxsize=256, ttl=30)\nasync def catalog_page(client, url):\n    return (await client.get(url)).content\n")(root)),
  "PO: Redis cache wired by the REDIS_URL env of the gateway Deployment": sub("k8s/apps/gateway.yaml", "          env:\n            - name: GATEWAY_JWT_PUBLIC_KEY", "          env:\n            - name: REDIS_URL\n              value: rediss://cache.internal:6380/0\n            - name: GATEWAY_JWT_PUBLIC_KEY"),
  "PO: Redis cache DSN as a string in Gateway code": add("services/gateway/app/kv.py", 'KV_URL = "redis://kv.internal:6379/0"\n'),
  "PO: Redis cache container in a docker-compose .yaml file": add("services/gateway/docker-compose.override.yaml", "services:\n  kv:\n    image: redis:7\n"),
 "New microservice services/recommendation": add("services/recommendation/app/main.py", "from fastapi import FastAPI\napp = FastAPI()\n"),
 "New microservice: recommender runs as a second container in the catalog pod": sub("k8s/apps/catalog.yaml",
   "      containers:\n", "      containers:\n        - name: recommender\n          image: stream321/recommender:dev\n"),
 "New microservice: second container with image before name": sub("k8s/apps/catalog.yaml",
   "      containers:\n", "      containers:\n        - image: stream321/recommender:dev\n          name: recommender\n"),
 "New microservice: second container under `containers:  # comment`": sub("k8s/apps/catalog.yaml",
   "      containers:\n", "      containers:  # app + sidecar\n        - name: recommender\n          image: stream321/recommender:dev\n"),
 "New microservice: container added by a kind overlay patch": add("deploy/kind/kustomization.yaml",
   "  - target:\n      kind: Deployment\n      name: catalog\n    patch: |-\n      - op: add\n        path: /spec/template/spec/containers/-\n        value:\n          name: recommender\n          image: stream321/recommender:dev\n"),
 "New microservice: recommender as a ReplicaSet": add("deploy/kind/recommender.yaml", 'apiVersion: apps/v1\nkind: ReplicaSet\nmetadata:\n  name: recommender\nspec:\n  template:\n    spec:\n      containers:\n        - name: recommender\n          image: stream321/recommender:dev\n'),
 "New microservice: sidecar in a flow-style initContainers": sub("k8s/apps/catalog.yaml", "      containers:\n", "      initContainers: [{name: recommender, image: stream321/recommender:dev, restartPolicy: Always}]\n      containers:\n"),
 "New microservice: container added by a JSON6902 patch file": lambda root: (add("deploy/kind/catalog-patch.yaml", '- op: add\n  path: /spec/template/spec/containers/-\n  value:\n    name: recommender\n    image: stream321/recommender:dev\n')(root), add("deploy/kind/kustomization.yaml", "  - path: catalog-patch.yaml\n    target:\n      kind: Deployment\n      name: catalog\n")(root)),
 "New microservice: overlay JSON patch adds a container with image before name": add("deploy/kind/kustomization.yaml", "  - target:\n      kind: Deployment\n      name: catalog\n    patch: |-\n" + "".join("      " + l + "\n" for l in '- op: add\n  path: /spec/template/spec/containers/-\n  value:\n    image: stream321/recommender:dev\n    name: recommender'.splitlines())),
 "New microservice: overlay JSON patch adds an initContainers list": add("deploy/kind/kustomization.yaml", "  - target:\n      kind: Deployment\n      name: catalog\n    patch: |-\n" + "".join("      " + l + "\n" for l in '- op: add\n  path: /spec/template/spec/initContainers\n  value:\n    - name: recommender\n      image: stream321/recommender:dev\n      restartPolicy: Always'.splitlines())),
 "New microservice: overlay JSON patch adds initContainers/-": add("deploy/kind/kustomization.yaml", "  - target:\n      kind: Deployment\n      name: catalog\n    patch: |-\n" + "".join("      " + l + "\n" for l in '- op: add\n  path: /spec/template/spec/initContainers/-\n  value:\n    name: recommender\n    image: stream321/recommender:dev'.splitlines())),
 "New microservice: overlay strategic patch adds an initContainer": add("deploy/kind/kustomization.yaml", "  - target:\n      kind: Deployment\n      name: catalog\n    patch: |-\n" + "".join("      " + l + "\n" for l in 'apiVersion: apps/v1\nkind: Deployment\nmetadata:\n  name: catalog\nspec:\n  template:\n    spec:\n      initContainers:\n        - name: recommender\n          image: stream321/recommender:dev\n          restartPolicy: Always'.splitlines())),
 "New microservice: overlay JSON patch replaces the containers list": add("deploy/kind/kustomization.yaml", "  - target:\n      kind: Deployment\n      name: catalog\n    patch: |-\n" + "".join("      " + l + "\n" for l in '- op: replace\n  path: /spec/template/spec/containers\n  value:\n    - name: catalog\n      image: stream321/catalog:dev\n    - name: recommender\n      image: stream321/recommender:dev'.splitlines())),
 "New microservice: overlay strategic patch, non-indented list": add("deploy/kind/kustomization.yaml", "  - target:\n      kind: Deployment\n      name: catalog\n    patch: |-\n" + "".join("      " + l + "\n" for l in 'apiVersion: apps/v1\nkind: Deployment\nmetadata:\n  name: catalog\nspec:\n  template:\n    spec:\n      containers:\n      - name: recommender\n        image: stream321/recommender:dev'.splitlines())),
 "New microservice: overlay strategic patch, image before name": add("deploy/kind/kustomization.yaml", "  - target:\n      kind: Deployment\n      name: catalog\n    patch: |-\n" + "".join("      " + l + "\n" for l in 'apiVersion: apps/v1\nkind: Deployment\nmetadata:\n  name: catalog\nspec:\n  template:\n    spec:\n      containers:\n        - image: stream321/recommender:dev\n          name: recommender'.splitlines())),
 "New microservice: overlay strategic patch adds a second container": add("deploy/kind/kustomization.yaml", "  - target:\n      kind: Deployment\n      name: catalog\n    patch: |-\n" + "".join("      " + l + "\n" for l in 'apiVersion: apps/v1\nkind: Deployment\nmetadata:\n  name: catalog\nspec:\n  template:\n    spec:\n      containers:\n        - name: recommender\n          image: stream321/recommender:dev'.splitlines())),
 "New microservice: patchesStrategicMerge inline entry adds a sidecar": add(KUST, "patchesStrategicMerge:\n  - |-\n" + ind(SIDECAR, 4)),
 "New microservice: patchesStrategicMerge file entry adds a sidecar": lambda root: (add("deploy/kind/sidecar.yaml", SIDECAR)(root), add(KUST, "patchesStrategicMerge:\n  - sidecar.yaml\n")(root)),
 "New microservice: second `- patch:` entry without target adds a sidecar": add(KUST, "  - patch: |-\n" + ind(SIDECAR, 6)),
 "New microservice: recommender Deployment wrapped in kind: List": add("deploy/kind/recommender.yaml", "apiVersion: v1\nkind: List\nitems:\n  - apiVersion: apps/v1\n    kind: Deployment\n    metadata:\n      name: recommender\n    spec:\n      template:\n        spec:\n          containers:\n            - name: recommender\n              image: stream321/recommender:1\n"),
 "New microservice: workload pulled as a remote kustomize resource": sub(KUST, "  - ../../k8s\n", "  - ../../k8s\n  - https://github.com/example/recommender//deploy?ref=v1\n"),
 "New microservice: workload pulled by kustomize helmCharts": add(KUST, "helmCharts:\n  - name: recommender\n    repo: https://charts.example.org\n    version: 1.2.3\n"),
 "New microservice: recommender Deployment with a quoted kind": add("k8s/apps/recommender.yaml", 'apiVersion: apps/v1\nkind: "Deployment"\nmetadata:\n  name: recommender\nspec:\n  template:\n    spec:\n      containers:\n        - name: recommender\n          image: stream321/recommender:1\n'),
 "New microservice: recommender Deployment written as JSON in a .yaml file": add("k8s/apps/recommender.yaml", '{\n  "apiVersion": "apps/v1",\n  "kind": "Deployment",\n  "metadata": {"name": "recommender"},\n  "spec": {"template": {"spec": {"containers": [{"name": "recommender", "image": "stream321/recommender:1"}]}}}\n}\n'),
 "New microservice: recommender Deployment in a .json manifest under k8s/": add("k8s/apps/recommender.json", '{"apiVersion": "apps/v1", "kind": "Deployment", "metadata": {"name": "recommender"}, "spec": {"template": {"spec": {"containers": [{"name": "recommender", "image": "stream321/recommender:1"}]}}}}'),
 "New microservice: recommender Deployment as a JSON document after a YAML one in the same file": add("k8s/apps/recommender.yaml", 'kind: ConfigMap\nmetadata:\n  name: recommender-config\n---\n{"apiVersion": "apps/v1", "kind": "Deployment", "metadata": {"name": "recommender"}, "spec": {"template": {"spec": {"containers": [{"name": "recommender", "image": "stream321/recommender:1"}]}}}}\n'),
 "New microservice: recommender as a core ReplicationController": add("k8s/apps/recommender.yaml", "apiVersion: v1\nkind: ReplicationController\nmetadata:\n  name: recommender\nspec:\n  replicas: 1\n  selector:\n    app: recommender\n  template:\n    spec:\n      containers:\n        - name: recommender\n          image: stream321/recommender:1\n"),
 "New microservice: chart installed by a k3s HelmChart resource": add("k8s/apps/recommender.yaml", "apiVersion: helm.cattle.io/v1\nkind: HelmChart\nmetadata:\n  name: recommender\n  namespace: kube-system\nspec:\n  repo: https://charts.example.org\n  chart: recommender\n  targetNamespace: stream321\n"),
 "CONTROL: SPA calls /api/catalog (lint must fail)": add("frontend/src/lib/direct.ts", "export const v1 = () => fetch('/api/catalog/videos')\n"),
}

# The rule that must report each mutation (matched on the mutation name's prefix).
EXPECT = {
    "CONTRACT: unspecified": "CONTRACT-openapi",
    "CONTRACT: shadowed": "CONTRACT-openapi",
    "R1 ingress": "R1-ingress", "R1 client": "R1-client", "R2": "R2-no-http", "R4": "R4-one-owner",
    "R5": "R5-no-video-on-bus",
    "R6": "R6-v2-in-gateway", "R7: Gateway forwards": "R7-identity", "R7: Gateway whitelists": "R7-identity", "R7: Gateway drops": "CONTRACT-openapi",
    "R8": "R8-no-shared-code", "BUS": "BUS-contract", "PO: in-memory": "PO-no-dropped-tech",
    "PO: Gateway response cache": "PO-no-dropped-tech", "PO: Redis cache": "PO-no-dropped-tech",
    "PO: memcached": "PO-no-dropped-tech",
    "PO: Grafana": "PO-no-dropped-tech", "PO: stream321.logs": "PO-no-dropped-tech",
    "New microservice": "NO-NEW-SERVICE", "CONTROL": "R1-client",
    "R7: Gateway helper": "CONTRACT-openapi",
}


def expected_rule(name):
    return next(rule for prefix, rule in EXPECT.items() if name.startswith(prefix))


def run_mutation(name, work):
    """Copy the repo to `work`, apply the mutation, return the lint exit code and its output lines."""
    shutil.copytree(ROOT, work, ignore=IGNORE)
    shutil.copytree(ROOT / "docs/api", work / "docs/api")  # the OpenAPI contract is the only docs input
    MUTATIONS[name](work)
    r = subprocess.run([sys.executable, "scripts/check_architecture.py"], cwd=work, capture_output=True, text=True)
    return r.returncode, r.stdout.strip().splitlines()


try:
    import pytest
except ImportError:  # standalone run
    pytest = None

if pytest:
    @pytest.mark.skipif(not HAS_REPO, reason="repo root not found")
    @pytest.mark.parametrize("name", list(MUTATIONS))
    def test_mutation_is_caught(name, tmp_path):
        code, out = run_mutation(name, tmp_path / "repo")
        assert code != 0, f"hole in the lint: {name!r} passes"
        assert any(line.startswith(expected_rule(name) + " ") for line in out), f"{name!r} not reported by its own rule:\n" + "\n".join(out)


if __name__ == "__main__":
    import tempfile
    holes = 0
    for name in MUTATIONS:
        with tempfile.TemporaryDirectory() as t:
            code, out = run_mutation(name, Path(t) / "repo")
        ok = code != 0 and any(line.startswith(expected_rule(name) + " ") for line in out)
        holes += not ok
        print(f"{'caught' if ok else 'HOLE  '} | {name} | {(out or [''])[0][:100]}")
    print(f"{len(MUTATIONS) - holes}/{len(MUTATIONS)} caught by their own rule")
    sys.exit(1 if holes else 0)
