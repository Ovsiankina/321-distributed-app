from fastapi import APIRouter, HTTPException, Request

from .. import config
from ..auth import require_jwt
from ..proxy import forward_v2

router = APIRouter(prefix="/api/v2", tags=["v2"])


async def _forward_auth(path: str, request: Request, *, needs_jwt: bool) -> object:
    identity = require_jwt(request) if needs_jwt else None
    return await forward_v2(
        request,
        upstream_base=config.auth_upstream_base(),
        path_prefix="/api/auth/",
        path_suffix=path,
        timeout_seconds=config.auth_timeout_seconds(),
        identity=identity,
    )


@router.post("/auth/register")
async def auth_register_v2(request: Request):
    return await _forward_auth("register", request, needs_jwt=False)


@router.post("/auth/login")
async def auth_login_v2(request: Request):
    return await _forward_auth("login", request, needs_jwt=False)


@router.get("/auth/me")
async def auth_me_v2(request: Request):
    return await _forward_auth("me", request, needs_jwt=True)


@router.get("/auth/favorites")
async def auth_favorites_v2(request: Request):
    return await _forward_auth("favorites", request, needs_jwt=True)


@router.api_route("/auth/favorites/{video_id}", methods=["POST", "DELETE"])
async def auth_favorite_v2(video_id: str, request: Request):
    return await _forward_auth(f"favorites/{video_id}", request, needs_jwt=True)


@router.api_route("/catalog/{path:path}", methods=["GET", "HEAD", "OPTIONS"])
async def catalog_v2(path: str, request: Request):
    return await forward_v2(
        request,
        upstream_base=config.catalog_upstream_base(),
        path_prefix="/api/catalog/",
        path_suffix=path,
        timeout_seconds=config.catalog_timeout_seconds(),
    )


async def _forward_stream(path: str, request: Request) -> object:
    # Média valide la qualité et le fichier : la Gateway ne fait que transmettre.
    return await forward_v2(
        request,
        upstream_base=config.streaming_upstream_base(),
        path_prefix="/api/stream/",
        path_suffix=path,
        timeout_seconds=config.streaming_timeout_seconds(),
    )


@router.api_route("/stream/{video_id}/master.m3u8", methods=["GET", "HEAD"])
async def stream_master_v2(video_id: str, request: Request):
    return await _forward_stream(f"{video_id}/master.m3u8", request)


@router.api_route("/stream/{video_id}/{quality}/{file}", methods=["GET", "HEAD"])
async def stream_file_v2(video_id: str, quality: str, file: str, request: Request):
    return await _forward_stream(f"{video_id}/{quality}/{file}", request)


@router.api_route("/upload/videos", methods=["POST"])
async def upload_v2(request: Request):
    identity = require_jwt(request)
    if not str(identity.get("channel_id") or "").strip():
        raise HTTPException(status_code=403, detail="Compte créateur requis")
    return await forward_v2(
        request,
        upstream_base=config.upload_upstream_base(),
        path_prefix="/api/upload/",
        path_suffix="videos",
        timeout_seconds=config.upload_timeout_seconds(),
        identity=identity,
    )


@router.api_route(
    "/{path:path}",
    methods=["GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"],
)
def unknown_v2(path: str):
    raise HTTPException(status_code=404, detail="Route inconnue")