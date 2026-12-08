import asyncio
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.exc import SQLAlchemyError
from starlette.exceptions import HTTPException as StarletteHTTPException

from . import metrics
from .bus import amqp_url, consume_video_events
from .db import SessionLocal, init_db, ping_database
from .routers import auth
from .seed import seed_users


@asynccontextmanager
async def lifespan(_app: FastAPI):
    init_db()
    db = SessionLocal()
    try:
        seed_users(db)
    finally:
        db.close()
    consumer = asyncio.create_task(consume_video_events()) if amqp_url() else None
    try:
        yield
    finally:
        if consumer is not None:
            consumer.cancel()


app = FastAPI(title="Stream321 Auth", version="0.1.0", lifespan=lifespan)
app.add_middleware(metrics.MetricsMiddleware)
logging.getLogger("uvicorn.access").addFilter(metrics.QuietPathsFilter())
app.include_router(metrics.router)
app.include_router(auth.router)


def validation_detail(errors: list[dict]) -> str:
    fields = set()
    for error in errors:
        location = error["loc"]
        if error["type"] == "extra_forbidden" or len(location) != 2:
            return "Requête invalide"
        fields.add(location[1])
    if "email" in fields:
        return "Email invalide"
    if "password" in fields:
        return "Mot de passe invalide"
    return "Requête invalide"


@app.exception_handler(RequestValidationError)
def invalid_request(_request: Request, exc: RequestValidationError) -> JSONResponse:
    # Le contrat veut un 400 et { "detail": "<message>" }, pas le 422 de FastAPI.
    return JSONResponse(
        status_code=400, content={"detail": validation_detail(exc.errors())}
    )


# Messages que Starlette et FastAPI écrivent eux-mêmes, en anglais : route inconnue,
# méthode non servie, corps JSON qui n'est pas de l'UTF-8 valide. Les `detail` levés
# par les routes sont déjà en français et passent tels quels.
FRAMEWORK_DETAILS = {
    "Not Found": "Route inconnue",
    "Method Not Allowed": "Méthode non autorisée",
    "There was an error parsing the body": "Requête invalide",
}


@app.exception_handler(StarletteHTTPException)
def http_error(_request: Request, exc: StarletteHTTPException) -> JSONResponse:
    return JSONResponse(
        status_code=exc.status_code,
        content={"detail": FRAMEWORK_DETAILS.get(exc.detail, exc.detail)},
        headers=exc.headers,
    )


@app.get("/health")
def health():
    try:
        ping_database()
    except SQLAlchemyError:
        return JSONResponse(
            status_code=503,
            content={"status": "unavailable", "service": "auth"},
        )
    return {"status": "ok", "service": "auth"}
