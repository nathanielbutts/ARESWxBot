"""Render supplemental weather products as part of the local dashboard."""
from html import escape

from .geometry import parts
from .product_cache import MAX_AGE, age_seconds
from .products import IMAGE_SIZE
from .radar_basemap import radar_layers

RISK = {"TSTM": "General thunderstorms", "MRGL": "Marginal risk", "SLGT": "Slight risk",
        "ENH": "Enhanced risk", "MDT": "Moderate risk", "HIGH": "High risk"}
QUALITY = {"Z": "Preliminary", "C": "Coarse pass", "S": "Screened", "V": "Verified",
           "X": "Rejected", "Q": "Questioned", "G": "Subjective good", "B": "Subjective bad"}


def panel(title, source, reading, body, extra_class=""):
    state = reading["state"]
    labels = {"current": "Current", "upcoming": "Upcoming", "degraded": "Cached",
              "stale": "Stale", "unavailable": "Unavailable"}
    failure = reading.get("problem")
    if failure:
        body += f'<p class="metadata provider-error">{escape(failure)}</p>'
    return f"""<section class="supplement {state} {extra_class}">
<div class="product-heading"><h2>{title}</h2><span>{labels[state]}</span></div>
<p class="metadata">{source}</p>{body}</section>"""


def radar_panel(reading, boundaries, alerts, time_tag):
    alert_polygons = [parts(product.event["area"].get("geometry")) for product in alerts
                      if product.state != "scheduled"]
    key = reading.get("image_key")
    bbox = reading["payload"]["bbox"] if key else reading["scope"]
    base, overlay, has_basemap = radar_layers(bbox, boundaries, alert_polygons)
    image = ""
    if key:
        observed = time_tag(reading["observed_at"])
        age = reading["age_seconds"] // 60
        image = (f'<img src="/radar.png?frame={escape(key)}" width="{IMAGE_SIZE[0]}" height="{IMAGE_SIZE[1]}" '
                 'alt="NOAA radar base reflectivity around the configured area.">')
        details = (f'<p class="metadata">Frame {observed} · {age} min old.</p>'
                   '<p class="metadata">A blank frame provides no radar coverage confirmation.</p>')
    else:
        details = "<p>No verified radar frame is cached.</p>"
    counts = "Blue outlines show counties. Orange outlines show alert polygons."
    if has_basemap:
        counts += " Towns, roads and waterways are from U.S. Census Bureau TIGERweb."
    body = (f'<div class="radar-picture">{base}{image}{overlay}</div>{details}'
            f'<p class="metadata">{counts}</p>'
            '<p><a href="https://radar.weather.gov/" rel="noreferrer">Open NWS radar</a></p>')
    return panel("Regional radar", "NOAA MRMS base reflectivity", reading, body, "radar-panel")


def metrics_view(metrics, at, time_tag, *, river=False):
    rows = []
    for row in metrics:
        value = "Unknown" if row["value"] is None else f'{row["value"]:,.1f} {escape(row["unit"])}'
        quality = row.get("quality")
        quality = quality if river else QUALITY.get(quality, "Quality unknown")
        details = []
        if quality:
            details.append(escape(str(quality)))
        if river and row.get("qualifier"):
            details.append(escape(str(row["qualifier"])))
        observed = row.get("observed_at")
        if observed:
            details.insert(0, time_tag(observed))
            if age_seconds(observed, at) >= MAX_AGE["water"]:
                details.append("Stale")
        metadata = f'<small>{" · ".join(details)}</small>' if details else ""
        rows.append(f'<div><dt>{escape(row["label"])}</dt><dd>{value}{metadata}</dd></div>')
    return f'<dl class="metric-grid">{"".join(rows)}</dl>'


def other_panels(products, at, time_tag):
    panels = []
    for key in ("observations", "spc", "water"):
        reading = products.get(key)
        if reading is None:
            continue
        data = reading.get("payload")
        if key == "observations":
            body = ("<p>No station report is cached.</p>" if data is None else
                    f'<p class="metadata">Observed {time_tag(reading["observed_at"])}</p>'
                    f'{metrics_view(data["metrics"], at, time_tag)}')
            provider = escape(data["provider"]) if data else "NOAA"
            panels.append(panel("Station observations", f'{provider} · {escape(reading["scope"])}', reading, body))
        elif key == "spc":
            lon, lat = reading["scope"]
            if data is None:
                body = "<p>No dated outlook is cached.</p>"
            else:
                category = RISK.get(data["category"], "No outlook category at this point")
                body = f"""<p class="outlook-category">{category}</p><p class="metadata">
Issued {time_tag(reading['observed_at'])}<br>Valid {time_tag(data['valid_from'])}
through {time_tag(data['valid_until'])}</p>"""
            body += '<p><a href="https://www.spc.noaa.gov/products/outlook/" rel="noreferrer">Open SPC outlooks</a></p>'
            panels.append(panel("Day 1 convective outlook", f'SPC · {lat:.4f}, {lon:.4f}', reading, body))
        else:
            body = ("<p>No dated gauge reading is cached.</p>" if data is None else
                    metrics_view(data["metrics"], at, time_tag, river=True))
            site = escape(reading["scope"])
            body += f'<p><a href="https://waterdata.usgs.gov/monitoring-location/{site}/" rel="noreferrer">Open USGS gauge</a></p>'
            panels.append(panel("River observations", f'USGS · {site}', reading, body))
    if not panels:
        return ""
    return '<div class="supplement-grid">' + "".join(panels) + '</div>'
