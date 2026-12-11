"""WinSight cloud API entry point.

    uvicorn server.main:app --host 0.0.0.0 --port 8000

Serves the REST API under /api and the PWA dashboard (web/) at /.
Configuration comes from environment variables (see server/config.py).
"""
from .app import create_app

app = create_app()
