"""
Location-Based Road & Corridor Classifier for Multimodal Road Hazard Ingestion.
Infers Indian State, City, RoadClassification (hospital_corridor, school_zone,
interstate, arterial, collector, residential), and traffic/emergency context
from GPS coordinates, nearby RoadSegments, and road/description semantics.
"""

import json
import math
import os
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple

from backend.models.schemas import RoadClassification, RoadSegment


_INDIAN_STATE_CENTROIDS = [
    {"state": "Karnataka", "city": "Bengaluru", "lat": 12.9716, "lng": 77.5946, "min_lat": 11.5, "max_lat": 18.5, "min_lng": 74.0, "max_lng": 78.6},
    {"state": "Maharashtra", "city": "Mumbai", "lat": 19.0760, "lng": 72.8777, "min_lat": 15.6, "max_lat": 22.0, "min_lng": 72.5, "max_lng": 80.9},
    {"state": "Delhi NCR", "city": "New Delhi", "lat": 28.6139, "lng": 77.2090, "min_lat": 28.3, "max_lat": 28.9, "min_lng": 76.8, "max_lng": 77.4},
    {"state": "Tamil Nadu", "city": "Chennai", "lat": 13.0827, "lng": 80.2707, "min_lat": 8.0, "max_lat": 13.6, "min_lng": 76.2, "max_lng": 80.4},
    {"state": "Telangana", "city": "Hyderabad", "lat": 17.3850, "lng": 78.4867, "min_lat": 15.8, "max_lat": 19.9, "min_lng": 77.2, "max_lng": 81.8},
    {"state": "Uttar Pradesh", "city": "Lucknow", "lat": 26.8467, "lng": 80.9462, "min_lat": 23.8, "max_lat": 30.4, "min_lng": 77.0, "max_lng": 84.7},
    {"state": "West Bengal", "city": "Kolkata", "lat": 22.5726, "lng": 88.3639, "min_lat": 21.5, "max_lat": 27.2, "min_lng": 85.8, "max_lng": 89.9},
    {"state": "Gujarat", "city": "Ahmedabad", "lat": 23.0225, "lng": 72.5714, "min_lat": 20.1, "max_lat": 24.7, "min_lng": 68.1, "max_lng": 74.5},
    {"state": "Rajasthan", "city": "Jaipur", "lat": 26.9124, "lng": 75.7873, "min_lat": 23.3, "max_lat": 30.2, "min_lng": 69.5, "max_lng": 78.3},
    {"state": "Kerala", "city": "Kochi", "lat": 9.9312, "lng": 76.2673, "min_lat": 8.2, "max_lat": 12.8, "min_lng": 74.8, "max_lng": 77.4},
    {"state": "Punjab & Haryana", "city": "Chandigarh", "lat": 30.7333, "lng": 76.7794, "min_lat": 27.6, "max_lat": 32.5, "min_lng": 73.8, "max_lng": 77.6},
    {"state": "Madhya Pradesh", "city": "Indore", "lat": 22.7196, "lng": 75.8577, "min_lat": 21.1, "max_lat": 26.9, "min_lng": 74.0, "max_lng": 82.8},
    {"state": "Odisha", "city": "Bhubaneswar", "lat": 20.2961, "lng": 85.8245, "min_lat": 17.8, "max_lat": 22.6, "min_lng": 81.4, "max_lng": 87.5},
    {"state": "Assam", "city": "Guwahati", "lat": 26.1445, "lng": 91.7362, "min_lat": 24.1, "max_lat": 28.0, "min_lng": 89.7, "max_lng": 96.0},
    {"state": "Jammu & Kashmir", "city": "Srinagar", "lat": 34.0837, "lng": 74.7973, "min_lat": 32.2, "max_lat": 37.1, "min_lng": 73.4, "max_lng": 80.3},
    {"state": "Andhra Pradesh", "city": "Visakhapatnam", "lat": 17.6868, "lng": 83.2185, "min_lat": 12.6, "max_lat": 19.1, "min_lng": 76.7, "max_lng": 84.8},
    {"state": "Goa", "city": "Panaji", "lat": 15.4909, "lng": 73.8278, "min_lat": 14.9, "max_lat": 15.8, "min_lng": 73.6, "max_lng": 74.3},
]

_KEYWORD_RULES: List[Tuple[RoadClassification, Tuple[str, ...]]] = [
    (
        RoadClassification.HOSPITAL_CORRIDOR,
        (
            "hospital", "medical", "aiims", "nimhans", "pgimer", "apollo",
            "fortis", "manipal", "ambulance", "trauma", "emergency", "clinic",
            "health cent", "nursing home", "phc", "chc",
        ),
    ),
    (
        RoadClassification.SCHOOL_ZONE,
        (
            "school", "college", "university", "campus", "vidyalaya", "academy",
            "coaching", "hostel", "iit", "nit", "institute", "educational",
        ),
    ),
    (
        RoadClassification.INTERSTATE,
        (
            "nh-", "nh ", "national highway", "expressway", "expwy", "highway",
            "outer ring road", "orr", "bypass", "toll", "elevated", "yamuna",
            "western express", "eastern express", "mumbai-pune", "sg highway", "gt road",
        ),
    ),
    (
        RoadClassification.RESIDENTIAL,
        (
            "colony", "layout", "nagar", "vihar", "enclave", "apartment",
            "residential", "society", "gali", "lane", "phase ", "block ",
        ),
    ),
    (
        RoadClassification.COLLECTOR,
        (
            "cross", "link road", "sector ", "market", "bazaar", "station road",
            "feeder", "connector",
        ),
    ),
    (
        RoadClassification.ARTERIAL,
        (
            "mg road", "ring road", "main road", "avenue", "marg", "salai",
            "corridor", "junction", "circle", "spine", "arterial", "it park",
            "tech park", "metro", "flyover",
        ),
    ),
]

_AADT_BY_CLASS = {
    RoadClassification.INTERSTATE: 85000,
    RoadClassification.HOSPITAL_CORRIDOR: 60000,
    RoadClassification.ARTERIAL: 55000,
    RoadClassification.SCHOOL_ZONE: 28000,
    RoadClassification.COLLECTOR: 24000,
    RoadClassification.RESIDENTIAL: 8000,
}


@dataclass
class LocationContextResult:
    road_class: RoadClassification
    state: str
    city: str
    matched_road_name: Optional[str]
    classification_reason: str
    is_emergency_route: bool
    is_public_transit_corridor: bool
    aadt_traffic_volume: int
    temperature_c: float = 28.0
    precipitation_mm: float = 8.0
    freeze_thaw_cycles_24h: int = 0
    weather_source: str = "baseline"


def _haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6371.0
    d_lat = math.radians(lat2 - lat1)
    d_lon = math.radians(lon2 - lon1)
    a = (
        math.sin(d_lat / 2.0) ** 2
        + math.cos(math.radians(lat1))
        * math.cos(math.radians(lat2))
        * math.sin(d_lon / 2.0) ** 2
    )
    return r * 2.0 * math.atan2(math.sqrt(a), math.sqrt(1.0 - a))


def infer_indian_state_and_city(latitude: float, longitude: float) -> Tuple[str, str]:
    for item in _INDIAN_STATE_CENTROIDS:
        if (
            item["min_lat"] <= latitude <= item["max_lat"]
            and item["min_lng"] <= longitude <= item["max_lng"]
        ):
            return item["state"], item["city"]
    nearest = min(
        _INDIAN_STATE_CENTROIDS,
        key=lambda item: math.hypot(latitude - item["lat"], longitude - item["lng"]),
    )
    return nearest["state"], nearest["city"]


class LocationClassifier:
    """Classifies road corridor type and environmental context from GPS and location text."""

    def __init__(self, roads_db: Optional[List[RoadSegment]] = None, enable_live_lookup: Optional[bool] = None):
        self.roads_db = roads_db or []
        self._osm_cache: Dict[Tuple[float, float], Optional[Dict[str, Any]]] = {}
        self._weather_cache: Dict[Tuple[float, float], Optional[Dict[str, Any]]] = {}
        if enable_live_lookup is None:
            self.enable_live_lookup = not bool(os.environ.get("PYTEST_CURRENT_TEST"))
        else:
            self.enable_live_lookup = enable_live_lookup

    def _fetch_osm_context(self, latitude: float, longitude: float) -> Optional[Dict[str, Any]]:
        """Query Overpass API (with Nominatim fallback) to classify road & nearby POIs from GPS alone."""
        cache_key = (round(latitude, 3), round(longitude, 3))
        if cache_key in self._osm_cache:
            return self._osm_cache[cache_key]

        result: Optional[Dict[str, Any]] = None
        overpass_query = (
            f"[out:json][timeout:2];"
            f"(node(around:250,{latitude},{longitude})[amenity~\"hospital|clinic|doctors|school|college|university|kindergarten\"];"
            f"way(around:250,{latitude},{longitude})[amenity~\"hospital|clinic|doctors|school|college|university|kindergarten\"];"
            f"way(around:80,{latitude},{longitude})[highway];);"
            f"out tags center 15;"
        )
        try:
            data = urllib.parse.urlencode({"data": overpass_query}).encode("utf-8")
            req = urllib.request.Request(
                "https://overpass-api.de/api/interpreter",
                data=data,
                headers={"User-Agent": "SadakSurakshaAI/1.0"},
            )
            with urllib.request.urlopen(req, timeout=2.0) as resp:
                payload = json.loads(resp.read().decode("utf-8"))
                elements = payload.get("elements") or []
                result = self._interpret_osm_elements(elements)
        except Exception:
            result = None

        if result is None:
            try:
                nom_url = (
                    f"https://nominatim.openstreetmap.org/reverse?format=jsonv2"
                    f"&lat={latitude}&lon={longitude}&zoom=17&addressdetails=1"
                )
                req = urllib.request.Request(nom_url, headers={"User-Agent": "SadakSurakshaAI/1.0"})
                with urllib.request.urlopen(req, timeout=2.0) as resp:
                    nom = json.loads(resp.read().decode("utf-8"))
                    result = self._interpret_nominatim(nom)
            except Exception:
                result = None

        self._osm_cache[cache_key] = result
        return result

    def _fetch_open_meteo_weather(self, latitude: float, longitude: float) -> Optional[Dict[str, Any]]:
        """Query Open-Meteo (free, keyless) for live temperature, rain, and freeze-thaw cycles."""
        cache_key = (round(latitude, 2), round(longitude, 2))
        if cache_key in self._weather_cache:
            return self._weather_cache[cache_key]

        weather: Optional[Dict[str, Any]] = None
        url = (
            f"https://api.open-meteo.com/v1/forecast"
            f"?latitude={latitude}&longitude={longitude}"
            f"&current=temperature_2m,precipitation"
            f"&daily=temperature_2m_max,temperature_2m_min,precipitation_sum"
            f"&forecast_days=1&timezone=auto"
        )
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "SadakSurakshaAI/1.0"})
            with urllib.request.urlopen(req, timeout=2.0) as resp:
                payload = json.loads(resp.read().decode("utf-8"))
                weather = self._interpret_open_meteo(payload)
        except Exception:
            weather = None

        self._weather_cache[cache_key] = weather
        return weather

    def _interpret_open_meteo(self, payload: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        if not payload:
            return None
        current = payload.get("current") or {}
        daily = payload.get("daily") or {}

        temp_c = current.get("temperature_2m")
        if temp_c is None:
            return None

        curr_precip = float(current.get("precipitation") or 0.0)
        daily_precip_list = daily.get("precipitation_sum") or []
        daily_precip = float(daily_precip_list[0] or 0.0) if daily_precip_list else 0.0
        precip_mm = round(max(curr_precip, daily_precip), 2)

        t_min_list = daily.get("temperature_2m_min") or []
        t_max_list = daily.get("temperature_2m_max") or []
        freeze_thaw = 0
        if t_min_list and t_max_list and t_min_list[0] is not None and t_max_list[0] is not None:
            if float(t_min_list[0]) <= 0.0 < float(t_max_list[0]):
                freeze_thaw = 1

        return {
            "temperature_c": round(float(temp_c), 1),
            "precipitation_mm": precip_mm,
            "freeze_thaw_cycles_24h": freeze_thaw,
            "weather_source": "open-meteo",
        }

    def _interpret_osm_elements(self, elements: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
        if not elements:
            return None
        road_name: Optional[str] = None
        highway_tag: Optional[str] = None
        has_hospital = False
        has_school = False

        for el in elements:
            tags = el.get("tags") or {}
            amenity = str(tags.get("amenity") or "").lower()
            if amenity in ("hospital", "clinic", "doctors") or tags.get("healthcare"):
                has_hospital = True
            elif amenity in ("school", "college", "university", "kindergarten"):
                has_school = True
            hw = str(tags.get("highway") or "").lower()
            if hw and highway_tag is None:
                highway_tag = hw
                road_name = tags.get("name") or tags.get("ref") or road_name

        if has_hospital:
            return {"road_class": RoadClassification.HOSPITAL_CORRIDOR, "road_name": road_name, "reason": "OSM GPS proximity: hospital/medical facility within 250m"}
        if has_school:
            return {"road_class": RoadClassification.SCHOOL_ZONE, "road_name": road_name, "reason": "OSM GPS proximity: school/college within 250m"}
        if highway_tag:
            hw_map = {
                "motorway": RoadClassification.INTERSTATE,
                "motorway_link": RoadClassification.INTERSTATE,
                "trunk": RoadClassification.INTERSTATE,
                "trunk_link": RoadClassification.INTERSTATE,
                "primary": RoadClassification.ARTERIAL,
                "primary_link": RoadClassification.ARTERIAL,
                "secondary": RoadClassification.COLLECTOR,
                "secondary_link": RoadClassification.COLLECTOR,
                "tertiary": RoadClassification.COLLECTOR,
                "tertiary_link": RoadClassification.COLLECTOR,
                "residential": RoadClassification.RESIDENTIAL,
                "living_street": RoadClassification.RESIDENTIAL,
                "service": RoadClassification.RESIDENTIAL,
                "unclassified": RoadClassification.RESIDENTIAL,
            }
            if highway_tag in hw_map:
                rc = hw_map[highway_tag]
                return {"road_class": rc, "road_name": road_name, "reason": f"OSM GPS road tag '{highway_tag}' -> {rc.value}"}
        return None

    def _interpret_nominatim(self, nom: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        if not nom:
            return None
        addr = nom.get("address") or {}
        road_name = addr.get("road") or nom.get("name")
        combined = f" {nom.get('category', '')} {nom.get('type', '')} {nom.get('display_name', '')} ".lower()
        for r_class, keywords in _KEYWORD_RULES:
            if any(kw in combined for kw in keywords):
                return {"road_class": r_class, "road_name": road_name, "reason": f"Nominatim GPS reverse-geocode -> {r_class.value}"}
        return None

    def classify(
        self,
        latitude: float,
        longitude: float,
        road_name: Optional[str] = None,
        text: Optional[str] = None,
        state: Optional[str] = None,
        city: Optional[str] = None,
        explicit_road_class: Optional[RoadClassification] = None,
        roads_db: Optional[List[RoadSegment]] = None,
    ) -> LocationContextResult:
        inferred_state, inferred_city = infer_indian_state_and_city(latitude, longitude)
        final_state = (state or "").strip() or inferred_state
        final_city = (city or "").strip() or inferred_city

        segments = roads_db if roads_db is not None else self.roads_db
        matched_segment = self._find_nearest_segment(latitude, longitude, segments, max_km=0.8)

        chosen_class: Optional[RoadClassification] = explicit_road_class
        reason = ""
        matched_name = (road_name or "").strip() or (matched_segment.name if matched_segment else None)

        if chosen_class is not None:
            reason = f"Explicit road classification: {chosen_class.value}"
        else:
            # 1. Semantic keyword match on road_name + description/notes
            combined = f" {road_name or ''} {text or ''} ".lower()
            for r_class, keywords in _KEYWORD_RULES:
                if any(kw in combined for kw in keywords):
                    chosen_class = r_class
                    reason = f"Location keyword classification -> {r_class.value}"
                    break

            # 2. Spatial match against known Indian RoadSegments (within 800m)
            if chosen_class is None and matched_segment is not None:
                chosen_class = matched_segment.road_class
                reason = f"Matched corridor '{matched_segment.name}' -> {chosen_class.value}"

            # 3. Live GPS reverse-lookup via OpenStreetMap (Overpass + Nominatim)
            if chosen_class is None and self.enable_live_lookup:
                osm_ctx = self._fetch_osm_context(latitude, longitude)
                if osm_ctx is not None:
                    chosen_class = osm_ctx["road_class"]
                    reason = osm_ctx["reason"]
                    if not matched_name and osm_ctx.get("road_name"):
                        matched_name = osm_ctx["road_name"]

            # 4. Urban metro core vs outer collector fallback
            if chosen_class is None:
                min_metro_km = min(
                    _haversine_km(latitude, longitude, item["lat"], item["lng"])
                    for item in _INDIAN_STATE_CENTROIDS
                )
                if min_metro_km <= 18.0:
                    chosen_class = RoadClassification.ARTERIAL
                    reason = "Urban metro corridor proximity -> arterial"
                else:
                    chosen_class = RoadClassification.COLLECTOR
                    reason = "Regional/peri-urban GPS fallback -> collector"

        is_emergency = chosen_class == RoadClassification.HOSPITAL_CORRIDOR
        is_transit = chosen_class in {
            RoadClassification.ARTERIAL,
            RoadClassification.INTERSTATE,
            RoadClassification.HOSPITAL_CORRIDOR,
        }
        aadt = (
            matched_segment.aadt_traffic
            if matched_segment is not None and matched_segment.road_class == chosen_class
            else _AADT_BY_CLASS.get(chosen_class, 35000)
        )

        weather_ctx = (
            self._fetch_open_meteo_weather(latitude, longitude)
            if self.enable_live_lookup
            else None
        )
        temperature_c = weather_ctx["temperature_c"] if weather_ctx else 28.0
        precipitation_mm = weather_ctx["precipitation_mm"] if weather_ctx else 8.0
        freeze_thaw = weather_ctx["freeze_thaw_cycles_24h"] if weather_ctx else 0
        weather_source = weather_ctx["weather_source"] if weather_ctx else "baseline"

        return LocationContextResult(
            road_class=chosen_class,
            state=final_state,
            city=final_city,
            matched_road_name=matched_name,
            classification_reason=reason,
            is_emergency_route=is_emergency,
            is_public_transit_corridor=is_transit,
            aadt_traffic_volume=aadt,
            temperature_c=temperature_c,
            precipitation_mm=precipitation_mm,
            freeze_thaw_cycles_24h=freeze_thaw,
            weather_source=weather_source,
        )

    def _find_nearest_segment(
        self,
        latitude: float,
        longitude: float,
        segments: List[RoadSegment],
        max_km: float = 0.8,
    ) -> Optional[RoadSegment]:
        best: Optional[RoadSegment] = None
        best_dist = float("inf")
        for seg in segments:
            mid_lat = (seg.start_lat + seg.end_lat) / 2.0
            mid_lng = (seg.start_lng + seg.end_lng) / 2.0
            d = min(
                _haversine_km(latitude, longitude, seg.start_lat, seg.start_lng),
                _haversine_km(latitude, longitude, mid_lat, mid_lng),
                _haversine_km(latitude, longitude, seg.end_lat, seg.end_lng),
            )
            if d <= max_km and d < best_dist:
                best = seg
                best_dist = d
        return best
