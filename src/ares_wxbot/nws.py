"""Normalize NWS alert GeoJSON from separate exercise and official sources."""
from dataclasses import dataclass
from datetime import datetime, timezone
import json
import re
from urllib.parse import quote


def utc(value):
    if not isinstance(value, str):
        raise ValueError("Expected an ISO timestamp with a timezone offset.")
    date = datetime.fromisoformat(value)
    if date.tzinfo is None:
        raise ValueError("Expected an ISO timestamp with a timezone offset.")
    return date.astimezone(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")


def encoded(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def text(value, field):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"Missing or invalid NWS alert {field}.")
    return value


def polygon(geometry):
    if geometry is None:
        return None
    if not isinstance(geometry, dict) or geometry.get("type") not in ("Polygon", "MultiPolygon"):
        raise ValueError("Alert geometry must be Polygon, MultiPolygon or null.")
    coordinates = geometry.get("coordinates")
    polygons = [coordinates] if geometry["type"] == "Polygon" else coordinates
    if not isinstance(polygons, list) or not polygons:
        raise ValueError("Invalid alert polygon.")
    for part in polygons:
        if not isinstance(part, list) or not part:
            raise ValueError("Invalid alert polygon.")
        for ring in part:
            if not isinstance(ring, list) or len(ring) < 4 or ring[0] != ring[-1]:
                raise ValueError("Invalid alert polygon ring.")
            for point in ring:
                if not isinstance(point, list) or len(point) != 2 or any(
                    type(number) not in (int, float) for number in point
                ) or not (-180 <= point[0] <= 180 and -90 <= point[1] <= 90):
                    raise ValueError("Alert coordinates must be longitude and latitude in bounds.")
    return geometry


@dataclass(frozen=True)
class Revision:
    identity: str
    sent: str
    scope: str
    counties: tuple[str, ...]
    geometry: dict | None
    payload: dict
    raw: str


def parse_feature(feature, counties, live=None):
    if not isinstance(feature, dict) or feature.get("type") != "Feature":
        raise ValueError("Expected an alert GeoJSON Feature.")
    props = feature.get("properties")
    if not isinstance(props, dict):
        raise ValueError("Expected alert properties.")
    identity = text(props.get("id"), "ID")
    sent = utc(props.get("sent"))
    status = text(props.get("status"), "status").lower()
    accepted_statuses = ("exercise", "test") if live is None else ("actual", "exercise", "test")
    if status not in accepted_statuses:
        status = "unknown"
    action = {"Alert": "issue", "Update": "update", "Cancel": "cancel"}.get(
        text(props.get("messageType"), "messageType")
    )
    if action is None:
        raise ValueError("Unsupported NWS alert messageType.")
    references = props.get("references", [])
    if not isinstance(references, list) or any(not isinstance(ref, dict) for ref in references):
        raise ValueError("Expected a list of alert references.")
    predecessor_ids = list(dict.fromkeys(text(ref.get("identifier"), "reference ID") for ref in references))
    geocode = props.get("geocode", {})
    codes = geocode.get("SAME", []) if isinstance(geocode, dict) else None
    if not isinstance(codes, list) or any(
        not isinstance(code, str) or re.fullmatch(r"[0-9]{6}", code) is None for code in codes
    ):
        raise ValueError("Invalid alert SAME codes.")
    matched = tuple(sorted(set(counties).intersection(code[1:] for code in codes)))
    scope = "matched" if matched else "outside" if codes else "unknown"
    if live is not None:
        matched, scope = live_scope(live.zones, geocode, matched, scope)
        action, scope = live_action(props, action, scope)
    description = text(props.get("description"), "description")
    if live is not None and props.get("instruction"):
        description += "\n\n" + text(props["instruction"], "instruction")
    payload = {
        "provider_alert_id": identity,
        "event": text(props.get("event"), "event"),
        "status": status,
        "action": action,
        "official_text": description,
        "references": predecessor_ids,
    }
    if live is not None:
        payload["official_url"] = "https://api.weather.gov/alerts/" + quote(identity, safe=":.")
    for field in ("severity", "urgency", "certainty"):
        if props.get(field) is not None:
            payload[field] = text(props[field], field)
    for field, key in (("effective", "effective_at"), ("expires", "expires_at")):
        if props.get(field) is not None:
            payload[key] = utc(props[field])
    if "expires_at" in payload and payload["expires_at"] < payload.get("effective_at", sent):
        raise ValueError("Alert expiry precedes its effective time.")
    return Revision(identity, sent, scope, matched, polygon(feature.get("geometry")), payload, encoded(feature))


def live_scope(mapping, geocode, same_counties, same_scope):
    ugcs = geocode.get("UGC", [])
    if not isinstance(ugcs, list) or any(not isinstance(code, str) for code in ugcs):
        raise ValueError("Invalid alert UGC codes.")
    via_ugc = {county for county, zones in mapping.items() if set(zones).intersection(ugcs)}
    if same_scope == "outside" and via_ugc:
        return (), "geography_conflict"
    matched = tuple(sorted(set(same_counties) | via_ugc))
    return matched, "matched" if matched else same_scope


def live_action(props, action, scope):
    if action != "update":
        return action, scope
    parameters = props.get("parameters") or {}
    codes = parameters.get("VTEC", []) if isinstance(parameters, dict) else None
    if not isinstance(codes, list) or any(not isinstance(code, str) for code in codes):
        raise ValueError("Invalid alert VTEC parameters.")
    actions = {match.group(1) for code in codes
               if (match := re.match(r"^/[OTEX]\.([A-Z]{3})\.", code))}
    if "CAN" not in actions:
        return action, scope
    if actions == {"CAN"} and scope == "matched":
        return "cancel", scope
    if scope == "outside":
        return action, scope
    return action, "ambiguous_cancel"


def parse_poll(snapshot, counties, live=None):
    if not isinstance(snapshot, dict) or snapshot.get("type") != "FeatureCollection":
        raise ValueError("Expected an alert GeoJSON FeatureCollection.")
    if snapshot.get("pagination") is not None and snapshot["pagination"] != {}:
        raise ValueError("Replay polls must contain a complete snapshot.")
    features = snapshot.get("features")
    if not isinstance(features, list):
        raise ValueError("Expected a list of alert features.")
    return sorted((parse_feature(item, counties, live) for item in features),
                  key=lambda revision: (revision.sent, revision.identity))
