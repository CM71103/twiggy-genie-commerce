import hashlib
import hmac
import json
import os
import secrets
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Literal

from fastapi import Depends, FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

import commerce
import genie
import mcp_server

ROOT = Path(__file__).resolve().parent
DB_PATH = os.environ.get("TWIGGY_DB", str(ROOT / "twiggy.sqlite3"))
app = FastAPI(title="Twiggy Commerce", lifespan=mcp_server.lifespan)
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


@contextmanager
def database():
    conn = sqlite3.connect(DB_PATH, timeout=15)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    try:
        with conn:
            yield conn
    finally:
        conn.close()


def initialize():
    with database() as db:
        db.execute("""CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY, token_hash TEXT UNIQUE NOT NULL, profile TEXT NOT NULL)""")
        db.execute("""CREATE TABLE IF NOT EXISTS accounts (
            email TEXT PRIMARY KEY, user_id INTEGER UNIQUE REFERENCES users(id),
            salt BLOB NOT NULL, password_hash BLOB NOT NULL)""")
        commerce.init(db)


def fingerprint(token):
    return hashlib.sha256(token.encode()).hexdigest()


def password_hash(password, salt):
    return hashlib.scrypt(password.encode(), salt=salt, n=2**15, r=8, p=1,
                          maxmem=64*1024*1024, dklen=32)


def create_user(db, profile):
    token = secrets.token_urlsafe(32)
    cursor = db.execute("INSERT INTO users(token_hash,profile) VALUES (?,?)",
                        (fingerprint(token), profile.model_dump_json()))
    return cursor.lastrowid, token


@app.post("/api/eval/token")
def eval_token(profile: Profile):
    with database() as db:
        _, token = create_user(db, profile)
    return {"token": token}


@app.post("/api/signup", status_code=201)
def signup(data: Signup):
    salt = secrets.token_bytes(16)
    digest = password_hash(data.password, salt)
    try:
        with database() as db:
            uid, token = create_user(db, data.profile)
            db.execute("INSERT INTO accounts VALUES (?,?,?,?)",
                       (data.email.strip().casefold(), uid, salt, digest))
    except sqlite3.IntegrityError:
        raise HTTPException(409, "Email already registered")
    return {"token": token}


@app.post("/api/login")
def login(data: Login):
    with database() as db:
        row = db.execute("SELECT * FROM accounts WHERE email=?",
                         (data.email.strip().casefold(),)).fetchone()
        digest = password_hash(data.password, row["salt"] if row else bytes(16))
        if not row or not hmac.compare_digest(digest, row["password_hash"]):
            raise HTTPException(401, "Invalid email or password")
        token = secrets.token_urlsafe(32)
        db.execute("UPDATE users SET token_hash=? WHERE id=?", (fingerprint(token), row["user_id"]))
    return {"token": token}


def authenticate(token):
    with database() as db:
        row = db.execute("SELECT id FROM users WHERE token_hash=?", (fingerprint(token),)).fetchone()
        return row["id"] if row else None


def user(auth: HTTPAuthorizationCredentials = Depends(bearer)):
    uid = authenticate(auth.credentials)
    if uid is None:
        raise HTTPException(401, "Invalid bearer token")
    return uid


def read_profile(db, uid):
    return json.loads(db.execute("SELECT profile FROM users WHERE id=?", (uid,)).fetchone()[0])


@app.get("/api/profile")
def profile(uid=Depends(user)):
    with database() as db:
        return read_profile(db, uid)


def execute(uid, name, args):
    with database() as db:
        return commerce.run(db, uid, read_profile(db, uid), name, args)


@app.post("/api/commerce/{action}")
def commerce_action(action: str, args: dict, uid=Depends(user)):
    try:
        mcp_server.validate_rest_args(action, args)
        return execute(uid, action, args)
    except (ValueError, KeyError) as exc:
        raise HTTPException(400, str(exc))


initialize()
app.include_router(genie.router, dependencies=[Depends(user)])
mcp_server.install(app, authenticate, execute)


@app.get("/", include_in_schema=False)
def genie_home():
    return FileResponse(ROOT / "static" / "index.html", headers={"Cache-Control": "no-cache"})


app.mount("/", StaticFiles(directory=ROOT / "static", html=True), name="genie")
