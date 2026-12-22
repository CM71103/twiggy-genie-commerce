import asyncio
import hashlib
import hmac
import json
import os
import httpx
import secrets
import time
from contextlib import asynccontextmanager
from collections import deque
from pathlib import Path
from typing import Literal

from fastapi import Depends, FastAPI, Header, HTTPException, Request, Response
from fastapi.responses import FileResponse, StreamingResponse, JSONResponse
from fastapi.exceptions import RequestValidationError
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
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
    headers["Permissions-Policy"] = "camera=(), geolocation=(), microphone=(self)"
    if request.url.path.startswith(("/api/", "/mcp")):
        headers["Cache-Control"] = "no-store"
    if request.url.path not in {"/docs", "/redoc", "/docs/oauth2-redirect"}:
        headers["Content-Security-Policy"] = (
            "default-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; "
            "form-action 'self'; script-src 'self'; style-src 'self'; connect-src 'self'"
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


class Login(BaseModel):
    email: str = Field(min_length=3, max_length=254, pattern=r"^[^\s@]+@[^\s@]+\.[^\s@]+$")
    password: str = Field(min_length=8, max_length=256)


class Signup(Login):
    profile: Profile


class GuestAddition(BaseModel):
    dish_id: str = Field(min_length=1, max_length=200)
    quantity: int = Field(default=1, strict=True, ge=1, le=10)


def fingerprint(token):
    return hashlib.sha256(token.encode()).hexdigest()


def password_hash(password, salt):
    return hashlib.scrypt(password.encode(), salt=salt, n=2**15, r=8, p=1,
                          maxmem=64*1024*1024, dklen=32)


def create_user(profile, **account):
    token = secrets.token_urlsafe(32)
    db.users.insert_one({"token_hash": fingerprint(token), "token_expires": time.time() + SESSION_SECONDS,
                         "profile": profile.model_dump(), **account})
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


def execute(uid, name, args):
    return commerce.run(db, uid, read_profile(uid), name, args)


def find_usual(uid):
    return commerce.usual_dish(db, uid, read_profile(uid))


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
