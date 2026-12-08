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
HTTP_MODULES = {"httpx", "requests", "aiohttp", "urllib.request"}
DROPPED = ("redis", "logstash", "elasticsearch", "kibana", "grafana", "cloudflare")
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


def r1_client(c: Ctx):
    for p in c.files("frontend/src/**/*"):
        for i, line in c.lines(p):
            if re.search(r"(?<!\w)/api/(?!v2(?![\w-]))", line):
                c.add("R1-client", p, i, "SPA calls a non-/api/v2 path")
    vite = c.root / "frontend/vite.config.ts"
    if vite.exists():
        text = vite.read_text()
        m = re.search(r"""['"]/api['"]\s*:\s*(?:\{[^}]*?target\s*:\s*)?['"]([^'"]+)['"]""", text)
        line = text[: m.start()].count("\n") + 1 if m else 1
        if not m:
            c.add("R1-client", vite, 1, "no /api proxy to the Gateway")
        elif not re.search(r":8000\b", m.group(1)):
            c.add("R1-client", vite, line, f"/api proxied to {m.group(1)}, expected Gateway :8000")


def k8s_docs(c: Ctx):
    for p in c.files("k8s/**/*.yaml", "k8s/**/*.yml"):
        text = p.read_text()
        pos = 0
        for doc in re.split(r"^---\s*$", text, flags=re.M):
            at = text.find(doc, pos)
            yield p, doc, text[:at].count("\n") + 1
            pos = at + len(doc)


def r1_ingress(c: Ctx):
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
                if re.match(r"/api(/|$)", m.group(1)) and (not svc or svc.group(1) != "gateway"):
                    ln = base + doc[: m.start()].count("\n")
                    c.add("R1-ingress", p, ln, f"{m.group(1)} routed to {svc.group(1) if svc else '?'}, not gateway")


def r2_no_http(c: Ctx):
    for p in c.files("services/*/app/**/*.py", skip_tests=True):
        svc = c.service_of(p)
        tree = c.py_ast(p)
        if svc != "gateway" and tree:
            for ln, mod in imported_modules(tree):
                if mod in HTTP_MODULES or mod.split(".")[0] in HTTP_MODULES - {"urllib.request"}:
                    c.add("R2-no-http", p, ln, f"{svc} imports HTTP client {mod}")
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
    seen: dict[str, tuple[str, Path, int]] = {}
    for p, doc, base in k8s_docs(c):
        if "/config/" in "/" + p.relative_to(c.root).as_posix():
            continue
        owner = re.sub(r"-db$", "", p.stem)
        for i, line in enumerate(doc.splitlines()):
            m = re.search(r"claimName:\s*(\S+)|name:\s*(\w+_DATABASE_URL)\b|key:\s*(\w*(?:DB|DATABASE)\w*)\b", line)
            if not m:
                continue
            tok = next(g for g in m.groups() if g)
            first = seen.setdefault(tok, (owner, p, base + i))
            if first[0] != owner:
                c.add("R4-one-owner", p, base + i, f"{tok} also used by {first[0]} ({first[1].relative_to(c.root)}:{first[2]})")
    vols: dict[str, tuple[str, Path]] = {}
    for p in c.files("services/*/docker-compose*.yml"):
        svc = c.service_of(p)
        text = p.read_text()
        m = re.search(r"^volumes:\s*\n((?:[ \t]+.*\n?|\n)*)", text, re.M)
        if not m:
            continue
        for v in re.finditer(r"^  (\S+):\s*\n((?:    .*\n?)*)", m.group(1), re.M):
            body = v.group(2)
            if not re.search(r"external:\s*true", body):
                continue
            nm = re.search(r"name:\s*(\S+)", body)
            key = nm.group(1) if nm else v.group(1)
            if key in vols and vols[key][0] != svc:
                ln = text[: m.start(1) + v.start()].count("\n") + 1
                c.add("R4-one-owner", p, ln, f"external volume {key} also in {vols[key][0]} compose")
            vols.setdefault(key, (svc, p))


def r6_v2_in_gateway(c: Ctx):
    for p in c.files("services/*/app/**/*.py", skip_tests=True):
        tree = c.py_ast(p)
        if c.service_of(p) == "gateway" or not tree:
            continue
        for n in ast.walk(tree):  # real route/router declarations, not docstrings
            if isinstance(n, ast.Call):
                for a in [*n.args, *(k.value for k in n.keywords)]:
                    if isinstance(a, ast.Constant) and isinstance(a.value, str) and a.value.startswith("/api/v2"):
                        c.add("R6-v2-in-gateway", p, a.lineno, "/api/v2 route outside services/gateway")


def r8_no_shared_code(c: Ctx):
    others = lambda s: {x for x in SERVICES if x != s}
    pkgs: dict[str, list[str]] = {}
    for d in c.files("services/*/*/__init__.py"):
        pkgs.setdefault(d.parent.name, []).append(c.service_of(d))
    for name, svcs in pkgs.items():
        if len(svcs) > 1 and name not in ("app", "tests"):
            for p in c.files(f"services/*/{name}/__init__.py"):
                c.add("R8-no-shared-code", p, 1, f"top-level package {name} copied in {', '.join(sorted(svcs))}")
    for p in c.files("services/**/*.py"):
        svc = c.service_of(p)
        tree = c.py_ast(p)
        if tree:
            for ln, mod in imported_modules(tree):
                top = mod.split(".")[0]
                if top == "services" or top in others(svc):
                    c.add("R8-no-shared-code", p, ln, f"{svc} imports {mod}")
        for i, line in c.lines(p):
            if re.search(r"sys\.path\.(append|insert)\(.*(\.\.|services)", line):
                c.add("R8-no-shared-code", p, i, "sys.path hack towards another package")


def norm(path: str):
    return re.sub(r"\{[^}]*\}", "{}", path)


def gateway_routes(c: Ctx):
    routes = []  # (path, method, file, line)
    for p in c.files("services/gateway/app/routers/*.py"):
        tree = c.py_ast(p)
        if not tree:
            continue
        prefixes = {}
        for n in ast.walk(tree):
            if isinstance(n, ast.Assign) and isinstance(n.value, ast.Call):
                for kw in n.value.keywords:
                    if kw.arg == "prefix" and isinstance(kw.value, ast.Constant):
                        prefixes[n.targets[0].id] = kw.value.value
        for n in ast.walk(tree):
            if not isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            for d in n.decorator_list:
                if not (isinstance(d, ast.Call) and isinstance(d.func, ast.Attribute) and d.args):
                    continue
                if not (isinstance(d.args[0], ast.Constant) and isinstance(d.func.value, ast.Name)):
                    continue
                attr = d.func.attr
                if attr == "api_route":
                    ms = next((k.value for k in d.keywords if k.arg == "methods"), None)
                    methods = [e.value.lower() for e in getattr(ms, "elts", []) if isinstance(e, ast.Constant)]
                elif attr in ("get", "post", "put", "patch", "delete"):
                    methods = [attr]
                else:
                    continue
                full = prefixes.get(d.func.value.id, "") + d.args[0].value
                for m in methods:
                    routes.append((norm(full), m, p, d.lineno))
    return routes


def contract_openapi(c: Ctx):
    spec = c.root / "docs/api/gateway.openapi.yaml"
    if not spec.exists():
        return
    docs, cur = [], None
    for i, line in c.lines(spec):
        m = re.match(r"^  (/api/v2\S*):\s*$", line)
        if m:
            cur = (norm(m.group(1)), i)
        elif re.match(r"^  \S", line) or re.match(r"^\S", line):
            cur = None
        elif cur and (m := re.match(r"^    (get|post|put|patch|delete):\s*$", line)):
            docs.append((cur[0], m.group(1), i))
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
    for path, m, p, ln in routes:
        if not path.startswith("/api/v2"):
            continue
        is_catch = path.endswith("/{}") and any(q.startswith(path[:-2]) for q, _ in spec_set)
        if m in ("head", "options") or is_catch:
            continue
        if (path, m) not in spec_set:
            c.add("CONTRACT-openapi", p, ln, f"{m.upper()} {path} is not in gateway.openapi.yaml")


def po_no_dropped_tech(c: Ctx):
    word = re.compile(r"\b(" + "|".join(DROPPED) + r")\b", re.I)
    names = ("requirements*.txt", "package.json", "Dockerfile*", "docker-compose*.yml")
    for p in c.files(*(f"**/{n}" for n in names), "k8s/**/*.yaml"):
        if {"scripts", "docs"} & set(p.relative_to(c.root).parts):
            continue
        for i, line in c.lines(p):
            code = re.sub(r"(^|\s)#.*", "", line) if p.suffix != ".json" else line
            m = word.search(code)
            if m:
                c.add("PO-no-dropped-tech", p, i, f"dropped tech {m.group(1).lower()}")
    for p in c.files("services/*/app/**/*.py", skip_tests=True):
        tree = c.py_ast(p)
        for ln, mod in imported_modules(tree) if tree else ():
            if mod.split(".")[0].lower() in DROPPED:
                c.add("PO-no-dropped-tech", p, ln, f"imports dropped tech {mod}")


def bus_contract(c: Ctx):
    # shortcut: only string literals are checked; `routing_key=kind` variables are not traced.
    for p in c.files("services/*/app/**/*.py", skip_tests=True):
        tree = c.py_ast(p)
        if not tree:
            continue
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
            if fn == "declare_exchange":
                ex = n.args[0] if n.args else next((k.value for k in n.keywords if k.arg == "name"), None)
                if isinstance(ex, ast.Constant) and ex.value != EXCHANGE:
                    c.add("BUS-contract", p, ex.lineno, f"exchange {ex.value!r}, expected {EXCHANGE}")


RULES = {
    "R1-client": r1_client,
    "R1-ingress": r1_ingress,
    "R2-no-http": r2_no_http,
    "R4-one-owner": r4_one_owner,
    "R6-v2-in-gateway": r6_v2_in_gateway,
    "R8-no-shared-code": r8_no_shared_code,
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
