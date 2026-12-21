import hashlib
import hmac
import secrets
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal

from fastapi import Depends, FastAPI, HTTPException
from fastapi.responses import FileResponse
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


def fingerprint(token):
    return hashlib.sha256(token.encode()).hexdigest()


def password_hash(password, salt):
    return hashlib.scrypt(password.encode(), salt=salt, n=2**15, r=8, p=1,
                          maxmem=64*1024*1024, dklen=32)


def create_user(profile, **account):
    token = secrets.token_urlsafe(32)
    db.users.insert_one({"token_hash": fingerprint(token), "profile": profile.model_dump(), **account})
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
    db.users.update_one({"_id": row["_id"]}, {"$set": {"token_hash": fingerprint(token)}})
    return {"token": token}


def authenticate(token):
    row = db.users.find_one({"token_hash": fingerprint(token)}, {"_id": 1})
    return row["_id"] if row else None


def user(auth: HTTPAuthorizationCredentials = Depends(bearer)):
    uid = authenticate(auth.credentials)
    if uid is None:
        raise HTTPException(401, "Invalid bearer token")
    return uid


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


@app.post("/api/commerce/{action}")
def commerce_action(action: str, args: dict, uid=Depends(user)):
    try:
        mcp_server.validate_rest_args(action, args)
        return execute(uid, action, args)
    except (ValueError, KeyError) as exc:
        raise HTTPException(400, str(exc))


app.include_router(genie.router, dependencies=[Depends(user)])
mcp_server.install(app, authenticate, execute)


@app.get("/", include_in_schema=False)
def genie_home():
    return FileResponse(ROOT / "static" / "index.html", headers={"Cache-Control": "no-cache"})


app.mount("/", StaticFiles(directory=ROOT / "static", html=True), name="genie")
