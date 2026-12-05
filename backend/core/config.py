"""
Configuration Loader module for AERO-VISION Platform.
Reads config.yaml and environment variable overrides.
"""

import os
from pathlib import Path
from typing import Dict, Any, List, Optional
import yaml
from pydantic import BaseModel, Field

# Root directory of the project
ROOT_DIR = Path(__file__).parent.parent.parent
CONFIG_FILE_PATH = ROOT_DIR / "config.yaml"
ENV_FILE_PATH = ROOT_DIR / ".env"

# Auto-load .env file into os.environ if present
if ENV_FILE_PATH.exists():
    try:
        with open(ENV_FILE_PATH, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    key, val = line.split("=", 1)
                    key = key.strip()
                    val = val.strip().strip('"').strip("'")
                    if key and key not in os.environ:
                        os.environ[key] = val
    except Exception as e:
        print(f"Warning: Could not read .env file ({e})")


def load_raw_config() -> Dict[str, Any]:
    """Load config.yaml with fallback to defaults if file is missing."""
    if CONFIG_FILE_PATH.exists():
        try:
            with open(CONFIG_FILE_PATH, "r", encoding="utf-8") as f:
                return yaml.safe_load(f) or {}
        except Exception as e:
            print(f"Warning: Could not load config.yaml ({e}), using built-in defaults.")
    return {}


_raw = load_raw_config()

# Helper accessors
SERVER_CONFIG = _raw.get("server", {})
AI_CONFIG = _raw.get("ai_models", {})
FUSION_CONFIG = _raw.get("sensor_fusion", {})
PRIO_CONFIG = _raw.get("prioritization", {})
WORK_ORDER_CONFIG = _raw.get("work_orders", {})
PATROL_CONFIG = _raw.get("patrol_simulation", {})

# Server settings
HOST = os.environ.get("HOST", SERVER_CONFIG.get("host", "127.0.0.1"))
PORT = int(os.environ.get("PORT", SERVER_CONFIG.get("port", 8000)))
ENVIRONMENT = os.environ.get("ENVIRONMENT", SERVER_CONFIG.get("environment", "development"))
DEBUG = os.environ.get("DEBUG", str(SERVER_CONFIG.get("debug", True))).lower() in ["true", "1", "yes"]

# Fusion Weights
FUSION_WEIGHTS = FUSION_CONFIG.get("weights", {
    "visual": 0.45,
    "inertial_imu": 0.35,
    "acoustic": 0.12,
    "citizen_text": 0.08,
})

# Route Multipliers
ROUTE_MULTIPLIERS = PRIO_CONFIG.get("route_criticality_multipliers", {
    "hospital_corridor": 1.45,
    "interstate": 1.40,
    "school_zone": 1.35,
    "arterial": 1.25,
    "collector": 1.10,
    "residential": 0.90,
})

# Roboflow settings
ROBOFLOW_API_KEY = os.environ.get("ROBOFLOW_API_KEY", "")
ROBOFLOW_WORKSPACE = os.environ.get("ROBOFLOW_WORKSPACE", "protyushs-workspace")
ROBOFLOW_WORKFLOW_ID = os.environ.get("ROBOFLOW_WORKFLOW_ID", "general-segmentation-api")
ROBOFLOW_CLASSES = os.environ.get("ROBOFLOW_CLASSES", "pothole, Alligator, Edge Cracking, Lateral-Crack, Longitudinal-Crack")
ROBOFLOW_TREE_WORKFLOW_ID = os.environ.get("ROBOFLOW_TREE_WORKFLOW_ID", "general-segmentation-api-6")
ROBOFLOW_TREE_CLASSES = os.environ.get("ROBOFLOW_TREE_CLASSES", "a, fallen_tree")
ROBOFLOW_MODEL_ID = os.environ.get("ROBOFLOW_MODEL_ID", "pothole-vhmow/2")
ROBOFLOW_EXCLUSIVE_MODE = os.environ.get("ROBOFLOW_EXCLUSIVE_MODE", "true").lower() in ["true", "1", "yes"]
