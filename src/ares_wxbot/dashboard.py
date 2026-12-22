"""Read-only dashboard for the selected ARESWxBot database."""
from dataclasses import dataclass
from datetime import datetime
from functools import partial
from html import escape
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import sqlite3
from urllib.parse import parse_qs, urlsplit
import re

from .collector import database, revision_graph, snapshot
from .geometry import ASSETS, load_boundaries, map_paths, matching_counties
from .live import now_utc
from .nws import utc
from .product_cache import radar_image, view
from .product_views import other_panels, radar_panel
from .presentation import approved_events

SEVERITY = {"extreme": 0, "severe": 1, "moderate": 2, "minor": 3}
CURRENT_STATES = ("active", "scheduled", "nws_active")
HISTORY_LIMIT = 25
ASSET_TYPES = {"dashboard.css": "text/css; charset=utf-8",
               "dashboard.js": "application/javascript; charset=utf-8",
               "obs.js": "application/javascript; charset=utf-8"}


@dataclass(frozen=True)
class Product:
    event: dict
    state: str
    counties: tuple[str, ...]
    coverage: str
    reasons: tuple[str, ...] = ()


def source_records(db, status, boundaries):
    projected = {item["revision"]: (item["event"], item["state"], "", set())
                 for item in status["alerts"]}
    current = status.get("nws_active_feed", {}).get("products", [])
    revisions = {row["id"]: (json.loads(row["envelope"]), row["scope"])
                 for row in db.execute("SELECT id, envelope, scope FROM revisions ORDER BY sent, id")}
    overlaps = {identity: matching_counties(event["area"].get("geometry"), boundaries)
                for identity, (event, _) in revisions.items()}
    polygon_matches = {identity for identity, (_, scope) in revisions.items()
                       if scope == "unknown" and overlaps[identity]}
    terminated = {key for item in status["alerts"] if item["state"] == "canceled"
                  for key in (item["root"], item["revision"])}
    if polygon_matches:
        known_roots = {item["root"] for item in status["alerts"]}
        _, heads, canceled, _ = revision_graph(
            db, live=not status["exercise"], geographic_matches=polygon_matches,
        )
        for root in sorted(polygon_matches.intersection(heads).difference(known_roots)):
            head = canceled.get(root, heads[root])
            event, scope = revisions[head]
            if root in canceled:
                state = "canceled"
                terminated.update((root, head))
            else:
                state = product_state(event, status["as_of"])
            if head in projected:
                # One cancellation product can reference several county roots.
                projected[head][3].update(overlaps[root])
            else:
                projected[head] = (event, state, scope, set(overlaps[root]))

    result = dict(projected)
    previous = set()
    queue = [(ref, event["occurred_at"]) for event, _, _, _ in projected.values()
             for ref in event["payload"].get("references", [])]
    while queue:
        ref, before = queue.pop()
        if ref in previous or ref not in revisions:
            continue
        event, _ = revisions[ref]
        if event["occurred_at"] >= before:
            continue
        previous.add(ref)
        queue.extend((ancestor, event["occurred_at"]) for ancestor in event["payload"]["references"])
    for identity, (event, _) in revisions.items():
        if terminated.intersection(event["payload"]["references"]):
            terminated.add(identity)
    for item in current:
        event = item["event"]
        identity = event["payload"]["provider_alert_id"]
        if identity not in previous and identity not in terminated:
            result.setdefault(identity, (event, "nws_active", item["county_scope"], set()))
    if status["exercise"]:
        needs_review = {item["provider_id"] for item in status["review"]}
        for identity, (event, scope) in revisions.items():
            if (identity not in previous and identity not in terminated
                    and (scope != "matched" or identity in needs_review)):
                result.setdefault(identity, (event, "needs_review", scope, set()))
    return result, overlaps


def product_state(event, at):
    payload = event["payload"]
    expires = payload.get("expires_at")
    if at is None or expires is None:
        return "needs_review"
    if expires <= at:
        return "expired"
    return "scheduled" if payload.get("effective_at", event["occurred_at"]) > at else "active"


def classify(db, status, boundaries, selected):
    reasons = {item["provider_id"]: set(item["reasons"]) for item in status["review"]}
    products = []
    records, overlaps = source_records(db, status, boundaries)
    for identity, (event, state, scope, inherited) in records.items():
        area, payload = event["area"], event["payload"]
        geometry = area.get("geometry")
        codes = set(area.get("county_fips", []))
        overlap = overlaps[identity]
        counties = tuple(sorted(codes | overlap | inherited))
        notes = reasons.get(identity, set())
        # A selected county with no boundary can still match by official county code.
        outside = scope == "outside" and not overlap
        disjoint = (geometry is not None and any(code in boundaries and code not in overlap
                                                  for code in codes))
        if outside or (selected and counties and selected not in counties):
            continue
        if not counties:
            coverage = "County coverage unavailable"
        elif disjoint:
            coverage = "County codes and polygon differ"
        elif overlap and codes:
            coverage = "County codes and polygon overlap"
        elif overlap:
            coverage = "Polygon intersects county"
        elif inherited and not codes:
            coverage = "County from linked alert"
        else:
            coverage = "Provider county codes"

        if state in ("nws_active", "needs_review"):
            at = status["as_of"]
            expires = payload.get("expires_at")
            blocker = notes - {"unknown_scope", "missing_reference", "unresolved_or_ambiguous_chain"}
            candidate = state == "nws_active"
            if payload["action"] == "cancel":
                state = "canceled" if state == "nws_active" and counties and not blocker else "needs_review"
            elif expires and at and expires <= at:
                state = "expired"
            elif candidate and counties and not blocker and not disjoint and expires and at:
                state = "scheduled" if payload.get("effective_at", event["occurred_at"]) > at else (
                    "nws_active" if state == "nws_active" else "active"
                )
            else:
                state = "needs_review"
        elif state in CURRENT_STATES and (not counties or disjoint or notes & {
            "geography_conflict", "ambiguous_cancel", "unknown_status",
        }):
            state = "needs_review"
        if state in CURRENT_STATES and scope == "outside":
            coverage = "Polygon intersects county, provider codes differ"
            state = "needs_review"
        if scope in ("geography_conflict", "ambiguous_cancel") and state not in ("expired", "canceled"):
            state = "needs_review"
        products.append(Product(event, state, counties, coverage, tuple(sorted(notes))))

    products.sort(key=lambda item: item.event["occurred_at"], reverse=True)
    current = [item for item in products if item.state in CURRENT_STATES]
    order = {"active": 0, "nws_active": 0, "scheduled": 1}
    current.sort(key=lambda item: (order[item.state],
                                  SEVERITY.get(item.event["payload"].get("severity", "").lower(), 4)))
    review = [item for item in products if item.state == "needs_review"]
    history = [item for item in products if item.state in ("expired", "canceled")]
    return current, review, history[:HISTORY_LIMIT]


def local_time(value, settings):
    if value is None:
        return "Unavailable"
    date = datetime.fromisoformat(value).astimezone(settings.zone)
    return date.strftime("%b %d, %Y %H:%M %Z")


def time_tag(value, settings):
    if value is None:
        return "Unavailable"
    return f'<time datetime="{escape(value)}">{escape(local_time(value, settings))}</time>'


def source_panel(status, settings):
    feed = status["source"]
    labels = {
        "ok": ("Current", "The latest poll completed."),
        "degraded": ("Degraded", "The latest poll failed. Showing cached products."),
    }
    if feed["freshness"] == "stale":
        label, detail = "Stale", "Updates may be missing. Showing cached products."
    elif feed["freshness"] == "unknown":
        label, detail = "Unavailable", "No successful poll has been recorded."
    else:
        label, detail = labels[feed["state"]]
    age = feed["age_seconds"]
    age_text = f"{int(age) // 60}m {int(age) % 60:02d}s" if age is not None else "Unavailable"
    failure = f'<p class="source-note">{escape(feed["last_failure"])}</p>' if feed["last_failure"] else ""
    gap = ('<p class="source-note">An outage exceeded the history window. Earlier products may be missing.</p>'
           if status.get("nws_active_feed", {}).get("history_gap") else "")
    return f"""<section id="source" class="source {label.lower()}" aria-labelledby="source-label">
<div><h2 id="source-label">Source status <span>{label}</span></h2><p>{detail}</p>{failure}{gap}</div>
<dl><div><dt>Last successful poll</dt><dd>{time_tag(feed['last_success_at'], settings)}</dd></div>
<div><dt>Data age</dt><dd>{age_text}</dd></div>
<div><dt>As of</dt><dd>{time_tag(status['as_of'], settings)}</dd></div></dl></section>"""


def product_card(product, settings, names):
    event = product.event
    payload = event["payload"]
    severity = payload.get("severity", "Unspecified")
    states = {"active": "Active", "nws_active": "NWS active feed", "scheduled": "Scheduled",
              "expired": "Expired product", "canceled": "Canceled", "needs_review": "Needs review"}
    severity_class = severity.lower() if severity.lower() in SEVERITY else "unknown"
    areas = ", ".join(names[county] for county in product.counties)
    geometry = "Alert polygon available" if event["area"].get("geometry") else "No polygon supplied"
    county_text = escape(areas) if areas else "No county confirmed"
    provenance = "NWS" if event["verification"] == "official_source" else "Synthetic exercise fixture"
    evidence = {"missing_reference": "Earlier product unavailable",
                "unresolved_or_ambiguous_chain": "Lifecycle unresolved",
                "unknown_status": "Unknown product status", "unknown_scope": "County code evidence unavailable",
                "geography_conflict": "Conflicting geography", "ambiguous_cancel": "Ambiguous cancellation",
                "nonpreceding_reference": "Reference timestamps conflict"}
    notes = ", ".join(evidence[reason] for reason in product.reasons if reason in evidence)
    note = f'<p class="metadata">{escape(notes)}</p>' if notes else ""
    endpoint = payload.get("official_url")
    link = (f'<p><a href="{escape(endpoint)}" rel="noreferrer">Open NWS product</a></p>'
            if endpoint and endpoint.startswith("https://api.weather.gov/alerts/") else "")
    product_id = escape(event["event_id"])
    return f"""<article class="product {severity_class}">
<div class="product-heading"><h3>{escape(payload['event'])}</h3><span>{states[product.state]}</span></div>
<p class="metadata">{escape(severity)} severity · {provenance}</p>
<dl class="product-times"><div><dt>Issued</dt><dd>{time_tag(event['occurred_at'], settings)}</dd></div>
<div><dt>Effective</dt><dd>{time_tag(payload.get('effective_at'), settings)}</dd></div>
<div><dt>Product expires</dt><dd>{time_tag(payload.get('expires_at'), settings)}</dd></div></dl>
<p class="coverage">{county_text} · {escape(product.coverage)} · {geometry}</p>{note}
<details id="message-{product_id}"><summary>{'Exercise message' if event['is_exercise'] else 'NWS message'}</summary>
<div class="provider-text">{escape(payload['official_text'])}</div>{link}</details></article>"""


def map_panel(boundaries, products, boundary_credit):
    geometries = [item.event["area"].get("geometry") for item in products if item.state != "scheduled"]
    paths = map_paths(boundaries, geometries)
    if paths is None:
        content = "<p>No county outline or current alert polygon is available.</p>"
    else:
        county, alerts = paths
        outline = "".join(f'<path class="outline" d="{path}"/>' for path in county)
        areas = "".join(f'<path class="alert-area" d="{path}"/>' for path in alerts)
        names = ", ".join(boundary.name for boundary in boundaries) or "No county outline available"
        count = len(alerts)
        legend = []
        if county:
            legend.append('<li><span class="county-key" aria-hidden="true"></span>County outline</li>')
        if alerts:
            legend.append('<li><span class="alert-key" aria-hidden="true"></span>Alert polygon</li>')
        description = f"{names}. {count} current alert {'polygon' if count == 1 else 'polygons'}."
        content = f"""<svg viewBox="0 0 600 360" role="img" aria-labelledby="map-title map-summary">
<title id="map-title">County and alert map</title><desc id="map-summary">{escape(description)}</desc>
{outline}{areas}</svg>
<ul class="map-key">{''.join(legend)}</ul>
<p>{escape(description)} Alert cards list county and polygon coverage in text.</p>"""
    credit = f'<p class="metadata">{escape(boundary_credit)}</p>' if boundaries else ""
    return f'<section class="map" aria-labelledby="map-heading"><h2 id="map-heading">County map</h2>{content}{credit}</section>'


def render_dashboard(status, groups, settings, boundaries, selected, boundary_credit, supplemental):
    current, review, history = groups
    names = {county: boundaries[county].name if county in boundaries else f"FIPS {county}"
             for county in settings.counties}
    options = ['<option value="">All configured counties</option>']
    for county, name in names.items():
        chosen = " selected" if county == selected else ""
        options.append(f'<option value="{county}"{chosen}>{escape(name)}</option>')
    shown_boundaries = [value for county, value in boundaries.items() if not selected or county == selected]
    active = [item for item in current if item.state != "scheduled"]
    scheduled = [item for item in current if item.state == "scheduled"]
    current_html = "".join(product_card(item, settings, names) for item in active)
    current_html = current_html or '<p class="empty">No current products in this view.</p>'
    review_html = "".join(product_card(item, settings, names) for item in review)
    history_html = "".join(product_card(item, settings, names) for item in history)
    optional = ""
    if scheduled:
        items = "".join(product_card(item, settings, names) for item in scheduled)
        optional += f'<section aria-labelledby="scheduled-heading"><h2 id="scheduled-heading">Scheduled products</h2>{items}</section>'
    if review:
        optional += f'<section aria-labelledby="review-heading"><h2 id="review-heading">Needs review</h2>{review_html}</section>'
    if history:
        optional += f'<section aria-labelledby="history-heading"><h2 id="history-heading">Recent expired or canceled products</h2>{history_html}</section>'
    mode = "Exercise data" if status["exercise"] else "NWS alerts"
    obs_link = '<a href="/obs">OBS preview</a>' if settings.live and settings.live.public_output else ""
    timestamp = partial(time_tag, settings=settings)
    radar = supplemental.get("radar")
    radar_html = radar_panel(radar, shown_boundaries, current, timestamp) if radar else ""
    panels = other_panels(supplemental, status["as_of"], timestamp)
    return page("Weather alerts", f"""<header><p class="brand">ARESWxBot</p><span class="mode">{mode}</span>
<h1>Weather alerts</h1><p class="area-name">{escape(settings.label)}</p></header>
{source_panel(status, settings)}
<form action="/" method="get" class="filters">
<label for="county">County</label><select id="county" name="county">{''.join(options)}</select>
<button type="submit">Apply filter</button><a id="manual-refresh" href="?county={selected}">Refresh</a>{obs_link}
<label class="refresh-toggle" hidden><input id="refresh" type="checkbox" checked> Refresh every 30s</label></form>
<div id="products"><div class="layout"><div class="list">
<section aria-labelledby="alerts-heading"><h2 id="alerts-heading">Current products ({len(active)})</h2>{current_html}</section>
{optional}{panels}</div><div class="weather-side">{radar_html}{map_panel(shown_boundaries, current, boundary_credit)}</div></div></div>""",
        refresh_script=not status["exercise"])


def render_obs(events, state, settings):
    cards = []
    for event in events:
        payload = event["payload"]
        cards.append(f"""<article class="obs-card"><h2>{escape(payload['event'])}</h2>
<p>NWS · Issued {time_tag(event['occurred_at'], settings)} · Product expires
{time_tag(payload['expires_at'], settings)}</p>
<div class="provider-text">{escape(payload['official_text'])}</div></article>""")
    if not cards:
        message = ("No approved current NWS alerts." if state["source"]["state"] == "ok"
                   else "Approved alert feed unavailable.")
        cards.append(f"<p>{message}</p>")
    return f"""<!doctype html><html lang="en" class="obs-page"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Approved NWS alerts | ARESWxBot</title><link rel="stylesheet" href="/dashboard.css">
<script defer src="/obs.js"></script></head><body><main id="obs-board">
<header><p class="brand">ARESWxBot</p><h1>Approved NWS alerts</h1>
<p>{escape(settings.label)}</p></header>{''.join(cards)}</main></body></html>"""


def page(title, content, *, refresh_script=False):
    script = '<script defer src="/dashboard.js"></script>' if refresh_script else ""
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{escape(title)} | ARESWxBot</title><link rel="stylesheet" href="/dashboard.css">{script}
</head><body><main>{content}</main></body></html>"""


class DashboardHandler(BaseHTTPRequestHandler):
    timeout = 5

    def __init__(self, *args, path, settings, boundaries, boundary_credit, **kwargs):
        self.database_path = path
        self.settings = settings
        self.boundaries = boundaries
        self.boundary_credit = boundary_credit
        super().__init__(*args, **kwargs)

    def log_message(self, format, *args):
        pass

    def send_content(self, status, content, mime="text/html; charset=utf-8"):
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(content)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy",
                         "default-src 'none'; img-src 'self'; style-src 'self'; script-src 'self'; connect-src 'self'; "
                         "frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
        self.end_headers()
        self.wfile.write(content)

    def message(self, status, title, detail):
        self.send_content(status, page(title, f"<h1>{escape(title)}</h1><p>{escape(detail)}</p>").encode())

    def do_GET(self):
        authority = f"127.0.0.1:{self.server.server_port}"
        if self.headers.get_all("Host") != [authority]:
            self.message(HTTPStatus.BAD_REQUEST, "Invalid host", "Open the URL printed in the terminal.")
            return
        try:
            url = urlsplit(self.path)
            if url.scheme or url.netloc:
                raise ValueError
            asset = url.path.removeprefix("/")
            if asset in ASSET_TYPES:
                self.send_content(HTTPStatus.OK, (ASSETS / asset).read_bytes(), ASSET_TYPES[asset])
                return
            if url.path == "/obs":
                if not (self.settings.live and self.settings.live.public_output):
                    self.message(HTTPStatus.NOT_FOUND, "OBS view disabled", "Enable public output in a live profile.")
                    return
                with database(self.database_path, self.settings, write=False) as db:
                    state = snapshot(db, self.settings, wall_time=utc(now_utc().isoformat()))
                    events = approved_events(db, state)
                self.send_content(HTTPStatus.OK, render_obs(events, state, self.settings).encode())
                return
            if url.path == "/radar.png":
                frames = parse_qs(url.query, max_num_fields=1).get("frame", [])
                if len(frames) != 1 or not re.fullmatch(r"[0-9a-f]{64}", frames[0]):
                    raise ValueError
                with database(self.database_path, self.settings, write=False) as db:
                    image = radar_image(db, self.settings, frames[0])
                if image is None:
                    self.message(HTTPStatus.NOT_FOUND, "Radar frame unavailable", "Reload for the latest cached frame.")
                else:
                    self.send_content(HTTPStatus.OK, image, "image/png")
                return
            if url.path != "/":
                self.message(HTTPStatus.NOT_FOUND, "Page unavailable", "Open the dashboard from its home page.")
                return
            query = parse_qs(url.query, keep_blank_values=True, max_num_fields=1)
            values = query.get("county", [""])
            if len(values) != 1 or set(query) - {"county"}:
                raise ValueError
            selected = values[0]
            if selected and selected not in self.settings.counties:
                raise ValueError
            wall_time = utc(now_utc().isoformat()) if self.settings.live else None
            with database(self.database_path, self.settings, write=False) as db:
                status = snapshot(db, self.settings, wall_time=wall_time)
                groups = classify(db, status, self.boundaries, selected)
                supplemental = view(db, self.settings, wall_time)
            body = render_dashboard(
                status, groups, self.settings, self.boundaries, selected, self.boundary_credit, supplemental,
            )
        except (OSError, sqlite3.Error):
            self.message(HTTPStatus.SERVICE_UNAVAILABLE, "Weather data unavailable",
                         "Check the selected database and reload the dashboard.")
            return
        except ValueError:
            self.message(HTTPStatus.BAD_REQUEST, "Dashboard request unavailable",
                         "Check the selected county and database profile.")
            return
        self.send_content(HTTPStatus.OK, body.encode())


def serve_dashboard(path, settings, port, boundary_path, credit):
    with database(path, settings, write=False):
        pass
    boundaries = load_boundaries(boundary_path, settings.counties)
    handler = partial(DashboardHandler, path=path, settings=settings, boundaries=boundaries, boundary_credit=credit)
    with ThreadingHTTPServer(("127.0.0.1", port), handler) as server:
        print(f"ARESWxBot dashboard http://127.0.0.1:{server.server_port}/", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
