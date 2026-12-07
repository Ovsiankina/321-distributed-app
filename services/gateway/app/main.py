import logging
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from . import metrics
from .routers import auth, catalog, fallback, home, streaming, subtitles, v2


@asynccontextmanager
async def lifespan(app: FastAPI):
    client = httpx.AsyncClient()
    app.state.http_client = client
    try:
        yield
    finally:
        await client.aclose()


app = FastAPI(title="Stream321 Gateway", version="0.1.0", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)
app.add_middleware(metrics.MetricsMiddleware)
logging.getLogger("uvicorn.access").addFilter(metrics.QuietPathsFilter())

app.include_router(metrics.router)
app.include_router(home.router)
app.include_router(catalog.router)
app.include_router(subtitles.router)
app.include_router(auth.router)
app.include_router(streaming.router)
app.include_router(v2.router)
app.include_router(fallback.router)


@app.middleware("http")
async def mark_v1_deprecated(request, call_next):
    response = await call_next(request)
    path = request.url.path
    if path.startswith("/api/") and not path.startswith("/api/v2"):
        response.headers["Deprecation"] = "true"
    return response


@app.get("/health")
def health():
    return {"status": "ok", "service": "gateway"}
