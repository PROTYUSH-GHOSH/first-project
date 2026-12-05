"""Frontend HTML page-serving routes and directory resolution."""

import os
from pathlib import Path

from fastapi import APIRouter
from fastapi.responses import FileResponse, JSONResponse

router = APIRouter()


def get_frontend_dir() -> Path:
    candidates = [
        Path(__file__).resolve().parent.parent.parent / "frontend",
        Path(os.getcwd()) / "frontend",
        Path("/var/task/frontend"),
        Path("./frontend"),
    ]
    for c in candidates:
        if c.exists() and (c / "index.html").exists():
            return c
    return candidates[0]


@router.get("/")
async def serve_gateway():
    """National Gateway & Role Selection Screen."""
    fdir = get_frontend_dir()
    file_path = fdir / "login.html"
    if file_path.exists():
        return FileResponse(str(file_path))
    return JSONResponse({"status": "active", "message": "SadakSuraksha AI API operational", "frontend_path": str(fdir)})


@router.get("/login")
async def serve_login():
    """Login and role gateway."""
    fdir = get_frontend_dir()
    file_path = fdir / "login.html"
    if file_path.exists():
        return FileResponse(str(file_path))
    return FileResponse(str(fdir / "index.html"))


@router.get("/dashboard")
async def serve_dashboard():
    """Government Official AI Command Center."""
    fdir = get_frontend_dir()
    file_path = fdir / "index.html"
    if file_path.exists():
        return FileResponse(str(file_path))
    return JSONResponse({"status": "error", "message": f"Dashboard not found at {file_path}"})


@router.get("/admin")
async def serve_admin():
    """Government Official AI Command Center alias."""
    fdir = get_frontend_dir()
    return FileResponse(str(fdir / "index.html"))


@router.get("/capture")
async def serve_mobile_capture():
    """Mobile Browser IMU + GPS Road Telemetry Capture Portal."""
    fdir = get_frontend_dir()
    file_path = fdir / "capture.html"
    if file_path.exists():
        return FileResponse(str(file_path))
    return FileResponse(str(fdir / "index.html"))


@router.get("/report")
async def serve_citizen_report():
    """Indian Citizen Mobile Reporting Portal."""
    fdir = get_frontend_dir()
    file_path = fdir / "report.html"
    if file_path.exists():
        return FileResponse(str(file_path))
    return FileResponse(str(fdir / "index.html"))


@router.get("/manifest.webmanifest")
async def serve_manifest():
    fdir = get_frontend_dir()
    file_path = fdir / "manifest.webmanifest"
    return FileResponse(str(file_path), media_type="application/manifest+json")


@router.get("/sw-capture.js")
async def serve_capture_sw():
    fdir = get_frontend_dir()
    file_path = fdir / "sw-capture.js"
    return FileResponse(str(file_path), media_type="application/javascript")
