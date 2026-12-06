"""Multi-source ingestion routes: Citizen Portal, Mobile IMU Telemetry, CCTV, and Google Maps."""

import logging
import re
import uuid
from datetime import datetime
from typing import Any, Dict, List

from fastapi import APIRouter, HTTPException

import backend.state as app_state
from backend.data.demo_data import generate_sample_telemetry_trace
from backend.models.schemas import (
    CctvFrameIngestRequest,
    CitizenReport,
    CitizenSubmissionRequest,
    CitizenTicketResponse,
    EnvironmentalContext,
    GoogleMapsAnomalyRequest,
    HazardIncident,
    HazardType,
    IngestionStreamStatus,
    MobileTelemetryIngestRequest,
    MobileTelemetryIngestResponse,
    SeverityLevel,
    TelemetrySample,
)

logger = logging.getLogger("RoadHazardAI")
router = APIRouter()


@router.post("/api/ingest/citizen-report", response_model=CitizenTicketResponse)
async def ingest_citizen_report(req: CitizenSubmissionRequest):
    """Public endpoint for citizen mobile portal submissions."""
    if app_state.postgres_available() or app_state.get_cloud_endpoint():
        app_state.sync_hazards_from_disk()
    incident, ticket = app_state.ingestion_service.process_citizen_report(req, app_state.hazards_db)
    was_merged = any(h.id == incident.id for h in app_state.hazards_db)
    if not was_merged:
        app_state.hazards_db.insert(0, incident)
    persisted = app_state.save_persisted_citizen_hazards(app_state.hazards_db)
    if app_state.durable_storage_required() and not persisted:
        if not was_merged:
            app_state.hazards_db[:] = [h for h in app_state.hazards_db if h.id != incident.id]
        app_state.refresh_work_orders()
        logger.error("Citizen report creation rejected because durable storage is unavailable in Vercel.")
        raise HTTPException(
            status_code=503,
            detail=app_state.durable_storage_failure_detail("Citizen complaint"),
        )

    app_state.refresh_work_orders()
    return ticket


@router.get("/api/ingest/citizen-report/{ticket_id}", response_model=CitizenTicketResponse)
async def get_citizen_ticket_status(ticket_id: str):
    """Public endpoint for citizens to track their report status."""
    app_state.sync_hazards_from_disk()
    ticket = app_state.ingestion_service.get_ticket_status(ticket_id, app_state.hazards_db)
    if not ticket:
        raise HTTPException(status_code=404, detail=f"Ticket '{ticket_id}' not found.")
    return ticket


@router.post("/api/ingest/cctv-feed")
async def ingest_cctv_frame(req: CctvFrameIngestRequest):
    """Webhook for Smart City / NHAI CCTV camera frame ingestion."""
    incident = app_state.ingestion_service.process_cctv_frame(req, app_state.hazards_db)
    if incident:
        app_state.hazards_db.insert(0, incident)
        app_state.save_persisted_citizen_hazards(app_state.hazards_db)
        app_state.refresh_work_orders()
        return {"status": "hazard_detected", "hazard_id": incident.id, "severity": incident.severity.value}
    return {"status": "no_hazard_detected", "message": "Frame processed, no actionable defect found."}


@router.post("/api/ingest/google-maps-traffic")
async def ingest_google_maps_anomaly(req: GoogleMapsAnomalyRequest):
    """Webhook for Google Maps / telematics traffic anomaly data."""
    incident = app_state.ingestion_service.process_google_maps_anomaly(req, app_state.hazards_db)
    if incident:
        app_state.hazards_db.insert(0, incident)
        app_state.save_persisted_citizen_hazards(app_state.hazards_db)
        app_state.refresh_work_orders()
        return {"status": "hazard_correlated", "hazard_id": incident.id, "severity": incident.severity.value}
    return {"status": "traffic_only", "message": "Speed anomaly not correlated with road surface damage."}


def _classify_imu_waveform(
    trace_dicts: List[Dict[str, Any]],
    dyn_peak: float,
    peak_jerk: float,
    iri: float,
) -> HazardType:
    """Distinguish pothole craters, rutting, alligator cracking, and minor undulations from IMU waveform shape."""
    if trace_dicts:
        active_samples = sum(1 for pt in trace_dicts if abs(float(pt.get("acc_z", 1.0)) - 1.0) >= 0.20)
        sustained_ratio = active_samples / len(trace_dicts)
        peak_count = 0
        in_peak = False
        for pt in trace_dicts:
            dev = abs(float(pt.get("acc_z", 1.0)) - 1.0)
            if not in_peak and dev >= 0.28:
                peak_count += 1
                in_peak = True
            elif in_peak and dev < 0.15:
                in_peak = False
    else:
        sustained_ratio = 0.0
        peak_count = 1 if dyn_peak >= 0.28 else 0

    if sustained_ratio >= 0.28 and (iri >= 3.8 or peak_count >= 4) and dyn_peak < 1.10:
        return HazardType.RUTTING
    if peak_count >= 2 and dyn_peak < 1.05 and peak_jerk < 15.0:
        return HazardType.ALLIGATOR_CRACK
    if dyn_peak < 0.55 and peak_jerk < 8.5 and iri < 2.8:
        return HazardType.OTHER
    return HazardType.POTHOLE


@router.post("/api/ingest/mobile-telemetry", response_model=MobileTelemetryIngestResponse)
async def ingest_mobile_telemetry(req: MobileTelemetryIngestRequest):
    """Ingests real smartphone browser IMU + GPS shock telemetry, runs fusion, and persists HazardIncident."""
    if app_state.postgres_available() or app_state.get_cloud_endpoint():
        app_state.sync_hazards_from_disk()

    now_str = (req.detected_at or "").strip() or datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    loc_ctx = app_state.location_classifier.classify(
        latitude=req.latitude,
        longitude=req.longitude,
        road_name=req.road_name,
        text=req.notes,
        state=req.state,
        city=req.city,
        explicit_road_class=req.road_class,
    )
    state_name = loc_ctx.state
    city_name = loc_ctx.city
    resolved_road_class = loc_ctx.road_class

    trace_dicts = [pt.model_dump(exclude_none=True) for pt in req.telemetry_trace]
    if trace_dicts:
        z_series = [pt.acc_z for pt in req.telemetry_trace]
        computed_iri = app_state.fusion_engine.calculate_iri_proxy(z_series, req.speed_kmh)
        iri = round(max(computed_iri, float(req.iri_roughness_m_km or 0.0)), 2)
        peak_pt = max(req.telemetry_trace, key=lambda pt: abs(pt.acc_z - 1.0))
        trace_dyn_peak = abs(peak_pt.acc_z - 1.0)
        trace_jerk_peak = max(abs(pt.vertical_jerk) for pt in req.telemetry_trace)
        acc_x_peak = round(peak_pt.acc_x, 3)
        acc_y_peak = round(peak_pt.acc_y, 3)
    else:
        trace_dyn_peak = 0.0
        trace_jerk_peak = 0.0
        acc_x_peak = 0.0
        acc_y_peak = 0.0
        iri = round(float(req.iri_roughness_m_km or 2.5), 2)

    dyn_candidates = [trace_dyn_peak]
    if req.peak_dyn_g is not None:
        dyn_candidates.append(abs(req.peak_dyn_g))
    if req.peak_acc_g is not None:
        dyn_candidates.append(abs(req.peak_acc_g - 1.0))
    dyn_peak = max(dyn_candidates)
    peak_jerk = max(trace_jerk_peak, abs(req.peak_jerk_g_s or 0.0))
    acc_z_g = round(1.0 + dyn_peak, 3)

    if not trace_dicts:
        trace_dicts = generate_sample_telemetry_trace(acc_z_peak=acc_z_g, is_bump=(dyn_peak >= 0.30))

    telemetry = TelemetrySample(
        timestamp=now_str,
        latitude=req.latitude,
        longitude=req.longitude,
        speed_kmh=round(req.speed_kmh, 1),
        acc_x_g=acc_x_peak,
        acc_y_g=acc_y_peak,
        acc_z_g=acc_z_g,
        vertical_jerk_g_s=round(peak_jerk, 2),
        iri_roughness_m_km=iri,
    )

    citizen = None
    if req.notes and req.notes.strip():
        urgency = 5 if dyn_peak >= 1.25 else (4 if dyn_peak >= 0.70 else 3)
        citizen = CitizenReport(
            report_id=req.ride_id or f"MOBILE-IMU-{datetime.now().strftime('%y%m%d%H%M%S')}",
            timestamp=now_str,
            text_content=req.notes.strip(),
            reporter_urgency=urgency,
            source="Mobile_IMU_GPS_Capture",
            citizen_category="Smartphone Telemetry Probe",
        )

    env = EnvironmentalContext(
        temperature_c=loc_ctx.temperature_c,
        precipitation_mm=loc_ctx.precipitation_mm,
        freeze_thaw_cycles_24h=loc_ctx.freeze_thaw_cycles_24h,
        aadt_traffic_volume=loc_ctx.aadt_traffic_volume,
        is_emergency_route=loc_ctx.is_emergency_route,
        is_public_transit_corridor=loc_ctx.is_public_transit_corridor,
    )

    if dyn_peak >= 1.35 or peak_jerk >= 18.0 or (dyn_peak >= 1.0 and peak_jerk >= 14.0):
        imu_sev = SeverityLevel.CRITICAL
    elif dyn_peak >= 0.75 or peak_jerk >= 11.0:
        imu_sev = SeverityLevel.HIGH
    elif dyn_peak >= 0.40 or peak_jerk >= 6.0:
        imu_sev = SeverityLevel.MEDIUM
    else:
        imu_sev = SeverityLevel.LOW

    # Cross-modal merge: if a citizen photo/visual hazard already exists within 50m, corroborate & merge
    nearby_visual = app_state.ingestion_service.find_nearby_citizen_or_visual_hazard(
        app_state.hazards_db,
        req.latitude,
        req.longitude,
        max_distance_km=0.05,
    )
    if nearby_visual is not None:
        primary_det = nearby_visual.visual_detections[0] if nearby_visual.visual_detections else None
        merged_env = nearby_visual.env_context or env
        merged_fusion = app_state.fusion_engine.fuse(
            visual=primary_det,
            telemetry=telemetry,
            acoustic=nearby_visual.acoustic,
            citizen_report=nearby_visual.citizen_report,
            env_context=merged_env,
            roboflow_only_mode=False,
            imu_only_mode=(primary_det is None),
        )
        sev_rank = {
            SeverityLevel.LOW: 1,
            SeverityLevel.MEDIUM: 2,
            SeverityLevel.HIGH: 3,
            SeverityLevel.CRITICAL: 4,
        }
        merged_sev = (
            SeverityLevel.LOW
            if merged_fusion.is_false_positive
            else max(nearby_visual.severity, imu_sev, key=lambda s: sev_rank[s])
        )
        merged_priority = app_state.prioritization_engine.calculate_priority_metrics(
            hazard_type=nearby_visual.hazard_type,
            severity=merged_sev,
            fusion=merged_fusion,
            road_class=nearby_visual.road_class,
            env_context=merged_env,
        )

        nearby_visual.telemetry = telemetry
        nearby_visual.telemetry_trace = trace_dicts
        nearby_visual.fusion = merged_fusion
        nearby_visual.severity = merged_sev
        nearby_visual.priority = merged_priority
        nearby_visual.title = (
            f"Corroborated {nearby_visual.hazard_type.value.replace('_', ' ').title()}: "
            f"Photo + Mobile IMU ({merged_sev.value.title()} • {acc_z_g:.2f}g)"
        )

        persisted = app_state.save_persisted_citizen_hazards(app_state.hazards_db)
        if app_state.durable_storage_required() and not persisted:
            logger.error("Mobile telemetry merge rejected because durable storage is unavailable in Vercel.")
            raise HTTPException(
                status_code=503,
                detail=app_state.durable_storage_failure_detail("Mobile telemetry hazard"),
            )

        app_state.refresh_work_orders()
        app_state.ingestion_service.record_mobile_telemetry_event(merged_fusion.is_false_positive, now_str)
        logger.info(
            f"Mobile telemetry merged with citizen/visual hazard {nearby_visual.id} ({merged_sev.value}, {acc_z_g:.2f}g)"
        )
        return MobileTelemetryIngestResponse(
            status="merged_corroborated",
            hazard_id=nearby_visual.id,
            severity=nearby_visual.severity.value,
            hazard_type=nearby_visual.hazard_type.value,
            risk_score=nearby_visual.priority.raw_risk_score,
            iri_roughness_m_km=iri,
            inertial_score=merged_fusion.inertial_score,
            fused_confidence=merged_fusion.fused_confidence,
            physical_depth_cm=merged_fusion.physical_depth_cm,
            estimated_repair_cost_inr=nearby_visual.priority.estimated_repair_cost_usd,
            is_false_positive=merged_fusion.is_false_positive,
            incident=nearby_visual,
        )

    fusion = app_state.fusion_engine.fuse(
        visual=None,
        telemetry=telemetry,
        acoustic=None,
        citizen_report=citizen,
        env_context=env,
        imu_only_mode=True,
    )

    ht = req.hazard_type or _classify_imu_waveform(trace_dicts, dyn_peak, peak_jerk, iri)
    sev = SeverityLevel.LOW if fusion.is_false_positive else imu_sev

    # IMU-to-IMU deduplication: if an active IMU hazard already exists within 30m, corroborate & boost confidence
    if not fusion.is_false_positive:
        nearby_imu = app_state.ingestion_service.find_nearby_imu_hazard(
            app_state.hazards_db,
            req.latitude,
            req.longitude,
            max_distance_km=0.03,
        )
        if nearby_imu is not None:
            pass_match = re.search(r"(\d+)x Confirmed", nearby_imu.title or "")
            passes = (int(pass_match.group(1)) if pass_match else 1) + 1
            sev_rank = {
                SeverityLevel.LOW: 1,
                SeverityLevel.MEDIUM: 2,
                SeverityLevel.HIGH: 3,
                SeverityLevel.CRITICAL: 4,
            }
            merged_sev = max(nearby_imu.severity, sev, key=lambda s: sev_rank[s])
            prev_z = nearby_imu.telemetry.acc_z_g if nearby_imu.telemetry else 1.0
            if acc_z_g >= prev_z:
                nearby_imu.telemetry = telemetry
                nearby_imu.telemetry_trace = trace_dicts
            peak_z = max(prev_z, acc_z_g)

            nearby_imu.fusion.inertial_score = round(max(nearby_imu.fusion.inertial_score, fusion.inertial_score), 2)
            nearby_imu.fusion.fused_confidence = round(
                min(1.0, max(nearby_imu.fusion.fused_confidence, fusion.fused_confidence) + 0.08),
                3,
            )
            nearby_imu.fusion.physical_depth_cm = round(max(nearby_imu.fusion.physical_depth_cm, fusion.physical_depth_cm), 1)
            nearby_imu.fusion.physical_area_sqm = round(max(nearby_imu.fusion.physical_area_sqm, fusion.physical_area_sqm), 2)
            nearby_imu.severity = merged_sev
            nearby_imu.priority = app_state.prioritization_engine.calculate_priority_metrics(
                hazard_type=nearby_imu.hazard_type,
                severity=merged_sev,
                fusion=nearby_imu.fusion,
                road_class=nearby_imu.road_class,
                env_context=nearby_imu.env_context or env,
            )
            nearby_imu.title = (
                f"Mobile IMU {nearby_imu.hazard_type.value.replace('_', ' ').title()} "
                f"({merged_sev.value.title()} • {peak_z:.2f}g • {passes}x Confirmed)"
            )

            persisted = app_state.save_persisted_citizen_hazards(app_state.hazards_db)
            if app_state.durable_storage_required() and not persisted:
                logger.error("Mobile telemetry IMU deduplication rejected because durable storage is unavailable in Vercel.")
                raise HTTPException(
                    status_code=503,
                    detail=app_state.durable_storage_failure_detail("Mobile telemetry hazard"),
                )

            app_state.refresh_work_orders()
            app_state.ingestion_service.record_mobile_telemetry_event(False, now_str)
            return MobileTelemetryIngestResponse(
                status="merged_corroborated",
                hazard_id=nearby_imu.id,
                severity=nearby_imu.severity.value,
                hazard_type=nearby_imu.hazard_type.value,
                risk_score=nearby_imu.priority.raw_risk_score,
                iri_roughness_m_km=iri,
                inertial_score=nearby_imu.fusion.inertial_score,
                fused_confidence=nearby_imu.fusion.fused_confidence,
                physical_depth_cm=nearby_imu.fusion.physical_depth_cm,
                estimated_repair_cost_inr=nearby_imu.priority.estimated_repair_cost_usd,
                is_false_positive=False,
                incident=nearby_imu,
            )

    priority = app_state.prioritization_engine.calculate_priority_metrics(
        hazard_type=ht,
        severity=sev,
        fusion=fusion,
        road_class=resolved_road_class,
        env_context=env,
    )

    new_id = f"HAZ-{datetime.now().strftime('%y%m%d')}-{uuid.uuid4().hex[:4].upper()}"
    road_title = (
        (req.road_name or "").strip()
        or loc_ctx.matched_road_name
        or f"Mobile IMU Patrol ({city_name})"
    )
    acc_note = f" • ±{req.gps_accuracy_m:.0f}m GPS" if req.gps_accuracy_m is not None else ""
    speed_note = f" @ {req.speed_kmh:.1f} km/h"
    if req.bypass_speed_gate and req.speed_kmh <= 5.0:
        speed_note += " [Bench Test]"

    incident = HazardIncident(
        id=new_id,
        title=f"Mobile IMU {ht.value.replace('_', ' ').title()} ({sev.value.title()} • {acc_z_g:.2f}g)",
        hazard_type=ht,
        severity=sev,
        state=state_name,
        city=city_name,
        road_id=f"ROAD-IMU-{(req.device_id or 'PROBE').upper()[:12]}",
        road_name=road_title,
        road_class=resolved_road_class,
        latitude=req.latitude,
        longitude=req.longitude,
        address=f"Mobile IMU GPS: {req.latitude:.5f}°N, {req.longitude:.5f}°E ({road_title}, {city_name}, {state_name}{speed_note}{acc_note})",
        detected_at=now_str,
        visual_detections=[],
        telemetry=telemetry,
        acoustic=None,
        citizen_report=citizen,
        env_context=env,
        fusion=fusion,
        priority=priority,
        status="Active",
        image_url=None,
        annotated_image_url=None,
        telemetry_trace=trace_dicts,
    )

    app_state.hazards_db.insert(0, incident)
    persisted = app_state.save_persisted_citizen_hazards(app_state.hazards_db)
    if app_state.durable_storage_required() and not persisted:
        app_state.hazards_db[:] = [h for h in app_state.hazards_db if h.id != incident.id]
        app_state.refresh_work_orders()
        logger.error("Mobile telemetry hazard creation rejected because durable storage is unavailable in Vercel.")
        raise HTTPException(
            status_code=503,
            detail=app_state.durable_storage_failure_detail("Mobile telemetry hazard"),
        )

    app_state.refresh_work_orders()
    app_state.ingestion_service.record_mobile_telemetry_event(fusion.is_false_positive, now_str)
    logger.info(
        f"Mobile telemetry ingested: {new_id} ({sev.value}, {acc_z_g:.2f}g, jerk={peak_jerk:.1f}g/s, iri={iri}) in {city_name}, {state_name}"
    )

    return MobileTelemetryIngestResponse(
        status="filtered_noise" if fusion.is_false_positive else "hazard_detected",
        hazard_id=new_id,
        severity=sev.value,
        hazard_type=ht.value,
        risk_score=priority.raw_risk_score,
        iri_roughness_m_km=iri,
        inertial_score=fusion.inertial_score,
        fused_confidence=fusion.fused_confidence,
        physical_depth_cm=fusion.physical_depth_cm,
        estimated_repair_cost_inr=priority.estimated_repair_cost_usd,
        is_false_positive=fusion.is_false_positive,
        incident=incident,
    )


@router.get("/api/ingest/streams", response_model=List[IngestionStreamStatus])
async def list_ingestion_streams():
    """Returns status of all active ingestion feeds."""
    return app_state.ingestion_service.get_stream_statuses()
