import httpx
from fastapi import HTTPException, Request, Response
from fastapi.responses import StreamingResponse

_FORWARD_HEADERS = ("authorization", "content-type")
_V2_HEADERS = (
    "authorization",
    "content-type",
    "content-length",
    "range",
    "if-range",
)
_HOP_BY_HOP = frozenset({"transfer-encoding", "connection", "keep-alive"})


def _upstream_url(
    upstream_base: str, path_prefix: str, path_suffix: str, query: str
) -> str:
    prefix = f"{upstream_base.rstrip('/')}{path_prefix}"
    target = f"{prefix}{path_suffix}"
    # Le chemin reçu est déjà décodé (`%2E` devient `.`, `%2F` devient `/`) et
    # httpx résout les segments `..` : sans ce contrôle,
    # `/api/catalog/..%2F..%2Fmetrics` atteindrait le `/metrics` du service.
    # Une route proxifiée ne sort jamais de son préfixe, placé après le chemin
    # éventuel de l'URL du service (`http://edge/catalog` + `/api/catalog/`).
    if not httpx.URL(target).path.startswith(httpx.URL(prefix).path):
        raise HTTPException(status_code=404, detail="Route inconnue")
    return f"{target}?{query}" if query else target


async def forward_request(
    request: Request,
    *,
    upstream_base: str,
    path_prefix: str,
    path_suffix: str,
    timeout_seconds: float,
) -> Response:
    target = _upstream_url(upstream_base, path_prefix, path_suffix, request.url.query)

    headers = {
        name: request.headers[name]
        for name in _FORWARD_HEADERS
        if name in request.headers
    }
    body = await request.body()

    try:
        async with httpx.AsyncClient(timeout=timeout_seconds) as client:
            upstream_response = await client.request(
                request.method,
                target,
                headers=headers,
                content=body if body else None,
            )
    except httpx.HTTPError:
        raise HTTPException(status_code=502, detail="Service indisponible")

    response_headers = {
        key: value
        for key, value in upstream_response.headers.items()
        if key.lower() not in _HOP_BY_HOP
    }

    return Response(
        content=upstream_response.content,
        status_code=upstream_response.status_code,
        headers=response_headers,
    )


async def forward_v2(
    request: Request,
    *,
    upstream_base: str,
    path_prefix: str,
    path_suffix: str,
    timeout_seconds: float,
    identity: dict | None = None,
    forwarded_prefix: str = "/api/v2",
) -> StreamingResponse:
    """Proxy v2 : corps transmis par morceaux, identité posée par la Gateway."""
    target = _upstream_url(upstream_base, path_prefix, path_suffix, request.url.query)

    headers = {
        name: request.headers[name]
        for name in _V2_HEADERS
        if name in request.headers
    }
    headers["x-forwarded-prefix"] = forwarded_prefix
    if identity is not None:
        headers["x-user-id"] = str(identity["sub"])
        channel = identity.get("channel_id")
        if channel:
            headers["x-channel-id"] = str(channel)

    client = request.app.state.http_client
    upstream_request = client.build_request(
        request.method,
        target,
        headers=headers,
        content=request.stream(),
        timeout=timeout_seconds,
    )
    try:
        upstream_response = await client.send(upstream_request, stream=True)
    except httpx.HTTPError:
        raise HTTPException(status_code=502, detail="Service indisponible") from None

    response_headers = {
        key: value
        for key, value in upstream_response.headers.items()
        if key.lower() not in _HOP_BY_HOP
    }

    async def chunks():
        try:
            async for chunk in upstream_response.aiter_raw():
                yield chunk
        finally:
            await upstream_response.aclose()

    return StreamingResponse(
        chunks(),
        status_code=upstream_response.status_code,
        headers=response_headers,
    )
