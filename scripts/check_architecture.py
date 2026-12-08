#!/usr/bin/env python3
"""Architecture lint for Stream321 (docs/ARCHITECTURE.md). Standard library only.

Usage: python scripts/check_architecture.py [--root DIR] [--rule NAME]
Prints `RULE path:line message` per violation, exits 1 if any.
"""
import argparse
import ast
import json
import re
import sys
import textwrap
from pathlib import Path
from urllib.parse import urlparse

SKIP_DIRS = {".git", "node_modules", ".claude", ".venv", "venv", "__pycache__", "dist"}
PORT_OWNER = {"8000": "gateway", "8001": "auth", "8002": "catalog", "8003": "upload"}
ALIAS = {"media": "upload"}  # k8s calls the upload service "media"
SERVICES = ["auth", "catalog", "gateway", "media", "upload"]
HTTP_TOP = {"httpx", "requests", "aiohttp", "urllib", "urllib3"}  # `http.client` is matched separately
SERVICE_DIRS = {"auth", "catalog", "gateway", "rabbitmq", "upload"}
# workload name -> its allowed container names (`containers` and `initContainers`)
WORKLOADS = {
    "auth": {"auth"}, "catalog": {"catalog"}, "gateway": {"gateway"}, "media": {"media"}, "spa": {"spa"},
    "traefik": {"traefik"}, "auth-db": {"mariadb"}, "catalog-db": {"mariadb"}, "rabbitmq": {"rabbitmq"},
    "prometheus": {"prometheus"},
}
QUEUE_PREFIX = {"auth": "auth.", "catalog": "catalog.", "upload": "media."}
APP_DIRS = ("services/*/app/**/*.py",)
DROPPED = ("redis", "logstash", "elasticsearch", "kibana", "grafana", "cloudflare", "valkey", r"stream321\.logs", "memcached?", "pymemcache", "async[-_]lru", "aiocache")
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


_R1_SINK = r"""\b(?:fetch|EventSource|WebSocket|loadSource|axios\.?\w*)\(|\bsrc\s*=\s*\{?|\.open\(\s*['"`]\w+['"`]\s*,"""

_R1_NEWURL = r"""\bnew\s+URL\([^()]*(?:\([^()]*\))*[^()]*,\s*['"`](?:https?|wss?)://"""


def _strip_comments(text: str, line_comments: bool) -> str:
    """Blank out `/* */` (and `//`) comments, keeping strings and line numbers."""
    out, i, q = [], 0, None
    while i < len(text):
        two, ch = text[i : i + 2], text[i]
        if q:
            out.append(ch)
            if ch == "\\" and i + 1 < len(text):
                out.append(text[i + 1])
                i += 1
            elif ch == q or (ch == "\n" and q != "`"):
                q = None
        elif ch == "/" and line_comments and two not in ("/*", "//") and text[i + 1 : i + 2] != ">" and text[i - 1 : i] != "<" and re.search(r"(^|[(,=:\[!&|?{};+\-*%<>~^])\s*$", text[max(0, text.rfind("\n", 0, i)) : i]) and (
            rx := re.match(r"/(?:\\.|\[(?:\\.|[^\]\\\n])*\]|[^/\\\n\[])+/", text[i:])
        ):  # shortcut: regex literal after an operator; `a / b / c` after an operand is not matched
            out.append(rx.group())
            i += len(rx.group())
            continue
        elif ch in "'\"" and not re.match(rf"{ch}(?:\\.|[^{ch}\\\n])*{ch}", text[i:]):
            out.append(ch)  # an apostrophe in JSX text: no closing quote on the line, not a string
        elif two == "/*":
            j = text.find("*/", i + 2)
            j = len(text) if j < 0 else j + 2
            out.append(re.sub(r"[^\n]", "", text[i:j]))
            i = j - 1
        elif two == "//" and line_comments:
            while i < len(text) and text[i] != "\n":
                i += 1
            continue
        else:
            q = ch if ch in "'\"`" else None
            out.append(ch)
        i += 1
    return "".join(out)


def _in_sink_call(prefix: str) -> bool:
    """True when the text ends inside the open parentheses of a sink call (`fetch(` split over several lines)."""
    depth = 0
    for i in range(len(prefix) - 1, -1, -1):
        if prefix[i] == ")":
            depth += 1
        elif prefix[i] == "(":
            if depth == 0 and re.search(_R1_SINK + "$", prefix[: i + 1]):
                return True
            depth = max(0, depth - 1)
    return False


def r1_client(c: Ctx):
    for p in c.files("frontend/src/**/*"):
        if p.suffix not in {".ts", ".tsx", ".js", ".jsx", ".vue", ".html", ".css"}:
            continue
        # shortcut: `//` is only a comment in script files; html/css keep it (unquoted `url(https://x)`)
        code = _strip_comments(p.read_text(errors="replace"), p.suffix in {".ts", ".tsx", ".js", ".jsx"}).split("\n")
        is_test = bool(re.search(r"\.(test|spec)\.|/(test|tests|__tests__)/", p.as_posix()))
        for i, line in enumerate(code, 1):
            # a module specifier (`from '../api/x'`, `import('./x')`) is not a call
            line = re.sub(r"""\b(from\s+|import\s*\(?\s*|require\(\s*|vi\.\w+\(\s*)(['"])[^'"]*\2""", "", line)
            if re.search(r"(?<!\w)/api/(?!v2(?![\w-]))|://[^\s'\"`/]+/api/(?!v2(?![\w-]))", line):
                c.add("R1-client", p, i, "SPA calls a non-/api/v2 path")
            if re.search(r"""['"`]//[\w$-]""", line) or re.search(r":800[0-3]\b", line) or re.search(
                # a bare scheme or `}//` followed by a host that is not location.host: the origin is built in code
                r"""['"`](?:(?:https?|wss?):)?//['"`]\s*\+(?!\s*(?:window\.)?location\.host)|\}//\$\{(?!(?:window\.)?location\.host)""", line
            ) or any(
                # shortcut: a link kept in a variable is allowed; a loaded one is caught by loader or host; vitest files may name localhost
                not m.group(1).startswith(("www.w3.org/", "${location.", "${window.location.")) and (
                    re.search(_R1_SINK + r"\s*['\"`]$", line[: m.start()])
                    or m.group(1).startswith("${")
                    or re.match(r"(localhost|127\.0\.0\.1)" if not is_test else r"(auth|catalog|gateway|media|upload|rabbitmq)\b", m.group(1))
                    or re.match(r"(auth|catalog|gateway|media|upload|rabbitmq)\b", m.group(1))
                )
                for m in re.finditer(r"(?:https?|wss?)://([^\s'\"`)]+)", line)
            ):
                c.add("R1-client", p, i, "SPA names an absolute URL or a service port, only /api/v2 is allowed")
        # an absolute origin kept in a const (or a name derived from it) is flagged when it reaches a sink anywhere in the file
        lines = list(enumerate(code, 1))
        for i, line in lines:
            # `const NAME = '//origin'` or an object property `{ name: 'https://origin' }`
            m = re.match(r"\s*(?:export\s+)?(?:const|let|var)\s+(\w+)(?:\s*:[^=]+)?\s*=\s*['\"`](?:(?:https?|wss?):)?//", line) or re.search(
                r"(\w+)\s*:\s*['\"`](?:(?:https?|wss?):)?//", line
            )
            nu = not is_test and re.search(_R1_NEWURL, line)  # parse-only `new URL(x, base)` is fine: only a sink makes it a call
            if nu:
                m = re.match(r"\s*(?:export\s+)?(?:const|let|var)\s+(\w+)(?:\s*:[^=]+)?\s*=\s*new\s+URL\(", line)
                if not m and (re.search(_R1_SINK, line) or _in_sink_call("\n".join(code[max(0, i - 6) : i - 1]) + "\n" + line[: nu.start()])):
                    c.add("R1-client", p, i, "SPA names an absolute URL or a service port, only /api/v2 is allowed")
            if not m:
                continue
            names = {m.group(1)}
            for _ in lines:  # propagate through `const url = NAME + ...`
                for _, l in lines:
                    d = re.match(r"\s*(?:export\s+)?(?:const|let|var)\s+(\w+)(?:\s*:[^=]+)?\s*=(.*)", l)
                    if d and any(re.search(rf"\b{n}\b", d.group(2)) for n in names):
                        names.add(d.group(1))
            if any(re.search(_R1_SINK, l) and any(re.search(rf"\b{n}\b", l) for n in names) for _, l in lines):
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


def list_items(doc: str):
    """(text, line offset) of each item of a `kind: List` document, dedented into a document of its own."""
    m = re.search(r"^items:[ \t]*\n", doc, re.M)
    items, col, n0 = [], None, doc[: m.end()].count("\n") if m else 0
    for i, l in enumerate(doc[m.end() :].splitlines(True) if m else ()):
        if re.match(r"[A-Za-z]", l):  # the next top-level key
            break
        mm = re.match(r"(\s*)- ", l)
        if mm and col in (None, len(mm.group(1))):
            col = len(mm.group(1))
            items.append([n0 + i, ""])
            l = l[:col] + "  " + l[col + 2 :]
        if items:
            items[-1][1] += l
    return [(textwrap.dedent(t), off) for off, t in items]


def expand_lists(doc: str, base: int):
    if re.search(r"^kind:\s*[\x22']?List\b", doc, re.M):
        for t, off in list_items(doc):
            yield from expand_lists(t, base + off)
    else:
        yield doc, base


def _yaml_of(o, ind=0):
    """A parsed JSON value as block YAML, so a JSON manifest goes through the same regexes as a YAML one."""
    pad = " " * ind
    scalar = lambda v: v if isinstance(v, str) and re.fullmatch(r"[\w./:-]+", v) else json.dumps(v)
    leaf = lambda v: not isinstance(v, (dict, list)) or not v
    if isinstance(o, dict) and o:
        return "".join(f"{pad}{k}: {scalar(v)}\n" if leaf(v) else f"{pad}{k}:\n{_yaml_of(v, ind + 2)}" for k, v in o.items())
    if isinstance(o, list) and o:
        return "".join(f"{pad}- {scalar(v)}\n" if leaf(v) else f"{pad}- {_yaml_of(v, ind + 2).lstrip()}" for v in o)
    return pad + json.dumps(o) + "\n"


def _json_docs(text: str):
    """(document, parsed JSON or None) of each `---` part of a file, parsed when it starts with `{` or `[`."""
    for doc in re.split(r"^---\s*$", text, flags=re.M):
        try:
            parsed = json.loads(doc) if doc.lstrip()[:1] in ("{", "[") else None
        except ValueError:
            parsed = None
        yield doc, parsed


def k8s_docs(c: Ctx, roots=("k8s", "deploy")):
    for p in c.files(*(f"{r}/**/*.{e}" for r in roots for e in ("yaml", "yml", "json"))):
        text = p.read_text()
        pos = 0
        for doc, parsed in _json_docs(text):
            at = text.find(doc, pos)
            line = text[:at].count("\n") + 1
            pos = at + len(doc)
            if isinstance(parsed, (dict, list)):  # a JSON manifest (any extension): each object is a document
                for obj in parsed if isinstance(parsed, list) else [parsed]:
                    if isinstance(obj, dict):
                        yield from ((p, d, b) for d, b in expand_lists(_yaml_of(obj), line))
            else:
                yield from ((p, d, b) for d, b in expand_lists(doc, line))


def doc_name(doc: str):
    m = re.search(r"^\s*name:\s*(\S+)", doc, re.M)
    return m.group(1) if m else None


def k8s_units(c: Ctx):
    """YAML documents, with each entry of a kustomize patches / patchesStrategicMerge / patchesJson6902 list as its own unit."""
    for p, doc, base in k8s_docs(c):
        if not p.name.startswith("kustomization"):
            yield p, doc, base
            continue
        parts, offs, col, block = [""], [0], None, False
        for i, l in enumerate(doc.splitlines(True)):
            m = re.match(r"(\s*)- ", l)
            if re.match(r"\w", l):  # a top-level key
                block, col = bool(re.match(r"patches\w*:", l)), None
                parts.append("")
                offs.append(i)
            elif block and m and col in (None, len(m.group(1))):  # an entry: `- target:`, `- patch:`, `- |-`, `- file.yaml`
                col = len(m.group(1))
                parts.append("")
                offs.append(i)
            parts[-1] += l
        for part, off in zip(parts, offs):
            yield p, part, base + off


def backend_names(unit: str):
    """(offset, name) of every `service:` backend, in block or flow style and in any key order."""
    unit = "\n".join(nocomment(x) for x in unit.splitlines())
    for m in re.finditer(r"service:[ \t]*(\{.*?\}\s*\}?|\n(?:[ \t]+.*(?:\n|$))*)", unit):
        body = re.sub(r"port:\s*\{[^{}]*\}", "", m.group(1))  # a port may carry its own `name:`
        body = re.sub(r"^([ \t]*)port:[ \t]*\n(?:\1[ \t]+.*\n?)*", "", body, flags=re.M)
        for n in re.finditer(r"(?<![\w-])name:\s*[\"']?([\w.-]+)", body):
            yield m.start(), n.group(1)


def patch_inline(unit: str):
    """The inline patch block of a kustomize unit: `patch: |` or a `- |` entry of patchesStrategicMerge."""
    return re.search(r"^[ \t]*(?:-[ \t]+)?(?:patch:|-)[ \t]*[|>][-+]?[ \t]*\n((?:[ \t]+.*(?:\n|$)|\n)*)", unit, re.M)


def patch_file(p: Path, unit: str):
    """The file named by `path:` or by a `- file.yaml` entry of a kustomize unit, if it exists."""
    m = re.search(r"^[ \t-]*path:[ \t]*[\"']?([^/\s\"'][^\s\"']*)", unit, re.M) or re.match(r"[ \t]*-[ \t]+[\"']?([^\s\"'|>{\[#][^\s\"']*)", unit)
    f = p.parent / m.group(1) if m else None
    return f if f and f.is_file() else None


def patch_body(p: Path, unit: str) -> str:
    """The patch of a kustomize unit: the inline block, or its file (a JSON object becomes YAML, like a manifest)."""
    m = patch_inline(unit)
    if m:
        return textwrap.dedent(m.group(1))
    f = patch_file(p, unit)
    if not f:
        return ""
    return "---\n".join(_yaml_of(o) if isinstance(o, dict) else d for d, o in _json_docs(f.read_text()))


def list_names(text: str, keys: str = "initContainers|containers"):
    """(line, name) of each item's own `name:` under a `<keys>:` list: block (indented or not) or flow, any key order."""
    text = "\n".join(nocomment(x) for x in text.splitlines())
    lines = text.splitlines()

    def flow(s):  # names of the `{...}` items of a flow list `[...]`
        depth, start = 0, 0
        for i, ch in enumerate(s):
            if ch in "[{":
                depth += 1
                start = i if depth == 2 else start
            elif ch in "]}":
                if depth == 2:
                    inner = s[start + 1 : i]
                    while (t := re.sub(r"[\[{][^\[\]{}]*[\]}]", "", inner)) != inner:  # drop nested ports/env
                        inner = t
                    yield from re.findall(r"(?:^|,)\s*[\"']?name[\"']?:\s*[\"']?([\w.-]+)", inner)
                depth -= 1
                if depth == 0:
                    return

    for m in re.finditer(rf"(?<![\w-])[\"']?(?:{keys})[\"']?:[ \t]*(?=\[|$)", text, re.M):
        n0 = text.count("\n", 0, m.start())
        if text[m.end() :].startswith("["):
            for nm in flow(text[m.end() :]):
                yield n0, nm
            continue
        ind = m.start() - (text.rfind("\n", 0, m.start()) + 1)
        item = key = None
        for n in range(n0 + 1, len(lines)):
            if not lines[n].strip():
                continue
            mm = re.match(r"^(\s*)(- )?(.*)", lines[n])
            col = len(mm.group(1))
            if col < ind or (col == ind and not mm.group(2)):
                break
            if mm.group(2) and item is None:
                item = col
            if mm.group(2) and col == item:
                key = item + 2  # column of the item's keys, whatever their order
                if mm.group(3).startswith("{"):
                    for nm in flow("[" + mm.group(3) + "]"):
                        yield n, nm
                    continue
            elif mm.group(2) or col != key:  # a nested list or a deeper key
                continue
            nm = re.match(r"[\"']?name[\"']?:\s*[\"']?([\w.-]+)", mm.group(3))
            if nm:
                yield n, nm.group(1)


def json_patch_ops(body: str):
    """(path, value text) of each JSON6902 op, from a JSON array or a YAML block list, in any key order."""
    try:
        return [(o.get("path", ""), json.dumps(o.get("value"))) for o in json.loads(body)]
    except (ValueError, TypeError, AttributeError):
        pass
    ops = []
    col = min((len(l) - len(l.lstrip()) for l in body.splitlines() if l.lstrip().startswith("- ")), default=0)
    for item in re.split(rf"^(?= {{{col}}}- )", body, flags=re.M)[1:]:
        k, path, val, on = col + 2, "", [], False
        for l in item.replace("- ", "  ", 1).splitlines():
            m = re.match(rf" {{{k}}}(\w+):[ \t]*(.*)", l)
            if m or (on and l.strip() and len(l) - len(l.lstrip()) <= k and not l.lstrip().startswith("- ")):
                on = bool(m) and m.group(1) == "value"
                path = m.group(2) if m and m.group(1) == "path" else path
                val = [m.group(2)] if on else val
            elif on:
                val.append(l)
        ops.append((path.strip("\"' "), "\n".join(val[:1]) + "\n" + textwrap.dedent("\n".join(val[1:]))))
    return ops


def patch_containers(body: str):
    """Container names a kustomize patch adds or replaces: strategic merge or JSON6902, flow or block."""
    ops = json_patch_ops(body) if re.match(r"\s*(\[|- )", body) else []
    if not ops:
        yield from (nm for _, nm in list_names(body))
    for path, val in ops:
        m = re.search(r"/(?:init)?[cC]ontainers(/[-\d]+)?$", path)
        v = textwrap.dedent(val).strip()
        if m and m.group(1):  # one container
            yield from (nm for _, nm in list_names("containers:\n- " + v.replace("\n", "\n  ")))
        elif m:  # the whole list
            yield from (nm for _, nm in list_names("containers: " + v if v.startswith("[") else "containers:\n" + v))
        elif "/spec/template/spec/containers".startswith(path):  # a bigger object holding the lists
            yield from (nm for _, nm in list_names(v))


def r1_ingress(c: Ctx):
    for p, unit, base in k8s_units(c):  # Ingress documents and kustomize patches targeting an Ingress
        text = unit + "\n" + (patch_body(p, unit) if p.name.startswith("kustomization") and not patch_inline(unit) else "")  # patch files too
        if re.search(r"^\s*kind:\s*[\x22']?Ingress\b", text, re.M):
            for off, svc in backend_names(text):
                if svc not in ("gateway", "spa"):
                    c.add("R1-ingress", p, base + text[: min(off, len(unit))].count("\n"), f"Ingress backend {svc}, only gateway and spa are allowed")
            for path, val in json_patch_ops(patch_body(p, unit)) if p.name.startswith("kustomization") else ():  # a JSON patch that retargets a backend
                v = textwrap.dedent(val).strip()
                v = (f"service: {v}" if v.startswith("{") else f"service:\n  {v}") if path.endswith("/service") else val
                for svc in [val.strip("\"' \n")] if path.endswith("/service/name") else [n for _, n in backend_names(v)]:
                    if svc not in ("gateway", "spa"):
                        c.add("R1-ingress", p, base, f"patch retargets an Ingress backend to {svc}, only gateway and spa are allowed")
    kust = [(p, unit, base) for p, unit, base in k8s_units(c) if p.name.startswith("kustomization")]
    patch_files = {patch_file(p, unit) for p, unit, _ in kust} - {None}  # judged with their target, below
    for p, unit, base in k8s_units(c):
        if re.search(r"^kind:\s*[\x22']?Cluster\b", unit, re.M) or p in patch_files:  # kind-config.yaml maps host ports on purpose
            continue
        name = doc_name(unit)  # a kustomize entry names its target first
        if p.name.startswith("kustomization") and not patch_inline(unit):
            unit += "\n" + patch_body(p, unit)
        for i, line in enumerate(unit.splitlines()):
            m = re.search(r"\b(hostNetwork:\s*true|hostPort|NodePort|nodePort|LoadBalancer|externalIPs)\b", nocomment(line))
            if m and not (m.group(1) in ("hostPort", "LoadBalancer", "externalIPs") and name == "traefik"):
                c.add("R1-ingress", p, base + i, f"{m.group(1).split(':')[0]} exposes a workload outside the Ingress")
    for p, doc, base in k8s_docs(c):
        kind = re.search(r"^kind:\s*[\x22']?(\w+)", doc, re.M)
        if not kind:
            continue
        name = re.search(r"^  name:\s*(\S+)", doc, re.M)
        name = name.group(1) if name else "?"
        if re.fullmatch(r"IngressRoute\w*", kind.group(1)):  # Traefik CRDs route like an Ingress
            for n, svc in list_names(doc, "services"):
                if svc not in ("gateway", "spa"):
                    c.add("R1-ingress", p, base + n, f"{kind.group(1)} service {svc}, only gateway and spa are allowed")
        elif re.fullmatch(r"(?:HTTP|GRPC|TCP|TLS|UDP)Route", kind.group(1)):  # Gateway API routes
            for n, svc in list_names(doc, "backendRefs"):
                if svc not in ("gateway", "spa"):
                    c.add("R1-ingress", p, base + n, f"{kind.group(1)} backend {svc}, only gateway and spa are allowed")
        elif kind.group(1) == "Service":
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
            for n in ast.walk(tree):  # importlib.import_module("httpx"), __import__("requests")
                if isinstance(n, ast.Call) and getattr(n.func, "attr", getattr(n.func, "id", "")) in ("import_module", "__import__") and (
                        n.args and isinstance(n.args[0], ast.Constant) and isinstance(n.args[0].value, str) and bad_http(n.args[0].value)):
                    c.add("R2-no-http", p, n.lineno, f"{svc} loads HTTP client {n.args[0].value} dynamically")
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
                # shortcut: `.connect` only on receivers named *sock* or assigned from socket()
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
        if re.search(r'''^kind:\s*["']?NetworkPolicy\b''', doc, re.M):  # selects a DB pod, does not consume it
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
        theirs = set(SERVICES) - {svc} - {k for k, v in ALIAS.items() if v == svc}
        for i, line in c.lines(p):
            code = nocomment(line)
            for m in re.finditer(r"(?:\.\./)+(?:services/)?(\w+)/", code):  # bind mount of another service's directory
                if m.group(1) in SERVICE_DIRS - {svc}:
                    c.add("R4-one-owner", p, i, f"{svc} mounts the directory of {m.group(1)}")
            for m in re.finditer(r"://(\w+)(?::[^@\s]*)?@[^/\s]+/(\w+)", code):  # DSN naming another service's DB user or database
                if {m.group(1), m.group(2)} & theirs:
                    c.add("R4-one-owner", p, i, f"{svc} DSN names the database of another service: {m.group(0)}")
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
                if not (path.startswith("/api/v2") or path in ("/health", "/metrics", "/api/{}", "/api/{**}")):
                    c.add("R6-v2-in-gateway", p, ln, f"gateway route {m.upper()} {path} is outside /api/v2, /health and /metrics")
            continue
        out = lambda p, ln, msg: c.add("R6-v2-in-gateway", p, ln, msg)
        for mn, M in S.mods.items():  # a literal or constant naming /api/v2 in a router or route constructor, e.g. APIRouter(prefix=...)
            for n in ast.walk(M["tree"]):
                ctor = isinstance(n, ast.Call) and (getattr(n.func, "id", None) or getattr(n.func, "attr", None)) in (
                    "APIRouter", "FastAPI", "include_router", "add_api_route", "api_route", "mount")
                for a in [*n.args, *(k.value for k in n.keywords)] if ctor else []:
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
    pypi = ("pypi.org", "files.pythonhosted.org")
    src = r"\s*(?:-f|--find-links|--extra-index-url|--index-url|-i)[\s=]+(\S+)"
    for p in c.files("services/*/requirements*.txt"):  # a package source other than PyPI is shared code
        for i, line in c.lines(p):
            m = re.match(src, nocomment(line))
            if m and urlparse(m.group(1)).hostname not in pypi:
                c.add("R8-no-shared-code", p, i, f"package source other than PyPI: {line.strip()}")
    for p in c.files("services/*/Dockerfile*"):  # a VCS URL or a private index in an image
        for i, line in c.lines(p):
            code = nocomment(line)
            if "pip" in code and (re.search(r"\+https?://|\bgit\+", code) or any(urlparse(u).hostname not in pypi for u in re.findall(r"https?://[^\s\"']+", code))):
                c.add("R8-no-shared-code", p, i, f"pip installs from outside PyPI: {line.strip()}")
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
    """Path parameters become `{}`; a `{x:path}` converter, the only one that spans several segments, becomes `{**}`."""
    return re.sub(r"\{[^}]*\}", lambda m: "{**}" if m.group().endswith(":path}") else "{}", path)


class Svc:
    """Routes of one service: module constants, APIRouter prefixes and include_router mounts folded into full paths."""

    def __init__(self, c: Ctx, svc: str, paths):
        app = c.root / "services" / svc / "app"
        self.mods, self.routers, self.mounts, self.routes = {}, {}, [], []  # routers: (module, var) -> (call, file, line)
        for p in paths:
            tree = c.py_ast(p)
            if tree:
                parts = list(p.relative_to(app).with_suffix("").parts)
                assigns = {}  # name -> every value assigned to it anywhere in the module (function-local prefixes count)
                for n in ast.walk(tree):
                    for t in (n.targets if isinstance(n, ast.Assign) else [n.target]) if isinstance(n, (ast.Assign, ast.AnnAssign)) and n.value else []:
                        if isinstance(t, ast.Name):
                            assigns.setdefault(t.id, []).append(n.value)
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
                if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    for d in n.decorator_list:
                        self.declare(mn, d, n, n.decorator_list)
                elif isinstance(n, ast.Call) and getattr(n.func, "attr", "") in ("add_api_route", "add_route", "add_websocket_route", "add_api_websocket_route"):
                    e = n.args[1] if len(n.args) > 1 else next((k.value for k in n.keywords if k.arg == "endpoint"), None)
                    self.declare(mn, n, self.function(mn, getattr(e, "id", None)), [n])

    def declare(self, mn, d, handler, deps):
        """Record the route(s) that `@x.get(path)`, `@x.api_route(path, methods=...)` or `x.add_api_route(path, fn, methods=...)` declares."""
        f = d.func if isinstance(d, ast.Call) else None
        base = f.value.value if isinstance(f, ast.Attribute) and isinstance(f.value, ast.Attribute) and f.value.attr == "router" \
            else getattr(f, "value", None)  # app.router.get(...) too
        if not (isinstance(f, ast.Attribute) and isinstance(base, ast.Name)):
            return
        a0 = d.args[0] if d.args else next((k.value for k in d.keywords if k.arg == "path"), None)
        path = self.ev(mn, a0) if a0 is not None else None
        if path is None:
            return
        if f.attr in ("websocket", "add_websocket_route", "add_api_websocket_route"):
            methods = ["ws"]
        elif f.attr in ("api_route", "add_api_route", "route", "add_route"):
            ms = next((k.value for k in d.keywords if k.arg == "methods"), None)
            methods = ["get"] if ms is None else self.methods(mn, ms) or ["get", "post", "put", "patch", "delete"]  # unknown: any
        elif f.attr in ("get", "post", "put", "patch", "delete"):
            methods = [f.attr]
        else:
            return
        key = self.rkey(mn, base.id)
        for full in self.full(key):
            for me in methods:
                self.routes.append((norm(full + path), me, self.mods[mn]["path"], d.lineno, handler, [*self.deps(key), *deps], key))

    def function(self, mn, name):
        """The def called `name`, from `mn` first, else any module of the service; an empty one when unknown."""
        defs = [f for k in sorted(self.mods, key=lambda k: k != mn) for f in ast.walk(self.mods[k]["tree"])
                if isinstance(f, (ast.FunctionDef, ast.AsyncFunctionDef)) and f.name == name]
        return defs[0] if defs else ast.parse("def _(): pass").body[0]

    def lookup(self, mn, name, depth=0):
        """(module, value node) pairs a name may hold in `mn`: its assignments there, else the imported one."""
        M = self.mods[mn]
        if name in M["assigns"]:
            return [(mn, v) for v in M["assigns"][name]]
        t, orig = M["imports"].get(name, (None, None))
        return self.lookup(t, orig, depth + 1) if orig and t in self.mods and depth < 8 else []

    def methods(self, mn, n, depth=0):
        """Lower-case method names of a list/tuple/set literal, or of a name holding one."""
        if isinstance(n, ast.Name) and depth < 8:
            return [x for m, v in self.lookup(mn, n.id) for x in self.methods(m, v, depth + 1)]
        return [e.value.lower() for e in getattr(n, "elts", []) if isinstance(e, ast.Constant) and isinstance(e.value, str)]

    def ev(self, mn, n, depth=0):
        """Value of a string expression: literal, f-string, `+`, module constant, imported constant. None if unknown."""
        if depth > 8 or mn not in self.mods:
            return None
        d = depth + 1
        if isinstance(n, ast.Constant):
            return n.value if isinstance(n.value, str) else None
        if isinstance(n, ast.BinOp) and isinstance(n.op, ast.Add):
            a, b = self.ev(mn, n.left, d), self.ev(mn, n.right, d)
            return a + b if a is not None and b is not None else None
        if isinstance(n, ast.JoinedStr):  # an unknown part is a path parameter, "{}"
            return "".join((self.ev(mn, v.value, d) or "{}") if isinstance(v, ast.FormattedValue) else v.value for v in n.values)
        if isinstance(n, ast.Name):  # a name assigned several times: the /api/v2 value wins, it is the one to flag
            vals = list(dict.fromkeys(v for m, x in self.lookup(mn, n.id, depth) if (v := self.ev(m, x, d)) is not None))
            return next((v for v in vals if v.startswith("/api/v2")), vals[0] if vals else None)
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr == "format":  # "/api/{}".format("v2")
            s, args = self.ev(mn, n.func.value, d), iter([*n.args, *(k.value for k in n.keywords)])
            return None if s is None else re.sub(r"\{\w*\}", lambda _: self.ev(mn, next(args, ast.Constant(None)), d) or "{}", s)
        if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name):  # config.NAME
            t, orig = self.mods[mn]["imports"].get(n.value.id, (None, 1))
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
    return routes_in(c, c.files("services/gateway/app/**/*.py"))  # any module, `app` itself included


def _truth(t, env=None):
    """Constant truth value of a test, None when unknown. env: parameter name -> truth value, bound by the caller."""
    if isinstance(t, ast.Constant):
        return bool(t.value)
    if isinstance(t, (ast.Name, ast.Attribute)):  # `NEEDS_JWT`, or `config.NEEDS_JWT` (a module constant of the Gateway)
        v = (env or {}).get(_name(t))
        return None if v is None else bool(v)
    if isinstance(t, ast.Compare) and len(t.ops) == 1 and isinstance(t.ops[0], (ast.In, ast.NotIn, ast.Eq, ast.NotEq)):  # `path not in PUBLIC`
        a, b = (_val(x, env) for x in (t.left, t.comparators[0]))
        if a is None or b is None:
            return None
        try:
            r = a in b if isinstance(t.ops[0], (ast.In, ast.NotIn)) else a == b
        except TypeError:
            return None
        return r if isinstance(t.ops[0], (ast.In, ast.Eq)) else not r
    if isinstance(t, ast.UnaryOp) and isinstance(t.op, ast.Not):
        v = _truth(t.operand, env)
        return None if v is None else not v
    if isinstance(t, ast.BoolOp):
        vs = [_truth(v, env) for v in t.values]
        if isinstance(t.op, ast.And):
            return False if False in vs else True if all(v is True for v in vs) else None
        return True if True in vs else False if all(v is False for v in vs) else None


def _lit(n):
    """Constant value of a literal: a scalar, or a set/list/tuple (`frozenset({...})` too) of literals. None when unknown."""
    if isinstance(n, ast.Constant):
        return n.value
    if isinstance(n, ast.Call) and _name(n.func) in ("frozenset", "set", "tuple", "list") and len(n.args) == 1:
        return _lit(n.args[0])
    if isinstance(n, (ast.Set, ast.List, ast.Tuple)):
        vs = [_lit(e) for e in n.elts]
        return None if None in vs else frozenset(vs)


def _val(n, env):
    return (env or {}).get(_name(n)) if isinstance(n, (ast.Name, ast.Attribute)) else _lit(n)


_CATCH = {"HTTPException", "Exception", "BaseException"}


def _name(n):
    return getattr(n, "id", None) or getattr(n, "attr", None)


def _error_helper(f, helpers=None, seen=()) -> bool:
    # shortcut: a plain def (no await inside) that raises, returns a *Response, sets a status_code or calls another error helper is an error builder; an async one is a forward.
    return isinstance(f, (ast.FunctionDef, ast.AsyncFunctionDef)) and not any(isinstance(x, ast.Await) for x in ast.walk(f)) and any(
        isinstance(x, ast.Raise) or isinstance(x, ast.Call) and (
            (_name(x.func) or "").endswith("Response") or any(k.arg == "status_code" and not (isinstance(k.value, ast.Constant) and k.value.value < 400) for k in x.keywords)
            or (h := (helpers or {}).get(_name(x.func))) is not f and h not in seen and _error_helper(h, helpers, (*seen, f)))
        for x in ast.walk(f))


def _exits(body, helpers, seen=(), raising=False) -> bool:
    """Every path of `body` ends in an error: a raise, a call to a helper that always raises, or (unless `raising`) a returned error response
    or error helper. An `if` ends only when both branches do, so a conditional re-raise falls through."""
    for x in body:
        v = getattr(x, "value", None)
        v = v.value if isinstance(v, ast.Await) else v
        if isinstance(x, ast.Raise):
            return True
        if isinstance(x, ast.Return):
            return not raising and v is not None and (not isinstance(v, ast.Call) or (_name(v.func) or "").endswith("Response") or any(
                k.arg == "status_code" for k in v.keywords) or _error_helper(helpers.get(_name(v.func)), helpers))
        f = helpers.get(_name(v.func)) if isinstance(x, ast.Expr) and isinstance(v, ast.Call) else None
        if isinstance(f, (ast.FunctionDef, ast.AsyncFunctionDef)) and f not in seen and _exits(f.body, helpers, (*seen, f), True):
            return True
        if isinstance(x, ast.If) and _exits(x.body, helpers, seen, raising) and _exits(x.orelse, helpers, seen, raising):
            return True
        if isinstance(x, (ast.With, ast.AsyncWith)) and _exits(x.body, helpers, seen, raising):
            return True
    return False


def _swallows(h, helpers=None) -> bool:
    """An except clause that catches HTTPException and does not end, on every path, in a raise or an error response (a returned forward is no
    error; a returned or called error helper, looked up in `helpers`, is)."""
    t = h.type
    return (t is None or bool({_name(e) for e in (t.elts if isinstance(t, ast.Tuple) else [t])} & _CATCH)) and not _exits(h.body, helpers or {})


def _trim(stmts):
    """Statements up to the first return/raise/continue/break: the rest is dead code."""
    out = []
    for x in stmts:
        out.append(x)
        if isinstance(x, (ast.Return, ast.Raise, ast.Continue, ast.Break)):
            break
    return out


def _live(n, env=None, helpers=None):
    """Children of `n` that can run: no dead branch, no code after a return, no swallowed try or suppress() body, no nested def
    (called ones are followed by the caller)."""
    if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
        return []
    if isinstance(n, (ast.If, ast.IfExp)):
        t = _truth(n.test, env)
        body, orelse = (_trim([x] if isinstance(x, ast.AST) else x) for x in (n.body, n.orelse))
        return [n.test, *([] if t is False else body), *([] if t is True else orelse)]
    if isinstance(n, ast.BoolOp):  # `flag and require_jwt(r)`: operands after a short-circuit or an unknown operand do not surely run
        out = []
        for v in n.values:
            out.append(v)
            if _truth(v, env) is not isinstance(n.op, ast.And):  # a later operand runs only if this one is known to let it
                break
        return out
    if isinstance(n, ast.Try):
        return _trim(n.finalbody) if any(_swallows(h, helpers) for h in n.handlers) else [*_trim(n.body), *n.handlers, *_trim(n.orelse), *_trim(n.finalbody)]
    if isinstance(n, (ast.With, ast.AsyncWith)) and any(
            isinstance(i.context_expr, ast.Call) and _name(i.context_expr.func) == "suppress" and {_name(a) for a in i.context_expr.args} & _CATCH
            for i in n.items):
        return [i.context_expr for i in n.items]
    return [y for f in n._fields for v in [getattr(n, f)] for y in (_trim(v) if isinstance(v, list) else [v]) if isinstance(y, ast.AST)]


def _target(a, helpers):
    """The function a `Depends(a)` runs: a def, the __init__ of a class, or the __call__ of an instance (`Depends(Guard())`, `guard = Guard()`)."""
    inst = isinstance(a, ast.Call)
    h = helpers.get(_name(a.func if inst else a))
    if isinstance(h, ast.Call):
        return _target(h, helpers)
    if isinstance(h, ast.ClassDef):
        return next((f for f in h.body if isinstance(f, ast.FunctionDef) and f.name == ("__call__" if inst else "__init__")), None)
    return h if isinstance(h, (ast.FunctionDef, ast.AsyncFunctionDef)) else None


def _jwt_dep(node, helpers, seen) -> bool:
    """`Depends(X)` / `Security(X)` in `node`, where X is require_jwt or a function or class that checks the JWT; an alias name is followed."""
    for n in ast.walk(node):
        if isinstance(n, ast.Call) and _name(n.func) in ("Depends", "Security"):
            a = n.args[0] if n.args else next((k.value for k in n.keywords if k.arg == "dependency"), None)
            h = _target(a, helpers) if a is not None else None
            if _name(a) == "require_jwt" or (h is not None and h not in seen and checks_jwt(h, helpers, (), (*seen, h))):
                return True
        elif isinstance(n, ast.Name) and isinstance(helpers.get(n.id), ast.expr) and helpers[n.id] not in seen \
                and _jwt_dep(helpers[n.id], helpers, (*seen, helpers[n.id])):  # Annotated alias
            return True
    return False


def _bind(h, call, env):
    """Truth values of the parameters of `h` for this call: constant arguments, else the constant defaults."""
    a = h.args
    pos = [x.arg for x in [*a.posonlyargs, *a.args]]
    bound = {k: _truth(d) for k, d in [*zip(reversed(pos), reversed(a.defaults)), *((x.arg, d) for x, d in zip(a.kwonlyargs, a.kw_defaults) if d)]}
    for k, v in [*zip(pos, call.args), *((k.arg, k.value) for k in call.keywords)]:
        bound[k] = _truth(v, env)
    return {k: v for k, v in bound.items() if v is not None}


def checks_jwt(fn, helpers=None, deps=(), seen=(), env=None) -> bool:
    # helpers: name -> gateway function or class, or Annotated alias holding a Depends. A call to a helper is followed with its arguments
    # bound (env), so a flag parameter of any name that gates require_jwt must be true; an unknown function is assumed to ignore the JWT.
    # A check behind a condition that is not constant (`if "authorization" in request.headers`) is optional auth: it counts only when the
    # other branch ends in an error too.
    helpers, a = helpers or {}, fn.args
    # module constants (`NEEDS_JWT = False`) and locals assigned once to a constant are truth values too, unless a parameter shadows them
    params = {x.arg for x in [*a.posonlyargs, *a.args, *a.kwonlyargs]}
    env = {**{k: t for k, v in helpers.items() if k not in params and isinstance(v, ast.expr) and (t := _truth(v) if _truth(v) is not None else _lit(v)) is not None}, **(env or {})}
    sets = {}
    for x in ast.walk(fn):
        for t in x.targets if isinstance(x, ast.Assign) else [x.target] if isinstance(x, (ast.AugAssign, ast.AnnAssign, ast.NamedExpr, ast.For)) else []:
            for y in ast.walk(t):
                if isinstance(y, ast.Name):
                    sets.setdefault(y.id, []).append(x.value if isinstance(x, ast.Assign) and t is x.targets[0] else None)
    env.update({k: t for k, (v,) in ((k, v) for k, v in sets.items() if len(v) == 1) if k not in params and v is not None and (t := _truth(v, env)) is not None})
    sig = [*deps, *fn.decorator_list, *(x.annotation for x in [*a.posonlyargs, *a.args, *a.kwonlyargs] if x.annotation), *a.defaults, *(d for d in a.kw_defaults if d)]
    if any(_jwt_dep(x, helpers, (*seen, fn)) for x in sig):
        return True
    nested = {f.name: f for f in ast.walk(fn) if isinstance(f, (ast.FunctionDef, ast.AsyncFunctionDef)) and f is not fn}

    def found(stack):
        while stack:
            n = stack.pop()
            if isinstance(n, ast.Call):
                name = _name(n.func)
                if name == "require_jwt":
                    return True
                h = nested.get(name) or helpers.get(name)
                if isinstance(h, (ast.FunctionDef, ast.AsyncFunctionDef)) and h is not fn and h not in seen \
                        and checks_jwt(h, helpers, (), (*seen, fn, h), _bind(h, n, env)):
                    return True
            if isinstance(n, (ast.If, ast.IfExp)) and _truth(n.test, env) is None:
                b, o = ([x] if isinstance(x, ast.AST) else _trim(x) for x in (n.body, n.orelse))
                b, o = list(b), list(o)
                if found([n.test]) or (found(list(b)) or _exits(b, helpers)) and (found(list(o)) or _exits(o, helpers)):
                    return True
                continue
            stack.extend(_live(n, env, helpers))
        return False

    def protected(seq):  # seq: (statement, in a branch). Every path checks the JWT or ends in an error: an early `return forward(...)` is a path without
        for i, (x, br) in enumerate(seq):
            if isinstance(x, ast.If):
                t, rest = _truth(x.test, env), seq[i + 1:]
                body, orelse = ([(y, True) for y in b] for b in (x.body, x.orelse))
                if t is None:
                    return found([x.test]) or protected([*body, *rest]) and protected([*orelse, *rest])
                return protected([*(body if t else orelse), *rest])
            if found([x]):
                return True
            v = getattr(x, "value", None)
            v = v.value if isinstance(v, ast.Await) else v
            # on the main path only a clear error ends the path (status_code >= 400, an error builder): a forward or `Response(...)` is the answer
            clear = isinstance(v, ast.Call) and (any(k.arg == "status_code" and isinstance(k.value, ast.Constant) and k.value.value >= 400 for k in v.keywords)
                                                 or _error_helper(helpers.get(_name(v.func)), helpers))
            if _exits([x], helpers) and (br or not isinstance(x, ast.Return) or clear):
                return True
            if isinstance(x, ast.Return):
                return False
        return False

    return protected([(x, False) for x in fn.body])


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
    catch = {(p[:-4], m) for p, m in gw if p.endswith("/{**}") and p != "/api/v2/{**}"}
    for path, m, i in docs:
        covered = any(path.startswith(pre) and m == mm for pre, mm in catch)
        if (path, m) not in gw and not covered:
            c.add("CONTRACT-openapi", spec, i, f"{m.upper()} {path} has no gateway route")
    spec_set = {(p, m) for p, m, _ in docs}
    for path, m, p, ln, *_ in routes:
        if not path.startswith("/api/v2"):
            continue
        is_catch = path.endswith("/{**}") and any(q.startswith(path[:-4]) for q, _ in spec_set)
        if m in ("head", "options") or is_catch:
            continue
        if (path, m) not in spec_set:
            c.add("CONTRACT-openapi", p, ln, f"{m.upper()} {path} is not in gateway.openapi.yaml")

    helpers = {}  # gateway functions by name, and module-level aliases holding a Depends/Security (Annotated[...])
    for p in c.files("services/gateway/app/**/*.py"):
        tree = c.py_ast(p) or ast.Module([], [])
        for f in ast.walk(tree):
            if isinstance(f, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                helpers.setdefault(f.name, f)
        for f in tree.body:
            if isinstance(f, ast.Assign) and isinstance(f.targets[0], ast.Name):
                helpers.setdefault(f.targets[0].id, f.value)
    gw_svc = services(c).get("gateway")

    def rank(key, seen=()):  # position of the include_router that serves a router: routers are served in include order
        i = next((i for i, mt in enumerate(gw_svc.mounts) if key is not None and mt[2] == key), None)
        up = None if i is None or gw_svc.mounts[i][3] in (None, *seen) else rank(gw_svc.mounts[i][3], (*seen, key))
        return i if up is None else up

    def pos(r):  # a router route sits where its router is included; a route declared on `app` sits before the next include_router of its file
        if r[6] is not None:
            return rank(r[6])
        return next((i for i, mt in enumerate(gw_svc.mounts) if mt[3] is None and mt[0] == r[2] and mt[1].lineno > r[3]), len(gw_svc.mounts)) - .5

    def before(r2, r):  # shortcut: include order is the order of the include_router calls as found, files in path order
        if r2[2] == r[2] and r2[6] == r[6]:
            return r2[3] < r[3]
        return None not in (pos(r2), pos(r)) and pos(r2) < pos(r)

    for r in routes:  # an earlier route (same router by line, else by include order) that matches this path serves it first
        path, m, p, ln = r[:4]
        for r2 in routes:
            q, mm, ln2 = r2[0], r2[1], r2[3]
            seg = lambda s: s.split("/")  # only `{**}` (a `{x:path}` converter, last) spans several segments: `/x/{id}` leaves `/x/a/b` alone
            if q in ("/api/{**}", "/api/v2/{**}") and (r2[2], r2[6]) != (r[2], r[6]):  # a 404 fallback shadows only what its own router declares after it
                continue
            if mm == m and q != path and (path, m) in spec_set and before(r2, r) and len(seg(q)) <= len(seg(path)) and all(
                    a in ("{}", "{**}") or a == b for a, b in zip(seg(q), seg(path))) and (len(seg(q)) == len(seg(path)) or seg(q)[-1] == "{**}"):
                c.add("CONTRACT-openapi", p, ln, f"{m.upper()} {path} is shadowed by the earlier route {q} (line {ln2})")

    for path, m in sorted(secured):  # a security requirement in the spec must be enforced by the handler
        r = next((x for x in routes if (x[0], x[1]) == (path, m)), None) or next(
            (x for x in sorted(routes, key=lambda x: -len(x[0])) if x[0].startswith("/api/v2/") and x[0].endswith("/{**}") and x[0] != "/api/v2/{**}"
         and x[1] == m and path.startswith(x[0][:-4])), None)
        # the catch-all's `{p:path}` parameter is the rest of the spec path: `path not in PUBLIC` is evaluated for it
        pname = next((g.group(1) for d in r[4].decorator_list if isinstance(d, ast.Call) and d.args and isinstance(d.args[0], ast.Constant)
                      and (g := re.search(r"\{(\w+):path\}", str(d.args[0].value)))), None) if r and r[0] != path else None
        if r and not checks_jwt(r[4], helpers, r[5], env={pname: path[len(r[0]) - 4:]} if pname else None):
            c.add("CONTRACT-openapi", r[2], r[3], f"{m.upper()} {path} requires security in the spec but the handler never checks the JWT")


def po_no_dropped_tech(c: Ctx):
    # `_` and `/` end a word: REDIS_URL and redis://host are the dropped tech, `aioredis` is a module name (see `sub`)
    word = re.compile(r"(?<![A-Za-z0-9])(" + "|".join(DROPPED) + r")(?![A-Za-z0-9])", re.I)
    sub = re.compile("(" + "|".join(DROPPED) + ")", re.I)  # `aioredis`, `redis-py`: substring of a package or module name
    names = ("requirements*.txt", "package.json", "pyproject.toml", "Dockerfile*", "docker-compose*.y*ml", "compose*.y*ml")
    for p in c.files(*(f"**/{n}" for n in names), "k8s/**/*.y*ml", "deploy/**/*.y*ml"):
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
        docs = {id(b[0].value) for b in ast.walk(tree) if isinstance(b, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
                for b in [b.body] if b and isinstance(b[0], ast.Expr)} if tree else set()  # a docstring may name what was dropped
        for n in strings(tree) if tree else ():
            m = word.search(n.value)
            if m and id(n) not in docs:
                c.add("PO-no-dropped-tech", p, n.lineno, f"dropped tech {m.group(1).lower()} in a string")
        for n in ast.walk(tree) if tree else ():  # settings fields and variables: redis_url, REDIS_URL
            m = word.search(getattr(n, "id", None) or getattr(n, "attr", None) or getattr(n, "arg", None) or "")
            if m:
                c.add("PO-no-dropped-tech", p, n.lineno, f"dropped tech {m.group(1).lower()} as a name")
    for p in c.files("services/gateway/app/**/*.py", skip_tests=True):  # no Gateway cache (Redis was dropped)
        tree = c.py_ast(p)
        for n in ast.walk(tree) if tree else ():
            hit = None
            if isinstance(n, ast.Name) and n.id in ("lru_cache", "alru_cache"):
                hit = n.id
            elif isinstance(n, ast.Attribute) and n.attr == "alru_cache":
                hit = n.attr
            elif isinstance(n, ast.Attribute) and n.attr in ("lru_cache", "cache") and isinstance(n.value, ast.Name) and n.value.id == "functools":
                hit = f"functools.{n.attr}"
            elif isinstance(n, (ast.Import, ast.ImportFrom)):
                hit = next((m for _, m in imported_modules(ast.Module([n], []))
                           if m.split(".")[0] in ("cachetools", "async_lru", "aiocache") or m in ("functools.lru_cache", "functools.cache")), None)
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
        # by shape, whatever the name: an empty dict (module, self.x or app.state.x) that one function fills and another reads back is a cache
        dicts = {ast.unparse(t) for n in ast.walk(tree or ast.Module([], [])) if isinstance(n, (ast.Assign, ast.AnnAssign)) and empty(n.value)
                 for t in (n.targets if isinstance(n, ast.Assign) else [n.target]) if isinstance(t, (ast.Name, ast.Attribute))}
        writes, reads = {}, {}
        shared_mod = {t.id for n in (tree.body if tree else ()) if isinstance(n, (ast.Assign, ast.AnnAssign)) and empty(n.value)
                      for t in (n.targets if isinstance(n, ast.Assign) else [n.target]) if isinstance(t, ast.Name)}
        # a gauge (`d[k] += 1`, a number) or a registry of upstream URLs is not a cache: only a stored body/result is
        ctor = re.compile(r"(?i)(client|session|lock|semaphore|queue|pool|limiter|event)$")
        isctor = lambda v: isinstance(v, ast.Call) and ctor.search(getattr(v.func, "attr", "") or getattr(v.func, "id", ""))
        binds = [([t for t in (n.targets if isinstance(n, ast.Assign) else [n.target]) if isinstance(t, ast.Name)], n.value)
                 for n in ast.walk(tree or ast.Module([], [])) if isinstance(n, (ast.Assign, ast.AnnAssign)) and n.value is not None]
        made = {t.id for ts, v in binds if isctor(v) for t in ts}  # `gate = asyncio.Semaphore(..)`: a name holding such an object
        fetched = set()  # names that hold an upstream response or the handler's result: assigned from an await, or from such a name
        while True:
            more = {t.id for ts, v in binds if any(isinstance(x, ast.Await) or isinstance(x, ast.Name) and x.id in fetched for x in ast.walk(v))
                    for t in ts} - fetched
            if not more:
                break
            fetched |= more
        plain = {id(t) for n in ast.walk(tree or ast.Module([], [])) if isinstance(n, (ast.Assign, ast.AnnAssign, ast.AugAssign)) and n.value is not None
                 for t in (n.targets if isinstance(n, ast.Assign) else [n.target]) if isinstance(t, ast.Subscript)
                 and (isinstance(n, ast.AugAssign) or isinstance(n.value, (ast.Constant, ast.BinOp))
                      or isctor(n.value) or isinstance(n.value, ast.Name) and n.value.id in made  # a registry of connections
                      # a value computed locally (breaker timestamp, parsed key) is not a stored response: only an await or a response-like name is
                      or isinstance(n.value, ast.Call) and not any(isinstance(x, ast.Await) for x in ast.walk(n.value))
                      and not re.search(r"(?i)resp|body|content|result|fetch|request|json", ast.unparse(n.value))
                      and not any(isinstance(x, ast.Name) and x.id in fetched for x in ast.walk(n.value))
                      or isinstance(n.value, (ast.Name, ast.Attribute)) and re.search(r"(?i)url|uri|host|addr|endpoint|upstream|base", ast.unparse(n.value)))}
        for fn in ast.walk(tree) if tree else ():
            for n in ast.walk(fn) if isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)) else ():
                if id(n) in plain:
                    continue
                if isinstance(n, ast.Subscript):
                    (writes if isinstance(n.ctx, ast.Store) else reads).setdefault(ast.unparse(n.value), {}).setdefault(fn, n.lineno)
                elif isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr in ("get", "pop"):
                    reads.setdefault(ast.unparse(n.func.value), {}).setdefault(fn, n.lineno)
                elif isinstance(n, ast.Compare) and isinstance(n.ops[0], (ast.In, ast.NotIn)):  # `if key not in d`
                    reads.setdefault(ast.unparse(n.comparators[0]), {}).setdefault(fn, n.lineno)
        for d, w in writes.items():
            # a module-level, self.x or app.state dict checked and filled by ONE function is a memo; elsewhere two functions are needed
            if (d in dicts or ".state." in d) and any(f != g or d in shared_mod or d.startswith("self.") or ".state." in d for f in w for g in reads.get(d, ())):
                c.add("PO-no-dropped-tech", p, min(w.values()), f"gateway cache ({d} is filled and read back), caching was dropped")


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
        assigned = {t.id: n.value for n in ast.walk(tree) if isinstance(n, ast.Assign) and isinstance(n.value, ast.Constant)
                    for t in n.targets if isinstance(t, ast.Name)}  # any scope; a reused name keeps its last literal
        for n in strings(tree):
            if re.fullmatch(r"video\.[\w.-]*ed", n.value) and n.value not in ROUTING_KEYS:
                c.add("BUS-contract", p, n.lineno, f"event type {n.value!r} not in the bus contract")
            if re.fullmatch(r"(auth|catalog|media)\.[a-z]+(?:-[a-z]+)+", n.value) and not n.value.startswith(own):
                c.add("BUS-contract", p, n.lineno, f"queue {n.value!r} belongs to another service")
        for n in ast.walk(tree):
            if not isinstance(n, ast.Call):
                continue
            fn = n.func.attr if isinstance(n.func, ast.Attribute) else getattr(n.func, "id", "")
            keys = [k.value for k in n.keywords if k.arg == "routing_key"]
            if fn == "bind" and len(n.args) > 1:
                keys.append(n.args[1])
            if fn == "publish_event" and n.args:  # the event type is the routing key
                keys.append(n.args[0])
            for k in keys:
                k = assigned.get(k.id, k) if isinstance(k, ast.Name) else k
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
        kind = re.search(r"^kind:\s*[\x22']?(\w+)", doc, re.M)
        name = doc_name(doc)
        if p.name.startswith("kustomization"):  # its patches are judged below, each against its own target
            continue
        if kind and re.fullmatch(r"HelmRelease|HelmChart|HelmChartInflationGenerator", kind.group(1)):
            c.add("NO-NEW-SERVICE", p, base, f"{kind.group(1)} {name} installs workloads that cannot be verified")
        elif kind and kind.group(1) in ("Deployment", "StatefulSet", "DaemonSet", "ReplicaSet", "ReplicationController", "Job", "CronJob", "Pod") and name not in WORKLOADS:
            c.add("NO-NEW-SERVICE", p, base, f"{kind.group(1)} {name} is not an allowed workload")
        elif kind and name in WORKLOADS:
            for n, nm in list_names(doc):
                if nm not in WORKLOADS[name]:
                    c.add("NO-NEW-SERVICE", p, base + n, f"container {nm} is not allowed in {name}")
    for p, unit, base in k8s_units(c):  # a kustomize patch that adds a container
        if not p.name.startswith("kustomization"):
            continue
        t = re.search(r"^([ \t]*)(-[ \t]+)?target:[ \t]*\n((?:[ \t]+.*\n?)*)", unit, re.M)
        own = ""  # the target's own keys: only the lines indented deeper than `target:`, not the patch beside it
        for l in t.group(3).splitlines(True) if t else ():
            if len(l) - len(l.lstrip()) <= len(t.group(1)) + len(t.group(2) or ""):
                break
            own += l
        for part in re.split(r"^---\s*$", patch_body(p, unit), flags=re.M):  # a patch file may hold several patches
            tname = doc_name(own) or doc_name(part)  # no `target:`: the patch names its own object
            for nm in patch_containers(part):
                if nm not in WORKLOADS.get(tname, ()):
                    c.add("NO-NEW-SERVICE", p, base, f"patch adds container {nm} to {tname}")
    for p, doc, base in k8s_docs(c):  # a remote kustomize base cannot be checked here
        if p.name.startswith("kustomization"):
            if re.search(r"^helmCharts:", doc, re.M):
                c.add("NO-NEW-SERVICE", p, base, "kustomize helmCharts installs workloads that cannot be verified")
            for m in re.finditer(r"^(?:resources|bases|components):(.*(?:\n(?![A-Za-z]).*)*)", "\n".join(nocomment(x) for x in doc.splitlines()), re.M):
                for r in re.finditer(r"\S*://\S*|\bgit@\S+|\b(?:github|gitlab|bitbucket)\.\w+/\S+", m.group(0)):
                    c.add("NO-NEW-SERVICE", p, base + m.string[: m.start() + r.start()].count("\n"), f"remote kustomize resource {r.group(0).strip(chr(34) + chr(39))} cannot be verified")


def r5_no_video_on_bus(c: Ctx):
    # shortcut: a key is judged by its name words; a file-content value counts only when its dict reaches a publish call,
    # followed by name (any scope) through assignment, `x[k] = v`, `x.update(...)` and `dict(x, ...)`.
    meta = {"type", "path", "count", "duration", "size", "name", "id", "title", "length", "url", "format", "ext", "seconds", "metadata"}
    blob, filey = {"bytes", "binary", "raw", "content", "data", "blob", "base64", "b64"}, {"video", "mp4", "file"}
    summary = {"hexdigest", "digest", "len", "sha256", "sha1", "md5"}  # a hash or a size of the file is not the file
    filefns, local = set(), set()  # functions that return file content: followed one level; every function of the file (reset per file)

    def reads_file(v, tainted=(), handles=()):
        stack = [v]
        while stack:
            n = stack.pop()
            if isinstance(n, ast.Name) and n.id in tainted:
                return True
            if isinstance(n, ast.Compare):  # a comparison is a bool
                continue
            if isinstance(n, ast.IfExp):  # the test only classifies; the branches are the value
                stack += [n.body, n.orelse]
                continue
            if isinstance(n, ast.Call):
                f = n.func.attr if isinstance(n.func, ast.Attribute) else getattr(n.func, "id", "")
                if f in summary:
                    continue
                if f in filefns:
                    return True
                # classifying a chunk (a detector helper, startswith, a small decoded slice) yields metadata, not content
                if f in local and isinstance(n.func, ast.Name) or f in ("startswith", "endswith") or f == "decode" and isinstance(n.func, ast.Attribute) and isinstance(
                        n.func.value, ast.Subscript) and isinstance(n.func.value.slice, ast.Slice) and isinstance(n.func.value.slice.upper, ast.Constant) \
                        and n.func.value.slice.upper.value <= 4096:
                    continue
                # `.read()` counts on an opened file only: a subprocess or popen output is not the video
                if f in ("read_bytes", "b64encode", "open") or f == "read" and isinstance(n.func, ast.Attribute) and (
                        isinstance(n.func.value, ast.Name) and n.func.value.id in handles or re.search(r"\bopen\(", ast.unparse(n.func.value))):
                    return True
            stack.extend(ast.iter_child_nodes(n))
        return False

    def root(e):
        while isinstance(e, (ast.Subscript, ast.Attribute)):
            e = e.value
        return e.id if isinstance(e, ast.Name) else None

    def bad(key, value, in_publish, flows, reads_file=reads_file):
        key, words = str(key), set(re.split(r"[^a-z0-9]+", str(key).lower()))
        if key.startswith((".", "thumbnail_")) or "/" in key:  # a MIME map or a thumbnail is not a video payload
            return False
        if flows and value is not None and reads_file(value):
            return True
        if words & meta:
            return False
        return bool(words & blob and words & filey or words & {"base64", "b64"} or in_publish and key.lower() in ("file", "mp4"))

    for p in c.files(*APP_DIRS, skip_tests=True):
        tree = c.py_ast(p)
        if not tree:
            continue
        filefns.clear()
        local.clear()
        handles, tainted = set(), set()  # `with open(..) as fh`, `fh = open(..)`; names that hold file content (any scope)
        for n in ast.walk(tree):
            for t, v in [(i.optional_vars, i.context_expr) for i in getattr(n, "items", [])] + (
                    [(t, n.value) for t in n.targets] if isinstance(n, ast.Assign) else []):
                if isinstance(t, ast.Name) and re.search(r"\bopen\(", ast.unparse(v)):
                    handles.add(t.id)
            if isinstance(n, ast.arg) and n.annotation and "UploadFile" in ast.unparse(n.annotation):
                handles.add(n.arg)  # the uploaded file: `await file.read()`
        binds = [(n.targets if isinstance(n, ast.Assign) else [n.target], n.value) for n in ast.walk(tree)
                 if isinstance(n, (ast.Assign, ast.AnnAssign, ast.AugAssign)) and n.value is not None]
        binds += [([n.target], n.value) for n in ast.walk(tree) if isinstance(n, ast.NamedExpr)]  # `if (clip := f.read_bytes())`
        fns = [f for f in ast.walk(tree) if isinstance(f, (ast.FunctionDef, ast.AsyncFunctionDef))]
        local |= {f.name for f in fns}
        while True:
            more = {t.id for ts, v in binds if reads_file(v, tainted, handles) for t in ts if isinstance(t, ast.Name)} - tainted
            fmore = {f.name for f in fns if any(isinstance(r, ast.Return) and r.value and reads_file(r.value, tainted, handles)
                                                for r in ast.walk(f))} - filefns
            if not more and not fmore:
                break
            tainted |= more
            filefns |= fmore
        file_of = lambda v: reads_file(v, tainted, handles)
        pubs = [n for n in ast.walk(tree) if isinstance(n, ast.Call) and re.search(r"publish|Message", ast.unparse(n.func))]
        in_publish = {x for n in pubs for x in ast.walk(n)}
        sent = {x.id for n in pubs for x in ast.walk(n) if isinstance(x, ast.Name)}  # names that reach a publish call
        flowing = set(in_publish)
        for n in ast.walk(tree):
            if isinstance(n, (ast.Assign, ast.AnnAssign, ast.AugAssign)) and n.value is not None and any(
                    root(t) in sent for t in (n.targets if isinstance(n, ast.Assign) else [n.target])):  # `x = {..}`, `x |= {..}`
                flowing |= set(ast.walk(n.value))
                if isinstance(n, ast.Assign):
                    flowing.add(n)
            elif isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr in ("update", "setdefault") and root(n.func.value) in sent:
                flowing |= set(ast.walk(n))
        for n in ast.walk(tree):
            pairs = [(k.value, v, k.lineno) for k, v in zip(getattr(n, "keys", []), getattr(n, "values", [])) if isinstance(k, ast.Constant)]
            if isinstance(n, ast.Call) and (n in flowing or "publish" in ast.unparse(n.func)):
                pairs += [(k.arg, k.value, n.lineno) for k in n.keywords if k.arg]
                if isinstance(n.func, ast.Attribute) and n.func.attr == "setdefault" and len(n.args) == 2 and isinstance(n.args[0], ast.Constant):
                    pairs.append((n.args[0].value, n.args[1], n.lineno))
                if "Message" in ast.unparse(n.func):  # the AMQP body itself
                    pairs += [("body", a, n.lineno) for a in n.args[:1]]
            if isinstance(n, ast.Assign) and n in flowing and isinstance(n.targets[0], ast.Subscript):
                k = n.targets[0].slice
                pairs.append((k.value if isinstance(k, ast.Constant) else ast.unparse(k), n.value, n.lineno))
            for key, value, ln in pairs:
                if bad(key, value, n in in_publish, n in flowing, file_of):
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
        tree = c.py_ast(p) or ast.Module([], [])
        fns = {f.name: f for f in ast.walk(tree) if isinstance(f, (ast.FunctionDef, ast.AsyncFunctionDef))}
        # a Request is a parameter named request/req, annotated Request, or (unannotated, not named like a response, an upstream
        # or an exception) that reads .headers/.scope/.cookies or is handed a request at a call site; any other annotation (httpx.Response, HTTPException..) is not one
        params = lambda f: f.args.posonlyargs + f.args.args + f.args.kwonlyargs
        # an unannotated parameter is a response when its .status_code/.content/.json()/.text is read, or a call site passes it an awaited / httpx result
        got = {x.id for n in ast.walk(tree) if isinstance(n, (ast.Assign, ast.NamedExpr)) or isinstance(n, ast.withitem)
               if any(isinstance(y, ast.Await) or "httpx" in ast.unparse(y) for y in ast.walk(n.value if not isinstance(n, ast.withitem) else n.context_expr))
               for x in ast.walk(n.optional_vars if isinstance(n, ast.withitem) and n.optional_vars else n.targets[0] if isinstance(n, ast.Assign) else n.target)
               if isinstance(x, ast.Name)}
        resp_arg = lambda v: isinstance(v, ast.Await) or isinstance(v, ast.Name) and v.id in got
        calls = [n for n in ast.walk(tree) if isinstance(n, ast.Call)]
        is_resp = lambda f, a: any(isinstance(x, ast.Attribute) and x.attr in ("status_code", "content", "json", "text", "raise_for_status", "aread")
                                   and isinstance(x.value, ast.Name) and x.value.id == a.arg for x in ast.walk(f)) or any(
            resp_arg(v) for n in calls if getattr(n.func, "id", getattr(n.func, "attr", None)) == f.name
            for q, v in list(zip(params(f), n.args)) + [(q, k.value) for k in n.keywords for q in params(f) if q.arg == k.arg] if q is a)
        reqs = {"request", "req"} | {a.arg for f in fns.values() for a in params(f)
                                     if a.annotation and re.search(r"(?<!httpx\.)\b(Request|HTTPConnection|WebSocket)\b", ast.unparse(a.annotation))
                                     or not a.annotation and not re.search(r"resp|upstream|exc|err", a.arg, re.I) and any(  # unannotated: it reads .headers/.scope/.cookies
                                         isinstance(x, ast.Attribute) and x.attr in ("headers", "scope", "cookies") and isinstance(x.value, ast.Name)
                                         and x.value.id == a.arg for x in ast.walk(f)) and not is_resp(f, a)}
        for _ in range(3):  # one pass per call level
            for n in ast.walk(tree):
                f = fns.get(n.func.id if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) else n.func.attr
                            if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) else "")
                if f:
                    ps = params(f)[1:] if isinstance(n.func, ast.Attribute) and f.args.args[:1] and f.args.args[0].arg in ("self", "cls") else params(f)
                    for a, v in list(zip(ps, n.args)) + [(a, k.value) for k in n.keywords for a in ps if a.arg == k.arg]:
                        if isinstance(v, ast.Name) and v.id in reqs and not a.annotation and not re.search(r"resp|upstream|exc|err", a.arg, re.I):
                            reqs.add(a.arg)
        aliases = set()
        scope = lambda v: isinstance(v, ast.Attribute) and v.attr == "scope" and isinstance(v.value, ast.Name) and v.value.id in reqs
        is_hdr = lambda v: (isinstance(v, ast.Attribute) and v.attr in ("headers", "cookies") and isinstance(v.value, ast.Name) and v.value.id in reqs
                            or isinstance(v, ast.Subscript) and scope(v.value) and "headers" in ast.unparse(v.slice)
                            or isinstance(v, ast.Call) and isinstance(v.func, ast.Attribute) and v.func.attr == "get" and scope(v.func.value)
                            and bool(v.args) and "headers" in ast.unparse(v.args[0])
                            or isinstance(v, ast.Name) and v.id in aliases)
        targets = lambda n: n.targets if isinstance(n, ast.Assign) else [n.target]
        assigns = [n for n in ast.walk(tree) if isinstance(n, (ast.Assign, ast.AnnAssign, ast.NamedExpr)) and n.value is not None]
        bound = lambda n: [x.id for t in targets(n) for x in ast.walk(t) if isinstance(x, ast.Name) and isinstance(x.ctx, ast.Store)]  # tuple targets too
        for _ in range(2):
            aliases |= {t for n in assigns if is_hdr(n.value) for t in bound(n)}
        # data flow: a client header named x-user-* / x-channel-id read from request.headers, literally or through a loop variable
        env = {}  # "NAME" / "cfg.attr" / parameter -> assigned value, to resolve a collection through constants, attributes and one call level

        def grow(k, v):
            env[k] = ast.BinOp(env[k], ast.Add(), v) if k in env else v

        for n in ast.walk(tree):
            if isinstance(n, (ast.Assign, ast.AnnAssign)) and n.value is not None:
                for t in targets(n):
                    grow(ast.unparse(t), n.value)
            elif isinstance(n, ast.AugAssign):
                grow(ast.unparse(n.target), n.value)
            elif isinstance(n, ast.Call):
                if isinstance(n.func, ast.Attribute) and n.func.attr in ("append", "add", "extend", "update") and n.args:
                    grow(ast.unparse(n.func.value), n.args[0])
                f = fns.get(n.func.id if isinstance(n.func, ast.Name) else n.func.attr if isinstance(n.func, ast.Attribute) else "")
                if f:  # bind the call's arguments to the parameters of the helper they feed
                    params = [a.arg for a in f.args.args]
                    for q, a in zip(params[1:] if isinstance(n.func, ast.Attribute) and params[:1] in (["self"], ["cls"]) else params, n.args):
                        grow(q, a)
                    for k in n.keywords:
                        if k.arg:
                            grow(k.arg, k.value)

        def strings(v, seen=()):  # lowercase string constants of a collection expression
            key = ast.unparse(v)
            if key in seen:
                return set()
            if isinstance(v, ast.Constant):
                return {v.value.lower()} if isinstance(v.value, str) else set()
            if isinstance(v, (ast.Tuple, ast.List, ast.Set)):
                return set().union(*[strings(e.value if isinstance(e, ast.Starred) else e, seen) for e in v.elts]) if v.elts else set()
            if isinstance(v, ast.Dict):  # keys and values: either side may be the header name
                return set().union(*[strings(e, seen) for e in v.keys + v.values if e is not None]) if v.keys else set()
            if isinstance(v, ast.BinOp):
                return strings(v.left, seen) | strings(v.right, seen)
            if isinstance(v, ast.Call) and isinstance(v.func, ast.Attribute) and v.func.attr == "split":
                sep = v.args[0].value if v.args and isinstance(v.args[0], ast.Constant) else None
                return {x.strip().lower() for r in strings(v.func.value, seen + (key,)) for x in r.split(sep)}
            if isinstance(v, ast.Call) and isinstance(v.func, ast.Attribute) and v.func.attr in ("keys", "values", "items") and not v.args:
                return strings(v.func.value, seen)
            if isinstance(v, ast.Call) and v.args:  # chain(A, B), tuple(A), sorted(A)
                return set().union(*[strings(a.value if isinstance(a, ast.Starred) else a, seen) for a in v.args])
            return strings(env[key], seen + (key,)) if key in env else set()

        ident = lambda names: any(re.match(r"x-(user-.*|channel-id)$", x) for x in names)
        # a read inside an `if` test only checks or rejects a header; with a walrus it could bind the value, so those stay flagged
        exempt = {id(x) for i in ast.walk(tree) if isinstance(i, ast.If) and not any(isinstance(t, ast.NamedExpr) for t in ast.walk(i.test)) for x in ast.walk(i.test)}

        def read_keys(root):  # key expression of every request.headers[...] / .get(...) under root
            for r in ast.walk(root):
                if isinstance(r, ast.Subscript) and isinstance(r.ctx, ast.Load) and is_hdr(r.value):
                    yield r, r.slice
                elif isinstance(r, ast.Call) and r.args and isinstance(r.func, ast.Attribute) and r.func.attr in ("get", "getlist") and is_hdr(r.func.value):
                    yield r, r.args[0]

        # a name is tainted when it is assigned (any number of plain assignments) from a client header, a cookie or a tainted name;
        # the Authorization header only feeds the token decoding, so what is derived from it is the token's identity, not the client's
        auth = {id(x) for r, k in read_keys(tree) if strings(k) == {"authorization"} for x in ast.walk(r)}
        tainted, tfn, grown = set(aliases), set(), True  # tfn: helpers whose return value is tainted (followed one level, by fixpoint)
        is_q = lambda v: (isinstance(v, ast.Attribute) and v.attr in ("query_params", "path_params") and isinstance(v.value, ast.Name) and v.value.id in reqs
                          or isinstance(v, ast.Attribute) and v.attr == "query" and isinstance(v.value, ast.Attribute) and v.value.attr == "url"  # request.url.query
                          and isinstance(v.value.value, ast.Name) and v.value.value.id in reqs
                          or isinstance(v, ast.Call) and isinstance(v.func, ast.Attribute) and v.func.attr in ("json", "form", "body")  # the request body
                          and isinstance(v.func.value, ast.Name) and v.func.value.id in reqs)
        taint = lambda x: (is_hdr(x) and id(x) not in auth or is_q(x) or isinstance(x, ast.Name) and x.id in tainted
                           or isinstance(x, ast.Call) and isinstance(x.func, ast.Name) and x.func.id in tfn)
        while grown:
            grown = False
            tfn |= {k for k, f in fns.items() if any(taint(x) for r in ast.walk(f) if isinstance(r, ast.Return) and r.value for x in ast.walk(r.value))}
            for n in assigns:
                if any(taint(x) for x in ast.walk(n.value)):
                    for t in bound(n):
                        if t not in tainted:
                            tainted.add(t)
                            grown = True
        for n in assigns:  # `x = request.headers.get("x-user-id")` only tested afterwards (`if x: raise`) is a rejection, like a read in an `if`
            t = targets(n)
            loads = [x for x in ast.walk(tree) if len(t) == 1 and isinstance(t[0], ast.Name) and isinstance(x, ast.Name) and isinstance(x.ctx, ast.Load) and x.id == t[0].id]
            if loads and all(id(x) in exempt for x in loads):
                exempt |= {id(x) for x in ast.walk(n.value)}

        def guard(test, var):  # names a guard keeps with `var in COLL` (a `not in` drops them)
            return {x for t in ast.walk(test) if isinstance(t, ast.Compare) and isinstance(t.left, ast.Name) and t.left.id == var
                    for o, cmp in zip(t.ops, t.comparators) if isinstance(o, ast.In) for x in strings(cmp)}

        flagged = set()

        def flag(r, msg="the Gateway forwards a client-supplied identity header: it sets x-user-* and x-channel-id from the token"):
            if r.lineno not in flagged:
                flagged.add(r.lineno)
                c.add("R7-identity", p, r.lineno, msg)

        for r, k in read_keys(tree):
            if id(r) not in exempt and ident(strings(k)):
                flag(r)
        for n in ast.walk(tree):  # an upstream x-user-* / x-channel-id value taken from any client header, not from the token
            pairs = [(n.args[0], n.args[1])] if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr == "setdefault" and len(n.args) == 2 else \
                [(t.slice, n.value) for t in n.targets if isinstance(t, ast.Subscript)] if isinstance(n, ast.Assign) else \
                [(k, v) for k, v in zip(n.keys, n.values) if k] if isinstance(n, ast.Dict) else [tuple(n.elts)] if isinstance(n, ast.Tuple) and len(n.elts) == 2 else []
            if any(ident(strings(k)) and any(is_hdr(x) or taint(x) for x in ast.walk(v)) for k, v in pairs):
                flag(n)
            if isinstance(n, ast.Call) and any(k.arg == "identity" and any(taint(x) for x in ast.walk(k.value)) for k in n.keywords):
                flag(n)  # forward_v2(identity={..}) built from client data
        iters = {id(i.func) for n in ast.walk(tree) for i in ([n.iter] if isinstance(n, ast.For) else [g.iter for g in getattr(n, "generators", [])])
                 if isinstance(i, ast.Call) and isinstance(i.func, ast.Attribute)}  # `for k, v in request.headers.items()`: judged by its filter below
        for n in ast.walk(tree):  # wholesale copies of the client headers
            bad = isinstance(n, ast.Attribute) and id(n) not in iters and is_hdr(n.value) and n.attr in ("items", "keys", "values", "raw", "multi_items", "copy", "mutablecopy") \
                or isinstance(n, ast.Call) and (any(k.arg in ("headers", None) and is_hdr(k.value) for k in n.keywords)
                                                or any(is_hdr(a.value if isinstance(a, ast.Starred) else a) for a in n.args) and (isinstance(n.func, ast.Name) and n.func.id in ("dict", "list", "tuple", "set", "Headers", "MutableHeaders")
                                                                                                                                   or any(isinstance(a, ast.Starred) for a in n.args))) \
                or isinstance(n, ast.Dict) and any(k is None and is_hdr(v) for k, v in zip(n.keys, n.values))
            if bad:
                flag(n, "gateway forwards client headers wholesale")
        for n in ast.walk(tree):
            if isinstance(n, ast.For):
                scopes = [(n.target, n.iter, [], n)]
            elif isinstance(n, (ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)):
                scopes = [(g.target, g.iter, g.ifs, n) for g in n.generators]
            else:
                continue
            for tgt, it, ifs, body in scopes:
                tgt = tgt.elts[0] if isinstance(tgt, ast.Tuple) and tgt.elts else tgt  # `for k, v in headers.items()`: k is the name
                if not isinstance(tgt, ast.Name):
                    continue
                conds = [(i, False) for i in ifs] + [(i.test, isinstance(i.body[0], ast.Continue)) for i in ast.walk(body) if isinstance(i, ast.If)]
                # iterating the client headers is a whitelist only if the loop variable is tested `in` a collection, or `not in` a deny list of identity names
                if is_hdr(it.func.value if isinstance(it, ast.Call) and isinstance(it.func, ast.Attribute) else it) and not any(
                        isinstance(t, ast.Compare) and isinstance(t.left, ast.Name) and t.left.id == tgt.id and any(
                            isinstance(o, ast.In) and (not ident(strings(cmp)) or skip) or isinstance(o, ast.NotIn) and ident(strings(cmp))
                            for o, cmp in zip(t.ops, t.comparators))
                        for test, skip in conds for t in ast.walk(test)):
                    flag(n, "gateway forwards client headers wholesale")
                guarded = [(i, body) for i in ifs] + [(i.test, ast.Module(i.body, [])) for i in ast.walk(body) if isinstance(i, ast.If)]  # an `elif` sits in orelse: not guarded
                for r, k in read_keys(body):
                    if isinstance(k, ast.Name) and k.id == tgt.id and id(r) not in exempt and (
                            ident(strings(it)) or any(ident(guard(t, tgt.id)) and any(r is q for q, _ in read_keys(sc)) for t, sc in guarded)):
                        flag(r)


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
