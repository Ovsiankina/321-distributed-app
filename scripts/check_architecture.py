#!/usr/bin/env python3
"""Architecture lint for Stream321 (docs/ARCHITECTURE.md). Standard library only.

Usage: python scripts/check_architecture.py [--root DIR] [--rule NAME]
Prints `RULE path:line message` per violation, exits 1 if any.
"""
import argparse
import ast
import re
import sys
from pathlib import Path

SKIP_DIRS = {".git", "node_modules", ".claude", ".venv", "venv", "__pycache__", "dist"}
PORT_OWNER = {"8000": "gateway", "8001": "auth", "8002": "catalog", "8003": "upload"}
ALIAS = {"media": "upload"}  # k8s calls the upload service "media"
SERVICES = ["auth", "catalog", "gateway", "media", "upload"]
HTTP_TOP = {"httpx", "requests", "aiohttp", "urllib"}  # `http.client` is matched separately
SERVICE_DIRS = {"auth", "catalog", "gateway", "rabbitmq", "upload"}
# workload name -> its allowed container names (`containers` and `initContainers`)
WORKLOADS = {
    "auth": {"auth"}, "catalog": {"catalog"}, "gateway": {"gateway"}, "media": {"media"}, "spa": {"spa"},
    "traefik": {"traefik"}, "auth-db": {"mariadb"}, "catalog-db": {"mariadb"}, "rabbitmq": {"rabbitmq"},
    "prometheus": {"prometheus"},
}
QUEUE_PREFIX = {"auth": "auth.", "catalog": "catalog.", "upload": "media."}
APP_DIRS = ("services/*/app/**/*.py",)
DROPPED = ("redis", "logstash", "elasticsearch", "kibana", "grafana", "cloudflare", "valkey", r"stream321\.logs")
ROUTING_KEYS = {"video.uploaded", "video.published", "video.removed", "video.rejected"}
EXCHANGE = "stream321.events"


class Ctx:
    def __init__(self, root: Path):
        self.root = root
        self.out: list[tuple[str, str, int, str]] = []

    def add(self, rule, path: Path, line: int, msg: str):
        self.out.append((rule, path.relative_to(self.root).as_posix(), line, msg))

    def files(self, *globs, skip_tests=False):
        seen = set()
        for g in globs:
            for p in sorted(self.root.glob(g)):
                rel = p.relative_to(self.root).parts
                if p.is_file() and p not in seen and not SKIP_DIRS & set(rel):
                    if skip_tests and (
                        "tests" in rel or p.name.startswith("test_") or p.name == "conftest.py"
                    ):
                        continue
                    seen.add(p)
                    yield p

    def lines(self, p: Path):
        return enumerate(p.read_text(errors="replace").splitlines(), 1)

    def service_of(self, p: Path):
        parts = p.relative_to(self.root).parts
        return parts[1] if len(parts) > 1 and parts[0] == "services" else None

    def py_ast(self, p: Path):
        try:
            return ast.parse(p.read_text(errors="replace"))
        except SyntaxError:
            return None


def imported_modules(tree):
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            for a in n.names:
                yield n.lineno, a.name
        elif isinstance(n, ast.ImportFrom) and n.level == 0 and n.module:
            yield n.lineno, n.module
            for a in n.names:  # `from urllib import request`
                yield n.lineno, f"{n.module}.{a.name}"


def bad_http(mod: str) -> bool:
    if mod.startswith("urllib.parse"):  # string helpers, no network
        return False
    return mod.split(".")[0] in HTTP_TOP or mod == "http.client" or mod.startswith("http.client.")


def strings(tree):
    for n in ast.walk(tree):
        if isinstance(n, ast.Constant) and isinstance(n.value, str):
            yield n


def nocomment(line: str) -> str:
    return re.sub(r"(^|\s)#.*", "", line)


def r1_client(c: Ctx):
    for p in c.files("frontend/src/**/*"):
        if p.suffix not in {".ts", ".tsx", ".js", ".jsx", ".vue", ".html", ".css"}:
            continue
        for i, line in c.lines(p):
            # a module specifier (`from '../api/x'`, `import('./x')`) is not a call
            line = re.sub(r"""\b(from\s+|import\s*\(?\s*|require\(\s*)(['"])[^'"]*\2""", "", line)
            if re.search(r"(?<!\w)/api/(?!v2(?![\w-]))", line):
                c.add("R1-client", p, i, "SPA calls a non-/api/v2 path")
            if re.search(r"""['"`]//[\w$-]""", line) or re.search(r":800[0-3]\b", line) or any(
                # shortcut: a link kept in a variable is allowed; a loaded one is caught by loader or host; vitest files may name localhost
                not m.group(1).startswith("www.w3.org/") and (
                    re.search(r"(\b(fetch|EventSource|axios\.?\w*)\(|\bsrc\s*=\s*\{?|\.open\(\s*['\"`]\w+['\"`]\s*,)\s*['\"`]$", line[: m.start()])
                    or re.match(r"(localhost|127\.0\.0\.1)" if not re.search(r"\.(test|spec)\.", p.name) else r"(auth|catalog|gateway|media|upload|rabbitmq)\b", m.group(1))
                    or re.match(r"(auth|catalog|gateway|media|upload|rabbitmq)\b", m.group(1))
                )
                for m in re.finditer(r"(?:https?|wss?)://([^\s'\"`)]+)", line)
            ):
                c.add("R1-client", p, i, "SPA names an absolute URL or a service port, only /api/v2 is allowed")
        # shortcut: a URL kept in a const is caught only when fetch(NAME ...) or fetch(`${NAME} ...`) appears in the same file
        lines = list(c.lines(p))
        for i, line in lines:
            m = re.match(r"\s*(?:export\s+)?(?:const|let|var)\s+(\w+)\s*=\s*['\"`]https?://", line)
            if m and any(re.search(r"\bfetch\(\s*[`'\"]?(\$\{)?" + m.group(1) + r"\b", l) for _, l in lines):
                c.add("R1-client", p, i, "SPA names an absolute URL or a service port, only /api/v2 is allowed")
    nginx = c.root / "frontend/nginx.conf"
    if nginx.exists():
        for i, line in c.lines(nginx):
            m = re.search(r"proxy_pass\s+(\S+?)\s*;", nocomment(line))
            if m and not re.match(r"https?://gateway(:8000)?(/|$)", m.group(1)):
                c.add("R1-client", nginx, i, f"nginx proxies to {m.group(1)}, only the Gateway is allowed")
    vite = c.root / "frontend/vite.config.ts"
    if vite.exists():
        text = vite.read_text()
        m = re.search(r"""['"]/api['"]\s*:\s*(?:\{[^}]*?target\s*:\s*)?['"]([^'"]+)['"]""", text)
        line = text[: m.start()].count("\n") + 1 if m else 1
        if not m:
            c.add("R1-client", vite, 1, "no /api proxy to the Gateway")
        elif not re.search(r":8000\b", m.group(1)):
            c.add("R1-client", vite, line, f"/api proxied to {m.group(1)}, expected Gateway :8000")


def k8s_docs(c: Ctx, roots=("k8s", "deploy")):
    for p in c.files(*(f"{r}/**/*.{e}" for r in roots for e in ("yaml", "yml"))):
        text = p.read_text()
        pos = 0
        for doc in re.split(r"^---\s*$", text, flags=re.M):
            at = text.find(doc, pos)
            yield p, doc, text[:at].count("\n") + 1
            pos = at + len(doc)


def doc_name(doc: str):
    m = re.search(r"^\s*name:\s*(\S+)", doc, re.M)
    return m.group(1) if m else None


def k8s_units(c: Ctx):
    """YAML documents, with each kustomize patch (`- target:`) as its own unit."""
    for p, doc, base in k8s_docs(c):
        if not p.name.startswith("kustomization"):
            yield p, doc, base
            continue
        off = 0
        for part in re.split(r"^(?=\s*- target:)", doc, flags=re.M):
            yield p, part, base + off
            off += part.count("\n")


def backend_names(unit: str):
    """(offset, name) of every `service:` backend, in block or flow style and in any key order."""
    unit = "\n".join(nocomment(x) for x in unit.splitlines())
    for m in re.finditer(r"service:[ \t]*(\{.*?\}\s*\}?|\n(?:[ \t]+.*(?:\n|$))*)", unit):
        body = re.sub(r"port:\s*\{[^{}]*\}", "", m.group(1))  # a port may carry its own `name:`
        body = re.sub(r"^([ \t]*)port:[ \t]*\n(?:\1[ \t]+.*\n?)*", "", body, flags=re.M)
        for n in re.finditer(r"(?<![\w-])name:\s*[\"']?([\w.-]+)", body):
            yield m.start(), n.group(1)


def r1_ingress(c: Ctx):
    for p, unit, base in k8s_units(c):  # Ingress documents and kustomize patches targeting an Ingress
        if re.search(r"^\s*kind:\s*Ingress\b", unit, re.M):
            for off, svc in backend_names(unit):
                if svc not in ("gateway", "spa"):
                    c.add("R1-ingress", p, base + unit[:off].count("\n"), f"Ingress backend {svc}, only gateway and spa are allowed")
    for p, unit, base in k8s_units(c):
        if re.search(r"^kind:\s*Cluster\b", unit, re.M):  # kind-config.yaml maps host ports on purpose
            continue
        name = doc_name(unit)
        for i, line in enumerate(unit.splitlines()):
            m = re.search(r"\b(hostNetwork:\s*true|hostPort|NodePort|nodePort|LoadBalancer)\b", nocomment(line))
            if m and not (m.group(1) in ("hostPort", "LoadBalancer") and name == "traefik"):
                c.add("R1-ingress", p, base + i, f"{m.group(1).split(':')[0]} exposes a workload outside the Ingress")
    for p, doc, base in k8s_docs(c):
        kind = re.search(r"^kind:\s*(\w+)", doc, re.M)
        if not kind:
            continue
        name = re.search(r"^  name:\s*(\S+)", doc, re.M)
        name = name.group(1) if name else "?"
        if kind.group(1) == "Service":
            t = re.search(r"^  type:\s*(\w+)", doc, re.M)
            if t and t.group(1) in ("LoadBalancer", "NodePort"):
                ln = base + doc[: t.start()].count("\n")
                if t.group(1) == "NodePort" or name != "traefik":
                    c.add("R1-ingress", p, ln, f"Service {name} is {t.group(1)}")
        elif kind.group(1) == "Ingress":
            for m in re.finditer(r"path:\s*(/\S*)(.*?)(?=\n\s*-\s*(?:path:|host:)|\Z)", doc, re.S):
                svc = re.search(r"service:\s*\n\s*name:\s*(\S+)", m.group(2))
                if not svc or svc.group(1) not in ("gateway", "spa"):
                    ln = base + doc[: m.start()].count("\n")
                    c.add("R1-ingress", p, ln, f"{m.group(1)} routed to {svc.group(1) if svc else '?'}, only gateway and spa are allowed")
                elif m.group(1).startswith("/api") and svc.group(1) != "gateway":
                    ln = base + doc[: m.start()].count("\n")
                    c.add("R1-ingress", p, ln, f"{m.group(1)} routed to {svc.group(1)}, not gateway")


def r2_no_http(c: Ctx):
    for p in c.files("services/*/app/**/*.py", skip_tests=True):
        svc = c.service_of(p)
        tree = c.py_ast(p)
        if svc != "gateway" and tree:
            for ln, mod in imported_modules(tree):
                if bad_http(mod):
                    c.add("R2-no-http", p, ln, f"{svc} imports HTTP client {mod}")
            smods, sctors, svars = set(), set(), set()  # `import socket as so`, `from socket import socket`, `s = socket()`
            for n in ast.walk(tree):
                if isinstance(n, ast.Import):
                    smods |= {a.asname or a.name for a in n.names if a.name == "socket"}
                elif isinstance(n, ast.ImportFrom) and n.module == "socket" and n.level == 0:
                    sctors |= {a.asname or a.name for a in n.names if a.name == "socket"}
            smods.add("socket")
            for n in ast.walk(tree):
                if isinstance(n, ast.Assign) and isinstance(n.value, ast.Call):
                    g = n.value.func
                    if (isinstance(g, ast.Name) and g.id in sctors) or (isinstance(g, ast.Attribute) and g.attr == "socket" and getattr(g.value, "id", "") in smods):
                        svars |= {t.id for t in n.targets if isinstance(t, ast.Name)}
            for n in ast.walk(tree):  # raw TCP; plain `import socket` (gethostname...) stays legal
                if not isinstance(n, ast.Call):
                    continue
                f = n.func
                name = f.attr if isinstance(f, ast.Attribute) else f.id if isinstance(f, ast.Name) else ""
                recv = f.value.id if isinstance(f, ast.Attribute) and isinstance(f.value, ast.Name) else ""
                # shortcut: `.connect` only on receivers named *sock*, bare `socket()` after `from socket import socket` is missed
                if name in ("open_connection", "create_connection", "connect_tcp", "open_tcp_stream") or (
                    recv in smods and name == "socket") or (isinstance(f, ast.Name) and f.id in sctors) or (
                    name == "connect" and ("sock" in recv or recv in svars)
                ):
                    c.add("R2-no-http", p, n.lineno, f"{svc} opens a raw TCP connection ({name})")
    own = lambda s: ALIAS.get(s, s)
    for p in c.files("services/*/app/**/*.py", "services/*/docker-compose*.yml", skip_tests=True):
        svc = c.service_of(p)
        if svc == "gateway":
            continue
        for i, line in c.lines(p):
            if line.strip().startswith("#"):
                continue
            for m in re.finditer(r"https?://(auth|catalog|media|upload|gateway)\b", line):
                if own(m.group(1)) != own(svc):
                    c.add("R2-no-http", p, i, f"{svc} names service {m.group(1)} in a URL")
            for m in re.finditer(r"(?:https?://|host\.docker\.internal:)[^\s\"'/]*?:?(800[0-3])\b", line):
                if PORT_OWNER[m.group(1)] != own(svc):
                    c.add("R2-no-http", p, i, f"{svc} targets port {m.group(1)} of {PORT_OWNER[m.group(1)]}")


def r4_one_owner(c: Ctx):
    # owner = the workload (metadata name, `-db` stripped) that uses a PVC claim, DB secret key or *_DATABASE_URL
    users: dict[str, dict[str, tuple[Path, int]]] = {}
    for p, doc, base in k8s_docs(c, roots=("k8s",)):
        if "/config/" in "/" + p.relative_to(c.root).as_posix() or p.name.startswith("kustomization"):
            continue
        if re.search(r"^kind:\s*NetworkPolicy\b", doc, re.M):  # selects a DB pod, does not consume it
            continue
        owner = re.sub(r"-db$", "", doc_name(doc) or p.stem)
        for i, line in enumerate(doc.splitlines()):
            code = nocomment(line)
            for m in re.finditer(r"claimName:\s*(\S+)|name:\s*(\w+_DATABASE_URL)\b|key:\s*(\w*(?:DB|DATABASE)\w*)\b", code):
                tok = next(g for g in m.groups() if g)
                users.setdefault(tok, {}).setdefault(owner, (p, base + i))
            for m in re.finditer(r"\b(\w+)-db\b", code):  # a DB host belongs to the service of the same name
                if m.group(1) != owner:
                    c.add("R4-one-owner", p, base + i, f"{m.group(0)} used by workload {owner}")
    for tok, by in users.items():
        (first, (fp, fl)), *rest = sorted(by.items(), key=lambda kv: (kv[1][0].as_posix(), kv[1][1]))
        for owner, (p, ln) in rest:
            c.add("R4-one-owner", p, ln, f"{tok} also used by {first} ({fp.relative_to(c.root)}:{fl})")
    prefixes = {"AUTH", "CATALOG", "GATEWAY", "UPLOAD", "MEDIA"}
    own = {"upload": {"UPLOAD", "MEDIA"}}  # upload owns the media database
    for p in c.files(*APP_DIRS, skip_tests=True):
        svc = c.service_of(p)
        tree = c.py_ast(p)
        for n in ast.walk(tree) if tree else ():
            if isinstance(n, ast.Constant) and isinstance(n.value, str):
                for m in re.finditer(r"\b(auth|catalog)-db\b", n.value):  # another service's DB host hard-coded
                    if m.group(1) != svc:
                        c.add("R4-one-owner", p, n.lineno, f"{svc} names {m.group(0)}, owned by another service")
                for m in re.finditer(r"\b([A-Z]+)_DATABASE_URL\b", n.value):
                    if m.group(1) in prefixes - own.get(svc, {svc.upper()}):
                        c.add("R4-one-owner", p, n.lineno, f"{svc} reads {m.group(0)}, owned by another service")
    vols: dict[str, tuple[str, Path]] = {}
    for p in c.files("services/*/docker-compose*.yml"):
        svc = c.service_of(p)
        text = p.read_text()
        m = re.search(r"^volumes:\s*\n((?:[ \t]+.*\n?|\n)*)", text, re.M)
        if not m:
            continue
        for v in re.finditer(r"^  (\S+):\s*\n((?:    .*\n?)*)", m.group(1), re.M):
            nm = re.search(r"name:\s*(\S+)", v.group(2))
            key = nm.group(1) if nm else f"{svc}_{v.group(1)}"  # compose project = service directory
            if key in vols and vols[key][0] != svc:
                ln = text[: m.start(1) + v.start()].count("\n") + 1
                c.add("R4-one-owner", p, ln, f"volume {key} also in {vols[key][0]} compose")
            vols.setdefault(key, (svc, p))


def r6_v2_in_gateway(c: Ctx):
    for svc, S in services(c).items():
        if svc == "gateway":
            for path, m, p, ln, *_ in S.routes:
                if not (path.startswith("/api/v2") or path in ("/health", "/metrics", "/api/{}")):
                    c.add("R6-v2-in-gateway", p, ln, f"gateway route {m.upper()} {path} is outside /api/v2, /health and /metrics")
            continue
        out = lambda p, ln, msg: c.add("R6-v2-in-gateway", p, ln, msg)
        for mn, M in S.mods.items():  # a literal or constant naming /api/v2 in any call, e.g. APIRouter(prefix=...)
            for n in ast.walk(M["tree"]):
                for a in [*n.args, *(k.value for k in n.keywords)] if isinstance(n, ast.Call) else []:
                    if (S.ev(mn, a) or "").startswith("/api/v2"):
                        out(M["path"], a.lineno, "/api/v2 route outside services/gateway")
        for p, n, _, parent, pre, _ in S.mounts:  # include_router prefix, even when the router itself is unresolved
            if any((pf + pre).startswith("/api/v2") for pf in S.full(parent)):
                out(p, n.lineno, f"prefix {pre!r} builds /api/v2 outside services/gateway")
        for key, (_, p, ln) in S.routers.items():  # mounted prefixes + own prefix
            if S.own_prefix(key).startswith("/v2") or any(f.startswith("/api/v2") for f in S.full(key)):
                out(p, ln, "router prefix builds /api/v2 outside services/gateway")
        for path, m, p, ln, *_ in S.routes:
            if path.startswith("/api/v2"):
                out(p, ln, f"{m.upper()} {path} resolves to /api/v2 outside services/gateway")


def r8_no_shared_code(c: Ctx):
    others = lambda s: {x for x in SERVICES if x != s}
    for p in c.files("**/__init__.py"):  # a package kept outside the services is shared code
        if p.relative_to(c.root).parts[0] not in ("services", "frontend", "scripts", "tests"):
            c.add("R8-no-shared-code", p, 1, "python package outside services/*: shared code between services")
    for p in c.files("services/*/requirements*.txt"):
        for i, line in c.lines(p):
            if re.match(r"\s*(-e\b|--editable\b)|.*(\.\./|\bfile:)", nocomment(line)):
                c.add("R8-no-shared-code", p, i, f"local or editable install: {line.strip()}")
    for p in c.files("services/*/requirements*.txt"):
        for i, line in c.lines(p):
            if not re.match(r"\s*-(?!e\b|-editable\b)", line) and re.search(r"git\+|https?://", nocomment(line)):
                c.add("R8-no-shared-code", p, i, f"requirement installed from a URL: {line.strip()}")
    pkgs: dict[str, list[str]] = {}
    for d in c.files("services/*/*/__init__.py"):
        pkgs.setdefault(d.parent.name, []).append(c.service_of(d))
    for name, svcs in pkgs.items():
        if len(svcs) > 1 and name not in ("app", "tests"):
            for p in c.files(f"services/*/{name}/__init__.py"):
                c.add("R8-no-shared-code", p, 1, f"top-level package {name} copied in {', '.join(sorted(svcs))}")
    # names (file stem, parent dir, top dir) of .py files kept outside services/frontend/scripts/tests
    outside = {n for q in c.files("**/*.py") if q.relative_to(c.root).parts[0] not in ("services", "frontend", "scripts", "tests")
               for n in (q.stem, q.parent.name, q.relative_to(c.root).parts[0])}
    for p in c.files("services/**/*.py"):
        svc = c.service_of(p)
        tree = c.py_ast(p)
        if tree:
            for ln, mod in imported_modules(tree):
                top = mod.split(".")[0]
                if top == "services" or top in others(svc):
                    c.add("R8-no-shared-code", p, ln, f"{svc} imports {mod}")
                elif (c.root / top / "__init__.py").exists() or (c.root / f"{top}.py").exists() or (
                    top in outside
                ):
                    c.add("R8-no-shared-code", p, ln, f"{svc} imports root-level package {top}")
        for i, line in c.lines(p):
            if re.search(r"sys\.path\.(append|insert)\(.*(\.\.|services)", line):
                c.add("R8-no-shared-code", p, i, "sys.path hack towards another package")


def norm(path: str):
    return re.sub(r"\{[^}]*\}", "{}", path)


class Svc:
    """Routes of one service: module constants, APIRouter prefixes and include_router mounts folded into full paths."""

    def __init__(self, c: Ctx, svc: str, paths):
        app = c.root / "services" / svc / "app"
        self.mods, self.routers, self.mounts, self.routes = {}, {}, [], []  # routers: (module, var) -> (call, file, line)
        for p in paths:
            tree = c.py_ast(p)
            if tree:
                parts = list(p.relative_to(app).with_suffix("").parts)
                assigns = {t.id: n.value for n in tree.body if isinstance(n, (ast.Assign, ast.AnnAssign)) and n.value
                           for t in (n.targets if isinstance(n, ast.Assign) else [n.target]) if isinstance(t, ast.Name)}
                self.mods[".".join(parts[:-1] if parts[-1] == "__init__" else parts)] = {
                    "path": p, "tree": tree, "pkg": parts[:-1], "assigns": assigns, "imports": {}}
        for m in self.mods.values():  # imports: name -> (module, None) for a module, (module, original name) otherwise
            for n in ast.walk(m["tree"]):
                if isinstance(n, ast.ImportFrom):
                    tgt = [*(m["pkg"][:max(0, len(m["pkg"]) - n.level + 1)] if n.level else []), *filter(None, (n.module or "").split("."))]
                    tgt = tgt[1:] if not n.level and tgt[:1] == ["app"] else tgt
                    for a in n.names:
                        sub = ".".join([*tgt, a.name])
                        m["imports"][a.asname or a.name] = (sub, None) if sub in self.mods else (".".join(tgt), a.name)
        for mn, m in self.mods.items():
            for n in ast.walk(m["tree"]):
                if isinstance(n, ast.Assign) and isinstance(n.value, ast.Call) and isinstance(n.targets[0], ast.Name) \
                        and (getattr(n.value.func, "id", None) or getattr(n.value.func, "attr", None)) == "APIRouter":
                    self.routers[(mn, n.targets[0].id)] = (n.value, m["path"], n.lineno)
        for mn, m in self.mods.items():
            for n in ast.walk(m["tree"]):
                if isinstance(n, ast.Call) and getattr(n.func, "attr", "") == "include_router" and n.args:
                    kw = {k.arg: k.value for k in n.keywords}
                    parent = self.rkey(mn, n.func.value.id) if isinstance(n.func.value, ast.Name) else None
                    self.mounts.append((m["path"], n, self.target(mn, n.args[0]), parent,
                                        (self.ev(mn, kw["prefix"]) if "prefix" in kw else "") or "", kw.get("dependencies")))
        for mn, m in self.mods.items():
            for n in ast.walk(m["tree"]):
                for d in n.decorator_list if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) else []:
                    if not (isinstance(d, ast.Call) and isinstance(d.func, ast.Attribute) and isinstance(d.func.value, ast.Name)):
                        continue
                    a0 = d.args[0] if d.args else next((k.value for k in d.keywords if k.arg == "path"), None)
                    path = self.ev(mn, a0) if a0 is not None else None
                    if path is None:
                        continue
                    if d.func.attr == "api_route":
                        ms = next((k.value for k in d.keywords if k.arg == "methods"), None)
                        methods = [e.value.lower() for e in getattr(ms, "elts", []) if isinstance(e, ast.Constant)]
                    elif d.func.attr in ("get", "post", "put", "patch", "delete"):
                        methods = [d.func.attr]
                    else:
                        continue
                    key = self.rkey(mn, d.func.value.id)
                    for full in self.full(key):
                        for me in methods:
                            self.routes.append((norm(full + path), me, m["path"], d.lineno, n, [*self.deps(key), *n.decorator_list]))

    def ev(self, mn, n, depth=0):
        """Value of a string expression: literal, f-string, `+`, module constant, imported constant. None if unknown."""
        if depth > 8 or mn not in self.mods:
            return None
        M, d = self.mods[mn], depth + 1
        if isinstance(n, ast.Constant):
            return n.value if isinstance(n.value, str) else None
        if isinstance(n, ast.BinOp) and isinstance(n.op, ast.Add):
            a, b = self.ev(mn, n.left, d), self.ev(mn, n.right, d)
            return a + b if a is not None and b is not None else None
        if isinstance(n, ast.JoinedStr):  # an unknown part is a path parameter, "{}"
            return "".join((self.ev(mn, v.value, d) or "{}") if isinstance(v, ast.FormattedValue) else v.value for v in n.values)
        if isinstance(n, ast.Name):
            if n.id in M["assigns"]:
                return self.ev(mn, M["assigns"][n.id], d)
            t, orig = M["imports"].get(n.id, (None, None))
            return self.ev(t, ast.Name(orig), d) if orig else None
        if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name):  # config.NAME
            t, orig = M["imports"].get(n.value.id, (None, 1))
            return self.ev(t, ast.Name(n.attr), d) if orig is None else None

    def rkey(self, mn, name, depth=0):
        """(module, variable) of the APIRouter that `name` designates in `mn`, following imports."""
        if (mn, name) in self.routers:
            return (mn, name)
        t, orig = self.mods[mn]["imports"].get(name, (None, None))
        return self.rkey(t, orig, depth + 1) if orig and t in self.mods and depth < 8 else None

    def target(self, mn, a):
        if isinstance(a, ast.Name):
            return self.rkey(mn, a.id)
        if isinstance(a, ast.Attribute) and isinstance(a.value, ast.Name):  # mod.router
            t, orig = self.mods[mn]["imports"].get(a.value.id, (None, 1))
            mods = [t] if orig is None else [k for k in self.mods if k.split(".")[-1] == a.value.id]  # not imported: match by file name
            return next((k for k in (self.rkey(m, a.attr) for m in mods if m in self.mods) if k), None)

    def own_prefix(self, key):
        call, mn = self.routers[key][0], key[0]
        return next((self.ev(mn, k.value) for k in call.keywords if k.arg == "prefix"), None) or ""

    def full(self, key, seen=()):
        """Every full prefix a router is served under: the prefixes of its mounts, then its own."""
        if key is None or key in seen:
            return [""]
        mounted = [pf + m[4] for m in self.mounts if m[2] == key for pf in self.full(m[3], (*seen, key))]
        return [pf + self.own_prefix(key) for pf in mounted or [""]]

    def deps(self, key, seen=()):
        """`dependencies=` of a router and of the include_router calls that mount it (any mount counts)."""
        if key is None or key in seen:
            return []
        own = [k.value for k in self.routers[key][0].keywords if k.arg == "dependencies"]
        return [*own, *(x for m in self.mounts if m[2] == key for x in [m[5], *self.deps(m[3], (*seen, key))] if x is not None)]


def services(c: Ctx):
    """One Svc per service, built once per run."""
    if not hasattr(c, "svc"):
        by = {}
        for p in c.files(*APP_DIRS, skip_tests=True):
            by.setdefault(c.service_of(p), []).append(p)
        c.svc = {s: Svc(c, s, ps) for s, ps in by.items()}
    return c.svc


def routes_in(c: Ctx, files):
    """(full path, method, file, line, handler, dependency nodes) of the routes declared in `files`."""
    files = set(files)
    return [r for S in services(c).values() for r in S.routes if r[2] in files]


def gateway_routes(c: Ctx):
    return routes_in(c, c.files("services/gateway/app/routers/*.py"))


def _truth(t):
    """Constant truth value of a test, None when unknown."""
    if isinstance(t, ast.Constant):
        return bool(t.value)
    if isinstance(t, ast.UnaryOp) and isinstance(t.op, ast.Not):
        v = _truth(t.operand)
        return None if v is None else not v
    if isinstance(t, ast.BoolOp):
        vs = [_truth(v) for v in t.values]
        if isinstance(t.op, ast.And):
            return False if False in vs else True if all(v is True for v in vs) else None
        return True if True in vs else False if all(v is False for v in vs) else None


def _swallows(h) -> bool:
    """An except clause that catches HTTPException and neither raises nor returns."""
    t = h.type
    names = {getattr(e, "id", None) or getattr(e, "attr", None) for e in (t.elts if isinstance(t, ast.Tuple) else [t])}
    return (t is None or bool(names & {"HTTPException", "Exception", "BaseException"})) \
        and not any(isinstance(x, (ast.Raise, ast.Return)) for x in ast.walk(h))


def _live(n):
    """Children of `n` that can run: no dead branch, no swallowed try body, no nested def (called ones are followed by the caller)."""
    if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
        return []
    if isinstance(n, (ast.If, ast.IfExp)):
        t = _truth(n.test)
        body, orelse = ([x] if isinstance(x, ast.AST) else x for x in (n.body, n.orelse))
        return [n.test, *([] if t is False else body), *([] if t is True else orelse)]
    if isinstance(n, ast.Try):
        return n.finalbody if any(_swallows(h) for h in n.handlers) else [*n.body, *n.handlers, *n.orelse, *n.finalbody]
    return list(ast.iter_child_nodes(n))


def _jwt_dep(node, helpers, seen) -> bool:
    """`Depends(X)` / `Security(X)` in `node`, where X is require_jwt or a function that checks the JWT; an alias name is followed."""
    for n in ast.walk(node):
        if isinstance(n, ast.Call) and (getattr(n.func, "id", None) or getattr(n.func, "attr", None)) in ("Depends", "Security"):
            a = n.args[0] if n.args else next((k.value for k in n.keywords if k.arg == "dependency"), None)
            name = getattr(a, "id", None) or getattr(a, "attr", None)
            h = helpers.get(name)
            if name == "require_jwt" or (isinstance(h, (ast.FunctionDef, ast.AsyncFunctionDef)) and h not in seen and checks_jwt(h, helpers, (), (*seen, h))):
                return True
        elif isinstance(n, ast.Name) and n.id in helpers and not isinstance(helpers[n.id], (ast.FunctionDef, ast.AsyncFunctionDef)) \
                and helpers[n.id] not in seen and _jwt_dep(helpers[n.id], helpers, (*seen, helpers[n.id])):  # Annotated alias
            return True
    return False


def checks_jwt(fn, helpers=None, deps=(), seen=()) -> bool:
    # helpers: name -> gateway function, or Annotated alias holding a Depends. A call to a function taking `needs_jwt` counts only
    # with needs_jwt=True; an unknown function is assumed to ignore the JWT.
    helpers, a = helpers or {}, fn.args
    sig = [*deps, *fn.decorator_list, *(x.annotation for x in [*a.posonlyargs, *a.args, *a.kwonlyargs] if x.annotation), *a.defaults, *(d for d in a.kw_defaults if d)]
    if any(_jwt_dep(x, helpers, (*seen, fn)) for x in sig):
        return True
    nested = {f.name: f for f in ast.walk(fn) if isinstance(f, (ast.FunctionDef, ast.AsyncFunctionDef)) and f is not fn}
    stack = list(fn.body)
    while stack:
        n = stack.pop()
        if isinstance(n, ast.Call):
            name = getattr(n.func, "id", None) or getattr(n.func, "attr", None)
            if name == "require_jwt":
                return True
            h = nested.get(name) or helpers.get(name)
            if isinstance(h, (ast.FunctionDef, ast.AsyncFunctionDef)) and h is not fn and h not in seen:
                gated = any(x.arg == "needs_jwt" for x in [*h.args.args, *h.args.kwonlyargs])
                on = any(k.arg == "needs_jwt" and isinstance(k.value, ast.Constant) and k.value.value is True for k in n.keywords)
                if (on or not gated) and checks_jwt(h, helpers, (), (*seen, fn, h)):
                    return True
        stack.extend(_live(n))
    return False


def contract_openapi(c: Ctx):
    spec = c.root / "docs/api/gateway.openapi.yaml"
    if not spec.exists():
        return
    docs, cur, op, secured = [], None, None, set()
    for i, line in c.lines(spec):
        m = re.match(r"^  (/api/v2\S*):\s*$", line)
        if m:
            cur, op = (norm(m.group(1)), i), None
        elif re.match(r"^  \S", line) or re.match(r"^\S", line):
            cur = None
        elif cur and (m := re.match(r"^    (get|post|put|patch|delete):\s*$", line)):
            docs.append((cur[0], m.group(1), i))
            op = (cur[0], m.group(1))
        elif op and re.match(r"^      security:(?!\s*\[\s*\]\s*(#.*)?$)", line):  # `security: []` means public
            secured.add(op)
    routes = gateway_routes(c)
    gw = {(r[0], r[1]) for r in routes if r[0].startswith("/api/v2")}
    # shortcut: a catch-all `/x/{path:path}` proxy covers every spec path below `/x/`.
    # The `/api/v2/{path}` 404 fallback is not a route for a spec path.
    catch = {(p[:-2], m) for p, m in gw if p.endswith("/{}") and p != "/api/v2/{}"}
    for path, m, i in docs:
        covered = any(path.startswith(pre) and m == mm for pre, mm in catch)
        if (path, m) not in gw and not covered:
            c.add("CONTRACT-openapi", spec, i, f"{m.upper()} {path} has no gateway route")
    spec_set = {(p, m) for p, m, _ in docs}
    for path, m, p, ln, *_ in routes:
        if not path.startswith("/api/v2"):
            continue
        is_catch = path.endswith("/{}") and any(q.startswith(path[:-2]) for q, _ in spec_set)
        if m in ("head", "options") or is_catch:
            continue
        if (path, m) not in spec_set:
            c.add("CONTRACT-openapi", p, ln, f"{m.upper()} {path} is not in gateway.openapi.yaml")

    helpers = {}  # gateway functions by name, and module-level aliases holding a Depends/Security (Annotated[...])
    for p in c.files("services/gateway/app/**/*.py"):
        tree = c.py_ast(p) or ast.Module([], [])
        for f in ast.walk(tree):
            if isinstance(f, (ast.FunctionDef, ast.AsyncFunctionDef)):
                helpers.setdefault(f.name, f)
        for f in tree.body:
            if isinstance(f, ast.Assign) and isinstance(f.targets[0], ast.Name):
                helpers.setdefault(f.targets[0].id, f.value)
    for path, m in sorted(secured):  # a security requirement in the spec must be enforced by the handler
        r = next((x for x in routes if (x[0], x[1]) == (path, m)), None) or next(
            (x for x in routes if x[0].endswith("/{}") and x[0] != "/api/v2/{}" and x[1] == m and path.startswith(x[0][:-2])), None)
        if r and not checks_jwt(r[4], helpers, r[5]):
            c.add("CONTRACT-openapi", r[2], r[3], f"{m.upper()} {path} requires security in the spec but the handler never checks the JWT")


def po_no_dropped_tech(c: Ctx):
    word = re.compile(r"\b(" + "|".join(DROPPED) + r")\b", re.I)
    sub = re.compile("(" + "|".join(DROPPED) + ")", re.I)  # `aioredis`, `redis-py`: substring of a package or module name
    names = ("requirements*.txt", "package.json", "Dockerfile*", "docker-compose*.yml")
    for p in c.files(*(f"**/{n}" for n in names), "k8s/**/*.yaml", "deploy/**/*.yaml"):
        if {"scripts", "docs"} & set(p.relative_to(c.root).parts):
            continue
        for i, line in c.lines(p):
            code = re.sub(r"(^|\s)#.*", "", line) if p.suffix != ".json" else line
            m = (sub if p.name.startswith("requirements") else word).search(code)
            if m:
                c.add("PO-no-dropped-tech", p, i, f"dropped tech {m.group(1).lower()}")
    for p in c.files("services/*/app/**/*.py", skip_tests=True):
        tree = c.py_ast(p)
        for ln, mod in imported_modules(tree) if tree else ():
            if sub.search(mod):
                c.add("PO-no-dropped-tech", p, ln, f"imports dropped tech {mod}")
        for n in strings(tree) if tree else ():
            if "stream321.logs" in n.value:
                c.add("PO-no-dropped-tech", p, n.lineno, "dropped stream321.logs exchange")
    for p in c.files("services/gateway/app/**/*.py", skip_tests=True):  # no Gateway cache (Redis was dropped)
        tree = c.py_ast(p)
        for n in ast.walk(tree) if tree else ():
            hit = None
            if isinstance(n, ast.Name) and n.id == "lru_cache":
                hit = "lru_cache"
            elif isinstance(n, ast.Attribute) and n.attr in ("lru_cache", "cache") and isinstance(n.value, ast.Name) and n.value.id == "functools":
                hit = f"functools.{n.attr}"
            elif isinstance(n, (ast.Import, ast.ImportFrom)):
                hit = next((m for _, m in imported_modules(ast.Module([n], []))
                           if m.split(".")[0] == "cachetools" or m in ("functools.lru_cache", "functools.cache")), None)
            elif isinstance(n, (ast.Assign, ast.AnnAssign)):
                tg = n.targets if isinstance(n, ast.Assign) else [n.target]
                hit = next((t.id for t in tg if isinstance(t, ast.Name) and re.match(r"(?i)_*cache(?!_?control)", t.id)), None)
            if hit:
                c.add("PO-no-dropped-tech", p, n.lineno, f"gateway cache ({hit}), caching was dropped")
        # a module-level empty dict with a cache-like name that a function fills is a cache
        empty = lambda v: (isinstance(v, ast.Dict) and not v.keys) or (
            isinstance(v, ast.Call) and (not v.args or getattr(v.func, "id", None) == "defaultdict") and (getattr(v.func, "id", None) or getattr(v.func, "attr", None)) in ("dict", "OrderedDict", "defaultdict"))
        shared = {t.id for n in (tree.body if tree else ()) if isinstance(n, (ast.Assign, ast.AnnAssign)) and empty(n.value)
                  for t in (n.targets if isinstance(n, ast.Assign) else [n.target]) if isinstance(t, ast.Name) and re.search(r"(?i)cache|memo|responses|store|seen|_kv", t.id)}
        for fn in ast.walk(tree) if tree else ():
            for n in ast.walk(fn) if isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)) else ():
                tg = n.targets if isinstance(n, ast.Assign) else [n.target] if isinstance(n, (ast.AugAssign, ast.AnnAssign)) else []
                hit = next((t.value.id for t in tg if isinstance(t, ast.Subscript) and isinstance(t.value, ast.Name) and t.value.id in shared), None)
                if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr in ("setdefault", "update") \
                        and isinstance(n.func.value, ast.Name) and n.func.value.id in shared:
                    hit = n.func.value.id
                if hit:
                    c.add("PO-no-dropped-tech", p, n.lineno, f"gateway cache ({hit} is filled by a function), caching was dropped")


def bus_contract(c: Ctx):
    # shortcut: string literals only; a type built at run time (f-string, concatenation) is not traced.
    for p in c.files(*APP_DIRS, skip_tests=True):
        tree = c.py_ast(p)
        if not tree:
            continue
        svc = c.service_of(p)
        own = QUEUE_PREFIX.get(svc, f"{svc}.")
        consts = {t.id: n.value.value for n in tree.body if isinstance(n, ast.Assign) and isinstance(n.value, ast.Constant)
                  for t in n.targets if isinstance(t, ast.Name)}
        for n in strings(tree):
            if re.fullmatch(r"video\.[\w.-]*ed", n.value) and n.value not in ROUTING_KEYS:
                c.add("BUS-contract", p, n.lineno, f"event type {n.value!r} not in the bus contract")
            if re.fullmatch(r"(auth|catalog|media)\.[a-z]+(?:-[a-z]+)+", n.value) and not n.value.startswith(own):
                c.add("BUS-contract", p, n.lineno, f"queue {n.value!r} belongs to another service")
        for n in ast.walk(tree):
            if not isinstance(n, ast.Call):
                continue
            fn = n.func.attr if isinstance(n.func, ast.Attribute) else ""
            keys = [k.value for k in n.keywords if k.arg == "routing_key"]
            if fn == "bind" and len(n.args) > 1:
                keys.append(n.args[1])
            for k in keys:
                if isinstance(k, ast.Constant) and isinstance(k.value, str) and k.value not in ROUTING_KEYS:
                    c.add("BUS-contract", p, k.lineno, f"routing key {k.value!r} not in the bus contract")
            if fn in ("iterator", "consume") and any(
                k.arg == "no_ack" and isinstance(k.value, ast.Constant) and k.value.value is True for k in n.keywords
            ):
                c.add("BUS-contract", p, n.lineno, "consumers ack manually after commit: no_ack=True is forbidden")
            if fn in ("declare_queue", "declare_exchange"):
                d = next((k.value for k in n.keywords if k.arg == "durable"), None)
                if not (isinstance(d, ast.Constant) and d.value is True):
                    c.add("BUS-contract", p, n.lineno, f"{fn} must pass durable=True")
            if fn == "declare_queue":
                q = n.args[0] if n.args else next((k.value for k in n.keywords if k.arg == "name"), None)
                q = consts.get(q.id) if isinstance(q, ast.Name) else getattr(q, "value", None)
                if isinstance(q, str) and not q.startswith(own):
                    c.add("BUS-contract", p, n.lineno, f"queue {q!r} must start with {own!r}")
            if fn == "declare_exchange":
                ex = n.args[0] if n.args else next((k.value for k in n.keywords if k.arg == "name"), None)
                if isinstance(ex, ast.Constant) and ex.value != EXCHANGE:
                    c.add("BUS-contract", p, ex.lineno, f"exchange {ex.value!r}, expected {EXCHANGE}")


def no_new_service(c: Ctx):
    services = c.root / "services"
    for d in sorted(services.iterdir()) if services.is_dir() else ():
        if d.is_dir() and not d.name.startswith((".", "__")) and d.name not in SERVICE_DIRS:
            c.add("NO-NEW-SERVICE", d, 1, f"services/{d.name} is not an allowed service")
    for p, doc, base in k8s_docs(c):
        kind = re.search(r"^kind:\s*(\w+)", doc, re.M)
        name = doc_name(doc)
        if kind and kind.group(1) in ("Deployment", "StatefulSet", "DaemonSet", "Job", "CronJob", "Pod") and name not in WORKLOADS:
            c.add("NO-NEW-SERVICE", p, base, f"{kind.group(1)} {name} is not an allowed workload")
        elif kind and name in WORKLOADS:
            # shortcut: list items found by indentation, no YAML parser; flow-style `containers: [...]` is missed.
            ind = item = key = None
            for n, line in enumerate(nocomment(x) for x in doc.splitlines()):
                m = re.match(r"^(\s*)(?:initContainers|containers):\s*$", line)
                if m:
                    ind, item = len(m.group(1)), None
                    continue
                m = re.match(r"^(\s*)(- )?(.*)", line)
                if ind is None or not line.strip():
                    continue
                if len(m.group(1)) < ind or (len(m.group(1)) == ind and not m.group(2)):
                    ind = None
                    continue
                if m.group(2) and item is None:
                    item = len(m.group(1))
                if m.group(2) and len(m.group(1)) == item:
                    key = item + 2  # column of the item's keys, whatever their order
                elif len(m.group(1)) != key:
                    continue
                nm = re.match(r"name:\s*(\S+)", m.group(3))
                if nm and nm.group(1) not in WORKLOADS[name]:
                    c.add("NO-NEW-SERVICE", p, base + n, f"container {nm.group(1)} is not allowed in {name}")
    for p, unit, base in k8s_units(c):  # a kustomize patch that adds a container
        tgt = re.search(r"kind:\s*(?:Deployment|StatefulSet|DaemonSet)\s+name:\s*(\S+)", unit)
        if p.name.startswith("kustomization") and tgt and re.search(r"containers(?:/-)?\s*$|^\s*containers:", unit, re.M | re.I):
            text = "\n".join(nocomment(x) for x in unit.splitlines())
            text = text[text.index("patch:"):]
            # a container name is a `- name:` item under `containers:` or the `name:` under a JSON-patch `value:`; env, volume and metadata names are not
            # shortcut: a strategic-merge item with `image` before `name` is missed.
            names = re.findall(r"containers/[-\d]+\s*\n\s*value:\s*\n\s*name:\s*(\S+)", text)
            for m in re.finditer(r"^(\s*)containers:\s*\n((?:\1[ \t]+.*\n?)*)", text, re.M):
                first = re.match(r"\s*", m.group(2)).group(0).lstrip("\n")
                names += re.findall(rf"^{first}- name:\s*(\S+)", m.group(2), re.M)
            for n in names:
                if n not in WORKLOADS.get(tgt.group(1), ()):
                    c.add("NO-NEW-SERVICE", p, base, f"patch adds container {n} to {tgt.group(1)}")


def r5_no_video_on_bus(c: Ctx):
    # shortcut: payload keys only; bytes read from an .mp4 and sent under another key are not traced.
    for p in c.files(*APP_DIRS, skip_tests=True):
        tree = c.py_ast(p)
        for n in ast.walk(tree) if tree else ():
            keys = [(k.value, k.lineno) for k in getattr(n, "keys", []) if isinstance(k, ast.Constant)]
            if isinstance(n, ast.Dict):  # a MIME map ({".mp4": "video/mp4"}, {"video/mp4": ".mp4"}) is not a publish payload
                keys = [x for x in keys if not str(x[0]).startswith(".") and "/" not in str(x[0])]
            if isinstance(n, ast.Call) and "publish" in ast.unparse(n.func):
                keys += [(k.arg, n.lineno) for k in n.keywords]
            for key, ln in keys:
                if re.search(r"(?i)^file$|mp4|video_?(bytes|content|data)", str(key)) or (
                        re.search(r"(?i)base64|b64", str(key)) and not str(key).startswith("thumbnail_")):
                    c.add("R5-no-video-on-bus", p, ln, f"{key!r} key: video files must not travel on the bus")


def r7_identity(c: Ctx):
    auth_flow = "services/auth/app/routers/auth.py"  # login/me read the bearer token themselves
    for p in c.files(*APP_DIRS, skip_tests=True):
        if c.service_of(p) == "gateway" or p.relative_to(c.root).as_posix() == auth_flow:
            continue
        tree = c.py_ast(p)
        for n in ast.walk(tree) if tree else ():
            name = n.id if isinstance(n, ast.Name) else n.attr if isinstance(n, ast.Attribute) else n.name if isinstance(n, ast.alias) \
                else n.arg if isinstance(n, ast.arg) else n.value if isinstance(n, ast.Constant) and isinstance(n.value, str) else ""
            if name.lower() == "authorization" or name in ("HTTPBearer", "HTTPAuthorizationCredentials", "OAuth2PasswordBearer", "HTTPBasic"):
                c.add("R7-identity", p, getattr(n, "lineno", 1), f"{c.service_of(p)} reads the Authorization header, only the Gateway does")
    for p in c.files("services/gateway/app/**/*.py", skip_tests=True):  # forward a whitelist, never every client header
        for i, line in c.lines(p):
            if re.search(r"dict\(\s*request\.headers|\*\*\s*request\.headers|request\.headers\.(items|raw|keys|multi_items|copy)\b", line):
                c.add("R7-identity", p, i, "gateway forwards client headers wholesale")
        tree = c.py_ast(p) or ast.Module([], [])
        lits = {}  # literal collection -> name it is bound to ("" when unnamed)
        for n in ast.walk(tree):
            if isinstance(n, (ast.Assign, ast.AnnAssign)) and n.value is not None:
                t = n.targets[0] if isinstance(n, ast.Assign) else n.target
                for v in ast.walk(n.value):
                    lits.setdefault(v, t.id if isinstance(t, ast.Name) else "")
        iterated = {g.iter for n in ast.walk(tree) for g in (getattr(n, "generators", None) or ([n] if isinstance(n, ast.For) else []))}
        for n in ast.walk(tree):  # the whitelist must not relay a client-supplied identity
            if not isinstance(n, (ast.Tuple, ast.List, ast.Set)) or not all(isinstance(k, ast.Constant) and isinstance(k.value, str) for k in n.elts):
                continue  # a (name, value) pair is the Gateway setting a header
            name = lits.get(n, "")
            # shortcut: a deny list is recognised by its name (STRIP/DROP/HOP/DENY/...); an unnamed literal counts only when iterated
            if (name == "" and n not in iterated) or re.search(r"(?i)strip|drop|hop|deny|forbid|block|remov|reject", name):
                continue
            for k in n.elts:
                if re.match(r"x-(user-.*|channel-id)$", k.value, re.I):
                    c.add("R7-identity", p, k.lineno, f"{k.value!r} in a header list: the Gateway sets identity headers, the client never does")


def r9_dockerfiles(c: Ctx):
    dirs = [d.parent.parent for d in c.files("services/*/app/__init__.py", "services/*/app/main.py")]
    if (c.root / "frontend/package.json").exists():
        dirs.append(c.root / "frontend")
    for d in sorted(set(dirs)):
        if not (d / "Dockerfile").exists():
            c.add("R9-dockerfile", d, 1, f"{d.relative_to(c.root)} has no Dockerfile")


RULES = {
    "R1-client": r1_client,
    "R1-ingress": r1_ingress,
    "R2-no-http": r2_no_http,
    "R4-one-owner": r4_one_owner,
    "R6-v2-in-gateway": r6_v2_in_gateway,
    "R5-no-video-on-bus": r5_no_video_on_bus,
    "R7-identity": r7_identity,
    "R8-no-shared-code": r8_no_shared_code,
    "R9-dockerfile": r9_dockerfiles,
    "NO-NEW-SERVICE": no_new_service,
    "CONTRACT-openapi": contract_openapi,
    "PO-no-dropped-tech": po_no_dropped_tech,
    "BUS-contract": bus_contract,
}


def run(root: Path, rule: str | None = None):
    c = Ctx(root.resolve())
    for name, fn in RULES.items():
        if rule in (None, name):
            fn(c)
    return sorted(c.out)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default=".")
    ap.add_argument("--rule", choices=sorted(RULES))
    a = ap.parse_args(argv)
    out = run(Path(a.root), a.rule)
    for rule, path, line, msg in out:
        print(f"{rule} {path}:{line} {msg}")
    return 1 if out else 0


if __name__ == "__main__":
    sys.exit(main())
