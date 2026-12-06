"""
Integration tests for FastAPI endpoints (Multi-State India & ₹ INR).
"""

import pytest
from fastapi.testclient import TestClient
from backend.main import app


@pytest.fixture(autouse=True)
def client():
    c = TestClient(app)
    c.post("/api/hazards/seed-demo")
    return c


def clear_cloud_storage_env(monkeypatch):
    for key in (
        "DATABASE_URL",
        "POSTGRES_URL",
        "POSTGRES_PRISMA_URL",
        "POSTGRES_URL_NON_POOLING",
        "CLOUD_DB_URL",
        "ALLOW_SERVERLESS_FILE_STORAGE",
    ):
        monkeypatch.delenv(key, raising=False)


def test_health_check(client):
    response = client.get("/api/health")
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "healthy"
    assert data["service"] == "SadakSuraksha-AI"
    assert "INR" in data["currency"]
    assert "storage_backend" in data
    assert "persistent_storage_configured" in data
    assert "durable_storage_required" in data
    assert data["active_incidents"] >= 0


def test_list_states(client):
    response = client.get("/api/states")
    assert response.status_code == 200
    states = response.json()
    assert len(states) >= 4
    state_names = [s["state"] for s in states]
    assert "Karnataka" in state_names
    assert "Maharashtra" in state_names


def test_list_hazards_with_state_filter(client):
    # Test Maharashtra filter
    response = client.get("/api/hazards?state=Maharashtra")
    assert response.status_code == 200
    hazards = response.json()
    assert len(hazards) > 0
    for h in hazards:
        assert h["state"] == "Maharashtra"


def test_multimodal_inspection_endpoint(client):
    payload = {
        "latitude": 19.1136,
        "longitude": 72.8697,
        "state": "Maharashtra",
        "city": "Mumbai",
        "speed_kmh": 45.0,
        "acc_z_g": 2.85,
        "vertical_jerk": 14.2,
        "acoustic_db": 80.0,
        "citizen_text": "Live test incident on Western Express Highway.",
        "road_class": "hospital_corridor",
        "road_name": "WEH Medical Corridor",
    }
    response = client.post("/api/hazards/inspect", json=payload)
    assert response.status_code == 200
    data = response.json()
    assert data["id"].startswith("HAZ-")
    assert data["state"] == "Maharashtra"
    assert data["priority"]["raw_risk_score"] > 50.0
    assert data["priority"]["estimated_repair_cost_usd"] > 1000.0  # In ₹ INR


def test_work_orders_generation(client):
    response = client.post("/api/work-orders/generate")
    assert response.status_code == 200
    work_orders = response.json()
    assert len(work_orders) > 0
    assert "id" in work_orders[0]


def test_copilot_chat(client):
    payload = {
        "prompt": "Which hazards pose the greatest risk to emergency hospital transit corridors in Maharashtra?",
        "state_filter": "Maharashtra",
    }
    response = client.post("/api/copilot/chat", json=payload)
    assert response.status_code == 200
    data = response.json()
    assert len(data["answer"]) > 20
    assert "referenced_hazards" in data


def test_citizen_report_submission(client):
    payload = {
        "latitude": 12.9716,
        "longitude": 77.5946,
        "state": "Karnataka",
        "city": "Bengaluru",
        "category": "pothole",
        "severity_self_report": 4,
        "description": "Large pothole near MG Road metro station causing traffic jam.",
        "reporter_name": "Test Citizen",
        "reporter_phone": "9876543210",
    }
    response = client.post("/api/ingest/citizen-report", json=payload)
    assert response.status_code == 200
    data = response.json()
    assert data["ticket_id"].startswith("CITIZEN-SURAKSHA-")
    assert data["ai_verified"] is True
    assert data["ai_risk_score"] > 0
    assert data["estimated_repair_cost_inr"] > 0


def test_citizen_ticket_tracking(client):
    # First submit a report
    payload = {
        "latitude": 19.0760,
        "longitude": 72.8777,
        "state": "Maharashtra",
        "city": "Mumbai",
        "category": "waterlogging",
        "severity_self_report": 5,
        "description": "Severe waterlogging hiding deep pothole.",
        "reporter_name": "Mumbai Citizen",
    }
    submit_res = client.post("/api/ingest/citizen-report", json=payload)
    ticket_id = submit_res.json()["ticket_id"]

    # Then track it
    track_res = client.get(f"/api/ingest/citizen-report/{ticket_id}")
    assert track_res.status_code == 200
    assert track_res.json()["ticket_id"] == ticket_id


def test_cctv_feed_ingestion(client):
    payload = {
        "camera_id": "CCTV-KA-TOLL-01",
        "camera_name": "NHAI Electronic City Toll Camera",
        "location_lat": 12.8430,
        "location_lng": 77.6630,
        "state": "Karnataka",
        "city": "Bengaluru",
        "road_name": "NH-44 Electronic City Toll",
        "road_class": "interstate",
    }
    response = client.post("/api/ingest/cctv-feed", json=payload)
    assert response.status_code == 200
    assert "status" in response.json()


def test_google_maps_anomaly_ingestion(client):
    payload = {
        "latitude": 12.9340,
        "longitude": 77.6080,
        "state": "Karnataka",
        "city": "Bengaluru",
        "road_name": "Hosur Road",
        "avg_speed_kmh": 15.0,
        "expected_speed_kmh": 50.0,
        "speed_drop_percent": 70.0,
        "congestion_level": "severe",
        "probe_vehicle_count": 25,
        "avg_vertical_roughness_g": 2.4,
    }
    response = client.post("/api/ingest/google-maps-traffic", json=payload)
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "hazard_correlated"
    assert "hazard_id" in data


def test_ingestion_streams_list(client):
    response = client.get("/api/ingest/streams")
    assert response.status_code == 200
    streams = response.json()
    assert len(streams) >= 5
    source_types = [s["source_type"] for s in streams]
    assert "cctv_feed" in source_types
    assert "citizen_mobile" in source_types
    assert "google_maps_traffic" in source_types


def test_html_routes_serving(client):
    # Gateway at root
    res_root = client.get("/")
    assert res_root.status_code == 200
    assert "text/html" in res_root.headers.get("content-type", "")

    # Login gateway
    res_login = client.get("/login")
    assert res_login.status_code == 200
    assert "text/html" in res_login.headers.get("content-type", "")

    # Official Command Center Dashboard
    res_dash = client.get("/dashboard")
    assert res_dash.status_code == 200
    assert "text/html" in res_dash.headers.get("content-type", "")

    # Citizen Reporting Portal
    res_report = client.get("/report")
    assert res_report.status_code == 200
    assert "text/html" in res_report.headers.get("content-type", "")


def test_road_forecasts_endpoint(client):
    res = client.get("/api/forecast/roads")
    assert res.status_code == 200
    items = res.json()
    assert len(items) >= 6
    assert any("Jaipur" in item["location"] for item in items)
    assert any("Bengaluru" in item["location"] for item in items)

    # Test state filter
    res_ka = client.get("/api/forecast/roads?state=Karnataka")
    assert res_ka.status_code == 200
    ka_items = res_ka.json()
    assert all(item["state"] == "Karnataka" for item in ka_items)

    # Test summary
    res_sum = client.get("/api/forecast/summary")
    assert res_sum.status_code == 200
    sum_data = res_sum.json()
    assert sum_data["high_risk_corridors_count"] > 0
    assert sum_data["estimated_prevention_savings_inr"] > 0


def test_forecast_simulation_run(client):
    res = client.post("/api/forecast/run")
    assert res.status_code == 200
    items = res.json()
    assert len(items) >= 6
    for item in items:
        assert 0 <= item["forecast_score"] <= 100
        assert item["forecast_risk"] in ["Critical", "High", "Medium", "Low"]


def test_multiple_citizen_reports_persistence_and_work_order_sync(client):
    # Reset clears citizen reports; demo hazards are always restored by sync
    client.post("/api/hazards/reset")

    # After reset, only demo hazards remain — capture this as the baseline
    hazards_before = client.get("/api/hazards").json()
    baseline_count = len(hazards_before)
    assert baseline_count >= 0  # May be 0 (empty demo) or many; just capture it

    # 1. Submit First Complaint (Mumbai — a city with no demo hazards in test DB)
    sub1 = {
        "latitude": 19.0760,
        "longitude": 72.8777,
        "state": "Maharashtra",
        "city": "Mumbai",
        "category": "pothole",
        "severity_self_report": 4,
        "description": "Deep pothole on Western Express Highway.",
        "reporter_name": "Rohan Sharma",
        "road_name": "WEH Bandra Flyover"
    }
    r1 = client.post("/api/ingest/citizen-report", json=sub1)
    assert r1.status_code == 200
    ticket1 = r1.json()["ticket_id"]
    hazard1_id = r1.json()["hazard_id"]

    # 2. Verify total count grew by exactly 1 (one new citizen report added on top of demo data)
    hazards_mid = client.get("/api/hazards").json()
    assert len(hazards_mid) == baseline_count + 1
    ids_mid = [h["id"] for h in hazards_mid]
    assert hazard1_id in ids_mid

    # 3. Verify Work Order was generated for the citizen report
    work_orders_mid = client.get("/api/work-orders").json()
    assert len(work_orders_mid) >= 1
    assert any(hazard1_id in wo.get("target_hazard_ids", []) for wo in work_orders_mid)

    # 4. Submit Second Complaint (Bengaluru)
    sub2 = {
        "latitude": 12.9716,
        "longitude": 77.5946,
        "state": "Karnataka",
        "city": "Bengaluru",
        "category": "alligator_cracking",
        "severity_self_report": 5,
        "description": "Cracked pavement on Outer Ring Road.",
        "reporter_name": "Priya Nair",
        "road_name": "ORR Bellandur"
    }
    r2 = client.post("/api/ingest/citizen-report", json=sub2)
    assert r2.status_code == 200
    hazard2_id = r2.json()["hazard_id"]

    # 5. Verify BOTH citizen complaints persist (total = baseline + 2)
    hazards_after = client.get("/api/hazards").json()
    assert len(hazards_after) == baseline_count + 2
    ids_after = [h["id"] for h in hazards_after]
    assert hazard1_id in ids_after
    assert hazard2_id in ids_after

    # 6. Verify the new citizen reports appear in their respective state filters
    #    (using the specific citizen hazard IDs to be resilient to demo data in same state)
    hazards_mh = client.get("/api/hazards?state=Maharashtra").json()
    mh_ids = [h["id"] for h in hazards_mh]
    assert hazard1_id in mh_ids
    assert any(h["city"] == "Mumbai" and h["id"] == hazard1_id for h in hazards_mh)

    hazards_ka = client.get("/api/hazards?state=Karnataka").json()
    ka_ids = [h["id"] for h in hazards_ka]
    assert hazard2_id in ka_ids
    assert any(h["city"] == "Bengaluru" and h["id"] == hazard2_id for h in hazards_ka)


def test_delete_individual_hazard_report(client):
    # 1. Submit a test report
    sub = {
        "latitude": 13.0827,
        "longitude": 80.2707,
        "state": "Tamil Nadu",
        "city": "Chennai",
        "category": "debris",
        "severity_self_report": 3,
        "description": "Fallen branch blocking Mount Road lane.",
        "reporter_name": "Karthik Raja",
        "road_name": "Anna Salai Mount Road"
    }
    res = client.post("/api/ingest/citizen-report", json=sub)
    assert res.status_code == 200
    hid = res.json()["hazard_id"]

    # 2. Confirm it is present in hazards list
    hazards = client.get("/api/hazards?state=Tamil Nadu").json()
    assert any(h["id"] == hid for h in hazards)

    # 3. Delete the report
    del_res = client.delete(f"/api/hazards/{hid}")
    assert del_res.status_code == 200
    assert del_res.json()["status"] == "success"
    assert del_res.json()["deleted_hazard_id"] == hid

    # 4. Verify it is gone from hazards list
    hazards_after = client.get("/api/hazards?state=Tamil Nadu").json()
    assert not any(h["id"] == hid for h in hazards_after)


def test_delete_work_order(client):
    # 1. Fetch work orders
    wos = client.get("/api/work-orders").json()
    assert len(wos) > 0
    target_wo_id = wos[0]["id"]
    initial_count = len(wos)

    # 2. Delete the first work order
    del_res = client.delete(f"/api/work-orders/{target_wo_id}")
    assert del_res.status_code == 200
    assert del_res.json()["status"] == "success"
    assert del_res.json()["deleted_order_id"] == target_wo_id

    # 3. Verify it is removed from work orders list
    wos_after = client.get("/api/work-orders").json()
    assert len(wos_after) == initial_count - 1
    assert not any(wo["id"] == target_wo_id for wo in wos_after)


def test_vercel_without_cloud_rejects_unpersisted_citizen_report(client, monkeypatch):
    """On Vercel without a cloud DB, citizen reports should still succeed via /tmp fallback storage.
    Previously returned 503 because /tmp was incorrectly excluded from get_storage_paths() on Vercel.
    """
    monkeypatch.setenv("VERCEL", "1")
    monkeypatch.delenv("VERCEL_ENV", raising=False)
    clear_cloud_storage_env(monkeypatch)

    client.post("/api/hazards/reset")
    payload = {
        "latitude": 28.6139,
        "longitude": 77.2090,
        "state": "Delhi NCR",
        "city": "New Delhi",
        "category": "pothole",
        "severity_self_report": 4,
        "description": "Fresh Vercel-mode citizen complaint.",
        "reporter_name": "Deployment Test",
        "road_name": "Kartavya Path",
    }

    # /tmp is always writable — submission must succeed with 200
    submit_res = client.post("/api/ingest/citizen-report", json=payload)
    assert submit_res.status_code == 200
    assert "ticket_id" in submit_res.json()

    hazards_res = client.get("/api/hazards")
    assert hazards_res.status_code == 200
    assert len(hazards_res.json()) == 1


def test_vercel_without_cloud_rejects_unpersisted_inspection_create(client, monkeypatch):
    """On Vercel without a cloud DB, inspection creates should still succeed via /tmp fallback storage."""
    client.post("/api/hazards/reset")
    monkeypatch.setenv("VERCEL", "1")
    monkeypatch.delenv("VERCEL_ENV", raising=False)
    clear_cloud_storage_env(monkeypatch)

    payload = {
        "latitude": 19.1136,
        "longitude": 72.8697,
        "state": "Maharashtra",
        "city": "Mumbai",
        "speed_kmh": 45.0,
        "acc_z_g": 2.85,
        "vertical_jerk": 14.2,
        "acoustic_db": 80.0,
        "citizen_text": "Live inspection should succeed with /tmp fallback.",
        "road_class": "hospital_corridor",
        "road_name": "WEH Medical Corridor",
    }

    # /tmp is always writable — inspection create must succeed with 200
    response = client.post("/api/hazards/inspect", json=payload)
    assert response.status_code == 200
    assert "id" in response.json()

    hazards_res = client.get("/api/hazards")
    assert hazards_res.status_code == 200
    assert len(hazards_res.json()) == 1


def test_vercel_without_cloud_rolls_back_unpersisted_hazard_delete(client, monkeypatch):
    """On Vercel without a cloud DB, hazard deletes should succeed via /tmp fallback storage."""
    client.post("/api/hazards/reset")
    payload = {
        "latitude": 13.0827,
        "longitude": 80.2707,
        "state": "Tamil Nadu",
        "city": "Chennai",
        "category": "debris",
        "severity_self_report": 3,
        "description": "Temporary local report used to verify Vercel delete via /tmp.",
        "reporter_name": "Deployment Test",
        "road_name": "Anna Salai Mount Road",
    }
    create_res = client.post("/api/ingest/citizen-report", json=payload)
    assert create_res.status_code == 200
    hazard_id = create_res.json()["hazard_id"]

    monkeypatch.setenv("VERCEL", "1")
    monkeypatch.delenv("VERCEL_ENV", raising=False)
    clear_cloud_storage_env(monkeypatch)

    # /tmp is always writable — delete must succeed with 200
    delete_res = client.delete(f"/api/hazards/{hazard_id}")
    assert delete_res.status_code == 200
    assert delete_res.json()["status"] == "success"

    # Hazard must be gone after delete
    hazards_res = client.get("/api/hazards?state=Tamil Nadu")
    assert hazards_res.status_code == 200
    assert not any(h["id"] == hazard_id for h in hazards_res.json())


def test_vercel_without_cloud_rolls_back_unpersisted_work_order_delete(client, monkeypatch):
    work_orders = client.get("/api/work-orders").json()
    assert len(work_orders) > 0
    work_order_id = work_orders[0]["id"]

    monkeypatch.setenv("VERCEL", "1")
    monkeypatch.setenv("STRICT_DURABLE_STORAGE", "1")
    monkeypatch.delenv("VERCEL_ENV", raising=False)
    clear_cloud_storage_env(monkeypatch)

    delete_res = client.delete(f"/api/work-orders/{work_order_id}")
    assert delete_res.status_code == 503
    assert "storage is not configured" in delete_res.json()["detail"]

    work_orders_after = client.get("/api/work-orders").json()
    assert any(wo["id"] == work_order_id for wo in work_orders_after)


def test_capture_page_route_served(client):
    res_capture = client.get("/capture")
    assert res_capture.status_code == 200
    assert "text/html" in res_capture.headers.get("content-type", "")
    html = res_capture.text
    assert "DeviceMotionEvent" in html
    assert "watchPosition" in html
    assert "/api/ingest/mobile-telemetry" in html


def test_mobile_telemetry_ingest_fuses_persists_and_shows_on_dashboard(client):
    client.post("/api/hazards/reset")

    trace = []
    for i in range(25):
        t = round(i * 0.1, 2)
        acc_z = 2.65 if i == 18 else (1.45 if i == 19 else 1.01)
        jerk = 15.2 if i == 18 else (6.5 if i == 19 else 0.3)
        trace.append({
            "time_sec": t,
            "acc_x": 0.12 if i == 18 else 0.02,
            "acc_y": 0.08 if i == 18 else 0.01,
            "acc_z": acc_z,
            "vertical_jerk": jerk,
        })

    payload = {
        "latitude": 19.0760,
        "longitude": 72.8777,
        "road_name": "Western Express Highway Probe",
        "road_class": "arterial",
        "speed_kmh": 42.5,
        "gps_accuracy_m": 6.0,
        "peak_acc_g": 2.65,
        "peak_dyn_g": 1.65,
        "peak_jerk_g_s": 15.2,
        "telemetry_trace": trace,
        "ride_id": "RIDE-TEST-001",
    }

    res = client.post("/api/ingest/mobile-telemetry", json=payload)
    assert res.status_code == 200
    data = res.json()
    assert data["status"] == "hazard_detected"
    assert data["hazard_id"].startswith("HAZ-")
    assert data["severity"] in ("critical", "high")
    assert data["is_false_positive"] is False
    assert data["fused_confidence"] >= 0.75
    assert data["risk_score"] > 50.0

    incident = data["incident"]
    assert incident["state"] == "Maharashtra"
    assert incident["city"] == "Mumbai"
    assert incident["telemetry"]["acc_z_g"] >= 2.65
    assert incident["telemetry"]["vertical_jerk_g_s"] >= 15.0
    assert len(incident["telemetry_trace"]) == len(trace)

    # Confirm persisted incident appears on /dashboard API (/api/hazards) & generates work order
    hazards_res = client.get("/api/hazards?state=Maharashtra")
    assert hazards_res.status_code == 200
    hazards = hazards_res.json()
    matched = [h for h in hazards if h["id"] == data["hazard_id"]]
    assert len(matched) == 1
    assert len(matched[0]["telemetry_trace"]) == len(trace)

    wos_res = client.get("/api/work-orders?state=Maharashtra")
    assert wos_res.status_code == 200
    assert any(data["hazard_id"] in wo.get("target_hazard_ids", []) for wo in wos_res.json())

    streams_res = client.get("/api/ingest/streams")
    assert streams_res.status_code == 200
    probe_streams = [s for s in streams_res.json() if s["source_id"] == "MOBILE-IMU-PROBE-01"]
    assert len(probe_streams) == 1
    assert probe_streams[0]["hazards_detected"] >= 1


def test_mobile_telemetry_low_amplitude_noise_filtered(client):
    client.post("/api/hazards/reset")
    trace = [
        {"time_sec": round(i * 0.1, 2), "acc_x": 0.01, "acc_y": 0.01, "acc_z": 1.03, "vertical_jerk": 0.4}
        for i in range(15)
    ]
    payload = {
        "latitude": 12.9716,
        "longitude": 77.5946,
        "speed_kmh": 30.0,
        "peak_acc_g": 1.03,
        "peak_dyn_g": 0.03,
        "peak_jerk_g_s": 0.4,
        "telemetry_trace": trace,
    }
    res = client.post("/api/ingest/mobile-telemetry", json=payload)
    assert res.status_code == 200
    data = res.json()
    assert data["status"] == "filtered_noise"
    assert data["is_false_positive"] is True
    client.post("/api/hazards/reset")


def _tiny_test_image_b64() -> str:
    import base64
    from io import BytesIO
    from PIL import Image

    img = Image.new("RGB", (64, 64), color=(60, 65, 70))
    buf = BytesIO()
    img.save(buf, format="JPEG")
    return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode("utf-8")


def test_cross_modal_merge_imu_first_then_citizen_photo(client):
    client.post("/api/hazards/reset")
    trace = [
        {
            "time_sec": round(i * 0.1, 2),
            "acc_x": 0.10,
            "acc_y": 0.06,
            "acc_z": 2.45 if i == 12 else 1.01,
            "vertical_jerk": 13.8 if i == 12 else 0.3,
        }
        for i in range(20)
    ]
    imu_res = client.post("/api/ingest/mobile-telemetry", json={
        "latitude": 12.9716,
        "longitude": 77.5946,
        "road_name": "MG Road Bengaluru",
        "speed_kmh": 38.0,
        "peak_acc_g": 2.45,
        "peak_dyn_g": 1.45,
        "peak_jerk_g_s": 13.8,
        "telemetry_trace": trace,
    })
    assert imu_res.status_code == 200
    imu_hid = imu_res.json()["hazard_id"]

    photo_b64 = _tiny_test_image_b64()
    cit_res = client.post("/api/ingest/citizen-report", json={
        "latitude": 12.97175,
        "longitude": 77.5947,
        "state": "Karnataka",
        "city": "Bengaluru",
        "category": "pothole",
        "severity_self_report": 4,
        "description": "Passerby photo of the same pothole.",
        "reporter_name": "Passerby Amit",
        "image_base64": photo_b64,
    })
    assert cit_res.status_code == 200
    cit_data = cit_res.json()
    assert cit_data["hazard_id"] == imu_hid
    assert "Corroborated" in cit_data["message"] or "corroborated" in cit_data["message"].lower()

    hazards = client.get("/api/hazards").json()
    assert len(hazards) == 1
    merged = hazards[0]
    assert merged["id"] == imu_hid
    assert "Corroborated" in merged["title"]
    assert merged["image_url"] == photo_b64
    assert merged["citizen_report"] is not None
    assert len(merged["telemetry_trace"]) == len(trace)
    assert merged["telemetry"]["acc_z_g"] >= 2.45
    client.post("/api/hazards/reset")


def test_cross_modal_merge_citizen_photo_first_then_imu(client):
    client.post("/api/hazards/reset")
    photo_b64 = _tiny_test_image_b64()
    cit_res = client.post("/api/ingest/citizen-report", json={
        "latitude": 19.0760,
        "longitude": 72.8777,
        "state": "Maharashtra",
        "city": "Mumbai",
        "category": "pothole",
        "severity_self_report": 3,
        "description": "Pothole spotted near junction.",
        "reporter_name": "Passerby Sneha",
        "image_base64": photo_b64,
        "road_name": "LBS Marg",
    })
    assert cit_res.status_code == 200
    cit_hid = cit_res.json()["hazard_id"]

    trace = [
        {
            "time_sec": round(i * 0.1, 2),
            "acc_x": 0.14,
            "acc_y": 0.09,
            "acc_z": 2.72 if i == 10 else 1.02,
            "vertical_jerk": 16.4 if i == 10 else 0.4,
        }
        for i in range(18)
    ]
    imu_res = client.post("/api/ingest/mobile-telemetry", json={
        "latitude": 19.0761,
        "longitude": 72.8778,
        "speed_kmh": 44.0,
        "peak_acc_g": 2.72,
        "peak_dyn_g": 1.72,
        "peak_jerk_g_s": 16.4,
        "telemetry_trace": trace,
    })
    assert imu_res.status_code == 200
    imu_data = imu_res.json()
    assert imu_data["status"] == "merged_corroborated"
    assert imu_data["hazard_id"] == cit_hid

    hazards = client.get("/api/hazards").json()
    assert len(hazards) == 1
    merged = hazards[0]
    assert merged["id"] == cit_hid
    assert "Corroborated" in merged["title"]
    assert merged["image_url"] == photo_b64
    assert merged["telemetry"]["acc_z_g"] >= 2.72
    assert len(merged["telemetry_trace"]) == len(trace)
    client.post("/api/hazards/reset")


def test_mobile_telemetry_waveform_classifies_rutting_and_alligator_crack(client):
    client.post("/api/hazards/reset")

    # 1. Sustained multi-peak rough oscillation -> rutting
    rut_trace = [
        {
            "time_sec": round(i * 0.1, 2),
            "acc_x": 0.05,
            "acc_y": 0.05,
            "acc_z": 1.65 if i % 3 == 0 else (0.65 if i % 3 == 1 else 1.25),
            "vertical_jerk": 7.5 if i % 3 == 0 else 3.0,
        }
        for i in range(25)
    ]
    rut_res = client.post("/api/ingest/mobile-telemetry", json={
        "latitude": 12.9716,
        "longitude": 77.5946,
        "speed_kmh": 35.0,
        "peak_acc_g": 1.65,
        "peak_dyn_g": 0.65,
        "peak_jerk_g_s": 7.5,
        "iri_roughness_m_km": 4.8,
        "telemetry_trace": rut_trace,
    })
    assert rut_res.status_code == 200
    assert rut_res.json()["hazard_type"] == "rutting"

    # 2. Double-pulse crack chatter -> alligator_crack
    client.post("/api/hazards/reset")
    crack_trace = []
    for i in range(25):
        acc_z = 1.55 if i in (8, 12) else 1.01
        jerk = 9.2 if i in (8, 12) else 0.4
        crack_trace.append({
            "time_sec": round(i * 0.1, 2),
            "acc_x": 0.04,
            "acc_y": 0.04,
            "acc_z": acc_z,
            "vertical_jerk": jerk,
        })
    crack_res = client.post("/api/ingest/mobile-telemetry", json={
        "latitude": 12.9716,
        "longitude": 77.5946,
        "speed_kmh": 35.0,
        "peak_acc_g": 1.55,
        "peak_dyn_g": 0.55,
        "peak_jerk_g_s": 9.2,
        "telemetry_trace": crack_trace,
    })
    assert crack_res.status_code == 200
    assert crack_res.json()["hazard_type"] == "alligator_crack"
    client.post("/api/hazards/reset")


def test_location_classifier_corridor_and_proximity():
    from backend.core.location_classifier import LocationClassifier
    from backend.data.demo_data import get_demo_road_segments
    from backend.models.schemas import RoadClassification

    segments = get_demo_road_segments()
    classifier = LocationClassifier(segments)

    hosp = classifier.classify(
        latitude=12.9716,
        longitude=77.5946,
        road_name="Victoria Hospital Approach Road",
    )
    assert hosp.road_class == RoadClassification.HOSPITAL_CORRIDOR
    assert hosp.is_emergency_route is True

    school = classifier.classify(
        latitude=12.9716,
        longitude=77.5946,
        text="Waterlogging near St. Joseph School Gate",
    )
    assert school.road_class == RoadClassification.SCHOOL_ZONE

    nh = classifier.classify(
        latitude=12.9716,
        longitude=77.5946,
        road_name="NH-48 Elevated Expressway",
    )
    assert nh.road_class == RoadClassification.INTERSTATE

    # Proximity match to a known demo road segment
    seg = segments[0]
    prox = classifier.classify(
        latitude=seg.start_lat,
        longitude=seg.start_lng,
    )
    assert prox.road_class == seg.road_class
    assert prox.matched_road_name == seg.name

    # Explicit non-auto override beats keywords
    override = classifier.classify(
        latitude=12.9716,
        longitude=77.5946,
        road_name="Apollo Hospital Main Road",
        explicit_road_class=RoadClassification.RESIDENTIAL,
    )
    assert override.road_class == RoadClassification.RESIDENTIAL

    # Pure GPS classification (no description or road_name) via OSM interpreter
    gps_only_classifier = LocationClassifier(roads_db=[], enable_live_lookup=True)
    gps_only_classifier._fetch_osm_context = lambda lat, lng: gps_only_classifier._interpret_osm_elements([
        {"tags": {"highway": "residential", "name": "12th Cross Indiranagar"}},
        {"tags": {"amenity": "school", "name": "National Public School"}},
    ])
    gps_res = gps_only_classifier.classify(latitude=12.9784, longitude=77.6408)
    assert gps_res.road_class == RoadClassification.SCHOOL_ZONE
    assert gps_res.matched_road_name == "12th Cross Indiranagar"

    # Open-Meteo live weather parsing & freeze-thaw detection
    weather_classifier = LocationClassifier(roads_db=[], enable_live_lookup=True)
    weather_classifier._fetch_osm_context = lambda lat, lng: None
    weather_classifier._fetch_open_meteo_weather = lambda lat, lng: weather_classifier._interpret_open_meteo({
        "current": {"temperature_2m": 2.5, "precipitation": 14.2},
        "daily": {
            "temperature_2m_min": [-2.0],
            "temperature_2m_max": [6.5],
            "precipitation_sum": [18.5],
        },
    })
    w_res = weather_classifier.classify(latitude=34.0837, longitude=74.7973)
    assert w_res.weather_source == "open-meteo"
    assert w_res.temperature_c == 2.5
    assert w_res.precipitation_mm == 18.5
    assert w_res.freeze_thaw_cycles_24h == 1


def test_multimodal_endpoints_auto_classify_road_from_location(client):
    client.post("/api/hazards/reset")

    # 1. /api/hazards/inspect with road_class="auto" + hospital keyword
    inspect_res = client.post("/api/hazards/inspect", json={
        "latitude": 12.9716,
        "longitude": 77.5946,
        "state": "Karnataka",
        "city": "Bengaluru",
        "acc_z_g": 2.4,
        "vertical_jerk": 10.5,
        "acoustic_db": 84.0,
        "citizen_text": "Deep crater outside Apollo Hospital emergency gate",
        "road_class": "auto",
    })
    assert inspect_res.status_code == 200
    inspect_data = inspect_res.json()
    assert inspect_data["road_class"] == "hospital_corridor"
    assert inspect_data["env_context"]["is_emergency_route"] is True

    # 2. /api/ingest/citizen-report infers school_zone from location/description
    citizen_res = client.post("/api/ingest/citizen-report", json={
        "latitude": 28.6139,
        "longitude": 77.2090,
        "state": "Delhi NCR",
        "city": "New Delhi",
        "category": "crack",
        "severity_self_report": 4,
        "description": "Broken pavement outside Kendriya Vidyalaya school campus",
        "reporter_name": "Parent Reporter",
    })
    assert citizen_res.status_code == 200
    citizen_data = citizen_res.json()
    assert citizen_data["road_class"] == "school_zone"
    ticket_id = citizen_data["ticket_id"]
    hazards_list = client.get("/api/hazards").json()
    matched = [
        h for h in hazards_list
        if (h.get("citizen_report") or {}).get("report_id") == ticket_id
    ]
    assert len(matched) == 1
    assert matched[0]["road_class"] == "school_zone"

    # 3. /api/ingest/mobile-telemetry with road_class="auto" + highway road_name
    imu_res = client.post("/api/ingest/mobile-telemetry", json={
        "latitude": 19.0760,
        "longitude": 72.8777,
        "road_name": "NH-44 Flyover Ramp",
        "road_class": "auto",
        "speed_kmh": 42.0,
        "peak_acc_g": 2.3,
        "peak_dyn_g": 1.3,
        "peak_jerk_g_s": 14.5,
    })
    assert imu_res.status_code == 200
    assert imu_res.json()["incident"]["road_class"] == "interstate"

    # 4. Explicit road_class override is preserved
    override_res = client.post("/api/hazards/inspect", json={
        "latitude": 12.9716,
        "longitude": 77.5946,
        "state": "Karnataka",
        "city": "Bengaluru",
        "acc_z_g": 2.1,
        "vertical_jerk": 8.0,
        "acoustic_db": 78.0,
        "citizen_text": "Crack near Hospital gate",
        "road_class": "residential",
    })
    assert override_res.status_code == 200
    assert override_res.json()["road_class"] == "residential"

    client.post("/api/hazards/reset")


def test_imu_to_imu_deduplication_within_30m(client):
    client.post("/api/hazards/reset")

    first = client.post("/api/ingest/mobile-telemetry", json={
        "latitude": 12.97160,
        "longitude": 77.59460,
        "speed_kmh": 36.0,
        "peak_acc_g": 1.85,
        "peak_dyn_g": 0.85,
        "peak_jerk_g_s": 11.2,
        "ride_id": "RIDE-CAR-1",
    })
    assert first.status_code == 200
    first_data = first.json()
    assert first_data["status"] == "hazard_detected"
    first_id = first_data["hazard_id"]
    first_conf = first_data["fused_confidence"]

    # Second vehicle ~11m away hits the same defect -> merges & boosts confidence instead of duplicating
    second = client.post("/api/ingest/mobile-telemetry", json={
        "latitude": 12.97168,
        "longitude": 77.59462,
        "speed_kmh": 40.0,
        "peak_acc_g": 2.45,
        "peak_dyn_g": 1.45,
        "peak_jerk_g_s": 17.5,
        "ride_id": "RIDE-CAR-2",
    })
    assert second.status_code == 200
    second_data = second.json()
    assert second_data["status"] == "merged_corroborated"
    assert second_data["hazard_id"] == first_id
    assert second_data["fused_confidence"] >= first_conf
    assert "2x Confirmed" in second_data["incident"]["title"]

    hazards = client.get("/api/hazards").json()
    assert len(hazards) == 1
    client.post("/api/hazards/reset")
