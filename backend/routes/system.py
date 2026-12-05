"""System health, API key config, state/road summaries, analytics, and copilot routes."""

import os
from typing import Any, Dict, List, Optional

from fastapi import APIRouter

import backend.state as app_state
from backend.core.vision_engine import VisionEngine
from backend.models.schemas import (
    CopilotQuery,
    CopilotResponse,
    RoadSegment,
    SeverityLevel,
)
from backend.services.copilot_service import CopilotService

router = APIRouter()


@router.get("/api/health")
async def health_check():
    return {
        "status": "healthy",
        "service": "SadakSuraksha-AI",
        "region": "All India (Multi-State)",
        "currency": "INR (₹)",
        "gemini_api_configured": bool(os.environ.get("GEMINI_API_KEY")),
        "storage_backend": app_state.storage_backend_name(),
        "persistent_storage_configured": app_state.has_persistent_hazard_storage(),
        "durable_storage_required": app_state.durable_storage_required(),
        "active_incidents": len(app_state.hazards_db),
        "active_work_orders": len(app_state.work_orders_db),
    }


@router.get("/api/config/apikey")
async def get_api_key_status():
    """Check if Gemini and Google Maps API Keys are currently active on the server."""
    key = os.environ.get("GEMINI_API_KEY", "")
    gmaps_key = os.environ.get("GOOGLE_MAPS_API_KEY", "")
    masked = f"{key[:4]}...{key[-4:]}" if len(key) > 8 else ("Configured" if key else "")
    gmaps_masked = f"{gmaps_key[:4]}...{gmaps_key[-4:]}" if len(gmaps_key) > 8 else ("Configured" if gmaps_key else "")
    return {
        "configured": bool(key),
        "masked_key": masked,
        "google_maps_configured": bool(gmaps_key),
        "google_maps_masked": gmaps_masked,
        "model": "gemini-2.5-flash" if key else "onboard-heuristic-cv",
    }


@router.post("/api/config/apikey")
async def set_api_key(payload: Dict[str, Any]):
    """Hot-swap Gemini and Google Maps API Keys dynamically on the live server."""
    key = str(payload.get("api_key", "")).strip()
    gmaps_key = str(payload.get("google_maps_api_key", "")).strip()

    if gmaps_key:
        os.environ["GOOGLE_MAPS_API_KEY"] = gmaps_key

    if key:
        os.environ["GEMINI_API_KEY"] = key
        app_state.vision_engine = VisionEngine(api_key=key)
        app_state.copilot_service = CopilotService(api_key=key)
        return {
            "status": "success",
            "message": "Google Cloud & Maps API Keys connected and active.",
            "configured": True,
            "google_maps_configured": bool(os.environ.get("GOOGLE_MAPS_API_KEY")),
            "model": "gemini-2.5-flash",
        }

    if "api_key" in payload and not key:
        os.environ.pop("GEMINI_API_KEY", None)
        app_state.vision_engine = VisionEngine()
        app_state.copilot_service = CopilotService()
    return {
        "status": "success",
        "message": "API key configuration updated.",
        "configured": bool(os.environ.get("GEMINI_API_KEY")),
        "google_maps_configured": bool(os.environ.get("GOOGLE_MAPS_API_KEY")),
    }


@router.get("/api/states")
async def list_states():
    """Returns available Indian States with regional incident statistics."""
    app_state.sync_hazards_from_disk()
    states_dict: Dict[str, Dict[str, Any]] = {}
    for h in app_state.hazards_db:
        st = h.state
        if st not in states_dict:
            states_dict[st] = {
                "state": st,
                "city": h.city,
                "incident_count": 0,
                "critical_count": 0,
                "total_repair_cost_inr": 0.0,
            }
        states_dict[st]["incident_count"] += 1
        if h.severity == SeverityLevel.CRITICAL and not h.fusion.is_false_positive:
            states_dict[st]["critical_count"] += 1
        if not h.fusion.is_false_positive:
            states_dict[st]["total_repair_cost_inr"] += h.priority.estimated_repair_cost_usd

    return list(states_dict.values())


@router.get("/api/roads", response_model=List[RoadSegment])
async def list_roads(state: Optional[str] = None):
    if state and state.lower() != "all":
        return [r for r in app_state.roads_db if r.state.lower() == state.lower()]
    return app_state.roads_db


@router.post("/api/copilot/chat", response_model=CopilotResponse)
async def copilot_chat(query: CopilotQuery):
    app_state.sync_hazards_from_disk()
    active_hazards = app_state.hazards_db
    if query.state_filter and query.state_filter.lower() != "all":
        active_hazards = [h for h in app_state.hazards_db if h.state.lower() == query.state_filter.lower()]
    return app_state.copilot_service.query(query, active_hazards, app_state.work_orders_db)


@router.get("/api/analytics/summary")
async def get_analytics_summary(state: Optional[str] = None):
    app_state.sync_hazards_from_disk()
    subset_hazards = app_state.hazards_db
    subset_roads = app_state.roads_db
    subset_work_orders = app_state.work_orders_db

    if state and state.lower() != "all":
        subset_hazards = [h for h in app_state.hazards_db if h.state.lower() == state.lower()]
        subset_roads = [r for r in app_state.roads_db if r.state.lower() == state.lower()]
        subset_work_orders = [wo for wo in app_state.work_orders_db if wo.state.lower() == state.lower()]

    actionable = [h for h in subset_hazards if not h.fusion.is_false_positive]
    false_positives = [h for h in subset_hazards if h.fusion.is_false_positive]
    critical_count = sum(1 for h in actionable if h.severity == SeverityLevel.CRITICAL)
    high_count = sum(1 for h in actionable if h.severity == SeverityLevel.HIGH)
    med_count = sum(1 for h in actionable if h.severity == SeverityLevel.MEDIUM)
    low_count = sum(1 for h in actionable if h.severity == SeverityLevel.LOW)

    total_cost_inr = sum(h.priority.estimated_repair_cost_usd for h in actionable)
    avg_pci = (sum(r.current_pci for r in subset_roads) / max(1, len(subset_roads))) if subset_roads else 65.0

    hazard_dist: Dict[str, int] = {}
    for h in actionable:
        k = h.hazard_type.value
        hazard_dist[k] = hazard_dist.get(k, 0) + 1

    return {
        "currency": "INR",
        "currency_symbol": "₹",
        "selected_state": state or "All India",
        "total_active_hazards": len(actionable),
        "critical_hazards": critical_count,
        "high_hazards": high_count,
        "medium_hazards": med_count,
        "low_hazards": low_count,
        "false_positives_filtered": len(false_positives),
        "total_estimated_repair_cost_usd": round(total_cost_inr, 2),
        "average_network_pci": round(avg_pci, 1),
        "active_work_orders_count": len(subset_work_orders),
        "hazard_type_distribution": hazard_dist,
    }
