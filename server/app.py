"""Application factory for the WinSight cloud API (see server/main.py)."""
import json
import logging
from pathlib import Path

from fastapi import FastAPI, HTTPException, status
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from protocol import load_private_key, new_private_key, private_key_pem

from .config import Settings
from .fcm import load_sender
from .google_auth import GoogleVerifier
from .models import make_session_factory
from .push import load_or_create_vapid
from .routes import agent_api, devices, push, users
from .security import LoginThrottle

WEB_DIR = Path(__file__).resolve().parent.parent / "web"
log = logging.getLogger("winsight")

# The dashboard's own files: browsers must ask for a newer copy every time (the answer is a short
# 304 when nothing changed). Without a rule, browsers guess, and keep an old app.js for hours
# after an update.
NO_CACHE = {"Cache-Control": "no-cache"}


class DashboardFiles(StaticFiles):
    async def get_response(self, path, scope):
        response = await super().get_response(path, scope)
        response.headers.update(NO_CACHE)
        return response


def load_signing_key(settings: Settings):
    path = settings.signing_key_path
    if not path.exists():
        path.write_bytes(private_key_pem(new_private_key()))
        log.warning("generated a new command-signing key at %s", path)
    return load_private_key(path.read_bytes())


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings()
    app = FastAPI(title="WinSight API", version="0.1.0",
                  description="Explainable Windows performance monitoring - cloud API")
    app.state.settings = settings
    app.state.sessions = make_session_factory(settings.database_url)
    app.state.signing_key = load_signing_key(settings)
    app.state.login_throttle = LoginThrottle()
    app.state.google_verifier = GoogleVerifier(settings.google_client_ids)
    app.state.vapid_public_key = load_or_create_vapid(settings.vapid_key_path)
    app.state.fcm_sender = load_sender(settings.fcm_key_path)

    app.include_router(users.router)
    app.include_router(devices.router)
    app.include_router(agent_api.router)
    app.include_router(push.router)

    @app.get("/api/health")
    def health():
        return {"ok": True}

    @app.api_route("/download/agent", methods=["GET", "HEAD"], include_in_schema=False)
    def download_agent():
        """The Windows installer (public: it holds no secrets; enrolling needs a code)."""
        path = settings.agent_installer_path
        if not path.is_file():
            raise HTTPException(status.HTTP_404_NOT_FOUND, "No agent installer on this server")
        return FileResponse(path, filename="WinSight-Agent-Setup.exe",
                            media_type="application/vnd.microsoft.portable-executable")

    @app.api_route("/download/app", methods=["GET", "HEAD"], include_in_schema=False)
    def download_app():
        """The Android app (public, like the agent installer: it holds no secrets)."""
        path = settings.app_apk_path
        if not path.is_file():
            raise HTTPException(status.HTTP_404_NOT_FOUND, "No Android app on this server")
        return FileResponse(path, filename="WinSight.apk",
                            media_type="application/vnd.android.package-archive")

    @app.get("/api/app/latest")
    def app_latest():
        """Version of the APK on /download/app, so the app can say "a new version is available".
        Read from WinSight.apk.json ({"version": "1.0.2", "build": 3}), written when the APK is uploaded."""
        info = settings.app_apk_path.with_suffix(".apk.json")
        if not settings.app_apk_path.is_file() or not info.is_file():
            raise HTTPException(status.HTTP_404_NOT_FOUND, "No app version published")
        try:
            data = json.loads(info.read_text())
            return {"version": str(data["version"]), "build": int(data["build"]), "url": "/download/app"}
        except (OSError, ValueError, KeyError, TypeError):
            raise HTTPException(status.HTTP_404_NOT_FOUND, "No app version published")

    if WEB_DIR.exists():
        app.mount("/static", DashboardFiles(directory=WEB_DIR), name="static")

        @app.get("/", include_in_schema=False)
        def index():
            return FileResponse(WEB_DIR / "index.html", headers=NO_CACHE)

        @app.get("/sw.js", include_in_schema=False)
        def service_worker():  # must be served from the root scope
            return FileResponse(WEB_DIR / "sw.js", media_type="application/javascript", headers=NO_CACHE)

        @app.get("/manifest.webmanifest", include_in_schema=False)
        def manifest():
            return FileResponse(WEB_DIR / "manifest.webmanifest", media_type="application/manifest+json",
                                headers=NO_CACHE)

    return app

