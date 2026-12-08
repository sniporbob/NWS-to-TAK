#!/usr/bin/env python3
"""NWS alert polygons -> TAK CoT. Python 3.10+. See config.toml and README.md.

With archive=false, ordinary polygons are not restored after ATAK restarts.
Geofenced polygons always use persistent drawings; offline clients that miss
their delete messages may need manual cleanup.
"""
from __future__ import annotations

import sys

if sys.version_info < (3, 10):
    raise SystemExit(
        f"Python 3.10 or newer is required; this interpreter is {sys.version.split()[0]}. "
        "Run the script with Python 3.10+."
    )

import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
import hashlib
import json
import logging
import math
from pathlib import Path
import re
import signal
import socket
import ssl
import threading
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlparse, urljoin
from urllib.request import Request, urlopen
import uuid
import xml.etree.ElementTree as ET

try:
    import tomllib
except ModuleNotFoundError:
    try:
        import tomli as tomllib
    except ModuleNotFoundError:
        raise SystemExit(
            "Missing TOML parser: Python 3.10 needs the tomli package. "
            f'Install the dependencies with: "{sys.executable}" -m pip install -r requirements.txt'
        )

try:
    import mgrs
    from pyproj import CRS, Geod, Transformer
    from shapely import constrained_delaunay_triangles, make_valid, normalize, transform
    from shapely.affinity import translate
    from shapely.geometry import LineString, MultiPolygon, Polygon, box
    from shapely.ops import split, unary_union
except ImportError as exc:
    raise SystemExit(
        f'Missing dependency: {exc}. Run: "{sys.executable}" -m pip install -r requirements.txt'
    )

VERSION = "1.1.0"
# ATAK Common Commo's streaming receiver has a UDP-sized per-message buffer,
# even over TCP/TLS. Leave headroom for XML/protobuf transport framing.
ATAK_DRAWING_BYTES = 60000
DRAWING_TYPE = "u-d-f"
# A generic, non-atom point: ATAK applies marker expiry without the extra delay
# used for stale tactical units. Its <shape> polyline is removed with its owner.
TEMPORARY_POLYGON_TYPE = "b-m-p-s-p"
UTC = timezone.utc
LOG = logging.getLogger("nws_tak")
STOP = threading.Event()
GEOD = Geod(ellps="WGS84")
API = "https://api.weather.gov"
SEVERITIES = {"Extreme", "Severe", "Moderate", "Minor", "Unknown"}
DEFAULTS = {
    "api": {"user_agent": "nws-to-tak/1.0 (set your contact in config.toml)",
            "areas": [], "poll_seconds": 60, "timeout_seconds": 25,
            "retries": 2, "request_interval_seconds": 0.25,
            "zone_workers": 4, "zone_cache_hours": 24, "resolve_zones": True},
    "region": {"enabled": False, "format": "dd", "bbox": [],
               "corners": [], "clip": False},
    "filters": {"all_event_types": False, "event_types": [],
                "severities": ["Extreme", "Severe", "Moderate", "Minor"],
                "statuses": ["Actual"], "urgencies": [], "certainties": []},
    "tak": {"protocol": "tcp", "tcp_mode": "stream", "host": "127.0.0.1", "port": 8087,
            "timeout_seconds": 15, "namespace": "nws-weather",
            "callsign_prefix": "NWS", "stale_seconds": 300,
            "archive": False, "labels": True, "max_event_bytes": 60000,
            "udp_max_bytes": 60000, "send_interval_seconds": 0.05,
            "delete_repeats": 3},
    "tls": {"ca_file": "", "cert_file": "", "key_file": "",
            "key_password_env": "", "server_hostname": ""},
    "geometry": {"simplify_meters": 0, "max_parts_per_alert": 2000},
    "style": {"stroke_color": "#FFAA00", "fill_color": "#FFAA00",
              "fill_opacity": 45, "stroke_weight": 3.0,
              "by_severity": {}, "by_event": {}},
    "geofence": {"enabled": False,
                 "event_types": ["Tornado Warning", "Flash Flood Warning"], "severities": [],
                 "tracking": True, "trigger": "Entry",
                 "monitor": "TAKUsers", "monitor_uids": [],
                 "bounding_sphere_meters": 160000, "elevation_monitored": False,
                 "min_elevation_m_hae": -1000000, "max_elevation_m_hae": 1000000},
    "storage": {"state_file": "runtime/state.json", "cache_dir": "runtime/zones"},
}


def utcnow():
    return datetime.now(UTC)


def iso(dt):
    return dt.astimezone(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def date(value):
    if not value:
        return None
    dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if dt.tzinfo is None:
        raise ValueError(f"Timestamp has no time zone: {value}")
    return dt.astimezone(UTC)


def refresh_packet_time(packet, now, expires, stale_seconds):
    event = ET.fromstring(packet)
    event.set("time", iso(now))
    event.set("start", iso(now))
    event.set("stale", iso(min(expires, now + timedelta(seconds=stale_seconds))))
    return ET.tostring(event, encoding="utf-8")


def atomic_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)


def number(value, name, low, high):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError(f"{name} must be a finite number")
    if not low <= value <= high:
        raise ValueError(f"{name} must be between {low} and {high}")


def load_config(path):
    path = Path(path).resolve()
    raw = tomllib.loads(path.read_text(encoding="utf-8-sig"))
    cfg = deepcopy(DEFAULTS)
    for section, values in raw.items():
        if section not in cfg or not isinstance(values, dict):
            raise ValueError(f"Unknown or invalid config section: {section}")
        unknown = set(values) - set(cfg[section])
        if unknown:
            raise ValueError(f"Unknown {section} setting(s): {', '.join(sorted(unknown))}")
        cfg[section].update(values)
    # Supplying coordinates implicitly enables the region when the enabled flag is omitted.
    # An omitted/empty region now means no local spatial restriction.
    region_input = raw.get("region", {})
    if "enabled" not in region_input:
        cfg["region"]["enabled"] = bool(region_input.get("bbox") or region_input.get("corners"))
    for section, values in DEFAULTS.items():
        for key, default in values.items():
            value = cfg[section][key]
            name = f"{section}.{key}"
            if isinstance(default, bool) and type(value) is not bool:
                raise ValueError(f"{name} must be true or false")
            if isinstance(default, str) and not isinstance(value, str):
                raise ValueError(f"{name} must be a string")
            if isinstance(default, list) and not isinstance(value, list):
                raise ValueError(f"{name} must be a list")
            if isinstance(default, dict) and not isinstance(value, dict):
                raise ValueError(f"{name} must be a table")
            if type(default) in (int, float):
                number(value, name, 0 if default >= 0 else -1e6, 1e9)
                if type(default) is int and type(value) is not int:
                    raise ValueError(f"{name} must be an integer")
    a, t, f, g = (cfg[k] for k in ("api", "tak", "filters", "geofence"))
    for key in ("areas",):
        if not all(isinstance(x, str) and re.fullmatch(r"[A-Z]{2}", x) for x in a[key]):
            raise ValueError("api.areas must contain two-letter uppercase state/marine codes")
    for key in ("event_types", "severities", "statuses", "urgencies", "certainties"):
        if not all(isinstance(x, str) and x for x in f[key]):
            raise ValueError(f"filters.{key} must contain nonempty strings")
    for key, allowed in {
        "severities": SEVERITIES, "statuses": {"Actual", "Exercise", "System", "Test", "Draft"},
        "urgencies": {"Immediate", "Expected", "Future", "Past", "Unknown"},
        "certainties": {"Observed", "Likely", "Possible", "Unlikely", "Unknown"},
    }.items():
        if set(f[key]) - allowed:
            raise ValueError(f"Invalid filters.{key}; allowed: {', '.join(sorted(allowed))}")
    if not f["severities"] or not f["statuses"]:
        raise ValueError("Select at least one severity and status")
    if not f["all_event_types"] and not f["event_types"]:
        raise ValueError("Select event_types or set filters.all_event_types=true")
    if t["protocol"] not in {"tcp", "udp", "tls"}:
        raise ValueError("tak.protocol must be tcp, udp, or tls")
    if t["tcp_mode"] not in {"single", "stream"}:
        raise ValueError("tak.tcp_mode must be single or stream")
    if not t["host"].strip() or any(s in t["host"] for s in ("://", "/", "[", "]")):
        raise ValueError("tak.host must be a hostname/IP only; enter port separately (IPv6 without brackets)")
    number(t["port"], "tak.port", 1, 65535)
    if not re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", t["namespace"]):
        raise ValueError("tak.namespace must be 1-64 letters, digits, dots, underscores, or hyphens")
    number(a["poll_seconds"], "api.poll_seconds", 15, 86400)
    for section, key in [("api", "timeout_seconds"), ("tak", "timeout_seconds")]:
        number(cfg[section][key], f"{section}.{key}", 1, 300)
    number(a["zone_workers"], "api.zone_workers", 1, 16)
    number(a["retries"], "api.retries", 0, 10)
    number(t["delete_repeats"], "tak.delete_repeats", 1, 100)
    number(t["udp_max_bytes"], "tak.udp_max_bytes", 512, 65507)
    number(t["max_event_bytes"], "tak.max_event_bytes", 1024, 10000000)
    number(t["stale_seconds"], "tak.stale_seconds", a["poll_seconds"] * 2, 86400)
    number(cfg["geometry"]["max_parts_per_alert"], "geometry.max_parts_per_alert", 1, 100000)
    for key in ("event_types", "severities"):
        if not all(isinstance(x, str) and x.strip() and x == x.strip() for x in g[key]):
            raise ValueError(f"geofence.{key} must contain nonempty strings without outer whitespace")
    if set(g["severities"]) - SEVERITIES:
        raise ValueError(f"Invalid geofence.severities; allowed: {', '.join(sorted(SEVERITIES))}")
    if g["trigger"] not in {"Entry", "Exit", "Both"}:
        raise ValueError("geofence.trigger must be Entry, Exit, or Both")
    if g["monitor"] not in {"TAKUsers", "Friendly", "Hostile", "Custom", "All"}:
        raise ValueError("Invalid geofence.monitor")
    if not all(isinstance(x, str) and x for x in g["monitor_uids"]):
        raise ValueError("geofence.monitor_uids must contain UID strings")
    if g["enabled"] and g["monitor"] == "Custom" and not g["monitor_uids"]:
        raise ValueError("Custom geofence monitoring requires monitor_uids")
    number(g["bounding_sphere_meters"], "geofence.bounding_sphere_meters", 1000, 5000000)
    if g["min_elevation_m_hae"] > g["max_elevation_m_hae"]:
        raise ValueError("Geofence minimum elevation exceeds maximum")
    for key in ("min_elevation_m_hae", "max_elevation_m_hae"):
        number(g[key], f"geofence.{key}", -1000000, 1000000)
    if not a["user_agent"].strip() or any(c in a["user_agent"] for c in "\r\n"):
        raise ValueError("Set a valid single-line api.user_agent")
    for group in ("by_severity", "by_event"):
        for key, override in cfg["style"][group].items():
            if group == "by_severity" and key not in SEVERITIES:
                raise ValueError(f"Invalid style severity: {key}")
            if not isinstance(override, dict) or set(override) - {
                "stroke_color", "fill_color", "fill_opacity", "stroke_weight"
            }:
                raise ValueError(f"Invalid style override: {group}.{key}")
            check_style({**cfg["style"], **override})
    check_style(cfg["style"])
    for section, keys in {"storage": ("state_file", "cache_dir"),
                          "tls": ("ca_file", "cert_file", "key_file")}.items():
        for key in keys:
            value = cfg[section][key]
            if value:
                cfg[section][key] = str((path.parent / value).resolve())
    if bool(cfg["tls"]["cert_file"]) != bool(cfg["tls"]["key_file"]):
        raise ValueError("Set both tls.cert_file and tls.key_file")
    for key in ("state_file", "cache_dir"):
        if not cfg["storage"][key]:
            raise ValueError(f"storage.{key} cannot be empty")
    cfg["_roi"] = region_geometry(cfg["region"]) if cfg["region"]["enabled"] else None
    return cfg


def argb(color, opacity=255):
    if not isinstance(color, str) or not re.fullmatch(r"#[0-9A-Fa-f]{6}", color):
        raise ValueError(f"Color must be #RRGGBB, got {color!r}")
    value = (opacity << 24) | int(color[1:], 16)
    return value - 2**32 if value >= 2**31 else value


def check_style(style):
    argb(style["stroke_color"])
    argb(style["fill_color"])
    number(style["fill_opacity"], "fill_opacity", 0, 255)
    if type(style["fill_opacity"]) is not int:
        raise ValueError("fill_opacity must be an integer")
    number(style["stroke_weight"], "stroke_weight", 0.1, 100)


def region_geometry(region):
    fmt = region["format"].lower()
    if fmt == "dd":
        coords = region["bbox"]
        if len(coords) != 4:
            raise ValueError("DD bbox must be [west, south, east, north]")
        west, south, east, north = coords
    elif fmt in {"utm", "mgrs"}:
        if len(region["corners"]) != 2:
            raise ValueError(f"{fmt.upper()} requires two corners: southwest then northeast")
        points = []
        for corner in region["corners"]:
            if fmt == "utm":
                if not isinstance(corner, dict) or set(corner) != {"zone", "hemisphere", "easting", "northing"}:
                    raise ValueError("Each UTM corner needs zone, hemisphere, easting, northing")
                number(corner["zone"], "UTM zone", 1, 60)
                if type(corner["zone"]) is not int or corner["hemisphere"] not in {"N", "S"}:
                    raise ValueError("UTM zone must be an integer; hemisphere must be N or S (not a latitude band)")
                number(corner["easting"], "UTM easting", 100000, 900000)
                number(corner["northing"], "UTM northing", 0, 10000000)
                epsg = (32600 if corner["hemisphere"] == "N" else 32700) + corner["zone"]
                lon, lat = Transformer.from_crs(epsg, 4326, always_xy=True).transform(
                    corner["easting"], corner["northing"])
            else:
                if not isinstance(corner, str):
                    raise ValueError("MGRS corners must be strings")
                lat, lon = mgrs.MGRS().toLatLon(re.sub(r"\s+", "", corner).upper())
            points.append((lon, lat))
        (west, south), (east, north) = points
    else:
        raise ValueError("region.format must be dd, utm, or mgrs")
    for value, name, low, high in [(west, "west", -180, 180), (east, "east", -180, 180),
                                   (south, "south", -90, 90), (north, "north", -90, 90)]:
        number(value, name, low, high)
    if south >= north or west == east:
        raise ValueError("Bounding box needs south < north and distinct west/east")
    if west > east:
        return unary_union([box(west, south, 180, north), box(-180, south, east, north)])
    return box(west, south, east, north)


def polygon_parts(geom):
    if geom.is_empty:
        return []
    if isinstance(geom, Polygon):
        return [geom] if geom.area > 0 else []
    return [p for child in getattr(geom, "geoms", []) for p in polygon_parts(child)]


def unwrap_ring(ring):
    result = []
    for coord in ring:
        if len(coord) < 2:
            raise ValueError("Polygon coordinate has fewer than two values")
        x, y = coord[:2]
        number(x, "polygon longitude", -180, 180)
        number(y, "polygon latitude", -90, 90)
        if result:
            x += 360 * round((result[-1][0] - x) / 360)
        result.append((x, y))
    return result


def geojson_polygons(obj):
    """Recursively traverse standard GeoJSON collections; repair and split the dateline."""
    if obj is None:
        return []
    if not isinstance(obj, dict):
        raise ValueError("GeoJSON object must be a dictionary")
    kind = obj.get("type")
    if kind == "FeatureCollection":
        return [p for item in obj["features"] for p in geojson_polygons(item)]
    if kind == "Feature":
        return geojson_polygons(obj.get("geometry"))
    if kind == "GeometryCollection":
        return [p for item in obj["geometries"] for p in geojson_polygons(item)]
    if kind == "MultiPolygon":
        return [p for coords in obj["coordinates"]
                for p in geojson_polygons({"type": "Polygon", "coordinates": coords})]
    if kind != "Polygon":
        return []
    rings = obj["coordinates"]
    if not rings:
        return []
    shell = unwrap_ring(rings[0])
    center_x = Polygon(shell).centroid.x
    holes = []
    for ring in rings[1:]:
        hole = unwrap_ring(ring)
        shift = 360 * round((center_x - Polygon(hole).centroid.x) / 360)
        holes.append([(x + shift, y) for x, y in hole])
    geom = make_valid(Polygon(shell, holes))
    if geom.is_empty:
        return []
    first = math.floor((geom.bounds[0] + 180) / 360)
    last = math.floor((geom.bounds[2] + 180) / 360)
    result = []
    for world in range(first, last + 1):
        cut = geom.intersection(box(-180 + 360 * world, -90, 180 + 360 * world, 90))
        result.extend(polygon_parts(translate(cut, xoff=-360 * world)))
    return result


def without_holes(poly):
    """TAK freeform shapes have one ring. Cut holes open without filling them in."""
    todo, result = [poly], []
    while todo:
        part = todo.pop()
        if not part.interiors:
            result.append(part)
            continue
        x = Polygon(part.interiors[0]).representative_point().x
        pieces = polygon_parts(split(part, LineString([(x, -91), (x, 91)])))
        if len(pieces) > 1 and sum(len(p.interiors) for p in pieces) < len(part.interiors):
            todo.extend(pieces)
        else:
            # Constrained triangulation retains all holes, unlike an exterior-only outline.
            result.extend(polygon_parts(constrained_delaunay_triangles(part)))
    return result


def simplify_meters(poly, tolerance):
    if not tolerance:
        return poly
    center = poly.representative_point()
    local = CRS.from_proj4(f"+proj=aeqd +lat_0={center.y} +lon_0={center.x} +datum=WGS84 +units=m")
    forward = Transformer.from_crs(4326, local, always_xy=True).transform
    backward = Transformer.from_crs(local, 4326, always_xy=True).transform
    projected = transform(poly, forward, interleaved=False)
    return transform(projected.simplify(tolerance, preserve_topology=True), backward, interleaved=False)


def trusted_url(url):
    parsed = urlparse(url)
    if parsed.scheme != "https" or parsed.netloc != "api.weather.gov":
        raise ValueError(f"Refusing a non-NWS linked URL: {url}")
    return url


class HttpClient:
    def __init__(self, cfg):
        self.cfg = cfg["api"]
        self.lock = threading.Lock()
        self.next_request = 0.0
        self.conditional = {}

    def get(self, url, conditional=False):
        trusted_url(url)
        for attempt in range(self.cfg["retries"] + 1):
            if STOP.is_set():
                raise InterruptedError("Stopping")
            with self.lock:
                delay = max(0, self.next_request - time.monotonic())
                self.next_request = time.monotonic() + delay + self.cfg["request_interval_seconds"]
            if STOP.wait(delay):
                raise InterruptedError("Stopping")
            headers = {"User-Agent": self.cfg["user_agent"], "Accept": "application/geo+json"}
            old = self.conditional.get(url) if conditional else None
            if old:
                if old[1]:
                    headers["If-None-Match"] = old[1]
                if old[2]:
                    headers["If-Modified-Since"] = old[2]
            try:
                with urlopen(Request(url, headers=headers), timeout=self.cfg["timeout_seconds"]) as response:
                    trusted_url(response.url)
                    payload = response.read(32 * 1024 * 1024 + 1)
                    if len(payload) > 32 * 1024 * 1024:
                        raise ValueError("NWS response exceeds 32 MiB")
                    data = json.loads(payload)
                    if not isinstance(data, dict):
                        raise ValueError("NWS response is not a JSON object")
                    if conditional:
                        self.conditional[url] = (data, response.headers.get("ETag"),
                                                 response.headers.get("Last-Modified"))
                    return data
            except HTTPError as exc:
                if exc.code == 304 and old:
                    return old[0]
                if exc.code not in {408, 429, 500, 502, 503, 504} or attempt == self.cfg["retries"]:
                    raise
                retry = exc.headers.get("Retry-After", "")
                try:
                    delay = float(retry)
                except ValueError:
                    try:
                        delay = (parsedate_to_datetime(retry) - utcnow()).total_seconds()
                    except (ValueError, TypeError, OverflowError):
                        delay = 2 ** attempt
                delay = max(1, min(delay, 60))
            except (URLError, TimeoutError, OSError):
                if attempt == self.cfg["retries"]:
                    raise
                delay = 2 ** attempt
            LOG.warning("NWS request failed; retrying in %.1fs: %s", delay, url)
            if STOP.wait(delay):
                raise InterruptedError("Stopping")
        raise RuntimeError("HTTP retry loop exhausted")


def fetch_alerts(http, areas):
    url = API + "/alerts/active"
    if areas:
        url += "?" + urlencode({"area": ",".join(areas)})
    seen, result = set(), []
    while url:
        if url in seen or len(seen) >= 100:
            raise ValueError("Invalid/cyclic NWS pagination")
        seen.add(url)
        data = http.get(url, conditional=True)
        if data.get("type") != "FeatureCollection" or not isinstance(data.get("features"), list):
            raise ValueError("Active-alert response is not a GeoJSON FeatureCollection")
        result.extend(data["features"])
        pagination = data.get("pagination") or {}
        url = urljoin(url, pagination["next"]) if pagination.get("next") else None
    return result


class ZoneResolver:
    def __init__(self, cfg, http):
        self.http, self.cfg = http, cfg
        self.memory, self.errors = {}, {}

    def path(self, url):
        return Path(self.cfg["storage"]["cache_dir"]) / (hashlib.sha256(url.encode()).hexdigest() + ".json")

    def fetch(self, url):
        trusted_url(url)
        if not re.fullmatch(r"/zones/(county|forecast|fire|public|marine|coastal|offshore)/[A-Z]{2}[CZ]\d{3}",
                            urlparse(url).path):
            raise ValueError(f"Unexpected NWS zone URL: {url}")
        path = self.path(url)
        try:
            cached = json.loads(path.read_text(encoding="utf-8"))
            age = time.time() - cached["fetched"]
            if cached["url"] == url and 0 <= age < self.cfg["api"]["zone_cache_hours"] * 3600:
                parts = geojson_polygons(cached["data"])
                if parts:
                    return parts
        except (OSError, ValueError, KeyError, TypeError):
            pass
        data = self.http.get(url)
        parts = geojson_polygons(data)
        if not parts:
            raise ValueError(f"No polygons in zone response: {url}")
        atomic_json(path, {"url": url, "fetched": time.time(), "data": data})
        return parts

    def prefetch(self, urls):
        # One fetch per unique zone per poll; disk cache expires to follow boundary changes.
        self.memory, self.errors = {}, {}
        urls = sorted(set(urls))
        if not urls:
            return
        LOG.info("Resolving %d affected zones (cached boundaries are reused)", len(urls))
        def worker(url):
            try:
                return url, self.fetch(url), None
            except Exception as exc:
                return url, None, str(exc)
        with ThreadPoolExecutor(max_workers=self.cfg["api"]["zone_workers"]) as pool:
            for index, (url, parts, error) in enumerate(pool.map(worker, urls), 1):
                if error:
                    self.errors[url] = error
                    LOG.warning("Zone unavailable %s: %s", url, error)
                else:
                    self.memory[url] = parts
                if index % 100 == 0:
                    LOG.info("Resolved %d/%d zones", index, len(urls))


def alert_id(feature):
    props = feature.get("properties") or {}
    value = props.get("id") or props.get("@id") or feature.get("id")
    if not isinstance(value, str) or not value:
        raise ValueError("Alert has no ID")
    return value


def expiration(props):
    """Hazard lifetime: NWS ends is distinct from CAP message-information expiry."""
    for key in ("ends", "expires"):
        if props.get(key):
            return date(props[key])
    raise ValueError("Alert has neither ends nor expires")


def selected(props, filters):
    if props.get("messageType") == "Cancel":
        return False
    if not filters["all_event_types"] and props.get("event") not in filters["event_types"]:
        return False
    for field, key in [("severity", "severities"), ("status", "statuses"),
                       ("urgency", "urgencies"), ("certainty", "certainties")]:
        if filters[key] and props.get(field, "Unknown") not in filters[key]:
            return False
    return True


def geofence_selected(props, settings):
    """Select metadata independently of polygon publication; populated lists use OR."""
    return settings["enabled"] and (
        not (settings["event_types"] or settings["severities"])
        or props.get("event") in settings["event_types"]
        or props.get("severity", "Unknown") in settings["severities"]
    )


def polygon_cot_type(props, cfg):
    # DrawingShape archives itself even without <archive/>. Keep that format
    # only for explicit persistence or native geofencing (which rejects the
    # plain Polyline created by a marker's <shape> detail).
    if cfg["tak"]["archive"] or geofence_selected(props, cfg["geofence"]):
        return DRAWING_TYPE
    return TEMPORARY_POLYGON_TYPE


def xml_clean(value):
    # CAP text can contain control characters that XML 1.0 cannot represent.
    return "".join(c for c in str(value or "") if c in "\t\n\r" or
                   0x20 <= ord(c) <= 0xD7FF or 0xE000 <= ord(c) <= 0xFFFD or
                   0x10000 <= ord(c) <= 0x10FFFF)


def event_base(uid, cot_type, lat, lon, now, stale):
    event = ET.Element("event", version="2.0", uid=uid, type=cot_type, how="m-g",
                       time=iso(now), start=iso(now), stale=iso(stale))
    ET.SubElement(event, "point", lat=f"{lat:.7f}", lon=f"{lon:.7f}",
                  hae="9999999.0", ce="9999999.0", le="9999999.0")
    return event, ET.SubElement(event, "detail")


def cot_polygon(uid, poly, props, cfg, now, expires, source):
    center = poly.representative_point()
    cot_type = polygon_cot_type(props, cfg)
    event, detail = event_base(uid, cot_type, center.y, center.x, now,
                               min(expires, now + timedelta(seconds=cfg["tak"]["stale_seconds"])))
    style = dict(cfg["style"])
    style.update(style["by_severity"].get(props.get("severity"), {}))
    style.update(style["by_event"].get(props.get("event"), {}))
    stroke = str(argb(style["stroke_color"]))
    fill = str(argb(style["fill_color"], style["fill_opacity"]))
    if cot_type == TEMPORARY_POLYGON_TYPE:
        # ATAK's ShapeDetailHandler updates the same child via ownerUID and
        # removes it when its marker is removed. Do not send <archive> at all:
        # ATAK treats even <archive value="false"/> as an archive request.
        # This handler fixes child line width at 2; stroke_weight remains
        # supported for standalone drawings only. Tap the marker for remarks.
        shape_detail = ET.SubElement(detail, "shape")
        polyline = ET.SubElement(shape_detail, "polyline", closed="true",
                                 color=stroke, fillColor=fill)
        for lon, lat in poly.exterior.coords:
            ET.SubElement(polyline, "vertex", lat=f"{lat:.7f}", lon=f"{lon:.7f}")
    else:
        for lon, lat in poly.exterior.coords:
            ET.SubElement(detail, "link", point=f"{lat:.7f},{lon:.7f}")
    ET.SubElement(detail, "strokeColor", value=stroke)
    ET.SubElement(detail, "color", value=stroke)
    ET.SubElement(detail, "strokeWeight", value=str(style["stroke_weight"]))
    ET.SubElement(detail, "fillColor", value=fill)
    callsign = xml_clean(f"{cfg['tak']['callsign_prefix']} {props.get('event', 'Alert')}")
    ET.SubElement(detail, "contact", callsign=callsign)
    ET.SubElement(detail, "labels_on", value=str(cfg["tak"]["labels"]).lower())
    if cfg["tak"]["archive"]:
        ET.SubElement(detail, "archive")
    text = [props.get("headline") or props.get("event", "Alert"),
            f"Severity: {props.get('severity')} | Urgency: {props.get('urgency')} | Certainty: {props.get('certainty')}",
            f"Area: {props.get('areaDesc', '')}",
            f"Sent: {props.get('sent', '')} | Onset: {props.get('onset', '')}",
            f"Message expires: {props.get('expires') or 'not specified'} | Event ends: {props.get('ends') or 'not specified'}",
            f"Drawing lifetime limit: {iso(expires)}",
            ("Message information is past its expiry; the supplied alert still has a future event end."
             if props.get("expires") and date(props["expires"]) <= now < expires else ""),
            f"Geometry: {source}" + ("; clipped to configured box"
                                      if cfg["_roi"] is not None and cfg["region"]["clip"] else ""),
            props.get("description", ""), props.get("instruction", ""),
            f"NWS ID: {props.get('id') or props.get('@id') or ''}"]
    ET.SubElement(detail, "remarks").text = xml_clean("\n\n".join(str(x) for x in text if x))
    gf = cfg["geofence"]
    if geofence_selected(props, gf):
        # Search radius, not a buffer added around the warning perimeter.
        radius = max(gf["bounding_sphere_meters"],
                     max(GEOD.inv(center.x, center.y, x, y)[2] for x, y in poly.exterior.coords) + 1000)
        if radius > 5000000:
            raise ValueError("Polygon exceeds ATAK's 5000 km geofence search-radius limit")
        fence = ET.SubElement(detail, "__geofence", trigger=gf["trigger"],
                              tracking=str(gf["tracking"]).lower(), monitor=gf["monitor"],
                              boundingSphere=str(math.ceil(radius / 1000) * 1000),
                              elevationMonitored=str(gf["elevation_monitored"]).lower(),
                              minElevation=str(gf["min_elevation_m_hae"]),
                              maxElevation=str(gf["max_elevation_m_hae"]))
        if gf["monitor"] == "Custom":
            for monitor_uid in gf["monitor_uids"]:
                ET.SubElement(fence, "monitor", uid=monitor_uid)
    return ET.tostring(event, encoding="utf-8"), {
        "lat": center.y, "lon": center.x, "callsign": callsign, "expires": iso(expires),
        "cot_type": cot_type}


def cot_delete(uid, record, now):
    event, detail = event_base(str(uuid.uuid4()), "t-x-d-d", record["lat"], record["lon"],
                               now, now + timedelta(minutes=5))
    # Records from earlier builds have no cot_type and always describe drawings.
    ET.SubElement(detail, "link", uid=uid, relation="p-p", type=record.get("cot_type", DRAWING_TYPE))
    ET.SubElement(detail, "__forcedelete")
    return ET.tostring(event, encoding="utf-8")


def drawing_byte_limit(cfg):
    key = "udp_max_bytes" if cfg["tak"]["protocol"] == "udp" else "max_event_bytes"
    return min(cfg["tak"][key], ATAK_DRAWING_BYTES)


def packet_size(packet, cfg):
    return len(packet if cfg["tak"]["protocol"] == "udp" else cot_document(packet))


def fit_drawing_parts(parts, uid_prefix, props, cfg, now, expires, source):
    """Partition oversized drawings spatially, preserving the complete geometry."""
    limit = drawing_byte_limit(cfg)
    maximum = cfg["geometry"]["max_parts_per_alert"]
    # Reserve the widest possible part index before deterministic final ordering.
    probe_uid = f"{uid_prefix}-{maximum - 1}"
    todo, result = list(parts), []
    if len(todo) > maximum:
        raise ValueError(f"Alert has {len(todo)} polygon parts; exceeds max_parts_per_alert")
    split_count, largest = 0, 0
    while todo:
        part = todo.pop()
        packet, _ = cot_polygon(probe_uid, part, props, cfg, now, expires, source)
        size = packet_size(packet, cfg)
        largest = max(largest, size)
        if size <= limit:
            result.append(part)
            continue
        # Removing vertices cannot help when the remarks/details alone exceed the budget.
        event = ET.fromstring(packet)
        detail = event.find("detail")
        for link in list(detail.findall("link")):
            detail.remove(link)
        polyline = detail.find("shape/polyline")
        if polyline is not None:
            for vertex in list(polyline.findall("vertex")):
                polyline.remove(vertex)
        if packet_size(ET.tostring(event, encoding="utf-8"), cfg) >= limit:
            raise ValueError(f"CoT metadata alone exceeds {limit} bytes; shorten alert text or metadata")
        coordinates = len(part.exterior.coords)
        if coordinates <= 4:
            raise ValueError(f"CoT is {size} bytes for a minimal polygon, limit {limit}; metadata leaves too little room")
        if coordinates <= 5:
            children = polygon_parts(constrained_delaunay_triangles(part))
        else:
            west, south, east, north = part.bounds
            # Cut the longer physical dimension; each child is another complete ring.
            if (east - west) * math.cos(math.radians((south + north) / 2)) >= north - south:
                midpoint = west + (east - west) / 2
                halves = [box(west, south, midpoint, north), box(midpoint, south, east, north)]
            else:
                midpoint = south + (north - south) / 2
                halves = [box(west, south, east, midpoint), box(west, midpoint, east, north)]
            children = [child for half in halves for child in polygon_parts(part.intersection(half))]
            if len(children) < 2 or max(len(p.exterior.coords) for p in children) >= coordinates:
                children = polygon_parts(constrained_delaunay_triangles(part))
        if len(children) < 2:
            raise ValueError(f"Cannot partition polygon to fit the {limit}-byte CoT limit")
        if len(result) + len(todo) + len(children) > maximum:
            raise ValueError(f"Size-limited alert exceeds max_parts_per_alert ({maximum}); use simplification")
        todo.extend(children)
        split_count += 1
    if split_count:
        LOG.info("Partitioned oversized %s from %s (%s): up to %d bytes -> %d complete drawings, limit %d bytes",
                 props.get("event", "alert"), props.get("senderName", "NWS"),
                 props.get("id", "?"), largest, len(result), limit)
    return result


def compile_alerts(features, cfg, resolver, now):
    candidates, failed = {}, set()
    incomplete = False
    for feature in features:
        try:
            identity = alert_id(feature)
        except (ValueError, TypeError, AttributeError) as exc:
            LOG.error("Malformed alert: %s", exc)
            incomplete = True
            continue
        try:
            props = feature.get("properties") or {}
            if not selected(props, cfg["filters"]):
                LOG.debug("Filtered %s id=%s messageType=%s severity=%s status=%s urgency=%s certainty=%s",
                          props.get("event"), identity, props.get("messageType"), props.get("severity"),
                          props.get("status"), props.get("urgency"), props.get("certainty"))
            elif expiration(props) > now:
                candidates[identity] = feature
            else:
                LOG.debug("Skipping ended %s id=%s message_expires=%s event_ends=%s",
                          props.get("event"), identity, props.get("expires"), props.get("ends"))
        except (ValueError, TypeError) as exc:
            LOG.error("Malformed alert %s: %s", identity, exc)
            failed.add(identity)
    zones = []
    for feature in candidates.values():
        if feature.get("geometry") is None and cfg["api"]["resolve_zones"]:
            zones.extend((feature.get("properties") or {}).get("affectedZones") or [])
    resolver.prefetch(zones)
    packets, records = {}, {}
    matched = 0
    for identity, feature in candidates.items():
        props = feature["properties"]
        try:
            parts = geojson_polygons(feature)
            source = "NWS alert polygon"
            if not parts:
                if feature.get("geometry") is not None:
                    raise ValueError("Alert geometry contains no usable polygons")
                if not cfg["api"]["resolve_zones"]:
                    LOG.info("Skipping non-polygon alert (resolve_zones=false): %s", identity)
                    continue
                zone_urls = props.get("affectedZones") or []
                if not zone_urls:
                    raise ValueError("No geometry and no affectedZones links")
                for url in zone_urls:
                    if url in resolver.errors:
                        raise ValueError(f"Affected zone unavailable: {url}")
                    parts.extend(resolver.memory[url])
                source = "NWS affected-zone boundaries (county/forecast/fire/marine areas)"
            roi = cfg["_roi"]
            # Union adjacent zone pieces first, to avoid artificial county/zone seams.
            overlapping = parts if roi is None else [p for p in parts if p.intersects(roi)]
            if not overlapping:
                continue
            geom = unary_union(overlapping)
            if roi is not None and cfg["region"]["clip"]:
                geom = geom.intersection(roi)
            final = []
            for part in polygon_parts(geom):
                simplified = simplify_meters(part, cfg["geometry"]["simplify_meters"])
                for repaired in polygon_parts(make_valid(simplified)):
                    final.extend(without_holes(repaired))
            digest = hashlib.sha256(identity.encode()).hexdigest()[:24]
            uid_prefix = f"{cfg['tak']['namespace']}-{digest}"
            if polygon_cot_type(props, cfg) == TEMPORARY_POLYGON_TYPE:
                # Reusing a DrawingShape UID for a Marker fails ATAK's class
                # checks. A separate deterministic identity lets normal state
                # reconciliation retire the old drawing during this upgrade,
                # and handles later geofence/archive setting changes as well.
                uid_prefix += "-marker"
            final = fit_drawing_parts(final, uid_prefix, props, cfg, now, expiration(props), source)
            # Stable alert/part identity across refreshes; deterministic component order.
            final.sort(key=lambda p: (p.bounds, normalize(p).wkb_hex))
            local_packets, local_records = {}, {}
            for index, part in enumerate(final):
                uid = f"{uid_prefix}-{index}"
                packet, record = cot_polygon(uid, part, props, cfg, now, expiration(props), source)
                if packet_size(packet, cfg) > drawing_byte_limit(cfg):
                    raise ValueError("CoT still exceeds the drawing byte limit after partitioning")
                local_packets[uid] = packet
                local_records[uid] = {**record, "alert_id": identity}
            packets.update(local_packets)
            records.update(local_records)
            if final:
                matched += 1
                LOG.debug("Prepared %s from %s id=%s messageType=%s source=%s bounds=%s drawings=%d largest_bytes=%d",
                          props.get("event"), props.get("senderName", "NWS"), identity,
                          props.get("messageType"), source, geom.bounds, len(final),
                          max(packet_size(p, cfg) for p in local_packets.values()))
        except Exception as exc:
            LOG.error("Cannot convert %s (%s): %s", props.get("event"), identity, exc)
            failed.add(identity)
    LOG.info("%d feed alerts, %d selected, %d matched alerts, %d CoT polygons, %d failed alerts",
             len(features), len(candidates), matched, len(packets), len(failed))
    temporary = sum(record["cot_type"] == TEMPORARY_POLYGON_TYPE for record in records.values())
    LOG.info("Polygon formats: %d temporary marker-owned, %d persistent ATAK drawings",
             temporary, len(records) - temporary)
    return packets, records, failed, incomplete


def tls_context(cfg):
    import os
    opts = cfg["tls"]
    context = ssl.create_default_context(cafile=opts["ca_file"] or None)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    if opts["cert_file"]:
        password = None
        if opts["key_password_env"]:
            password = os.environ.get(opts["key_password_env"])
            if password is None:
                raise ValueError(f"Set environment variable {opts['key_password_env']} for the TLS key password")
        context.load_cert_chain(opts["cert_file"], opts["key_file"], password=password)
    return context


def cot_document(payload):
    """Each TCP/TLS CoT document has its own declaration and ends at </event>."""
    body = payload.strip()
    if body.startswith(b"<?xml"):
        return body
    return b'<?xml version="1.0" encoding="UTF-8"?>\n' + body


def connect_tcp(cfg):
    opts = cfg["tak"]
    context = tls_context(cfg) if opts["protocol"] == "tls" else None
    sock = socket.create_connection((opts["host"], opts["port"]), timeout=opts["timeout_seconds"])
    if context:
        try:
            sock = context.wrap_socket(sock, server_hostname=cfg["tls"]["server_hostname"] or opts["host"])
        except Exception:
            sock.close()
            raise
    return sock


def send_packets(packets, cfg):
    if not packets:
        return
    opts = cfg["tak"]
    # Validate the complete batch before opening a socket. Never rely on TCP
    # fragmentation to make one oversized CoT acceptable to a receiving client.
    for payload in packets:
        if packet_size(payload, cfg) > drawing_byte_limit(cfg):
            raise ValueError("CoT event exceeds the drawing byte limit; partition before sending")
    target = (opts["host"], opts["port"])
    total = len(packets)

    def check_stop():
        if STOP.is_set():
            raise InterruptedError("Stopping during transmission; state retained for retry")

    def after_send(index, payload, wire_size):
        if LOG.isEnabledFor(logging.DEBUG):
            event = ET.fromstring(payload)
            mode = opts["tcp_mode"] if opts["protocol"] == "tcp" else opts["protocol"]
            LOG.debug("Sent event %d/%d uid=%s type=%s bytes=%d protocol=%s mode=%s destination=%s:%d",
                      index + 1, total, event.get("uid", "?"), event.get("type", "?"), wire_size,
                      opts["protocol"], mode, *target)
        if index + 1 < total and STOP.wait(opts["send_interval_seconds"]):
            raise InterruptedError("Stopping during transmission; state retained for retry")

    if opts["protocol"] == "tcp" and opts["tcp_mode"] == "single":
        # Compatibility with listeners that treat one TCP connection as one CoT document.
        for index, payload in enumerate(packets):
            check_stop()
            wire = cot_document(payload)
            with connect_tcp(cfg) as sock:
                sock.sendall(wire)
                sock.shutdown(socket.SHUT_WR)
            after_send(index, payload, len(wire))
        return

    if opts["protocol"] == "udp":
        addresses = socket.getaddrinfo(*target, type=socket.SOCK_DGRAM)
        family, socktype, protocol, _, address = addresses[0]
        sock = socket.socket(family, socktype, protocol)
        sock.settimeout(opts["timeout_seconds"])
        try:
            sock.connect(address)
        except Exception:
            sock.close()
            raise
    else:
        sock = connect_tcp(cfg)
    with sock:
        for index, payload in enumerate(packets):
            check_stop()
            if opts["protocol"] == "udp":
                if len(payload) > opts["udp_max_bytes"]:
                    raise ValueError("UDP event exceeds udp_max_bytes; no XML fragments were sent")
                if sock.send(payload) != len(payload):
                    raise OSError("Incomplete UDP send")
                wire_size = len(payload)
            else:
                wire = cot_document(payload)
                sock.sendall(wire)
                wire_size = len(wire)
            after_send(index, payload, wire_size)
        if opts["protocol"] == "tls":
            # Complete TLS shutdown before closing TCP. An immediate raw close can
            # interrupt a TLS 1.3 server that is still writing its session tickets.
            try:
                sock.unwrap().close()
            except ssl.SSLEOFError:
                # Some listeners close TCP without replying with close_notify.
                LOG.debug("TLS peer closed without close_notify after the batch")


def new_state(cfg):
    return {"version": 1, "namespace": cfg["tak"]["namespace"], "known": {}, "deletes": {}}


def read_state(cfg):
    path = Path(cfg["storage"]["state_file"])
    if not path.exists():
        return new_state(cfg)
    data = json.loads(path.read_text(encoding="utf-8"))
    if data.get("version") != 1 or data.get("namespace") != cfg["tak"]["namespace"]:
        raise ValueError("State version/namespace differs; use a separate state_file for this feed")
    for key in ("known", "deletes"):
        if not isinstance(data.get(key), dict):
            raise ValueError("Malformed state file")
        for uid, entry in data[key].items():
            record = entry if key == "known" else entry["record"]
            if not uid.startswith(cfg["tak"]["namespace"] + "-") or not date(record["expires"]):
                raise ValueError("Invalid UID/expiry in state file")
            number(record["lat"], "state latitude", -90, 90)
            number(record["lon"], "state longitude", -180, 180)
            if not isinstance(record["alert_id"], str):
                raise ValueError("Invalid alert_id in state file")
            if record.get("cot_type", DRAWING_TYPE) not in {DRAWING_TYPE, TEMPORARY_POLYGON_TYPE}:
                raise ValueError("Invalid cot_type in state file")
    return data


def plan_delivery(state, records, failed_ids, incomplete, cfg, now):
    current = dict(records)
    for uid, record in state["known"].items():
        if (incomplete or record["alert_id"] in failed_ids) and date(record["expires"]) > now:
            current.setdefault(uid, record)
    pending = deepcopy(state["deletes"])
    for uid, record in state["known"].items():
        if uid not in current:
            pending.setdefault(uid, {"record": record, "remaining": cfg["tak"]["delete_repeats"]})
    for uid in current:
        pending.pop(uid, None)
    return current, pending


def deliver(state, packets, records, failed_ids, incomplete, cfg, now):
    current, pending = plan_delivery(state, records, failed_ids, incomplete, cfg, now)
    # Journal before network I/O: partial delivery/crashes must not strand newly sent UIDs.
    journal = {**state, "known": {**state["known"], **current}, "deletes": pending}
    atomic_json(cfg["storage"]["state_file"], journal)
    deletions = [cot_delete(uid, item["record"], now) for uid, item in sorted(pending.items())]
    send_packets(deletions + list(packets.values()), cfg)
    pending = {uid: {**item, "remaining": item["remaining"] - 1}
               for uid, item in pending.items() if item["remaining"] > 1}
    result = {**state, "known": current, "deletes": pending}
    atomic_json(cfg["storage"]["state_file"], result)
    LOG.info("Submitted %d polygon updates and %d delete messages to %s %s:%d",
             len(packets), len(deletions), cfg["tak"]["protocol"].upper(), cfg["tak"]["host"], cfg["tak"]["port"])
    return result


@contextmanager
def state_lock(path):
    import os
    path = Path(str(path) + ".lock")
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+b") as handle:
        try:
            if os.name == "nt":
                import msvcrt
                handle.seek(0)
                if handle.read(1) == b"":
                    handle.write(b"0")
                    handle.flush()
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise RuntimeError("Another bridge is using this state_file; choose a separate file per instance") from exc
        try:
            yield
        finally:
            if os.name == "nt":
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(handle, fcntl.LOCK_UN)


def export_packets(directory, packets, records, now):
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    for uid, packet in packets.items():
        (directory / (uid + ".cot")).write_bytes(packet)
    atomic_json(directory / "manifest.json", {"generated": iso(now), "polygons": records,
                                             "files": [uid + ".cot" for uid in packets]})


def run(args, cfg):
    http = HttpClient(cfg)
    resolver = ZoneResolver(cfg, http)
    one_shot = args.once or args.input is not None
    state = new_state(cfg) if args.dry_run else read_state(cfg)
    while not STOP.is_set():
        started = time.monotonic()
        now, error = utcnow(), False
        packets, records, failed, incomplete = {}, {}, set(), True
        try:
            if args.input:
                data = json.loads(Path(args.input).read_text(encoding="utf-8-sig"))
                if data.get("type") == "FeatureCollection" and isinstance(data.get("features"), list):
                    features = data["features"]
                elif data.get("type") == "Feature":
                    features = [data]
                else:
                    raise ValueError("Input must be an alert GeoJSON Feature or FeatureCollection")
            else:
                features = fetch_alerts(http, cfg["api"]["areas"])
            packets, records, failed, incomplete = compile_alerts(features, cfg, resolver, now)
            error = bool(failed or incomplete)
        except (OSError, ValueError, KeyError, TypeError, InterruptedError) as exc:
            LOG.error("Source unavailable; retaining unexpired alerts: %s", exc)
            error = True
        # Conversion/zone fetching may take time; never send already expired warnings.
        now = utcnow()
        for uid in list(records):
            if date(records[uid]["expires"]) <= now:
                records.pop(uid)
                packets.pop(uid)
            else:
                packets[uid] = refresh_packet_time(packets[uid], now, date(records[uid]["expires"]),
                                                   cfg["tak"]["stale_seconds"])
        try:
            if args.output_dir:
                export_packets(args.output_dir, packets, records, now)
            if not args.dry_run:
                state = deliver(state, packets, records, failed, incomplete, cfg, now)
            else:
                LOG.info("Dry run: no TAK traffic or delivery-state changes")
        except (OSError, ValueError, InterruptedError) as exc:
            LOG.error("TAK delivery failed; state retained for retry: %s", exc)
            error = True
            if not args.dry_run:
                state = read_state(cfg)
        if one_shot:
            return 1 if error else 0
        STOP.wait(max(0, cfg["api"]["poll_seconds"] - (time.monotonic() - started)))
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", default="config.toml", help="TOML configuration file")
    parser.add_argument("--once", action="store_true", help="Poll and send once, then exit")
    parser.add_argument("--dry-run", action="store_true", help="Convert without TAK traffic or delivery-state changes")
    parser.add_argument("--input", metavar="GEOJSON", help="Read an alert GeoJSON file (implies --once)")
    parser.add_argument("--output-dir", help="Export current polygons as .cot XML and manifest.json")
    parser.add_argument("--check-config", action="store_true", help="Validate configuration without network access")
    parser.add_argument("--list-alert-types", action="store_true", help="Print current NWS event types as a TOML list")
    parser.add_argument("--verbose", action="store_true")
    parser.add_argument("--version", action="version", version=VERSION)
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO,
                        format="%(asctime)s %(levelname)s %(message)s", datefmt="%Y-%m-%d %H:%M:%S")
    try:
        cfg = load_config(args.config)
        if args.check_config:
            if cfg["_roi"] is None:
                LOG.info("Configuration valid. Region filter disabled; API areas: %s",
                         ", ".join(cfg["api"]["areas"]) or "all (nationwide feed)")
            else:
                LOG.info("Configuration valid. WGS84 region bounds: %s", cfg["_roi"].bounds)
            return 0
        if args.list_alert_types:
            data = HttpClient(cfg).get(API + "/alerts/types")
            print("event_types = [")
            for item in data["eventTypes"]:
                print(f"    {json.dumps(item)},")
            print("]")
            return 0
        for sig in (signal.SIGINT, signal.SIGTERM):
            signal.signal(sig, lambda *_: STOP.set())
        if args.dry_run:
            return run(args, cfg)
        with state_lock(cfg["storage"]["state_file"]):
            return run(args, cfg)
    except KeyboardInterrupt:
        return 130
    except Exception as exc:
        LOG.error("%s", exc)
        if args.verbose:
            LOG.exception("Details")
        return 2


if __name__ == "__main__":
    sys.exit(main())
