import logging
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from . import metrics
from .routers import fallback, v2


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
app.include_router(v2.router)
app.include_router(fallback.router)


@app.get("/health")
def health():
    return {"status": "ok", "service": "gateway"}
