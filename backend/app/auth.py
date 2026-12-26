import hashlib
import hmac
import re
from datetime import timedelta
from secrets import token_urlsafe
from threading import Lock
from time import monotonic, time
from typing import Annotated
from uuid import uuid4
from urllib.parse import urlsplit

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, EmailStr, Field, SecretStr, TypeAdapter, field_validator
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .models import User, UserSession, utc_now

SESSION_SECONDS = 12 * 60 * 60
TOKEN = re.compile(r"[A-Za-z0-9_-]{43}")
SIGNUP_CODE = re.compile(r"v1\.([0-9]{1,12})\.([a-f0-9]{64})")
SIGNUP_CODE_SECONDS = 7 * 24 * 60 * 60


def signup_signature(key: str, email: str, expires: int) -> str:
    return hmac.digest(key.encode(), f"memora:signup:v1:{expires}:{email}".encode(), "sha256").hex()


def issue_signup_code(key: str, email: str, *, lifetime_seconds: int = 86400) -> str:
    if not re.fullmatch(r"[A-Za-z0-9_-]{43,128}", key) or not 0 < lifetime_seconds <= SIGNUP_CODE_SECONDS:
        raise ValueError("A valid signup key and lifetime of up to seven days are required.")
    email = TypeAdapter(EmailStr).validate_python(email).casefold()
    expires = int(time()) + lifetime_seconds
    return f"v1.{expires}.{signup_signature(key, email, expires)}"


class Credentials(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    email: Annotated[EmailStr, Field(max_length=254)]
    password: Annotated[str, Field(min_length=1, max_length=128, repr=False)]

    @field_validator("email")
    @classmethod
    def normalize_email(cls, value):
        email = value.casefold()
        if len(email) > 254:
            raise ValueError("Email is too long.")
        return email


class Registration(Credentials):
    password: Annotated[str, Field(min_length=12, max_length=128, repr=False)]
    signup_code: Annotated[SecretStr | None, Field(repr=False, max_length=80)] = None


class SessionIdentity(BaseModel):
    id: str
    email: str
    demo_access: bool


class AuthRateLimit:
    def __init__(self):
        self.entries = {}
        self.lock = Lock()

    def check(self, request, operation, limit, *, subject=None):
        identity = subject or (request.client.host if request.client else "unknown")
        key = (identity, operation)
        now = monotonic()
        with self.lock:
            if len(self.entries) >= 4096 and key not in self.entries:
                self.entries = {key: item for key, item in self.entries.items() if item[0] > now}
                if len(self.entries) >= 4096:
                    raise HTTPException(429, "Too many attempts. Try again shortly.", headers={"Retry-After": "60"})
            expiry, count = self.entries.get(key, (now, 0))
            if expiry <= now:
                expiry, count = now + 60, 0
            if count >= limit:
                raise HTTPException(429, "Too many attempts. Try again shortly.",
                                    headers={"Retry-After": str(max(1, int(expiry - now) + 1))})
            self.entries[key] = (expiry, count + 1)


class Authentication:
    def __init__(self, engine, settings):
        self.engine = engine
        self.demo_owner_id = str(settings.demo_owner_id) if settings.profile == "demo" and settings.demo_owner_id else None
        self.secure = settings.frontend_origin.startswith("https://")
        self.cookie = "__Host-memora_session" if self.secure else "memora_session"
        self.hasher = PasswordHasher()
        self.dummy_hash = self.hasher.hash(token_urlsafe(32))
        self.rate_limit = AuthRateLimit()
        self.signup_key = settings.signup_key
        self.public_signup_enabled = settings.public_signup_enabled
        self.hosted_signup = settings.web_dist is not None and urlsplit(settings.frontend_origin).hostname not in {
            "localhost", "127.0.0.1", "::1",
        }

    def check_signup(self, data: Registration):
        key = self.signup_key.get_secret_value()
        if not key:
            if self.hosted_signup and not self.public_signup_enabled:
                raise HTTPException(403, "Registration is closed. Contact the MEMORA operator for access.")
            return
        match = SIGNUP_CODE.fullmatch(data.signup_code.get_secret_value()) if data.signup_code else None
        if match:
            expires = int(match[1])
            if (0 < expires - int(time()) <= SIGNUP_CODE_SECONDS
                    and hmac.compare_digest(match[2], signup_signature(key, data.email, expires))):
                return
        raise HTTPException(403, "Enter a valid signup code issued for this email address.")

    def session_hash(self, request):
        token = request.cookies.get(self.cookie, "")
        return hashlib.sha256(token.encode()).hexdigest() if TOKEN.fullmatch(token) else None

    def current_user(self, request: Request) -> User:
        return self.user_for_session(self.session_hash(request))

    def user_for_session(self, digest) -> User:
        if digest:
            with Session(self.engine) as db:
                user = db.scalar(select(User).join(UserSession).where(
                    UserSession.token_hash == digest, UserSession.expires_at > utc_now(), User.status == "active",
                ))
                if user is not None:
                    return user
        raise HTTPException(401, "Sign in to continue.", headers={"X-MEMORA-Session": "invalid"})

    def require_demo_owner(self, request: Request):
        user = self.current_user(request)
        if user.id != self.demo_owner_id:
            raise HTTPException(403, "This account does not have access to the local demo.")

    def identity(self, user):
        return SessionIdentity(id=user.id, email=user.email, demo_access=user.id == self.demo_owner_id)

    def router(self):
        router = APIRouter(prefix="/api/auth", tags=["authentication"])

        @router.post("/register", status_code=202)
        def register(data: Registration, request: Request):
            self.rate_limit.check(request, "register", 8)
            self.check_signup(data)
            with Session(self.engine) as db:
                db.add(User(id=str(uuid4()), email=data.email, password_hash=self.hasher.hash(data.password)))
                try:
                    db.commit()
                except IntegrityError:
                    db.rollback()
                    if db.scalar(select(User.id).where(User.email == data.email)) is None:
                        raise
            return {"message": "If registration completed, you can sign in with the details you entered."}

        @router.post("/login", response_model=SessionIdentity)
        def login(data: Credentials, request: Request, response: Response):
            self.rate_limit.check(request, "login", 12)
            with Session(self.engine) as db:
                user = db.scalar(select(User).where(User.email == data.email))
                password_hash = user.password_hash if user is not None else self.dummy_hash
                try:
                    verified = self.hasher.verify(password_hash, data.password)
                except (VerificationError, InvalidHashError):
                    verified = False
                if not verified or user is None or user.status != "active":
                    raise HTTPException(401, "Invalid email or password.")
                if self.hasher.check_needs_rehash(password_hash):
                    user.password_hash = self.hasher.hash(data.password)
                token = token_urlsafe(32)
                now = utc_now()
                previous = self.session_hash(request)
                if previous:
                    db.execute(delete(UserSession).where(UserSession.token_hash == previous))
                db.execute(delete(UserSession).where(UserSession.user_id == user.id, UserSession.expires_at <= now))
                db.add(UserSession(token_hash=hashlib.sha256(token.encode()).hexdigest(), user_id=user.id,
                                   expires_at=now + timedelta(seconds=SESSION_SECONDS)))
                result = self.identity(user)
                db.commit()
            response.set_cookie(self.cookie, token, max_age=SESSION_SECONDS, httponly=True,
                                secure=self.secure, samesite="lax", path="/")
            return result

        @router.get("/me", response_model=SessionIdentity)
        def me(request: Request):
            return self.identity(self.current_user(request))

        @router.post("/logout", status_code=204)
        def logout(request: Request, response: Response):
            digest = self.session_hash(request)
            if digest:
                with Session(self.engine) as db:
                    db.execute(delete(UserSession).where(UserSession.token_hash == digest))
                    db.commit()
            response.delete_cookie(self.cookie, httponly=True, secure=self.secure, samesite="lax", path="/")

        return router
