import jwt
from fastapi import APIRouter, Depends, Header, HTTPException, Response
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..config import settings
from ..db import get_db
from ..models import Favorite, User, VideoRef
from ..passwords import hash_password, verify_dummy_password, verify_password
from ..rate_limit import login_limiter
from ..schemas import (
    LoginRequest,
    RegisterRequest,
    FavoriteActionResponse,
    FavoritesResponse,
    TokenResponse,
    UserResponse,
    normalize_email,
)
from ..tokens import issue_token, verify_token

router = APIRouter(prefix="/api/auth", tags=["auth"])
_bearer = HTTPBearer(auto_error=False)


def _token_response(user_id: int, email: str, channel_id: str | None = None) -> TokenResponse:
    return TokenResponse(
        token=issue_token(user_id, channel_id),
        email=email,
        expires_in_hours=settings.token_ttl_hours,
    )


def _unauthorized() -> HTTPException:
    return HTTPException(status_code=401, detail="Authentification requise")


def current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer),
    db: Session = Depends(get_db),
) -> User:
    if credentials is None:
        raise _unauthorized()
    try:
        user_id = verify_token(credentials.credentials)
    except jwt.InvalidTokenError:
        raise _unauthorized() from None
    user = db.get(User, user_id)
    if user is None:
        raise _unauthorized()
    return user


@router.post("/register", status_code=201, response_model=TokenResponse)
def register(body: RegisterRequest, db: Session = Depends(get_db)):
    user = User(email=body.email, password_hash=hash_password(body.password))
    db.add(user)
    try:
        # La contrainte UNIQUE tranche : pas de SELECT préalable, donc pas de
        # course entre deux inscriptions simultanées.
        db.flush()
        # Lu avant le commit, qui expire l'objet : après, il coûterait un SELECT.
        user_id = user.id
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=409, detail="Cet email est déjà utilisé"
        ) from None
    return _token_response(user_id, body.email)


@router.post("/login", response_model=TokenResponse)
def login(body: LoginRequest, db: Session = Depends(get_db)):
    email = normalize_email(body.email)
    # Compté avant de hacher : des requêtes simultanées ne passent pas toutes le
    # contrôle avant que le premier échec soit enregistré.
    retry_after = login_limiter.acquire(email)
    if retry_after:
        raise HTTPException(
            status_code=429,
            detail="Trop de tentatives, réessayez plus tard",
            headers={"Retry-After": str(retry_after)},
        )
    account = db.execute(
        select(User.id, User.password_hash, User.channel_id).where(User.email == email)
    ).one_or_none()
    # Rend la connexion au pool avant le hachage Argon2, qui dure des dizaines de ms.
    db.close()
    if account is None:
        verify_dummy_password(body.password)
    if account is None or not verify_password(account.password_hash, body.password):
        raise HTTPException(status_code=401, detail="Identifiants incorrects")
    login_limiter.reset(email)
    # La comparaison est binaire : l'email normalisé est celui qui est stocké.
    return _token_response(account.id, email, account.channel_id)


@router.get("/me", response_model=UserResponse)
def me(user: User = Depends(current_user)):
    return UserResponse(id=user.id, email=user.email)


def current_user_id(
    x_user_id: str | None = Header(default=None),
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer),
) -> int:
    """v2 : X-User-Id posé par la Gateway. v1 : le JWT, comme /me."""
    if x_user_id is not None:
        if not x_user_id.isdecimal():
            raise _unauthorized()
        return int(x_user_id)
    if credentials is None:
        raise _unauthorized()
    try:
        return verify_token(credentials.credentials)
    except jwt.InvalidTokenError:
        raise _unauthorized() from None


@router.get("/favorites", response_model=FavoritesResponse)
def list_favorites(user_id: int = Depends(current_user_id), db: Session = Depends(get_db)):
    refs = db.scalars(
        select(VideoRef)
        .join(Favorite, Favorite.video_id == VideoRef.video_id)
        .where(Favorite.user_id == user_id)
        .order_by(Favorite.created_at.desc(), Favorite.id.desc())
    ).all()
    return FavoritesResponse(
        video_ids=[ref.video_id for ref in refs],
        videos=[
            {"id": ref.video_id, "title": ref.title, "channel_id": ref.channel_id}
            for ref in refs
        ],
    )


@router.post("/favorites/{video_id}", status_code=201, response_model=FavoriteActionResponse)
def add_favorite(
    video_id: str, user_id: int = Depends(current_user_id), db: Session = Depends(get_db)
):
    if db.get(VideoRef, video_id) is None:
        raise HTTPException(status_code=404, detail="Vidéo introuvable")
    exists = db.scalar(
        select(Favorite.id).where(Favorite.user_id == user_id, Favorite.video_id == video_id)
    )
    if exists is None:
        db.add(Favorite(user_id=user_id, video_id=video_id))
        try:
            db.commit()
        except IntegrityError:
            db.rollback()  # course avec une requête identique : déjà présent
    return FavoriteActionResponse(ok=True, video_id=video_id)


@router.delete("/favorites/{video_id}", status_code=204)
def remove_favorite(
    video_id: str, user_id: int = Depends(current_user_id), db: Session = Depends(get_db)
):
    db.execute(
        delete(Favorite).where(Favorite.user_id == user_id, Favorite.video_id == video_id)
    )
    db.commit()
    return Response(status_code=204)
