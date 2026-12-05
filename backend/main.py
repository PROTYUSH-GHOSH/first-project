"""
FastAPI Main Application Server for Multimodal Road Hazard AI Platform.
India Sector Deployment with Multi-State Filtering (Karnataka, Maharashtra, Delhi NCR, Tamil Nadu, Telangana).
All costs formatted in Indian Rupees (₹ INR).
"""

import asyncio
import logging
from typing import List, Optional

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

import backend.state as app_state
from backend.models.schemas import (
    ForecastSummaryResponse,
    PatrolTelemetryFrame,
    RoadForecastItem,
)
from backend.routes import hazards, ingestion, pages, system, work_orders
from backend.routes.pages import get_frontend_dir

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("RoadHazardAI")

app = FastAPI(
    title="SadakSuraksha AI // Multimodal Road Hazard AI & Maintenance Prioritization API",
    version="1.1.0",
    description="Multimodal platform for road distress detection and maintenance scheduling across Indian States (₹ INR).",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def add_api_no_store_headers(request, call_next):
    response = await call_next(request)
    if request.url.path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
        response.headers["Pragma"] = "no-cache"
        response.headers["Expires"] = "0"
    return response


# Include modular API & page routers
app.include_router(system.router)
app.include_router(hazards.router)
app.include_router(work_orders.router)
app.include_router(ingestion.router)
app.include_router(pages.router)


# ==========================================
# AI ROAD FORECAST & LIVE PATROL SIMULATION
# ==========================================

@app.get("/api/forecast/roads", response_model=List[RoadForecastItem])
async def get_road_forecasts(state: Optional[str] = None, risk: Optional[str] = None):
    """Retrieve 7-day predictive failure risk forecasts across road corridors."""
    return app_state.forecast_service.list_forecasts(state=state, risk=risk)


@app.post("/api/forecast/run", response_model=List[RoadForecastItem])
async def run_road_forecast():
    """Run AI machine learning deterioration simulation model."""
    return app_state.forecast_service.run_simulation()


@app.get("/api/forecast/summary", response_model=ForecastSummaryResponse)
async def get_forecast_summary(state: Optional[str] = None):
    """Returns aggregated high-risk corridor metrics and cost prevention savings."""
    return app_state.forecast_service.get_summary(state=state)


@app.websocket("/ws/patrol-simulation")
async def websocket_patrol_simulation(websocket: WebSocket):
    await websocket.accept()
    logger.info("Patrol simulation client connected (Multi-State India).")

    waypoints = [
        {"lat": 12.9340, "lng": 77.6080, "road": "Hosur Road Medical Corridor", "state": "Karnataka", "city": "Bengaluru", "speed": 42.0, "bump": True, "hazard_id": "HAZ-001"},
        {"lat": 12.9360, "lng": 77.6910, "road": "Outer Ring Road IT Corridor", "state": "Karnataka", "city": "Bengaluru", "speed": 45.0, "bump": True, "hazard_id": "HAZ-006"},
        {"lat": 13.0350, "lng": 77.5970, "road": "NH-44 Airport Expressway", "state": "Karnataka", "city": "Bengaluru", "speed": 75.0, "bump": True, "hazard_id": "HAZ-002"},
        {"lat": 19.1136, "lng": 72.8697, "road": "Western Express Highway", "state": "Maharashtra", "city": "Mumbai", "speed": 55.0, "bump": True, "hazard_id": "HAZ-011"},
        {"lat": 18.7500, "lng": 73.3700, "road": "Mumbai-Pune Expressway", "state": "Maharashtra", "city": "Pune", "speed": 80.0, "bump": True, "hazard_id": "HAZ-012"},
        {"lat": 28.5672, "lng": 77.2100, "road": "Ring Road AIIMS Emergency Corridor", "state": "Delhi NCR", "city": "New Delhi", "speed": 48.0, "bump": True, "hazard_id": "HAZ-014"},
        {"lat": 28.4900, "lng": 77.0850, "road": "Delhi-Gurugram Expressway NH-48", "state": "Delhi NCR", "city": "Gurugram", "speed": 70.0, "bump": True, "hazard_id": "HAZ-015"},
        {"lat": 12.9850, "lng": 80.2450, "road": "Rajiv Gandhi Salai OMR IT Expressway", "state": "Tamil Nadu", "city": "Chennai", "speed": 52.0, "bump": True, "hazard_id": "HAZ-017"},
        {"lat": 17.4500, "lng": 78.3800, "road": "HITEC City Cyber Towers Corridor", "state": "Telangana", "city": "Hyderabad", "speed": 38.0, "bump": True, "hazard_id": "HAZ-020"},
        {"lat": 27.5200, "lng": 77.6600, "road": "Yamuna Expressway", "state": "Uttar Pradesh", "city": "Agra", "speed": 90.0, "bump": True, "hazard_id": "HAZ-021"},
        {"lat": 22.5120, "lng": 88.3990, "road": "EM Bypass Medical Corridor", "state": "West Bengal", "city": "Kolkata", "speed": 46.0, "bump": True, "hazard_id": "HAZ-023"},
        {"lat": 23.0300, "lng": 72.5080, "road": "Sarkhej-Gandhinagar (SG) Highway", "state": "Gujarat", "city": "Ahmedabad", "speed": 60.0, "bump": True, "hazard_id": "HAZ-025"},
        {"lat": 26.8920, "lng": 75.8150, "road": "Tonk Road SMS Hospital Corridor", "state": "Rajasthan", "city": "Jaipur", "speed": 40.0, "bump": True, "hazard_id": "HAZ-027"},
        {"lat": 9.9680, "lng": 76.3200, "road": "NH-66 Edappally-Vyttila Corridor", "state": "Kerala", "city": "Kochi", "speed": 44.0, "bump": True, "hazard_id": "HAZ-029"},
        {"lat": 30.7650, "lng": 76.7780, "road": "Madhya Marg PGIMER Trauma Corridor", "state": "Punjab & Haryana", "city": "Chandigarh", "speed": 50.0, "bump": True, "hazard_id": "HAZ-031"},
    ]

    try:
        step = 0
        while True:
            wp = waypoints[step % len(waypoints)]

            if wp["bump"]:
                acc_z = 2.65 + (step % 3) * 0.15
                jerk = 13.5
                db = 76.0
                iri = 7.5
            else:
                acc_z = 1.0 + 0.04 * ((step % 3) - 1)
                jerk = 0.5
                db = 41.0
                iri = 2.1

            detected_h = None
            if wp["hazard_id"]:
                for h in app_state.hazards_db:
                    if h.id == wp["hazard_id"]:
                        detected_h = h
                        break

            frame = PatrolTelemetryFrame(
                step_id=step,
                timestamp="2026-08-25 13:10:00",
                latitude=wp["lat"],
                longitude=wp["lng"],
                speed_kmh=wp["speed"],
                acc_x=0.03 * ((step % 2) - 0.5),
                acc_y=0.02 * ((step % 4) - 1.5),
                acc_z=round(acc_z, 3),
                vertical_jerk=round(jerk, 2),
                iri_roughness=round(iri, 2),
                acoustic_db=round(db, 1),
                hazard_detected=detected_h,
                active_road_name=wp["road"],
                state=wp["state"],
                city=wp["city"],
            )

            await websocket.send_text(frame.model_dump_json())
            step += 1
            await asyncio.sleep(1.8)

    except WebSocketDisconnect:
        logger.info("Patrol simulation client disconnected.")
    except Exception as e:
        logger.error(f"WebSocket error: {e}")


# Static file mounts
frontend_dir = get_frontend_dir()
if frontend_dir.exists():
    app.mount("/static", StaticFiles(directory=str(frontend_dir)), name="static")
    if (frontend_dir / "assets").exists():
        app.mount("/assets", StaticFiles(directory=str(frontend_dir / "assets")), name="assets")
    if (frontend_dir / "css").exists():
        app.mount("/css", StaticFiles(directory=str(frontend_dir / "css")), name="css")
    if (frontend_dir / "js").exists():
        app.mount("/js", StaticFiles(directory=str(frontend_dir / "js")), name="js")
