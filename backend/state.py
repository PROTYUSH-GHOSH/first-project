"""
Shared application state, engine singletons, and persistence layer
(PostgreSQL, Cloud HTTP endpoint, and local JSON fallback) for SadakSuraksha AI.
"""

import json
import logging
import os
import re
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional, Set

from backend.core.location_classifier import LocationClassifier
from backend.core.prioritization_engine import PrioritizationEngine
from backend.core.sensor_fusion import SensorFusionEngine
from backend.core.vision_engine import VisionEngine
from backend.data.demo_data import get_demo_hazards, get_demo_road_segments
from backend.models.schemas import HazardIncident, RoadSegment, WorkOrder
from backend.services.copilot_service import CopilotService
from backend.services.forecast_service import ForecastService
from backend.services.ingestion_service import IngestionService

logger = logging.getLogger("RoadHazardAI")

try:
    import psycopg
    from psycopg.types.json import Jsonb
except Exception:
    psycopg = None
    Jsonb = None

# Core engine singletons
vision_engine = VisionEngine()
fusion_engine = SensorFusionEngine()
prioritization_engine = PrioritizationEngine()
copilot_service = CopilotService()
ingestion_service = IngestionService()
forecast_service = ForecastService()
location_classifier = LocationClassifier(get_demo_road_segments())

_CITIZEN_HAZARD_ID_RE = re.compile(r"^HAZ-\d{6}-.+$")
_in_memory_demo_seeded: Optional[bool] = None


def set_in_memory_demo_seeded(value: Optional[bool]) -> None:
    global _in_memory_demo_seeded
    _in_memory_demo_seeded = value


def get_cloud_endpoint() -> Optional[str]:
    url = os.environ.get("CLOUD_DB_URL", "").strip()
    return url if url else None


def get_postgres_dsn() -> Optional[str]:
    for key in ("DATABASE_URL", "POSTGRES_URL", "POSTGRES_PRISMA_URL", "POSTGRES_URL_NON_POOLING"):
        url = os.environ.get(key, "").strip()
        if url:
            return url
    return None


def is_vercel_runtime() -> bool:
    return bool(os.environ.get("VERCEL") or os.environ.get("VERCEL_ENV"))


def postgres_available() -> bool:
    return bool(get_postgres_dsn() and psycopg is not None and Jsonb is not None)


def ensure_postgres_store(conn) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS sadaksuraksha_app_state (
            name TEXT PRIMARY KEY,
            data JSONB NOT NULL,
            updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
        """
    )


def fetch_data_from_postgres() -> Optional[Dict[str, Any]]:
    dsn = get_postgres_dsn()
    if not dsn or psycopg is None:
        return None
    for attempt in range(2):
        try:
            with psycopg.connect(dsn, connect_timeout=5, autocommit=True) as conn:
                ensure_postgres_store(conn)
                row = conn.execute(
                    "SELECT data FROM sadaksuraksha_app_state WHERE name = %s",
                    ("hazards_store",),
                ).fetchone()
                if not row:
                    return None
                return row[0] if isinstance(row[0], dict) else None
        except Exception as e:
            logger.warning(f"Postgres hazard store fetch attempt {attempt + 1} failed: {e}")
            if attempt == 0:
                continue
            return None
    return None


def save_data_to_postgres(data_block: Dict[str, Any]) -> bool:
    dsn = get_postgres_dsn()
    if not dsn or psycopg is None or Jsonb is None:
        return False
    for attempt in range(2):
        try:
            with psycopg.connect(dsn, connect_timeout=5, autocommit=True) as conn:
                ensure_postgres_store(conn)
                conn.execute(
                    """
                    INSERT INTO sadaksuraksha_app_state (name, data, updated_at)
                    VALUES (%s, %s, NOW())
                    ON CONFLICT (name)
                    DO UPDATE SET data = EXCLUDED.data, updated_at = NOW()
                    """,
                    ("hazards_store", Jsonb(data_block)),
                )
            return True
        except Exception as e:
            logger.warning(f"Postgres hazard store save attempt {attempt + 1} failed: {e}")
            if attempt == 0:
                continue
            return False
    return False


def cloud_data_block() -> Optional[Dict[str, Any]]:
    pg_data = fetch_data_from_postgres()
    if pg_data is not None:
        return pg_data

    endpoint = get_cloud_endpoint()
    if not endpoint:
        return None
    try:
        req = urllib.request.Request(
            endpoint,
            headers={
                "Content-Type": "application/json",
                "User-Agent": "SadakSuraksha-Production/1.0",
            },
            method="GET",
        )
        with urllib.request.urlopen(req, timeout=2) as res:
            if res.status != 200:
                return None
            raw = res.read().decode("utf-8")
            res_obj = json.loads(raw)
            data_block = res_obj.get("data", {}) if isinstance(res_obj, dict) else {}
            return data_block if isinstance(data_block, dict) else None
    except Exception as e:
        logger.debug(f"Cloud DB fetch error: {e}")
    return None


def _is_citizen_hazard(hazard_id: str) -> bool:
    """Returns True only for citizen-submitted hazard IDs (HAZ-YYMMDD-XXXX format)."""
    return bool(_CITIZEN_HAZARD_ID_RE.match(hazard_id))


def fetch_hazards_from_cloud() -> List[HazardIncident]:
    """Fetches real-time persisted citizen complaints from Cloud Database if configured."""
    data_block = cloud_data_block()
    if data_block is None:
        return []
    try:
        hazards_list = data_block.get("hazards", [])
        if isinstance(hazards_list, list):
            items = []
            for d in hazards_list:
                if isinstance(d, dict) and d.get("id"):
                    d.pop("_id", None)
                    try:
                        items.append(HazardIncident(**d))
                    except Exception:
                        pass
            return items
    except Exception as e:
        logger.debug(f"Cloud DB parse error: {e}")
    return []


def save_hazards_to_cloud(hazards: List[HazardIncident], demo_seeded: Optional[bool] = None) -> bool:
    """Saves citizen hazard list atomically to Cloud Database if configured."""
    citizen_only = [inc.model_dump() for inc in hazards if _is_citizen_hazard(inc.id)]

    if demo_seeded is None:
        curr_cloud = cloud_data_block()
        if curr_cloud and isinstance(curr_cloud.get("demo_seeded"), bool):
            demo_seeded = curr_cloud["demo_seeded"]
        else:
            demo_seeded = False

    data_block: Dict[str, Any] = {
        "hazards": citizen_only[:500],
        "deleted_work_order_ids": sorted(str(wo_id).upper() for wo_id in deleted_work_order_ids),
        "deleted_demo_hazard_ids": sorted(str(hid).upper() for hid in deleted_demo_hazard_ids),
        "demo_seeded": bool(demo_seeded),
    }

    if save_data_to_postgres(data_block):
        return True

    endpoint = get_cloud_endpoint()
    if not endpoint:
        return False
    try:
        payload = json.dumps({
            "name": "sadaksuraksha_hazards_store",
            "data": data_block,
        }, default=str).encode("utf-8")
        req = urllib.request.Request(
            endpoint,
            data=payload,
            headers={
                "Content-Type": "application/json",
                "User-Agent": "SadakSuraksha-Production/1.0",
            },
            method="PUT",
        )
        with urllib.request.urlopen(req, timeout=3) as res:
            return res.status in (200, 201)
    except Exception as e:
        logger.debug(f"Cloud DB save error: {e}")
        return False


def clear_cloud_hazards() -> None:
    """Wipes all hazard records from Cloud Database if configured."""
    save_data_to_postgres({"hazards": [], "deleted_work_order_ids": [], "deleted_demo_hazard_ids": [], "demo_seeded": False})

    endpoint = get_cloud_endpoint()
    if not endpoint:
        return
    try:
        payload = json.dumps({
            "name": "sadaksuraksha_hazards_store",
            "data": {"hazards": [], "deleted_work_order_ids": [], "demo_seeded": False},
        }).encode("utf-8")
        req = urllib.request.Request(
            endpoint,
            data=payload,
            headers={
                "Content-Type": "application/json",
                "User-Agent": "SadakSuraksha-Production/1.0",
            },
            method="PUT",
        )
        with urllib.request.urlopen(req, timeout=2):
            pass
    except Exception as e:
        logger.debug(f"Cloud DB clear error: {e}")


def get_storage_paths() -> List[Path]:
    paths: List[Path] = []

    if not (is_vercel_runtime() and not os.environ.get("ALLOW_SERVERLESS_FILE_STORAGE")):
        try:
            base = Path(__file__).resolve().parent.parent / "database"
            base.mkdir(parents=True, exist_ok=True)
            paths.append(base / "persisted_citizen_hazards.json")
        except Exception:
            pass

        try:
            paths.append(Path.cwd() / "database" / "persisted_citizen_hazards.json")
        except Exception:
            pass

    try:
        paths.append(Path("/tmp") / "persisted_citizen_hazards.json")
    except Exception:
        pass

    return paths


def has_persistent_hazard_storage() -> bool:
    return bool(postgres_available() or get_cloud_endpoint() or get_storage_paths())


def durable_storage_required() -> bool:
    return is_vercel_runtime() and (
        os.environ.get("STRICT_DURABLE_STORAGE", "").strip() in {"1", "true", "yes"}
    )


def storage_backend_name() -> str:
    if postgres_available():
        return "postgres"
    if get_postgres_dsn():
        return "postgres_unavailable"
    if get_cloud_endpoint():
        return "cloud_endpoint"
    if get_storage_paths():
        return "local_file"
    return "none"


def durable_storage_failure_detail(operation: str) -> str:
    return (
        f"{operation} storage is not configured or unavailable for Vercel. "
        "Add a Postgres integration and set DATABASE_URL, or configure CLOUD_DB_URL."
    )


def demo_hazards_enabled() -> bool:
    global _in_memory_demo_seeded
    cloud_state = cloud_data_block()
    if cloud_state and isinstance(cloud_state.get("demo_seeded"), bool):
        _in_memory_demo_seeded = cloud_state["demo_seeded"]
        return cloud_state["demo_seeded"]
    if _in_memory_demo_seeded is not None:
        return _in_memory_demo_seeded

    return os.environ.get("SEED_DEMO_DATA", "false").strip().lower() in {"1", "true", "yes", "on"}


def load_deleted_work_order_ids_from_cloud() -> Set[str]:
    data_block = cloud_data_block()
    if not data_block:
        return set()
    raw_ids = data_block.get("deleted_work_order_ids", [])
    if not isinstance(raw_ids, list):
        return set()
    return {str(order_id).upper() for order_id in raw_ids if str(order_id).strip()}


def load_deleted_demo_hazard_ids_from_cloud() -> Set[str]:
    data_block = cloud_data_block()
    if not data_block:
        return set()
    raw_ids = data_block.get("deleted_demo_hazard_ids", [])
    if not isinstance(raw_ids, list):
        return set()
    return {str(hid).upper() for hid in raw_ids if str(hid).strip()}


def load_persisted_citizen_hazards() -> List[HazardIncident]:
    if postgres_available() or get_cloud_endpoint():
        return fetch_hazards_from_cloud()

    loaded_map: Dict[str, HazardIncident] = {}
    for p in get_storage_paths():
        try:
            if p.exists():
                with open(p, "r", encoding="utf-8") as f:
                    content = f.read().strip()
                if content:
                    data = json.loads(content)
                    if isinstance(data, list):
                        for d in data:
                            if isinstance(d, dict) and d.get("id") and d["id"] not in loaded_map:
                                try:
                                    loaded_map[d["id"]] = HazardIncident(**d)
                                except Exception:
                                    pass
        except Exception as e:
            logger.debug(f"Could not load persisted hazards from {p}: {e}")

    return list(loaded_map.values())


def save_persisted_citizen_hazards(incidents: List[HazardIncident]) -> bool:
    citizen_only = [inc.model_dump() for inc in incidents if _is_citizen_hazard(inc.id)]
    citizen_only = citizen_only[:200]
    payload_str = json.dumps(citizen_only, indent=2, default=str)
    saved = False

    for p in get_storage_paths():
        try:
            p.parent.mkdir(parents=True, exist_ok=True)
            with open(p, "w", encoding="utf-8") as f:
                f.write(payload_str)
            saved = True
        except Exception as e:
            logger.debug(f"Could not persist hazard to {p}: {e}")

    return save_hazards_to_cloud(incidents) or saved


def _parse_cloud_snapshot(data_block: Optional[Dict]) -> tuple:
    if not data_block:
        return [], set(), set()

    hazards = []
    for d in data_block.get("hazards", []):
        if isinstance(d, dict) and d.get("id"):
            d.pop("_id", None)
            try:
                hazards.append(HazardIncident(**d))
            except Exception:
                pass

    raw_wo = data_block.get("deleted_work_order_ids", [])
    wo_ids = {str(x).upper() for x in raw_wo if str(x).strip()} if isinstance(raw_wo, list) else set()

    raw_dh = data_block.get("deleted_demo_hazard_ids", [])
    dh_ids = {str(x).upper() for x in raw_dh if str(x).strip()} if isinstance(raw_dh, list) else set()

    return hazards, wo_ids, dh_ids


deleted_work_order_ids: Set[str] = load_deleted_work_order_ids_from_cloud()
deleted_demo_hazard_ids: Set[str] = load_deleted_demo_hazard_ids_from_cloud()

hazards_db: List[HazardIncident] = load_persisted_citizen_hazards() + (
    [h for h in get_demo_hazards() if h.id.upper() not in deleted_demo_hazard_ids]
    if demo_hazards_enabled()
    else []
)
roads_db: List[RoadSegment] = get_demo_road_segments()
work_orders_db: List[WorkOrder] = [
    wo for wo in prioritization_engine.cluster_and_generate_work_orders(hazards_db)
    if wo.id.upper() not in deleted_work_order_ids
]


def refresh_work_orders() -> List[WorkOrder]:
    work_orders_db[:] = [
        wo for wo in prioritization_engine.cluster_and_generate_work_orders(hazards_db)
        if wo.id.upper() not in deleted_work_order_ids
    ]
    return work_orders_db


def sync_hazards_from_disk() -> None:
    """Synchronises citizen-report hazards with persistent cloud & disk storage."""
    if not has_persistent_hazard_storage():
        refresh_work_orders()
        return

    snapshot = cloud_data_block()

    if snapshot is not None:
        persisted, new_wo_ids, new_dh_ids = _parse_cloud_snapshot(snapshot)
        deleted_work_order_ids.clear()
        deleted_work_order_ids.update(new_wo_ids)
        deleted_demo_hazard_ids.clear()
        deleted_demo_hazard_ids.update(new_dh_ids)
    else:
        loaded_map: Dict[str, HazardIncident] = {}
        for path in get_storage_paths():
            try:
                if path.exists():
                    with open(path, "r", encoding="utf-8") as f:
                        content = f.read().strip()
                    if content:
                        data = json.loads(content)
                        if isinstance(data, list):
                            for d in data:
                                if isinstance(d, dict) and d.get("id") and d["id"] not in loaded_map:
                                    try:
                                        loaded_map[d["id"]] = HazardIncident(**d)
                                    except Exception:
                                        pass
            except Exception as e:
                logger.debug(f"Could not load persisted hazards from {path}: {e}")
        persisted = list(loaded_map.values())

    demo_enabled = demo_hazards_enabled()
    demo_hazards = (
        [h for h in get_demo_hazards() if h.id.upper() not in deleted_demo_hazard_ids]
        if demo_enabled
        else []
    )

    hazards_db[:] = persisted + demo_hazards
    refresh_work_orders()
