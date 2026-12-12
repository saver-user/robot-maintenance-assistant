"""Named-user sessions, role gates, two-person repair approval and hash-chained audit."""

import hashlib
import hmac
import json
import os
import secrets
import time
from typing import Literal
from urllib.parse import urlsplit

from fastapi import HTTPException, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from src.config import settings

COOKIE = "maintenance_session"
ROLES = {"viewer", "operator", "engineer", "admin"}
REPAIR_PATH_PATTERN = r"^/api/(plc|agent)/(runs|actions)/[a-zA-Z0-9_-]+/(execute|rollback)$"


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
    CREATE TABLE IF NOT EXISTS security_approval_requests (
      id TEXT PRIMARY KEY, path TEXT NOT NULL, expected_revision INTEGER NOT NULL,
      order_id TEXT NOT NULL DEFAULT '', action_type TEXT NOT NULL DEFAULT 'execute',
      summary TEXT NOT NULL DEFAULT '', diff_payload TEXT NOT NULL DEFAULT '{}',
      requester TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'pending',
      reviewer TEXT NOT NULL DEFAULT '', review_note TEXT NOT NULL DEFAULT '',
      approval_id TEXT NOT NULL DEFAULT '', expires REAL NOT NULL,
      created_at REAL NOT NULL, reviewed_at REAL);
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
            db.execute(
                "UPDATE security_approval_requests SET status='revoked' "
                "WHERE reviewer=? AND status='approved'",
                (username,),
            )
    finally:
        db.close()


def _audit_action_label(method: str, path: str) -> str:
    if path == "/api/security/login":
        return "实名登录"
    if path == "/api/security/logout":
        return "退出登录"
    if path.startswith("/api/security/approval-requests") and path.endswith("/decide"):
        return "双人审批决议"
    if path == "/api/security/approval-requests":
        return "发起双人修复审批"
    if path == "/api/security/approvals":
        return "签发修复审批码"
    if path.startswith("/api/security/users"):
        return "管理员账号治理"
    if path.endswith("/execute"):
        return "执行仿真修复"
    if path.endswith("/rollback"):
        return "执行配置回滚"
    if path.endswith("/safety-checks"):
        return "提交 LOTO 安全前检"
    if path.endswith("/close"):
        return "试机验证与工单闭环"
    if path.endswith("/reopen"):
        return "工单复发重开"
    if path.endswith("/handoff"):
        return "工单跨班次交接"
    if path.startswith("/api/devices"):
        return "设备档案变更"
    if path.startswith("/api/vision/dataset/export"):
        return "导出工业 YOLO 训练集"
    if path.startswith("/api/parts") and path.endswith("/restock"):
        return "备件入库补货"
    if path.startswith("/api/parts"):
        return "备件台账维护"
    if path.endswith("/parts"):
        return "工单领用备件"
    if path.startswith("/api/pm/plans") and path.endswith("/execute"):
        return "执行 TPM 点检保养"
    if path.startswith("/api/pm/plans"):
        return "维护 TPM 保养计划"
    if path == "/api/knowledge/upload":
        return "上传企业知识文档"
    if path.startswith("/api/knowledge/cases/") and path.endswith("/publish"):
        return "审核发布经验案例"
    if path.startswith("/api/knowledge/cases/") and path.endswith("/withdraw"):
        return "撤回经验案例"
    if path == "/api/knowledge/cases":
        return "起草经验案例"
    if path == "/api/face-auth/verify":
        return "人脸识别权限核验"
    if path.startswith("/api/face-auth/profiles"):
        return "维护授权人脸档案"
    if path == "/api/face-auth/config":
        return "变更人脸权限门禁策略"
    if path == "/api/face-auth/lock":
        return "锁定人脸操作权限"
    return f"{method} {path}"


def audit(db, actor, method, path, status):
    db.execute("BEGIN IMMEDIATE")
    previous = db.execute(
        "SELECT hash FROM security_audit ORDER BY sequence DESC LIMIT 1"
    ).fetchone()
    previous = previous[0] if previous else "0" * 64
    payload = json.dumps(
        {
            "at": time.time(),
            "actor": actor,
            "method": method,
            "path": path,
            "status": status,
            "action": _audit_action_label(method, path),
        },
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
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
    path: str = Field(pattern=REPAIR_PATH_PATTERN)
    expected_revision: int = Field(ge=1)


class ApprovalRequestCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    path: str = Field(pattern=REPAIR_PATH_PATTERN)
    expected_revision: int = Field(ge=1)
    order_id: str = Field(default="", max_length=80)
    action_type: Literal["execute", "rollback"] = "execute"
    summary: str = Field(min_length=2, max_length=500)
    diff_payload: dict = Field(default_factory=dict)


class ApprovalDecision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    decision: Literal["approve", "reject"]
    review_note: str = Field(default="", max_length=500)


class AdminUserCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    username: str = Field(pattern=r"^[a-zA-Z0-9_.-]{2,80}$")
    password: str = Field(min_length=12, max_length=256)
    role: Literal["viewer", "operator", "engineer", "admin"]


class AdminUserUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    role: Literal["viewer", "operator", "engineer", "admin"] | None = None
    active: bool | None = None
    password: str | None = Field(default=None, min_length=12, max_length=256)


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
                    repair = path.startswith(("/api/plc/", "/api/agent/")) and path.endswith(
                        ("/execute", "/rollback")
                    )
                    if path == "/api/security/logout":
                        pass
                    elif path.startswith("/api/security/users"):
                        if role != "admin":
                            error = "需要系统管理员权限"
                    elif (
                        path.startswith("/api/security/")
                        or path.startswith("/api/plc/")
                        or path.startswith("/api/devices")
                        or path.startswith("/api/vision/dataset/")
                        or path.startswith("/api/parts")
                        or (path.startswith("/api/pm/plans") and not path.endswith("/execute"))
                        or path == "/api/knowledge/upload"
                        or (
                            path.startswith("/api/knowledge/cases/")
                            and path.endswith(("/publish", "/withdraw"))
                        )
                        or repair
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
                                if updated == 1:
                                    db.execute(
                                        "UPDATE security_approval_requests SET status='executed' "
                                        "WHERE approval_id=?",
                                        (approval_id,),
                                    )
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

    @app.get("/api/security/approval-requests")
    def list_approval_requests(request: Request):
        db = connect()
        try:
            setup(db)
            user = identity(request, db)
            if not user or user["role"] not in {"engineer", "admin"}:
                raise HTTPException(403, "需要工程师权限")
            now_ts = time.time()
            with db:
                db.execute(
                    "UPDATE security_approval_requests SET status='expired' "
                    "WHERE status IN ('pending','approved') AND expires<=?",
                    (now_ts,),
                )
            rows = db.execute(
                "SELECT r.*, a.used AS approval_used, a.expires AS approval_expires "
                "FROM security_approval_requests r "
                "LEFT JOIN security_approvals a ON a.id = r.approval_id "
                "ORDER BY r.created_at DESC LIMIT 100"
            ).fetchall()
            items = []
            pending_for_me = 0
            me_name = user["username"]
            for row in rows:
                status_val = row["status"]
                if status_val == "approved" and (
                    row["approval_used"] == 1
                    or (row["approval_expires"] is not None and row["approval_expires"] <= now_ts)
                ):
                    status_val = "executed" if row["approval_used"] == 1 else "expired"
                can_review = status_val == "pending" and row["requester"] != me_name
                if can_review:
                    pending_for_me += 1
                can_execute = (
                    status_val == "approved"
                    and row["requester"] == me_name
                    and row["approval_used"] == 0
                    and (row["approval_expires"] or 0) > now_ts
                )
                items.append(
                    {
                        "id": row["id"],
                        "path": row["path"],
                        "expected_revision": row["expected_revision"],
                        "order_id": row["order_id"],
                        "action_type": row["action_type"],
                        "summary": row["summary"],
                        "diff_payload": json.loads(row["diff_payload"] or "{}"),
                        "requester": row["requester"],
                        "status": status_val,
                        "reviewer": row["reviewer"],
                        "review_note": row["review_note"],
                        "approval_id": row["approval_id"]
                        if me_name in {row["requester"], row["reviewer"]}
                        else "",
                        "expires": row["expires"],
                        "created_at": row["created_at"],
                        "reviewed_at": row["reviewed_at"],
                        "can_review": can_review,
                        "can_execute": can_execute,
                    }
                )
            return {"requests": items, "pending_for_me": pending_for_me}
        finally:
            db.close()

    @app.post("/api/security/approval-requests", status_code=201)
    def create_approval_request(body: ApprovalRequestCreate, request: Request):
        db = connect()
        try:
            setup(db)
            user = identity(request, db)
            if not user or user["role"] not in {"engineer", "admin"}:
                raise HTTPException(403, "需要工程师权限")
            now_ts = time.time()
            existing = db.execute(
                "SELECT * FROM security_approval_requests "
                "WHERE path=? AND expected_revision=? AND requester=? "
                "AND status='pending' AND expires>?",
                (body.path, body.expected_revision, user["username"], now_ts),
            ).fetchone()
            if existing:
                return {
                    "id": existing["id"],
                    "status": existing["status"],
                    "requester": existing["requester"],
                    "already_pending": True,
                }
            req_id = secrets.token_urlsafe(12)
            with db:
                db.execute(
                    """INSERT INTO security_approval_requests
                    (id, path, expected_revision, order_id, action_type, summary, diff_payload,
                     requester, status, expires, created_at)
                    VALUES (?,?,?,?,?,?,?,?,'pending',?,?)""",
                    (
                        req_id,
                        body.path,
                        body.expected_revision,
                        body.order_id.strip(),
                        body.action_type,
                        body.summary.strip(),
                        json.dumps(body.diff_payload, ensure_ascii=False),
                        user["username"],
                        now_ts + 600,
                        now_ts,
                    ),
                )
            return {
                "id": req_id,
                "status": "pending",
                "requester": user["username"],
                "expires_in": 600,
                "already_pending": False,
            }
        finally:
            db.close()

    @app.post("/api/security/approval-requests/{req_id}/decide")
    def decide_approval_request(req_id: str, body: ApprovalDecision, request: Request):
        db = connect()
        try:
            setup(db)
            user = identity(request, db)
            if not user or user["role"] not in {"engineer", "admin"}:
                raise HTTPException(403, "需要工程师权限")
            now_ts = time.time()
            with db:
                db.execute("BEGIN IMMEDIATE")
                row = db.execute(
                    "SELECT * FROM security_approval_requests WHERE id=?", (req_id,)
                ).fetchone()
                if not row:
                    raise HTTPException(404, "审批申请不存在")
                if row["requester"] == user["username"]:
                    raise HTTPException(403, "双人复核规则：不能审批自己发起的修复申请")
                if row["status"] != "pending":
                    raise HTTPException(409, "该审批申请已处理或已失效")
                if row["expires"] <= now_ts:
                    db.execute(
                        "UPDATE security_approval_requests SET status='expired' WHERE id=?",
                        (req_id,),
                    )
                    raise HTTPException(409, "审批申请已超过 10 分钟有效期，请重新发起")
                if body.decision == "reject":
                    db.execute(
                        "UPDATE security_approval_requests "
                        "SET status='rejected', reviewer=?, review_note=?, "
                        "reviewed_at=? WHERE id=?",
                        (user["username"], body.review_note.strip(), now_ts, req_id),
                    )
                    return {
                        "id": req_id,
                        "status": "rejected",
                        "reviewer": user["username"],
                    }
                approval_id = secrets.token_urlsafe(24)
                approval_expires = now_ts + 300
                db.execute(
                    "INSERT INTO security_approvals VALUES (?,?,?,?,?,0)",
                    (
                        approval_id,
                        row["path"],
                        row["expected_revision"],
                        user["username"],
                        approval_expires,
                    ),
                )
                db.execute(
                    "UPDATE security_approval_requests "
                    "SET status='approved', reviewer=?, review_note=?, approval_id=?, "
                    "expires=?, reviewed_at=? WHERE id=?",
                    (
                        user["username"],
                        body.review_note.strip(),
                        approval_id,
                        approval_expires,
                        now_ts,
                        req_id,
                    ),
                )
                return {
                    "id": req_id,
                    "status": "approved",
                    "reviewer": user["username"],
                    "approval_id": approval_id,
                    "expires_in": 300,
                }
        finally:
            db.close()

    @app.get("/api/security/users")
    def list_users(request: Request):
        db = connect()
        try:
            setup(db)
            user = identity(request, db)
            if not user or user["role"] != "admin":
                raise HTTPException(403, "需要系统管理员权限")
            now_ts = time.time()
            sessions = {
                r["username"]: r["cnt"]
                for r in db.execute(
                    "SELECT username, COUNT(*) AS cnt FROM security_sessions "
                    "WHERE expires>? GROUP BY username",
                    (now_ts,),
                ).fetchall()
            }
            rows = db.execute(
                "SELECT username, role, active FROM security_users ORDER BY username"
            ).fetchall()
            return {
                "users": [
                    {
                        "username": r["username"],
                        "role": r["role"],
                        "active": bool(r["active"]),
                        "active_sessions": sessions.get(r["username"], 0),
                    }
                    for r in rows
                ]
            }
        finally:
            db.close()

    @app.post("/api/security/users", status_code=201)
    def create_user(body: AdminUserCreate, request: Request):
        db = connect()
        try:
            setup(db)
            user = identity(request, db)
            if not user or user["role"] != "admin":
                raise HTTPException(403, "需要系统管理员权限")
            if db.execute(
                "SELECT 1 FROM security_users WHERE username=?", (body.username,)
            ).fetchone():
                raise HTTPException(409, f"账号 {body.username} 已存在")
            with db:
                db.execute(
                    "INSERT INTO security_users VALUES (?,?,?,1)",
                    (body.username, password_hash(body.password), body.role),
                )
            return {"username": body.username, "role": body.role, "active": True}
        finally:
            db.close()

    @app.patch("/api/security/users/{username}")
    def update_user(username: str, body: AdminUserUpdate, request: Request):
        db = connect()
        try:
            setup(db)
            actor = identity(request, db)
            if not actor or actor["role"] != "admin":
                raise HTTPException(403, "需要系统管理员权限")
            target = db.execute(
                "SELECT username, role, active FROM security_users WHERE username=?",
                (username,),
            ).fetchone()
            if not target:
                raise HTTPException(404, "账号不存在")
            next_role = body.role if body.role is not None else target["role"]
            next_active = body.active if body.active is not None else bool(target["active"])
            if username == actor["username"] and (not next_active or next_role != "admin"):
                raise HTTPException(409, "不能停用当前登录的管理员或降低自身管理员角色")
            if target["role"] == "admin" and target["active"] == 1 and (
                next_role != "admin" or not next_active
            ):
                active_admins = db.execute(
                    "SELECT COUNT(*) FROM security_users WHERE role='admin' AND active=1"
                ).fetchone()[0]
                if active_admins <= 1:
                    raise HTTPException(409, "系统至少需保留一位活跃管理员账号")
            with db:
                if body.password is not None:
                    db.execute(
                        "UPDATE security_users SET password_hash=?, role=?, active=? "
                        "WHERE username=?",
                        (password_hash(body.password), next_role, int(next_active), username),
                    )
                else:
                    db.execute(
                        "UPDATE security_users SET role=?, active=? WHERE username=?",
                        (next_role, int(next_active), username),
                    )
                db.execute("DELETE FROM security_sessions WHERE username=?", (username,))
                db.execute("DELETE FROM security_approvals WHERE reviewer=?", (username,))
                db.execute(
                    "UPDATE security_approval_requests SET status='revoked' "
                    "WHERE reviewer=? AND status='approved'",
                    (username,),
                )
            return {"username": username, "role": next_role, "active": next_active}
        finally:
            db.close()

    @app.get("/api/security/audit")
    def audit_log(
        request: Request,
        actor: str | None = Query(default=None),
        q: str | None = Query(default=None),
    ):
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
            filtered = rows
            if actor or q:
                actor_l = (actor or "").strip().lower()
                q_l = (q or "").strip().lower()
                filtered = []
                for row in rows:
                    text = row["payload"].lower()
                    if actor_l and f'"actor":"{actor_l}' not in text:
                        continue
                    if q_l and q_l not in text:
                        continue
                    filtered.append(row)
            return {
                "valid_chain": valid,
                "head": previous,
                "entries": filtered[-500:],
                "total": len(rows),
                "filtered_total": len(filtered),
                "notice": "本地哈希链可检测修改；需外部保存链头检测整库替换",
            }
        finally:
            db.close()
