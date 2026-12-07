"""Named-user sessions, role gates, two-person repair approval and hash-chained audit."""

import hashlib
import hmac
import json
import os
import secrets
import time
from urllib.parse import urlsplit

from fastapi import HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from src.config import settings

COOKIE = "maintenance_session"
ROLES = {"viewer", "operator", "engineer", "admin"}


def enabled():
    value = os.getenv("WORKBENCH_AUTH_ENABLED")
    return value == "1" if value is not None else settings.workbench_auth_enabled


def production():
    return os.getenv("WORKBENCH_ENV", settings.workbench_env) == "production"


def password_hash(password, salt=None):
    if len(password) < 12:
        raise ValueError("Password must contain at least 12 characters")
    salt = salt or secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), 600000).hex()
    return "$".join(("pbkdf2_sha256", "600000", salt, digest))


def verify_password(password, encoded):
    try:
        algorithm, rounds, salt, digest = encoded.split("$")
        actual = hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), 600000).hex()
        return (
            algorithm == "pbkdf2_sha256"
            and rounds == "600000"
            and hmac.compare_digest(actual, digest)
        )
    except (ValueError, TypeError):
        return False


def setup(db):
    db.executescript("""
    CREATE TABLE IF NOT EXISTS security_users (
      username TEXT PRIMARY KEY, password_hash TEXT NOT NULL, role TEXT NOT NULL,
      active INTEGER NOT NULL DEFAULT 1);
    CREATE TABLE IF NOT EXISTS security_sessions (
      token_hash TEXT PRIMARY KEY, username TEXT NOT NULL, csrf TEXT NOT NULL,
      expires REAL NOT NULL);
    CREATE TABLE IF NOT EXISTS security_attempts (key TEXT PRIMARY KEY, count INTEGER, until REAL);
    CREATE TABLE IF NOT EXISTS security_approvals (
      id TEXT PRIMARY KEY, path TEXT NOT NULL, revision INTEGER NOT NULL,
      reviewer TEXT NOT NULL, expires REAL NOT NULL, used INTEGER NOT NULL DEFAULT 0);
    CREATE TABLE IF NOT EXISTS security_audit (
      sequence INTEGER PRIMARY KEY AUTOINCREMENT, payload TEXT NOT NULL,
      previous_hash TEXT NOT NULL, hash TEXT NOT NULL);
    """)


def provision(connect, username, password, role):
    if role not in ROLES or not username or len(username) > 80:
        raise ValueError("Invalid username or role")
    db = connect()
    try:
        setup(db)
        with db:
            db.execute(
                "INSERT INTO security_users VALUES (?,?,?,1) "
                "ON CONFLICT(username) DO UPDATE SET password_hash=excluded.password_hash, "
                "role=excluded.role,active=1",
                (username, password_hash(password), role),
            )
            db.execute("DELETE FROM security_sessions WHERE username=?", (username,))
            db.execute("DELETE FROM security_approvals WHERE reviewer=?", (username,))
    finally:
        db.close()


def audit(db, actor, method, path, status):
    db.execute("BEGIN IMMEDIATE")
    previous = db.execute(
        "SELECT hash FROM security_audit ORDER BY sequence DESC LIMIT 1"
    ).fetchone()
    previous = previous[0] if previous else "0" * 64
    payload = json.dumps(
        {"at": time.time(), "actor": actor, "method": method, "path": path, "status": status},
        sort_keys=True,
        separators=(",", ":"),
    )
    digest = hashlib.sha256((previous + payload).encode()).hexdigest()
    db.execute(
        "INSERT INTO security_audit(payload,previous_hash,hash) VALUES (?,?,?)",
        (payload, previous, digest),
    )
    db.commit()


class Login(BaseModel):
    username: str = Field(min_length=1, max_length=80)
    password: str = Field(min_length=1, max_length=256)


class Approval(BaseModel):
    path: str = Field(
        pattern=r"^/api/(plc|agent)/(runs|actions)/[a-zA-Z0-9_-]+/(execute|rollback)$"
    )
    expected_revision: int = Field(ge=1)


def install(app, connect):
    def identity(request, db):
        token = request.cookies.get(COOKIE, "")
        return db.execute(
            "SELECT u.username,u.role,s.csrf FROM security_sessions s "
            "JOIN security_users u ON u.username=s.username "
            "WHERE s.token_hash=? AND s.expires>? AND u.active=1",
            (hashlib.sha256(token.encode()).hexdigest(), time.time()),
        ).fetchone()

    @app.middleware("http")
    async def guard(request: Request, call_next):
        path = request.url.path
        if production() and not enabled():
            return JSONResponse({"detail": "生产模式必须启用身份认证"}, status_code=503)
        protected = path.startswith("/api/") or path in {"/docs", "/openapi.json", "/redoc"}
        if not enabled() and path.startswith("/api/security/") and path != "/api/security/status":
            return JSONResponse({"detail": "当前为本地演示模式"}, status_code=409)
        if not enabled() or not protected or path in {"/api/health", "/api/security/status"}:
            return await call_next(request)
        db = connect()
        actor = "anonymous"
        try:
            setup(db)
            mutating = request.method not in {"GET", "HEAD", "OPTIONS"}
            origin = request.headers.get("origin")
            if mutating and origin and urlsplit(origin).netloc != request.headers.get("host"):
                response = JSONResponse({"detail": "跨站请求被拒绝"}, status_code=403)
            elif path == "/api/security/login":
                try:
                    login_body = await request.json()
                except ValueError:
                    login_body = {}
                response = await call_next(request)
                if response.status_code == 200 and isinstance(login_body, dict):
                    actor = login_body.get("username", "anonymous")
            else:
                user = identity(request, db)
                actor = user["username"] if user else "anonymous"
                error, code = None, 403
                if not user:
                    error, code = "请先登录", 401
                elif mutating and not hmac.compare_digest(
                    request.headers.get("x-csrf-token", ""), user["csrf"]
                ):
                    error = "会话校验失败，请重新登录"
                elif mutating:
                    role = user["role"]
                    repair = path.endswith(("/execute", "/rollback"))
                    if path == "/api/security/logout":
                        pass
                    elif (
                        path.startswith("/api/security/") or path.startswith("/api/plc/") or repair
                    ):
                        if role not in {"engineer", "admin"}:
                            error = "需要工程师权限"
                    elif role not in {"operator", "engineer", "admin"}:
                        error = "只读账号不能修改数据"
                    if repair and not error:
                        try:
                            body = await request.json()
                        except ValueError:
                            body = {}
                        if not isinstance(body, dict):
                            body = {}
                        approval_id = request.headers.get("x-repair-approval", "")
                        approval = db.execute(
                            "SELECT * FROM security_approvals WHERE id=? AND path=? "
                            "AND revision=? AND expires>? AND used=0 AND reviewer<>?",
                            (approval_id, path, body.get("expected_revision"), time.time(), actor),
                        ).fetchone()
                        if not approval:
                            error = "需要另一位工程师对当前修复及版本实名审批"
                        else:
                            with db:
                                updated = db.execute(
                                    "UPDATE security_approvals SET used=1 WHERE id=? AND used=0",
                                    (approval_id,),
                                ).rowcount
                            if updated != 1:
                                error = "审批已使用"
                response = (
                    JSONResponse({"detail": error}, status_code=code)
                    if error
                    else await call_next(request)
                )
            if mutating:
                audit(db, actor, request.method, path, response.status_code)
            response.headers["Cache-Control"] = "no-store"
            response.headers["X-Content-Type-Options"] = "nosniff"
            return response
        finally:
            db.close()

    @app.get("/api/security/status")
    def status():
        return {"enabled": enabled(), "production": production()}

    @app.post("/api/security/login")
    def login(body: Login, request: Request):
        if not enabled():
            raise HTTPException(409, "当前为本地演示模式")
        db = connect()
        try:
            setup(db)
            key = hashlib.sha256((body.username + "|" + request.client.host).encode()).hexdigest()
            attempt = db.execute("SELECT * FROM security_attempts WHERE key=?", (key,)).fetchone()
            if attempt and attempt["until"] > time.time() and attempt["count"] >= 5:
                raise HTTPException(429, "登录失败次数过多，请 15 分钟后重试")
            user = db.execute(
                "SELECT * FROM security_users WHERE username=? AND active=1", (body.username,)
            ).fetchone()
            encoded = user["password_hash"] if user else "pbkdf2_sha256$600000$missing$" + "0" * 64
            valid = verify_password(body.password, encoded)
            if not user or not valid:
                count = attempt["count"] if attempt and attempt["until"] > time.time() else 0
                with db:
                    db.execute(
                        "INSERT OR REPLACE INTO security_attempts VALUES (?,?,?)",
                        (key, count + 1, time.time() + 900),
                    )
                raise HTTPException(401, "账号或密码错误")
            token, csrf = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
            with db:
                db.execute("DELETE FROM security_attempts WHERE key=?", (key,))
                db.execute("DELETE FROM security_sessions WHERE expires<?", (time.time(),))
                db.execute(
                    "INSERT INTO security_sessions VALUES (?,?,?,?)",
                    (
                        hashlib.sha256(token.encode()).hexdigest(),
                        body.username,
                        csrf,
                        time.time() + 28800,
                    ),
                )
            response = JSONResponse({"username": body.username, "role": user["role"], "csrf": csrf})
            response.set_cookie(
                COOKIE, token, httponly=True, secure=production(), samesite="strict", max_age=28800
            )
            return response
        finally:
            db.close()

    @app.get("/api/security/me")
    def me(request: Request):
        db = connect()
        try:
            setup(db)
            user = identity(request, db)
            if not user:
                raise HTTPException(401, "请先登录")
            return dict(user)
        finally:
            db.close()

    @app.post("/api/security/logout")
    def logout(request: Request):
        db = connect()
        try:
            with db:
                db.execute(
                    "DELETE FROM security_sessions WHERE token_hash=?",
                    (hashlib.sha256(request.cookies.get(COOKIE, "").encode()).hexdigest(),),
                )
            response = JSONResponse({"logged_out": True})
            response.delete_cookie(COOKIE)
            return response
        finally:
            db.close()

    @app.post("/api/security/approvals")
    def approve(body: Approval, request: Request):
        db = connect()
        try:
            user = identity(request, db)
            if not user:
                raise HTTPException(401, "请先登录")
            entry = secrets.token_urlsafe(24)
            with db:
                db.execute(
                    "INSERT INTO security_approvals VALUES (?,?,?,?,?,0)",
                    (entry, body.path, body.expected_revision, user["username"], time.time() + 300),
                )
            return {"approval_id": entry, "expires_in": 300, "reviewer": user["username"]}
        finally:
            db.close()

    @app.get("/api/security/audit")
    def audit_log(request: Request):
        db = connect()
        try:
            user = identity(request, db)
            if not user or user["role"] not in {"engineer", "admin"}:
                raise HTTPException(403, "需要工程师权限")
            rows = [dict(r) for r in db.execute("SELECT * FROM security_audit ORDER BY sequence")]
            previous, valid = "0" * 64, True
            for row in rows:
                valid = (
                    valid
                    and row["previous_hash"] == previous
                    and hmac.compare_digest(
                        row["hash"],
                        hashlib.sha256((previous + row["payload"]).encode()).hexdigest(),
                    )
                )
                previous = row["hash"]
            return {
                "valid_chain": valid,
                "head": previous,
                "entries": rows[-500:],
                "total": len(rows),
                "notice": "本地哈希链可检测修改；需外部保存链头检测整库替换",
            }
        finally:
            db.close()
