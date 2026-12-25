import asyncio
import base64
import hashlib
import hmac
import json
import os
import httpx
import secrets
import time
from contextlib import asynccontextmanager
from collections import deque
from datetime import datetime, timedelta, timezone
from urllib.parse import urlencode, urlsplit
from pathlib import Path
from typing import Literal

from fastapi import Depends, FastAPI, Header, HTTPException, Request, Response
from fastapi.responses import FileResponse, StreamingResponse, JSONResponse, RedirectResponse
from fastapi.exceptions import RequestValidationError
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, model_validator
from google.auth import exceptions as google_errors
from google.auth.transport.requests import Request as GoogleRequest
from google.oauth2 import id_token
from pymongo.errors import DuplicateKeyError
from starlette.concurrency import run_in_threadpool

import commerce
import genie
import mcp_server
import storage

ROOT = Path(__file__).resolve().parent
db = storage.connect()


@asynccontextmanager
async def lifespan(application):
    await run_in_threadpool(storage.initialize, db)
    async with mcp_server.lifespan(application):
        yield


app = FastAPI(title="Twiggy Commerce", lifespan=lifespan)
bearer = HTTPBearer()


SESSION_SECONDS = 24 * 3600
AUTH_LIMITS = {"/api/login": 15, "/api/signup": 10, "/api/eval/token": 120}
attempts = {}


def throttled(request):
    path = request.url.path.rstrip("/")
    if request.method != "POST" or path not in AUTH_LIMITS:
        return False
    now = time.monotonic()
    key = (path, request.client.host if request.client else "unknown")
    if key not in attempts and len(attempts) >= 4096:
        for stale in [k for k, entries in attempts.items() if entries[-1] <= now - 60]:
            del attempts[stale]
        if len(attempts) >= 4096:
            return True
    entries = attempts.setdefault(key, deque())
    while entries and entries[0] <= now - 60:
        entries.popleft()
    if len(entries) >= AUTH_LIMITS[path]:
        return True
    entries.append(now)
    return False


@app.middleware("http")
async def browser_protections(request, call_next):
    if throttled(request):
        response = JSONResponse({"detail": "Too many attempts. Try again in a minute."},
                                status_code=429, headers={"Retry-After": "60"})
    else:
        response = await call_next(request)
    headers = response.headers
    headers["X-Content-Type-Options"] = "nosniff"
    headers["X-Frame-Options"] = "DENY"
    headers["Referrer-Policy"] = "no-referrer"
    headers["Permissions-Policy"] = "camera=(), geolocation=(self), microphone=(self)"
    if request.url.path.startswith(("/api/", "/mcp")):
        headers["Cache-Control"] = "no-store"
    if request.url.path not in {"/docs", "/redoc", "/docs/oauth2-redirect"}:
        headers["Content-Security-Policy"] = (
            "default-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; "
            "form-action 'self'; script-src 'self'; style-src 'self' 'sha256-03H/EKQ3LJuQsQVJzaVxXiTovqZXv4fPdrGh2+TOZOc='; connect-src 'self'"
        )
    return response


@app.exception_handler(RequestValidationError)
async def validation_error(request, exc):
    # Do not echo passwords, bearer credentials or invite headers in validation responses.
    return JSONResponse({"detail": "Check the submitted fields and try again."}, status_code=422)


class Profile(BaseModel):
    diet: Literal["veg", "jain", "eggetarian", "nonveg"]
    allergens: list[str] = Field(max_length=100)
    city: str = Field(min_length=1, max_length=120)
    budget: int = Field(ge=0)
    address: str = Field(default="", max_length=400)
    latitude: float | None = Field(default=None, ge=-90, le=90)
    longitude: float | None = Field(default=None, ge=-180, le=180)

    @model_validator(mode="after")
    def validate_position(self):
        if (self.latitude is None) != (self.longitude is None):
            raise ValueError("Both coordinates are required")
        if self.latitude is not None:
            city, distance = commerce.nearest_city(self.latitude, self.longitude)
            if distance > 60 or commerce.city_key(self.city) != commerce.city_key(city):
                raise ValueError("Position outside selected delivery city")
        return self


class Login(BaseModel):
    email: str = Field(min_length=3, max_length=254, pattern=r"^[^\s@]+@[^\s@]+\.[^\s@]+$")
    password: str = Field(min_length=8, max_length=256)


class Signup(Login):
    profile: Profile


class GuestAddition(BaseModel):
    dish_id: str = Field(min_length=1, max_length=200)
    quantity: int = Field(default=1, strict=True, ge=1, le=10)


class LocationUpdate(BaseModel):
    city: str | None = Field(default=None, min_length=1, max_length=120)
    address: str | None = Field(default=None, max_length=400)
    latitude: float | None = Field(default=None, ge=-90, le=90)
    longitude: float | None = Field(default=None, ge=-180, le=180)

    @model_validator(mode="after")
    def check_location_fields(self):
        if (self.latitude is None) != (self.longitude is None):
            raise ValueError("Provide both latitude and longitude together")
        if self.city is None and self.address is None and self.latitude is None:
            raise ValueError("Provide a city, address, or coordinates")
        if self.city is not None and not self.city.strip():
            raise ValueError("City cannot be blank")
        return self


def fingerprint(token):
    return hashlib.sha256(token.encode()).hexdigest()


def password_hash(password, salt):
    return hashlib.scrypt(password.encode(), salt=salt, n=2**15, r=8, p=1,
                          maxmem=64*1024*1024, dklen=32)


def create_user(profile, **account):
    token = secrets.token_urlsafe(32)
    db.users.insert_one({"token_hash": fingerprint(token), "token_expires": time.time() + SESSION_SECONDS,
                         "profile": profile.model_dump(exclude_none=True), **account})
    return token


@app.post("/api/eval/token")
def eval_token(profile: Profile):
    return {"token": create_user(profile)}


@app.post("/api/signup", status_code=201)
def signup(data: Signup):
    salt = secrets.token_bytes(16)
    digest = password_hash(data.password, salt)
    try:
        token = create_user(data.profile, email=data.email.strip().casefold(), salt=salt, password_hash=digest)
    except DuplicateKeyError as error:
        raise HTTPException(409, "Email already registered") from error
    return {"token": token}


@app.post("/api/login")
def login(data: Login):
    row = db.users.find_one({"email": data.email.strip().casefold()}, {"salt": 1, "password_hash": 1})
    digest = password_hash(data.password, row["salt"] if row else bytes(16))
    if not row or not hmac.compare_digest(digest, row["password_hash"]):
        raise HTTPException(401, "Invalid email or password")
    token = secrets.token_urlsafe(32)
    db.users.update_one({"_id": row["_id"]}, {"$set": {"token_hash": fingerprint(token),
                                                         "token_expires": time.time() + SESSION_SECONDS},
                                         "$unset": {"preview": ""}})
    return {"token": token}


GOOGLE_COOKIE = "twiggy_google_flow"
GOOGLE_TICKET = "twiggy_google_ticket"
GOOGLE_PATH = "/api/auth/google"
GOOGLE_TTL = 600


def google_config():
    client_id = os.getenv("GOOGLE_OAUTH_CLIENT_ID")
    secret = os.getenv("GOOGLE_OAUTH_CLIENT_SECRET")
    origin = os.getenv("GOOGLE_OAUTH_ORIGIN")
    if not origin and os.getenv("RENDER_EXTERNAL_HOSTNAME"):
        origin = "https://" + os.environ["RENDER_EXTERNAL_HOSTNAME"]
    if not (client_id and secret and origin):
        return None
    url = urlsplit(origin)
    if url.scheme != "https" or not url.hostname or url.username or url.query or url.fragment or url.path not in ("", "/"):
        return None
    return client_id, secret, origin.rstrip("/") + GOOGLE_PATH + "/callback"


def google_cookie(response, name, value):
    response.set_cookie(name, value, max_age=GOOGLE_TTL, httponly=True, secure=True, samesite="lax",
                        path=GOOGLE_PATH)


@app.get(GOOGLE_PATH + "/available")
def google_available():
    return {"enabled": google_config() is not None}


@app.get(GOOGLE_PATH + "/start")
def google_start():
    config = google_config()
    if not config:
        raise HTTPException(404, "Google sign-in is unavailable")
    client_id, _, redirect = config
    state, verifier, nonce = (secrets.token_urlsafe(32) for _ in range(3))
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    query = urlencode({"client_id": client_id, "redirect_uri": redirect, "response_type": "code",
                       "scope": "openid email", "state": state, "nonce": nonce,
                       "code_challenge_method": "S256", "code_challenge": challenge})
    response = RedirectResponse("https://accounts.google.com/o/oauth2/v2/auth?" + query, status_code=303)
    google_cookie(response, GOOGLE_COOKIE, ".".join((state, verifier, nonce)))
    response.delete_cookie(GOOGLE_TICKET, path=GOOGLE_PATH)
    return response


@app.get(GOOGLE_PATH + "/callback")
def google_callback(request: Request, code: str = "", state: str = ""):
    response = RedirectResponse("/?google=error", status_code=303)
    response.delete_cookie(GOOGLE_COOKIE, path=GOOGLE_PATH)
    flow = request.cookies.get(GOOGLE_COOKIE, "").split(".")
    config = google_config()
    if not config or len(flow) != 3 or not code or not hmac.compare_digest(flow[0].encode(), state.encode()):
        return response
    client_id, secret, redirect = config
    try:
        exchange = httpx.post("https://oauth2.googleapis.com/token", timeout=10,
                              data={"code": code, "client_id": client_id, "client_secret": secret,
                                    "redirect_uri": redirect, "grant_type": "authorization_code",
                                    "code_verifier": flow[1]})
        exchange.raise_for_status()
        payload = id_token.verify_oauth2_token(exchange.json()["id_token"], GoogleRequest(), client_id)
        if payload.get("nonce") != flow[2] or payload.get("email_verified") is not True:
            return response
        subject, email = payload["sub"], payload["email"]
        if not isinstance(subject, str) or not subject or not isinstance(email, str) or not email:
            return response
    except (httpx.HTTPError, google_errors.GoogleAuthError, ValueError, KeyError):
        return response
    ticket = secrets.token_urlsafe(32)
    db.google_tickets.insert_one({"_id": fingerprint(ticket), "subject": subject, "email": email,
                                  "expires": datetime.now(timezone.utc) + timedelta(seconds=GOOGLE_TTL)})
    response.headers["location"] = "/?google=continue"
    google_cookie(response, GOOGLE_TICKET, ticket)
    return response


@app.post(GOOGLE_PATH + "/finish")
def google_finish(request: Request, response: Response, profile: Profile | None = None):
    if not google_config():
        raise HTTPException(404, "Google sign-in is unavailable")
    if request.headers.get("content-type", "").split(";", 1)[0] != "application/json":
        raise HTTPException(415, "Send JSON to finish Google sign-in")
    ticket = request.cookies.get(GOOGLE_TICKET)
    if not ticket:
        raise HTTPException(401, "Start Google sign-in again")
    match = {"_id": fingerprint(ticket), "expires": {"$gt": datetime.now(timezone.utc)}}
    identity = db.google_tickets.find_one(match)
    if identity is None:
        raise HTTPException(401, "Google sign-in expired. Start again.")
    owner = {"google_subject": identity["subject"]}
    account = db.users.find_one(owner, {"_id": 1})
    if account is None and profile is None:
        return {"needs_profile": True}
    if db.google_tickets.find_one_and_delete(match) is None:
        raise HTTPException(401, "Google sign-in expired. Start again.")
    response.delete_cookie(GOOGLE_TICKET, path=GOOGLE_PATH)
    if account is None:
        try:
            return {"token": create_user(profile, google_subject=identity["subject"], google_email=identity["email"])}
        except DuplicateKeyError:
            # A concurrent sign-in may have completed this Google account's onboarding.
            if db.users.find_one(owner, {"_id": 1}) is None:
                raise
    token = secrets.token_urlsafe(32)
    db.users.update_one(owner, {"$set": {"token_hash": fingerprint(token),
                                        "token_expires": time.time() + SESSION_SECONDS},
                                "$unset": {"preview": ""}})
    return {"token": token}


def authenticate(token):
    row = db.users.find_one({"token_hash": fingerprint(token), "token_expires": {"$gt": time.time()}},
                            {"_id": 1})
    return row["_id"] if row else None


def user(request: Request, auth: HTTPAuthorizationCredentials = Depends(bearer)):
    uid = authenticate(auth.credentials)
    if uid is None:
        raise HTTPException(401, "Invalid bearer token")
    request.state.user_id = uid
    return uid


@app.post("/api/logout", status_code=204)
async def logout(uid=Depends(user), auth: HTTPAuthorizationCredentials = Depends(bearer)):
    # Match the current token too, so delayed logout cannot revoke a newer login.
    await run_in_threadpool(
        db.users.update_one, {"_id": uid, "token_hash": fingerprint(auth.credentials)},
        {"$set": {"token_expires": 0, "token_hash": fingerprint(secrets.token_urlsafe(32))},
         "$unset": {"preview": "", "share": ""}},
    )
    genie.conversations.pop(hashlib.sha256(auth.credentials.encode()).digest(), None)


def read_profile(uid):
    row = db.users.find_one({"_id": uid}, {"profile": 1})
    if row is None:
        raise ValueError("User unavailable")
    return row["profile"]


@app.get("/api/profile")
def profile(uid=Depends(user)):
    return read_profile(uid)


@app.get("/api/cities")
def cities():
    return {"cities": commerce.available_cities(db)}


@app.patch("/api/profile")
def update_profile_location(
    data: LocationUpdate, response: Response, uid=Depends(user), auth: HTTPAuthorizationCredentials = Depends(bearer)
):
    current = dict(read_profile(uid))
    old_city = current["city"]
    snapped_to_centre = False
    if data.latitude is not None and data.longitude is not None:
        detected, distance_km = commerce.nearest_city(data.latitude, data.longitude)
        new_city = data.city.strip() if data.city is not None else detected
        if distance_km <= 60 and commerce.city_key(new_city) == commerce.city_key(detected):
            current["latitude"] = data.latitude
            current["longitude"] = data.longitude
        else:
            current.pop("latitude", None)
            current.pop("longitude", None)
            snapped_to_centre = data.city is None
    elif data.city is not None:
        new_city = data.city.strip()
        if commerce.city_key(new_city) != commerce.city_key(old_city):
            current.pop("latitude", None)
            current.pop("longitude", None)
    else:
        new_city = old_city

    canonical = commerce.CITY_NAMES.get(commerce.city_key(new_city))
    current["city"] = canonical or new_city
    if data.address is not None:
        current["address"] = data.address.strip()

    city_changed = commerce.city_key(old_city) != commerce.city_key(current["city"])
    unset_fields = {"preview": ""}
    if city_changed:
        unset_fields.update({"cart": "", "share": ""})
    db.users.update_one({"_id": uid}, {"$set": {"profile": current}, "$unset": unset_fields})
    if city_changed:
        genie.conversations.pop(hashlib.sha256(auth.credentials.encode()).digest(), None)
    response.headers["Cache-Control"] = "no-store"
    return {
        "profile": current,
        "city_changed": city_changed,
        "cart_cleared": city_changed,
        "snapped_to_centre": snapped_to_centre,
    }


def execute(uid, name, args):
    return commerce.run(db, uid, name, args)


def find_usual(uid):
    return commerce.usual_dish(db, uid, read_profile(uid))


def find_recent_orders(uid):
    return commerce.recent_orders(db, uid)


@app.get("/api/genie/usual")
def usual_dish(response: Response, uid=Depends(user)):
    response.headers["Cache-Control"] = "no-store"
    return {"usual": find_usual(uid)}


@app.post("/api/group/invite", status_code=201)
def create_invite(response: Response, uid=Depends(user)):
    invite = secrets.token_urlsafe(32)
    expires = int(time.time()) + 7200
    db.users.update_one({"_id": uid}, {"$set": {"share": {"token_hash": fingerprint(invite), "expires": expires}}})
    response.headers["Cache-Control"] = "no-store"
    return {"invite": invite, "expires_at": expires}


@app.delete("/api/group/invite", status_code=204)
def revoke_invite(uid=Depends(user)):
    db.users.update_one({"_id": uid}, {"$unset": {"share": ""}})


def use_invite(invite, response, data=None):
    try:
        result = commerce.shared_cart(db, fingerprint(invite), data.model_dump() if data else None)
    except ValueError as error:
        raise HTTPException(400, str(error)) from error
    if result is None:
        raise HTTPException(404, "This shared cart link has expired or was closed.")
    response.headers["Cache-Control"] = "no-store"
    return result


@app.get("/api/group/cart")
def view_group_cart(response: Response, invite: str = Header(alias="X-Twiggy-Invite", min_length=43, max_length=43)):
    return use_invite(invite, response)


@app.post("/api/group/cart")
def add_group_item(
    data: GuestAddition, response: Response, invite: str = Header(alias="X-Twiggy-Invite", min_length=43, max_length=43)
):
    return use_invite(invite, response, data)


@app.get("/api/orders/{order_id}/events")
async def order_events(
    request: Request, order_id: str, uid=Depends(user),
    auth: HTTPAuthorizationCredentials = Depends(bearer),
):
    # Check ownership before sending HTTP 200 or opening a subscription.
    def read_status():
        return execute(uid, "track_order", {"order_id": order_id})["status"]

    try:
        status = await run_in_threadpool(read_status)
    except ValueError as error:
        raise HTTPException(404, "Order not found") from error

    async def events():
        previous = None
        current = status
        for tick in range(101):
            if current != previous:
                payload = json.dumps({"order_id": order_id, "status": current})
                yield f"event: order\ndata: {payload}\n\n"
                previous = current
            elif tick % 5 == 0:
                yield ": keep-alive\n\n"
            if current in {"DELIVERED", "CANCELLED"} or await request.is_disconnected():
                return
            await asyncio.sleep(3)
            if await run_in_threadpool(authenticate, auth.credentials) != uid:
                return
            current = await run_in_threadpool(read_status)

    return StreamingResponse(events(), media_type="text/event-stream", headers={
        "Cache-Control": "no-store", "X-Accel-Buffering": "no",
    })


@app.post("/api/commerce/{action}")
def commerce_action(action: str, args: dict, uid=Depends(user)):
    try:
        mcp_server.validate_rest_args(action, args)
        return execute(uid, action, args)
    except (ValueError, KeyError) as exc:
        raise HTTPException(400, str(exc))


app.include_router(genie.router, dependencies=[Depends(user)])
app.state.find_usual = find_usual
app.state.find_recent_orders = find_recent_orders
app.state.read_profile = read_profile
mcp_server.install(app, authenticate, execute)


@app.get("/healthz", include_in_schema=False)
async def health():
    try:
        await run_in_threadpool(db.command, "ping")
        async with httpx.AsyncClient(timeout=2, trust_env=False) as client:
            url = os.getenv("TWIGGY_MASTRA_URL", "http://127.0.0.1:8100")
            response = await client.get(url.rstrip("/") + "/health")
            response.raise_for_status()
    except Exception:
        raise HTTPException(503, "Service unavailable") from None
    return {"status": "ok"}


@app.get("/", include_in_schema=False)
def genie_home():
    return FileResponse(ROOT / "static" / "index.html", headers={"Cache-Control": "no-cache"})


app.mount("/", StaticFiles(directory=ROOT / "static", html=True), name="genie")
