"""Settings for separately stored exercise and NWS profiles."""
from dataclasses import dataclass
from pathlib import Path
import re
from zoneinfo import ZoneInfo

import yaml


@dataclass(frozen=True)
class ProductSettings:
    interval: int
    radar_bbox: tuple[float, float, float, float] | None
    station: str | None
    spc_point: tuple[float, float] | None
    gauge: str | None

    def sources(self):
        return {name: target for name, target in (
            ("radar", self.radar_bbox), ("observations", self.station),
            ("spc", self.spc_point), ("water", self.gauge),
        ) if target is not None}


@dataclass(frozen=True)
class LiveSettings:
    zones: dict[str, tuple[str, ...]]
    user_agent: str
    interval: int
    history_hours: int
    products: ProductSettings | None = None
    public_output: bool = False
    tts: bool = False


@dataclass(frozen=True)
class Settings:
    instance: str
    area: str
    label: str
    counties: tuple[str, ...]
    zone: ZoneInfo
    stale_after: int
    database: Path
    live: LiveSettings | None = None


def load_settings(path):
    config = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(config, dict):
        raise ValueError("Configuration must be a mapping.")
    runtime = config.get("runtime")
    weather = config.get("weather")
    area = config.get("area")
    if not all(isinstance(section, dict) for section in (runtime, weather, area)):
        raise ValueError("Configuration requires runtime, weather and area sections.")
    exercise, enabled = runtime.get("exercise_mode"), weather.get("live_fetch_enabled")
    if config.get("bot") != "ARESWxBot":
        raise ValueError("Configuration bot must be ARESWxBot.")
    if type(exercise) is not bool or type(enabled) is not bool or exercise == enabled:
        raise ValueError("Choose exercise_mode: true with live_fetch_enabled: false, or the reverse.")
    counties = area.get("county_fips")
    if not isinstance(counties, list) or not counties or any(
        not isinstance(code, str) or re.fullmatch(r"[0-9]{5}", code) is None for code in counties
    ):
        raise ValueError("area.county_fips must contain quoted five-digit county codes.")
    live = None if exercise else load_live_settings(area, weather, set(counties), runtime)
    database_key = "database" if exercise else "live_database"
    values = (config.get("instance_id"), area.get("area_id"), area.get("label"),
              area.get("timezone"), runtime.get(database_key))
    if any(not isinstance(value, str) or not value.strip() for value in values):
        raise ValueError("Supply the instance, area ID, label, timezone and database path.")
    stale_after = weather.get("stale_after_seconds")
    if type(stale_after) is not int or stale_after <= 0:
        raise ValueError("weather.stale_after_seconds must be a positive integer.")
    instance, area_id, label, zone, database = values
    return Settings(instance, area_id, label, tuple(sorted(set(counties))), ZoneInfo(zone),
                    stale_after, Path(database), live)


def load_live_settings(area, weather, counties, runtime):
    mapping = area.get("nws_zones")
    if not isinstance(mapping, dict) or set(mapping) != counties:
        raise ValueError("Map each configured FIPS code to its county and public forecast UGCs in area.nws_zones.")
    zones = {}
    for county, codes in mapping.items():
        if not isinstance(codes, list) or any(
            not isinstance(code, str) or re.fullmatch(r"[A-Z]{2}[CZ][0-9]{3}", code) is None
            for code in codes
        ):
            raise ValueError("NWS zone mappings must be lists of county or public forecast UGCs.")
        county_codes = [code for code in codes if code[2] == "C"]
        if len(county_codes) != 1 or county_codes[0][3:] != county[2:] or not any(
            code[2] == "Z" and code[:2] == county_codes[0][:2] for code in codes
        ):
            raise ValueError("Each FIPS mapping requires its county UGC and a public forecast UGC.")
        zones[county] = tuple(sorted(set(codes)))
    agent = weather.get("contact_user_agent")
    if (not isinstance(agent, str) or not agent.isascii() or not agent.isprintable()
            or len(agent) > 240 or not re.search(r"@[^ @]+\.[^ @]+|https://[^ )]+", agent)
            or "example.com" in agent.lower() or "replace" in agent.lower()):
        raise ValueError("Set weather.contact_user_agent to an application name with a real contact email or HTTPS URL.")
    interval = weather.get("poll_interval_seconds")
    if type(interval) is not int or not 30 <= interval <= 3600:
        raise ValueError("weather.poll_interval_seconds must be between 30 and 3600.")
    history = weather.get("history_hours", 24)
    if type(history) is not int or not 1 <= history <= 144:
        raise ValueError("weather.history_hours must be between 1 and 144.")
    public, tts = runtime.get("public_output_enabled", False), weather.get("tts_enabled", False)
    if type(public) is not bool or type(tts) is not bool:
        raise ValueError("Public output and TTS settings must be true or false.")
    return LiveSettings(zones, agent, interval, history, load_products(weather, counties), public, tts)


def coordinates(value, limits, label):
    if not isinstance(value, list) or len(value) != len(limits) or any(
        type(number) not in (int, float) or not low <= number <= high
        for number, (low, high) in zip(value, limits)
    ):
        raise ValueError(f"Set {label} to valid longitude and latitude coordinates.")
    return tuple(float(number) for number in value)


def load_products(weather, counties):
    flags = ("radar_enabled", "observations_enabled", "spc_enabled", "water_enabled")
    enabled = [weather.get(flag, False) for flag in flags]
    if any(type(flag) is not bool for flag in enabled):
        raise ValueError("Product enable settings must be true or false.")
    if not any(enabled):
        return None
    interval = weather.get("product_interval_seconds", 300)
    if type(interval) is not int or not 300 <= interval <= 3600:
        raise ValueError("weather.product_interval_seconds must be between 300 and 3600.")
    defaults = {}
    if counties == {"21227"}:
        defaults = {"radar_bbox": [-87.4, 36.25, -85.45, 37.7], "observation_station": "KBWG",
                    "spc_point": [-86.4197, 36.9645], "water_gauge": "USGS-03314500"}
    options = defaults | weather
    radar, observations, spc, water = enabled
    bbox = None
    if radar:
        bbox = coordinates(options.get("radar_bbox"), [(-180, 180), (-85, 85)] * 2, "weather.radar_bbox")
        west, south, east, north = bbox
        if not (0 < east - west <= 30 and 0 < north - south <= 20):
            raise ValueError("weather.radar_bbox must describe a regional west, south, east, north extent.")
    station = options.get("observation_station") if observations else None
    if observations and (not isinstance(station, str) or not re.fullmatch(r"[A-Z0-9]{3,6}", station)):
        raise ValueError("Set weather.observation_station to an NWS station ID.")
    point = coordinates(options.get("spc_point"), [(-180, 180), (-90, 90)], "weather.spc_point") if spc else None
    gauge = options.get("water_gauge") if water else None
    if water and (not isinstance(gauge, str) or not re.fullmatch(r"USGS-[0-9]{8,15}", gauge)):
        raise ValueError("Set weather.water_gauge to a USGS monitoring location ID.")
    return ProductSettings(interval, bbox, station, point, gauge)
