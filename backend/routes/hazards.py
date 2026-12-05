"""Hazard listing, inspection, seeding, reset, and deletion routes."""

import logging
import uuid
from datetime import datetime
from typing import List, Optional

from fastapi import APIRouter, HTTPException

import backend.state as app_state
from backend.data.demo_data import generate_sample_telemetry_trace, get_demo_hazards
from backend.models.schemas import (
    AcousticFeature,
    CitizenReport,
    EnvironmentalContext,
    HazardIncident,
    HazardType,
    MultimodalUploadRequest,
    RoadClassification,
    SeverityLevel,
    TelemetrySample,
)

logger = logging.getLogger("RoadHazardAI")
router = APIRouter()


@router.post("/api/hazards/reset")
@router.delete("/api/hazards/citizen")
async def reset_citizen_hazards():
    """Clear all persisted citizen complaints and reset to completely clean fresh state (0 hazards)."""
    app_state.set_in_memory_demo_seeded(False)
    app_state.deleted_work_order_ids.clear()
    app_state.deleted_demo_hazard_ids.clear()
    app_state.clear_cloud_hazards()
    for p in app_state.get_storage_paths():
        try:
            if p.exists() or p.parent.exists():
                p.parent.mkdir(parents=True, exist_ok=True)
                with open(p, "w", encoding="utf-8") as f:
                    f.write("[]")
        except Exception as e:
            logger.debug(f"Reset write error on {p}: {e}")

    app_state.hazards_db[:] = []
    app_state.work_orders_db[:] = []
    return {
        "status": "success",
        "message": "Database completely emptied (0 road hazards).",
        "active_incidents": 0,
        "active_work_orders": 0,
    }


@router.post("/api/hazards/seed-demo")
async def seed_demo_hazards():
    """Optionally re-populate 95 benchmark demo hazards across 16 states."""
    app_state.set_in_memory_demo_seeded(True)
    app_state.deleted_work_order_ids.clear()
    app_state.deleted_demo_hazard_ids.clear()
    app_state.hazards_db[:] = app_state.load_persisted_citizen_hazards() + get_demo_hazards()
    app_state.save_hazards_to_cloud(app_state.hazards_db, demo_seeded=True)
    app_state.refresh_work_orders()
    return {
        "status": "success",
        "message": f"Populated {len(app_state.hazards_db)} demo road hazards.",
        "active_incidents": len(app_state.hazards_db),
        "active_work_orders": len(app_state.work_orders_db),
    }


@router.get("/api/hazards", response_model=List[HazardIncident])
async def list_hazards(
    state: Optional[str] = None,
    city: Optional[str] = None,
    hazard_type: Optional[HazardType] = None,
    severity: Optional[SeverityLevel] = None,
    road_class: Optional[RoadClassification] = None,
    min_risk: Optional[float] = None,
    exclude_false_positives: bool = False,
):
    app_state.sync_hazards_from_disk()
    results = app_state.hazards_db
    if state and state.lower() != "all":
        results = [h for h in results if h.state.lower() == state.lower()]
    if city and city.lower() != "all":
        results = [h for h in results if h.city.lower() == city.lower()]
    if hazard_type:
        results = [h for h in results if h.hazard_type == hazard_type]
    if severity:
        results = [h for h in results if h.severity == severity]
    if road_class:
        results = [h for h in results if h.road_class == road_class]
    if min_risk is not None:
        results = [h for h in results if h.priority.raw_risk_score >= min_risk]
    if exclude_false_positives:
        results = [h for h in results if not h.fusion.is_false_positive]
    return results


@router.get("/api/hazards/{hazard_id}", response_model=HazardIncident)
async def get_hazard_detail(hazard_id: str):
    for h in app_state.hazards_db:
        if h.id.upper() == hazard_id.upper():
            return h
    raise HTTPException(status_code=404, detail=f"Hazard incident '{hazard_id}' not found.")


@router.delete("/api/hazards/{hazard_id}")
async def delete_hazard(hazard_id: str):
    """Deletes a specific hazard incident/report and updates persisted storage and work orders."""
    app_state.sync_hazards_from_disk()
    previous_hazards = list(app_state.hazards_db)
    target = None
    for h in app_state.hazards_db:
        if h.id.upper() == hazard_id.upper():
            target = h
            break

    if not target:
        raise HTTPException(status_code=404, detail=f"Hazard incident '{hazard_id}' not found.")

    app_state.hazards_db.remove(target)

    if not app_state._is_citizen_hazard(target.id):
        app_state.deleted_demo_hazard_ids.add(target.id.upper())

    persisted = app_state.save_persisted_citizen_hazards(app_state.hazards_db)
    if app_state.durable_storage_required() and not persisted:
        app_state.hazards_db[:] = previous_hazards
        app_state.deleted_demo_hazard_ids.discard(target.id.upper())
        app_state.refresh_work_orders()
        logger.error("Hazard deletion rejected because durable storage is unavailable in Vercel.")
        raise HTTPException(
            status_code=503,
            detail=app_state.durable_storage_failure_detail("Hazard deletion"),
        )

    app_state.refresh_work_orders()

    return {
        "status": "success",
        "message": f"Hazard report '{hazard_id}' successfully deleted.",
        "deleted_hazard_id": hazard_id,
        "remaining_hazards": len(app_state.hazards_db),
        "active_work_orders": len(app_state.work_orders_db),
    }


@router.post("/api/hazards/inspect", response_model=HazardIncident)
async def inspect_multimodal(payload: MultimodalUploadRequest):
    hint_ht = payload.hazard_type
    if not hint_ht and payload.citizen_text:
        txt = payload.citizen_text.lower()
        if any(w in txt for w in ["water", "flood", "waterlogging", "submerged", "puddle"]):
            hint_ht = HazardType.STANDING_WATER
        elif any(w in txt for w in ["guardrail", "barrier", "crash barrier"]):
            hint_ht = HazardType.DAMAGED_GUARDRAIL
        elif any(w in txt for w in ["debris", "rock", "stone", "rubble", "trash", "tree", "fallen", "branch", "wood", "log"]):
            hint_ht = HazardType.DEBRIS
        elif any(w in txt for w in ["sign", "board", "signboard"]):
            hint_ht = HazardType.OBSCURED_SIGN
        elif "alligator" in txt:
            hint_ht = HazardType.ALLIGATOR_CRACK
        elif "crack" in txt:
            hint_ht = HazardType.LONGITUDINAL_CRACK
        elif "pothole" in txt:
            hint_ht = HazardType.POTHOLE

    detections = app_state.vision_engine.analyze_image(
        image_b64=payload.image_base64,
        image_url=payload.image_url,
        hint_hazard_type=hint_ht,
    )
    primary_det = detections[0] if detections else None

    telemetry = TelemetrySample(
        timestamp="2026-08-25 13:00:00",
        latitude=payload.latitude,
        longitude=payload.longitude,
        speed_kmh=payload.speed_kmh,
        acc_x_g=0.08,
        acc_y_g=0.12,
        acc_z_g=payload.acc_z_g,
        vertical_jerk_g_s=payload.vertical_jerk,
        iri_roughness_m_km=round(abs(payload.acc_z_g - 1.0) * 3.5 + 2.0, 1),
    )

    acoustic = AcousticFeature(
        timestamp="2026-08-25 13:00:00",
        dominant_freq_hz=950.0 if payload.acc_z_g > 1.4 else 320.0,
        impact_energy_db=payload.acoustic_db,
        acoustic_anomaly_score=min(1.0, max(0.0, (payload.acoustic_db - 35.0) / 45.0)),
        signature_type="dry_impact" if payload.acc_z_g > 1.5 else "smooth",
    )

    citizen = None
    if payload.citizen_text and payload.citizen_text.strip():
        citizen = CitizenReport(
            report_id=f"CITIZEN-LIVE-{len(app_state.hazards_db)+1:03d}",
            timestamp="2026-08-25 13:00:00",
            text_content=payload.citizen_text.strip(),
            reporter_urgency=4 if payload.acc_z_g > 1.8 else 3,
            citizen_category="Live Field Inspection",
        )

    loc_ctx = app_state.location_classifier.classify(
        latitude=payload.latitude,
        longitude=payload.longitude,
        road_name=payload.road_name,
        text=payload.citizen_text,
        state=payload.state,
        city=payload.city,
        explicit_road_class=payload.road_class,
    )
    resolved_road_class = loc_ctx.road_class

    env = EnvironmentalContext(
        temperature_c=loc_ctx.temperature_c,
        precipitation_mm=loc_ctx.precipitation_mm,
        freeze_thaw_cycles_24h=loc_ctx.freeze_thaw_cycles_24h,
        aadt_traffic_volume=loc_ctx.aadt_traffic_volume,
        is_emergency_route=loc_ctx.is_emergency_route,
        is_public_transit_corridor=loc_ctx.is_public_transit_corridor,
    )

    fusion = app_state.fusion_engine.fuse(
        visual=primary_det,
        telemetry=telemetry,
        acoustic=acoustic,
        citizen_report=citizen,
        env_context=env,
        roboflow_only_mode=True,
    )

    if primary_det:
        ht = primary_det.hazard_type
        if primary_det.confidence >= 0.85:
            sev = SeverityLevel.CRITICAL
        elif primary_det.confidence >= 0.70:
            sev = SeverityLevel.HIGH
        elif primary_det.confidence >= 0.40:
            sev = SeverityLevel.MEDIUM
        else:
            sev = SeverityLevel.LOW
    else:
        ht = HazardType.OTHER
        sev = SeverityLevel.LOW

    priority = app_state.prioritization_engine.calculate_priority_metrics(
        hazard_type=ht,
        severity=sev,
        fusion=fusion,
        road_class=resolved_road_class,
        env_context=env,
    )

    new_id = f"HAZ-{datetime.now().strftime('%y%m%d')}-{uuid.uuid4().hex[:4].upper()}"
    road_title = (
        payload.road_name
        or loc_ctx.matched_road_name
        or f"{resolved_road_class.value.replace('_', ' ').title()} Corridor"
    )
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    trace = generate_sample_telemetry_trace(acc_z_peak=payload.acc_z_g, is_bump=(payload.acc_z_g > 1.3))

    category_titles = {
        HazardType.POTHOLE: "Pothole",
        HazardType.STANDING_WATER: "Waterlogging",
        HazardType.DAMAGED_GUARDRAIL: "Guardrail Damage",
        HazardType.DEBRIS: "Fallen Tree / Road Obstacle",
        HazardType.OBSCURED_SIGN: "Broken Signage",
        HazardType.ALLIGATOR_CRACK: "Alligator Cracking",
        HazardType.LONGITUDINAL_CRACK: "Road Cracks",
        HazardType.RUTTING: "Road Rutting",
        HazardType.OTHER: "Road Distress",
    }
    label_title = (
        primary_det.bbox.label
        if (primary_det and primary_det.bbox and primary_det.bbox.label)
        else category_titles.get(ht, ht.value.replace("_", " ").title())
    )

    incident = HazardIncident(
        id=new_id,
        title=f"Detected {label_title} ({sev.value.title()})",
        hazard_type=ht,
        severity=sev,
        state=payload.state,
        city=payload.city,
        road_id="ROAD-IN-LIVE",
        road_name=road_title,
        road_class=resolved_road_class,
        latitude=payload.latitude,
        longitude=payload.longitude,
        address=f"Geotag: {payload.latitude:.4f}°N, {payload.longitude:.4f}°E ({road_title}, {payload.city}, {payload.state})",
        detected_at=now_str,
        visual_detections=detections,
        telemetry=telemetry,
        acoustic=acoustic,
        citizen_report=citizen,
        env_context=env,
        fusion=fusion,
        priority=priority,
        status="Active",
        image_url=payload.image_base64 or payload.image_url,
        annotated_image_url=(
            f"data:image/jpeg;base64,{primary_det.annotated_image_b64}"
            if (primary_det and primary_det.annotated_image_b64)
            else None
        ),
        telemetry_trace=trace,
    )

    app_state.hazards_db.insert(0, incident)
    persisted = app_state.save_persisted_citizen_hazards(app_state.hazards_db)
    if app_state.durable_storage_required() and not persisted:
        app_state.hazards_db[:] = [h for h in app_state.hazards_db if h.id != incident.id]
        app_state.refresh_work_orders()
        logger.error("Inspection hazard creation rejected because durable storage is unavailable in Vercel.")
        raise HTTPException(
            status_code=503,
            detail=app_state.durable_storage_failure_detail("Inspection hazard"),
        )

    app_state.refresh_work_orders()
    return incident
