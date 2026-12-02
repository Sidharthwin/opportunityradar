"""Browser session boundary and server-side n8n proxy. No infrastructure secret reaches JS."""
import hashlib
import hmac
import os
import secrets
import time
import io
import zipfile
from pathlib import Path
from urllib.parse import unquote
from uuid import uuid4

import httpx
from fastapi import Depends, HTTPException, Request, Response
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .models import Command
from .engine import iso
from .users import Users

COOKIE = "radar_session"
USER_COOKIE = "radar_workspace"
SESSION_SECONDS = 12 * 3600


class Login(BaseModel):
    password: str = Field(min_length=1, max_length=200)


class NewUser(BaseModel):
    profile: dict
    is_test: bool = False


class SelectUser(BaseModel):
    user_id: str


def workspace_id(request):
    value = request.cookies.get(USER_COOKIE, "")
    if not value:
        return "default"
    try:
        uid, sig = value.split(".", 1)
    except ValueError:
        raise HTTPException(401, "Invalid workspace selection")
    expected = hmac.new(signing_key(), ("workspace:" + uid).encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(sig, expected):
        raise HTTPException(401, "Invalid workspace selection")
    return uid


def set_workspace(response, request, uid):
    signature = hmac.new(signing_key(), ("workspace:" + uid).encode(), hashlib.sha256).hexdigest()
    response.set_cookie(USER_COOKIE, uid + "." + signature, httponly=True, samesite="strict", secure=request.url.scheme == "https", max_age=SESSION_SECONDS, path="/")


def signing_key():
    secret = os.environ.get("RADAR_UI_PASSWORD", "")
    api = os.environ.get("RADAR_API_KEY", "")
    if not secret or not api:
        raise HTTPException(503, "Browser access is not configured. Run scripts/setup.py and restart the backend.")
    return hashlib.sha256((api + ":session:" + secret).encode()).digest()


def create_session():
    payload = f"{int(time.time()) + SESSION_SECONDS}.{secrets.token_hex(16)}"
    return payload + "." + hmac.new(signing_key(), payload.encode(), hashlib.sha256).hexdigest()


def session(request: Request):
    token = request.cookies.get(COOKIE, "")
    try:
        expires, nonce, signature = token.split(".")
        expected = hmac.new(signing_key(), f"{expires}.{nonce}".encode(), hashlib.sha256).hexdigest()
        valid = hmac.compare_digest(expected, signature) and int(expires) > time.time()
    except (ValueError, TypeError):
        valid = False
    if not valid:
        raise HTTPException(401, "Please sign in to your workspace")


def same_origin(request: Request):
    if request.headers.get("x-radar-ui") != "1":
        raise HTTPException(403, "Missing browser request verification")
    origin = request.headers.get("origin")
    if origin and origin != str(request.base_url).rstrip("/"):
        raise HTTPException(403, "Cross-origin requests are not accepted")


def register_ui(app, get_radar):
    def selected_radar(request):
        return Users(get_radar()).get(workspace_id(request))

    @app.get("/ui/users", dependencies=[Depends(session)])
    def list_users(request: Request):
        return {"users": Users(get_radar()).list(), "current_user_id": workspace_id(request)}

    @app.post("/ui/users", dependencies=[Depends(session), Depends(same_origin)])
    def create_user(body: NewUser):
        try:
            return Users(get_radar()).create(body.profile, body.is_test)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc

    @app.post("/ui/users/select", dependencies=[Depends(session), Depends(same_origin)])
    def select_user(body: SelectUser, request: Request, response: Response):
        Users(get_radar()).get(body.user_id)
        set_workspace(response, request, body.user_id)
        return {"current_user_id": body.user_id}
    @app.middleware("http")
    async def browser_headers(request, call_next):
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "same-origin"
        response.headers["X-Frame-Options"] = "DENY"
        if request.url.path.startswith("/ui/"):
            response.headers["Cache-Control"] = "no-store"
        if request.url.path == "/" or request.url.path.startswith("/assets/"):
            response.headers["Content-Security-Policy"] = "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; font-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'self'; form-action 'self'"
        return response

    @app.post("/ui/login", dependencies=[Depends(same_origin)])
    def login(body: Login, request: Request, response: Response):
        signing_key()  # Fail closed if setup has not been completed.
        radar = get_radar()
        key = "login:" + (request.client.host if request.client else "local")
        with radar.store.connection() as db:
            row = radar.store.get(db, "settings", key) or {"attempts": []}
            attempts = [t for t in row["attempts"] if time.time() - t < 300]
            if len(attempts) >= 8:
                raise HTTPException(429, "Too many attempts. Please try again in five minutes.")
            valid = secrets.compare_digest(body.password, os.environ["RADAR_UI_PASSWORD"])
            radar.store.put(db, "settings", key, {"attempts": [] if valid else attempts + [time.time()]})
        if not valid:
            raise HTTPException(401, "That password is incorrect")
        response.set_cookie(COOKIE, create_session(), httponly=True, samesite="strict", secure=request.url.scheme == "https", max_age=SESSION_SECONDS, path="/")
        return {"authenticated": True}

    @app.get("/ui/session", dependencies=[Depends(session)])
    def whoami():
        return {"authenticated": True}

    @app.post("/ui/logout", dependencies=[Depends(session), Depends(same_origin)])
    def logout(response: Response):
        response.delete_cookie(COOKIE, path="/", samesite="strict")
        response.delete_cookie(USER_COOKIE, path="/", samesite="strict")
        return {"authenticated": False}

    def proxy(path, body):
        base = os.environ.get("N8N_INTERNAL_URL", "http://127.0.0.1:5680").rstrip("/")
        try:
            result = httpx.post(base + "/webhook/opportunityradar/" + path, json=body,
                                headers={"X-Radar-Key": os.environ["RADAR_API_KEY"]}, timeout=600)
        except httpx.HTTPError as exc:
            raise HTTPException(503, "The automation service is unavailable. Check that the Docker services are running.") from exc
        try:
            payload = result.json()
        except ValueError:
            payload = {"detail": "The automation service returned an unreadable response"}
        if result.status_code >= 400:
            raise HTTPException(result.status_code, payload.get("detail", payload.get("message", "Workflow failed")))
        return payload

    @app.post("/ui/command", dependencies=[Depends(session), Depends(same_origin)])
    def command(body: Command, request: Request):
        uid = workspace_id(request)
        Users(get_radar()).get(uid)
        return proxy("command", {**body.model_dump(), "user_id": uid})

    @app.post("/ui/discover", dependencies=[Depends(session), Depends(same_origin)])
    def discover(request: Request):
        uid = workspace_id(request)
        Users(get_radar()).get(uid)
        return proxy("discover", {"user_id": uid})

    @app.get("/ui/system", dependencies=[Depends(session)])
    def system():
        return {"ai_configured": bool(os.environ.get("OLLAMA_URL")), "model": os.environ.get("OLLAMA_MODEL", "qwen2.5:3b"), "notification_channel": "in_app", "deployment": "local"}

    @app.post("/ui/documents/{application_id}", dependencies=[Depends(session), Depends(same_origin)])
    async def upload(application_id: str, request: Request):
        radar = selected_radar(request)
        with radar.store.connection() as db:
            radar.require(db, "applications", application_id)
        name = Path(unquote(request.headers.get("x-file-name", ""))).name
        suffix = Path(name).suffix.lower()
        if suffix not in (".pdf", ".docx", ".txt") or not 1 <= len(name) <= 200:
            raise HTTPException(422, "Attach a PDF, DOCX, or UTF-8 text file")
        parts, size = [], 0
        async for chunk in request.stream():
            size += len(chunk)
            if size > 10 * 1024 * 1024:
                raise HTTPException(413, "Documents must be smaller than 10 MB")
            parts.append(chunk)
        content = b"".join(parts)
        if not content:
            raise HTTPException(422, "The document is empty")
        if suffix == ".pdf" and not content.startswith(b"%PDF-"):
            raise HTTPException(422, "This is not a valid PDF file")
        if suffix == ".docx":
            try:
                with zipfile.ZipFile(io.BytesIO(content)) as archive:
                    if "word/document.xml" not in archive.namelist():
                        raise ValueError("Missing document body")
            except (zipfile.BadZipFile, ValueError) as exc:
                raise HTTPException(422, "This is not a valid DOCX file") from exc
        if suffix == ".txt":
            try:
                content.decode("utf-8")
                if b"\0" in content:
                    raise ValueError("Binary content")
            except (UnicodeDecodeError, ValueError) as exc:
                raise HTTPException(422, "Text files must contain UTF-8 text") from exc
        did = uuid4().hex
        folder = Path(radar.store.path).parent / "documents"
        folder.mkdir(mode=0o700, exist_ok=True)
        path = folder / (did + suffix)
        path.write_bytes(content)
        path.chmod(0o600)
        try:
            with radar.store.connection() as db:
                document = radar.store.put(db, "documents", did, {"application_id": application_id, "filename": name,
                    "size": size, "suffix": suffix, "sha256": hashlib.sha256(content).hexdigest(), "created_at": iso(), "storage": "local"})
                radar.log(db, "document.attached", {"application_id": application_id, "document_id": did, "filename": name})
            return document
        except BaseException:
            path.unlink(missing_ok=True)
            raise

    @app.get("/ui/documents/{document_id}", dependencies=[Depends(session)])
    def download_document(document_id: str, request: Request):
        radar = selected_radar(request)
        with radar.store.connection() as db:
            document = radar.require(db, "documents", document_id)
        path = Path(radar.store.path).parent / "documents" / (document["id"] + document["suffix"])
        if not path.is_file():
            raise HTTPException(404, "Stored document not found")
        return FileResponse(path, filename=document["filename"], media_type="application/octet-stream", headers={"Cache-Control": "no-store"})

    dist = Path(os.environ.get("RADAR_FRONTEND", str(Path(__file__).resolve().parent.parent / "frontend/dist")))
    if (dist / "assets").exists():
        app.mount("/assets", StaticFiles(directory=dist / "assets"), name="frontend-assets")

    @app.get("/", include_in_schema=False)
    def index():
        if not (dist / "index.html").exists():
            raise HTTPException(503, "Frontend build missing. Run npm ci && npm run build in frontend/, or rebuild Docker.")
        return FileResponse(dist / "index.html")
