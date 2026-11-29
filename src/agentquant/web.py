"""Serve the built demo and its API from one origin for sharing."""

from pathlib import Path

from fastapi.staticfiles import StaticFiles

from .api import create_app


frontend = Path(__file__).resolve().parents[2] / "apps" / "web" / "dist"
if not (frontend / "index.html").is_file():
    raise RuntimeError("Build the frontend first: npm --prefix apps/web run build")

app = create_app()
# Mount after the API routes so requests to /api still reach FastAPI.
app.mount("/", StaticFiles(directory=frontend, html=True), name="demo")
