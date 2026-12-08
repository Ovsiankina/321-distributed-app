"""Réponses des services validées contre docs/api/gateway.openapi.yaml.

Partagé par les tests de services/auth et de services/catalog : leur pytest.ini met
ce dossier dans pythonpath.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

import jsonschema
from prance import ResolvingParser

REPO_ROOT = Path(__file__).resolve().parents[2]
GATEWAY_OPENAPI = REPO_ROOT / "docs/api/gateway.openapi.yaml"


@lru_cache(maxsize=1)
def gateway_spec() -> dict:
    parser = ResolvingParser(str(GATEWAY_OPENAPI))
    return parser.specification


def response_json_schema(path: str, method: str = "get", status: str = "200") -> dict:
    # Services serve /api/...; the Gateway publishes the same route under /api/v2/... (R6).
    operation = gateway_spec()["paths"][path.replace("/api/", "/api/v2/", 1)][method.lower()]
    return operation["responses"][status]["content"]["application/json"]["schema"]


def assert_matches_gateway_schema(
    instance: object,
    path: str,
    method: str = "get",
    status: str = "200",
) -> None:
    schema = response_json_schema(path, method, status)
    jsonschema.validate(instance=instance, schema=schema)
