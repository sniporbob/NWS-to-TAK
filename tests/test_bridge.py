"""Offline regression tests. Socket tests bind only to the loopback interface."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import shutil
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch
import xml.etree.ElementTree as ET
from urllib.error import HTTPError

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import nws_to_tak as b
from shapely.geometry import Polygon, box, mapping
from shapely.ops import unary_union

NOW = datetime(2030, 1, 1, 12, tzinfo=timezone.utc)


def config(directory=None):
    cfg = deepcopy(b.DEFAULTS)
    cfg["filters"]["all_event_types"] = True
    cfg["region"]["enabled"] = True
    cfg["region"]["bbox"] = [-85, 35, -83, 37]
    cfg["_roi"] = b.region_geometry(cfg["region"])
    cfg["tak"]["send_interval_seconds"] = 0
    if directory:
        cfg["storage"]["state_file"] = str(Path(directory) / "state.json")
        cfg["storage"]["cache_dir"] = str(Path(directory) / "zones")
    return cfg


def alert(geom=None, identity="urn:nws:test:one", **changes):
    props = {"id": identity, "event": "Tornado Warning", "severity": "Severe",
             "status": "Actual", "messageType": "Alert", "urgency": "Immediate",
             "certainty": "Observed", "expires": b.iso(NOW + timedelta(hours=1)),
             "ends": None, "headline": "SYNTHETIC TEST ONLY <&>",
             "description": "Test <polygon> & instructions \x00 removed", "instruction": "Test only",
             "affectedZones": []}
    props.update(changes)
    return {"type": "Feature", "id": identity, "properties": props, "geometry": geom}


class FakeResolver:
    def __init__(self, memory=None, errors=None):
        self.memory = memory or {}
        self.errors = errors or {}
        self.requested = []

    def prefetch(self, urls):
        self.requested = list(urls)


def three_polygon_packets(cfg):
    features = [alert(mapping(box(-84.8 + i * 0.2, 35.5, -84.7 + i * 0.2, 35.6)),
                      identity=f"urn:nws:test:{i}", description="Synthetic café alert\nSecond line")
                for i in range(3)]
    packets, _, failed, incomplete = b.compile_alerts(features, cfg, FakeResolver(), NOW)
    if len(packets) != 3 or failed or incomplete:
        raise AssertionError("Three distinct synthetic polygon events were expected")
    return list(packets.values())


def parse_cot_stream(chunks):
    """Strict XML-document framing; never assumes a socket read is a whole event."""
    buffer, events = b"", []
    for chunk in chunks:
        buffer += chunk
        while (end := buffer.find(b"</event>")) >= 0:
            end += len(b"</event>")
            document, buffer = buffer[:end], buffer[end:]
            if not document.startswith(b"<?xml"):
                raise AssertionError("Each document must start immediately with its XML declaration")
            events.append(ET.fromstring(document))
    if buffer:
        raise AssertionError("Trailing whitespace or an incomplete document remains in the stream")
    return events


def cot_geometry(root):
    """Read the transmitted ring from either ATAK-supported representation."""
    vertices = root.findall("detail/shape/polyline/vertex")
    if vertices:
        return Polygon([(float(v.get("lon")), float(v.get("lat"))) for v in vertices])
    pairs = [tuple(map(float, e.get("point").split(","))) for e in root.findall("detail/link")]
    return Polygon([(lon, lat) for lat, lon in pairs])


class GeometryTests(unittest.TestCase):
    def test_nested_feature_geometry_collections_and_multipolygon(self):
        p = mapping(box(-84.5, 35.5, -84, 36))
        nested = {"type": "FeatureCollection", "features": [
            {"type": "Feature", "geometry": {"type": "GeometryCollection", "geometries": [p,
                {"type": "MultiPolygon", "coordinates": [p["coordinates"], p["coordinates"]]}]}}]}
        self.assertEqual(len(b.geojson_polygons(nested)), 3)

    def test_dd_and_dateline_boxes(self):
        cfg = config()
        self.assertEqual(cfg["_roi"].bounds, (-85, 35, -83, 37))
        region = {"format": "dd", "bbox": [170, 50, -170, 65]}
        geom = b.region_geometry(region)
        self.assertTrue(geom.intersects(box(175, 55, 178, 56)))
        self.assertTrue(geom.intersects(box(-178, 55, -175, 56)))
        self.assertFalse(geom.intersects(box(-85, 35, -83, 37)))

    def test_utm_corners_across_two_zones(self):
        geom = b.region_geometry({"format": "utm", "corners": [
            {"zone": 16, "hemisphere": "N", "easting": 726756.37, "northing": 3931367.30},
            {"zone": 17, "hemisphere": "N", "easting": 321109.46, "northing": 4052362.55}]})
        for value, expected in zip(geom.bounds, (-84.5, 35.5, -83, 36.6)):
            self.assertAlmostEqual(value, expected, places=6)

    def test_mgrs_corner_precision_and_spaces(self):
        geom = b.region_geometry({"format": "mgrs", "corners": [
            "16S GE 26756 31367", "17SLA2110952362"]})
        for value, expected in zip(geom.bounds, (-84.5, 35.5, -83, 36.6)):
            self.assertAlmostEqual(value, expected, places=4)

    def test_southern_utm(self):
        points = []
        for lon, lat in [(150, -34), (151, -33)]:
            e, n = b.Transformer.from_crs(4326, 32756, always_xy=True).transform(lon, lat)
            points.append({"zone": 56, "hemisphere": "S", "easting": e, "northing": n})
        geom = b.region_geometry({"format": "utm", "corners": points})
        self.assertAlmostEqual(geom.bounds[0], 150)
        self.assertAlmostEqual(geom.bounds[1], -34)

    def test_dateline_polygon_splits_into_small_pieces(self):
        geom = {"type": "Polygon", "coordinates": [[[179, 52], [-179, 52],
                  [-179, 54], [179, 54], [179, 52]]]}
        parts = b.geojson_polygons(geom)
        self.assertEqual(len(parts), 2)
        self.assertAlmostEqual(sum(p.area for p in parts), 4)
        self.assertTrue(all(p.bounds[2] - p.bounds[0] <= 1.01 for p in parts))

    def test_holes_are_preserved(self):
        poly = Polygon(box(0, 0, 10, 10).exterior.coords,
                       [box(2, 2, 4, 4).exterior.coords, box(6, 6, 8, 8).exterior.coords])
        parts = b.without_holes(poly)
        self.assertTrue(all(not p.interiors for p in parts))
        self.assertLess(unary_union(parts).symmetric_difference(poly).area, 1e-10)

    def test_invalid_bowtie_is_repaired(self):
        parts = b.geojson_polygons({"type": "Polygon", "coordinates": [
            [[-84, 35], [-83, 36], [-84, 36], [-83, 35], [-84, 35]]]})
        self.assertEqual(len(parts), 2)
        self.assertTrue(all(p.is_valid for p in parts))

    def test_invalid_box_rejected(self):
        for coords in [[-84, 37, -83, 35], [-181, 35, -83, 37], [-84, 35, -84, 37]]:
            with self.assertRaises(ValueError):
                b.region_geometry({"format": "dd", "bbox": coords})

    def test_metric_simplification(self):
        poly = box(-84.5, 35.5, -84, 36).buffer(0.01, quad_segs=32)
        simple = b.simplify_meters(poly, 100)
        self.assertTrue(simple.is_valid)
        self.assertLess(len(simple.exterior.coords), len(poly.exterior.coords))


class OptionalRegionTests(unittest.TestCase):
    def load(self, region_text="", api_text=""):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "config.toml"
            path.write_text('[filters]\nall_event_types=true\n' + api_text + region_text)
            return b.load_config(path)

    def test_omitted_region_uses_api_areas_without_a_hidden_box(self):
        cfg = self.load(api_text='[api]\nareas=["TN","NC"]\n')
        self.assertIsNone(cfg["_roi"])
        self.assertFalse(cfg["region"]["enabled"])
        self.assertEqual(cfg["api"]["areas"], ["TN", "NC"])

    def test_empty_region_is_unrestricted(self):
        cfg = self.load('[region]\n')
        self.assertIsNone(cfg["_roi"])
        self.assertEqual(cfg["api"]["areas"], [])

    def test_explicit_disable_ignores_coordinates_and_clipping(self):
        cfg = self.load('[region]\nenabled=false\nformat="utm"\nbbox=[]\nclip=true\n')
        self.assertIsNone(cfg["_roi"])
        packets, _, failed, _ = b.compile_alerts(
            [alert(mapping(box(-120, 40, -119, 41)))], cfg, FakeResolver(), NOW)
        self.assertEqual(len(packets), 1)
        self.assertFalse(failed)
        self.assertNotIn(b"clipped to configured box", next(iter(packets.values())))

    def test_enabled_region_requires_valid_coordinates(self):
        with self.assertRaises(ValueError):
            self.load('[region]\nenabled=true\n')

    def test_coordinates_implicitly_enable_the_box(self):
        cfg = self.load('[region]\nbbox=[-85,35,-83,37]\n')
        self.assertTrue(cfg["region"]["enabled"])
        self.assertEqual(cfg["_roi"].bounds, (-85, 35, -83, 37))

    def test_disabled_region_keeps_all_disconnected_components(self):
        cfg = self.load('[region]\nenabled=false\nbbox=[-85,35,-83,37]\n')
        geom = {"type": "MultiPolygon", "coordinates": [
            mapping(box(-84.5, 35.5, -84, 36))["coordinates"],
            mapping(box(-120, 40, -119, 41))["coordinates"]]}
        packets, _, failed, _ = b.compile_alerts([alert(geom)], cfg, FakeResolver(), NOW)
        self.assertEqual(len(packets), 2)
        self.assertFalse(failed)

    def test_other_filters_still_apply_without_a_region(self):
        cfg = self.load()
        packets, _, failed, _ = b.compile_alerts([
            alert(mapping(box(-120, 40, -119, 41)), status="Test")], cfg, FakeResolver(), NOW)
        self.assertFalse(packets or failed)

    def test_api_areas_are_still_sent_to_nws(self):
        cfg = self.load(api_text='[api]\nareas=["TN","NC"]\n')
        class Http:
            def get(self, url, conditional=False):
                self.url = url
                return {"type": "FeatureCollection", "features": []}
        http = Http()
        b.fetch_alerts(http, cfg["api"]["areas"])
        self.assertEqual(http.url, b.API + "/alerts/active?area=TN%2CNC")

    def test_check_config_handles_disabled_region(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "config.toml"
            path.write_text('[filters]\nall_event_types=true\n[region]\nenabled=false\n')
            with self.assertLogs(b.LOG, level="INFO") as logs, patch.object(b.logging, "basicConfig"):
                self.assertEqual(b.main(["--config", str(path), "--check-config"]), 0)
            self.assertIn("Region filter disabled", " ".join(logs.output))


class ConversionTests(unittest.TestCase):
    def compile(self, features, cfg=None, resolver=None):
        return b.compile_alerts(features, cfg or config(), resolver or FakeResolver(), NOW)

    def test_polygon_enclosing_box_matches_without_vertices_in_box(self):
        packets, records, failed, incomplete = self.compile([alert(mapping(box(-90, 30, -80, 40)))])
        self.assertEqual(len(packets), 1)
        self.assertFalse(failed or incomplete)

    def test_bbox_overlap_alone_is_not_a_match(self):
        # This triangle's bbox overlaps the ROI but the triangle itself does not.
        triangle = Polygon([(-82, 34), (-86, 34), (-86, 38)])
        cfg = config()
        cfg["_roi"] = box(-83.6, 36.4, -83.2, 36.8)
        self.assertTrue(box(*triangle.bounds).intersects(cfg["_roi"]))
        self.assertFalse(triangle.intersects(cfg["_roi"]))
        self.assertFalse(self.compile([alert(mapping(triangle))], cfg)[0])

    def test_hole_containing_box_is_not_a_match(self):
        p = Polygon(box(-90, 30, -80, 40).exterior.coords,
                    [box(-86, 34, -82, 38).exterior.coords])
        self.assertFalse(self.compile([alert(mapping(p))])[0])

    def test_only_overlapping_disconnected_parts_are_sent(self):
        geom = {"type": "MultiPolygon", "coordinates": [
            mapping(box(-84.5, 35.5, -84, 36))["coordinates"],
            mapping(box(-120, 35, -119, 36))["coordinates"]]}
        self.assertEqual(len(self.compile([alert(geom)])[0]), 1)

    def test_clip_crops_full_polygon(self):
        cfg = config()
        cfg["region"]["clip"] = True
        packets = self.compile([alert(mapping(box(-90, 30, -80, 40)))], cfg)[0]
        root = ET.fromstring(next(iter(packets.values())))
        self.assertTrue(cot_geometry(root).equals(cfg["_roi"]))

    def test_escaped_closed_cot_and_color_priority(self):
        cfg = config()
        cfg["style"]["by_event"] = {"Tornado Warning": {"stroke_color": "#FF0000"}}
        packets, records, failed, _ = self.compile([alert(mapping(box(-84.5, 35.5, -84, 36)))], cfg)
        uid, payload = next(iter(packets.items()))
        root = ET.fromstring(payload)
        self.assertEqual(root.attrib["type"], b.TEMPORARY_POLYGON_TYPE)
        vertices = root.findall("detail/shape/polyline/vertex")
        self.assertEqual(vertices[0].attrib, vertices[-1].attrib)
        lat, lon = float(vertices[0].get("lat")), float(vertices[0].get("lon"))
        self.assertGreater(lat, 35)
        self.assertLess(lon, -83)
        self.assertIn("<polygon> & instructions", root.findtext("detail/remarks"))
        self.assertNotIn("\x00", payload.decode())
        self.assertEqual(root.find("detail/strokeColor").attrib["value"], "-65536")
        self.assertNotIn(b"<archive", payload)
        self.assertEqual(root.attrib["uid"], uid)
        self.assertFalse(failed)

    def test_geofence_enums_custom_uids_and_meters(self):
        cfg = config()
        cfg["geofence"].update(enabled=True, trigger="Both", monitor="Custom", monitor_uids=["ANDROID-TEST"])
        packets = self.compile([alert(mapping(box(-84.5, 35.5, -84, 36)))], cfg)[0]
        gf = ET.fromstring(next(iter(packets.values()))).find("detail/__geofence")
        self.assertEqual(gf.attrib["trigger"], "Both")
        self.assertEqual(gf.attrib["tracking"], "true")
        self.assertEqual(gf.find("monitor").attrib["uid"], "ANDROID-TEST")
        self.assertGreaterEqual(float(gf.attrib["boundingSphere"]), 160000)

    def test_null_geometry_fetches_zone_and_labels_source(self):
        url = b.API + "/zones/forecast/TNZ068"
        resolver = FakeResolver({url: [box(-84.5, 35.5, -84, 36)]})
        packets, records, failed, _ = self.compile([alert(affectedZones=[url])], resolver=resolver)
        self.assertEqual(resolver.requested, [url])
        self.assertFalse(failed)
        self.assertIn(b"affected-zone boundaries", next(iter(packets.values())))

    def test_partial_zone_failure_does_not_publish_incomplete_alert(self):
        a, c = b.API + "/zones/forecast/TNZ068", b.API + "/zones/forecast/TNZ067"
        resolver = FakeResolver({a: [box(-84.5, 35.5, -84, 36)]}, {c: "network down"})
        packets, records, failed, _ = self.compile([alert(affectedZones=[a, c])], resolver=resolver)
        self.assertFalse(packets or records)
        self.assertEqual(failed, {"urn:nws:test:one"})

    def test_stable_uid_when_geometry_changes(self):
        old = self.compile([alert(mapping(box(-84.5, 35.5, -84, 36)))])[0]
        new = self.compile([alert(mapping(box(-84.4, 35.5, -84, 36)))])[0]
        self.assertEqual(set(old), set(new))
        self.assertNotEqual(list(old.values()), list(new.values()))

    def test_expired_cancel_test_and_disabled_types_filtered(self):
        cfg = config()
        cfg["filters"]["all_event_types"] = False
        cfg["filters"]["event_types"] = ["Tornado Warning"]
        geom = mapping(box(-84.5, 35.5, -84, 36))
        for props in [{"expires": b.iso(NOW)}, {"messageType": "Cancel"},
                      {"status": "Test"}, {"event": "Administrative Message"}, {"severity": "Unknown"}]:
            self.assertFalse(self.compile([alert(geom, **props)], cfg)[0])

    def test_ends_shortens_lifetime_and_refresh_times_are_current(self):
        props = alert(ends=b.iso(NOW + timedelta(minutes=1)))["properties"]
        self.assertEqual(b.expiration(props), NOW + timedelta(minutes=1))
        cfg = config()
        packets = self.compile([alert(mapping(box(-84.5, 35.5, -84, 36)))], cfg)[0]
        later = NOW + timedelta(minutes=8)
        packet = b.refresh_packet_time(next(iter(packets.values())), later,
                                      NOW + timedelta(hours=1), 300)
        event = ET.fromstring(packet)
        self.assertEqual(b.date(event.attrib["time"]), later)
        self.assertEqual(b.date(event.attrib["stale"]), later + timedelta(seconds=300))

    def test_udp_oversize_is_reported_not_truncated(self):
        cfg = config()
        cfg["tak"]["protocol"] = "udp"
        cfg["tak"]["udp_max_bytes"] = 100
        packets, records, failed, _ = self.compile([alert(mapping(box(-84.5, 35.5, -84, 36)))], cfg)
        self.assertFalse(packets or records)
        self.assertTrue(failed)


class StateTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.cfg = config(self.temp.name)
        self.packets, self.records, _, _ = b.compile_alerts(
            [alert(mapping(box(-84.5, 35.5, -84, 36)))], self.cfg, FakeResolver(), NOW)
        self.uid = next(iter(self.records))
        self.state = {**b.new_state(self.cfg), "known": self.records}

    def test_disappearance_makes_forced_delete(self):
        current, pending = b.plan_delivery(self.state, {}, set(), False, self.cfg, NOW)
        self.assertFalse(current)
        task = ET.fromstring(b.cot_delete(self.uid, pending[self.uid]["record"], NOW))
        self.assertEqual(task.attrib["type"], "t-x-d-d")
        self.assertEqual(task.find("detail/link").attrib,
                         {"uid": self.uid, "relation": "p-p", "type": b.TEMPORARY_POLYGON_TYPE})
        self.assertIsNotNone(task.find("detail/__forcedelete"))

    def test_api_or_specific_alert_failure_preserves_unexpired(self):
        for failed, incomplete in [(set(), True), ({"urn:nws:test:one"}, False)]:
            current, pending = b.plan_delivery(self.state, {}, failed, incomplete, self.cfg, NOW)
            self.assertEqual(current, self.records)
            self.assertFalse(pending)

    def test_expiry_still_deletes_during_api_outage(self):
        current, pending = b.plan_delivery(self.state, {}, set(), True, self.cfg, NOW + timedelta(hours=2))
        self.assertFalse(current)
        self.assertIn(self.uid, pending)

    def test_socket_failure_journals_potentially_sent_uids(self):
        with patch.object(b, "send_packets", side_effect=OSError("test disconnect")):
            with self.assertRaises(OSError):
                b.deliver(b.new_state(self.cfg), self.packets, self.records, set(), False, self.cfg, NOW)
        recovered = b.read_state(self.cfg)
        self.assertIn(self.uid, recovered["known"])
        current, pending = b.plan_delivery(recovered, {}, set(), False, self.cfg, NOW)
        self.assertIn(self.uid, pending)

    def test_delete_repeated_exactly_configured_number_of_successful_cycles(self):
        state = self.state
        with patch.object(b, "send_packets") as send:
            for n in range(4):
                state = b.deliver(state, {}, {}, set(), False, self.cfg, NOW)
                self.assertEqual(len(send.call_args.args[0]), 1 if n < 3 else 0)
        self.assertFalse(state["known"] or state["deletes"])

    def test_reappearing_uid_cancels_pending_delete(self):
        state = {**self.state, "known": {}, "deletes": {
            self.uid: {"record": self.records[self.uid], "remaining": 2}}}
        current, pending = b.plan_delivery(state, self.records, set(), False, self.cfg, NOW)
        self.assertIn(self.uid, current)
        self.assertFalse(pending)

    def test_state_namespace_guard_and_lock(self):
        b.atomic_json(self.cfg["storage"]["state_file"], self.state)
        self.assertEqual(b.read_state(self.cfg), self.state)
        wrong = deepcopy(self.cfg)
        wrong["tak"]["namespace"] = "different"
        with self.assertRaises(ValueError):
            b.read_state(wrong)
        with b.state_lock(self.cfg["storage"]["state_file"]):
            with self.assertRaises(RuntimeError):
                with b.state_lock(self.cfg["storage"]["state_file"]):
                    pass


class HttpAndConfigTests(unittest.TestCase):
    def test_toml_parser_matches_interpreter(self):
        self.assertEqual(b.tomllib.__name__, "tomli" if sys.version_info < (3, 11) else "tomllib")

    def test_missing_toml_parser_has_install_command_without_traceback(self):
        script = """import builtins, runpy, sys
original = builtins.__import__
def import_without_toml(name, *args, **kwargs):
    if name in ('tomllib', 'tomli'):
        raise ModuleNotFoundError('simulated missing TOML parser', name=name)
    return original(name, *args, **kwargs)
builtins.__import__ = import_without_toml
runpy.run_path(sys.argv[1], run_name='bridge_startup_check')
"""
        result = subprocess.run([sys.executable, "-c", script, b.__file__],
                                capture_output=True, text=True, timeout=15)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("tomli", result.stderr)
        self.assertIn("-m pip install -r requirements.txt", result.stderr)
        self.assertNotIn("Traceback", result.stderr)

    def test_unsupported_python_has_clear_version_error_without_traceback(self):
        script = """import runpy, sys
sys.version_info = (3, 9, 99, 'final', 0)
runpy.run_path(sys.argv[1], run_name='bridge_startup_check')
"""
        result = subprocess.run([sys.executable, "-c", script, b.__file__],
                                capture_output=True, text=True, timeout=15)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Python 3.10 or newer is required", result.stderr)
        self.assertNotIn("Traceback", result.stderr)

    def test_conditional_request_304_reuses_valid_json(self):
        cfg = config()
        cfg["api"]["request_interval_seconds"] = 0
        http = b.HttpClient(cfg)
        class Response:
            url = b.API + "/alerts/active"
            headers = {"ETag": '"revision-1"', "Last-Modified": "Tue, 01 Jan 2030 12:00:00 GMT"}
            def __enter__(self): return self
            def __exit__(self, *args): pass
            def read(self, limit): return b'{"type":"FeatureCollection","features":[]}'
        with patch.object(b, "urlopen", side_effect=[Response(), HTTPError(
                Response.url, 304, "Not Modified", {}, None)]) as opening:
            first = http.get(Response.url, conditional=True)
            second = http.get(Response.url, conditional=True)
        self.assertIs(first, second)
        headers = dict((k.lower(), v) for k, v in opening.call_args.args[0].header_items())
        self.assertEqual(headers["if-none-match"], '"revision-1"')
        self.assertIn("user-agent", headers)

    def test_pagination_and_incomplete_page_failure(self):
        class Http:
            def get(self, url, conditional=False):
                if "cursor" in url:
                    return {"type": "FeatureCollection", "features": [2]}
                return {"type": "FeatureCollection", "features": [1],
                        "pagination": {"next": "/alerts/active?cursor=2"}}
        self.assertEqual(b.fetch_alerts(Http(), []), [1, 2])
        class Broken(Http):
            def get(self, url, conditional=False):
                if "cursor" in url:
                    raise OSError("second page unavailable")
                return super().get(url, conditional)
        with self.assertRaises(OSError):
            b.fetch_alerts(Broken(), [])

    def test_cyclic_pagination_rejected(self):
        class Http:
            def get(self, url, conditional=False):
                return {"type": "FeatureCollection", "features": [],
                        "pagination": {"next": url}}
        with self.assertRaises(ValueError):
            b.fetch_alerts(Http(), [])

    def test_zone_cache_deduplicates_and_reuses_geometry(self):
        class Http:
            calls = 0
            def get(self, url):
                self.calls += 1
                return {"type": "Feature", "geometry": mapping(box(-84.5, 35.5, -84, 36))}
        with tempfile.TemporaryDirectory() as temp:
            cfg, http = config(temp), Http()
            resolver = b.ZoneResolver(cfg, http)
            url = b.API + "/zones/forecast/TNZ068"
            resolver.prefetch([url, url])
            self.assertEqual(http.calls, 1)
            self.assertTrue(resolver.memory[url])
            resolver.prefetch([url])
            self.assertEqual(http.calls, 1)

    def test_non_nws_links_rejected(self):
        for url in ["http://api.weather.gov/alerts", "https://example.com/zones",
                    "https://api.weather.gov@example.com/alerts"]:
            with self.assertRaises(ValueError):
                b.trusted_url(url)

    def test_shipped_config_and_full_type_list(self):
        path = Path(__file__).resolve().parents[1] / "config.example.toml"
        cfg = b.load_config(path)
        self.assertFalse(cfg["geofence"]["enabled"])
        self.assertEqual(cfg["tak"]["port"], 8087)
        self.assertIn("Tornado Warning", cfg["filters"]["event_types"])
        self.assertNotIn("Test", cfg["filters"]["event_types"])
        self.assertTrue(Path(cfg["storage"]["state_file"]).is_absolute())

    def test_config_without_tcp_mode_defaults_to_streaming(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "config.toml"
            path.write_text('[filters]\nall_event_types=true\n[tak]\nprotocol="tcp"\nport=8301\n')
            cfg = b.load_config(path)
        self.assertEqual(cfg["tak"]["tcp_mode"], "stream")

    def test_invalid_config_typo_and_wrong_types_fail(self):
        for text in ['[tak]\nprotcol="udp"', '[tak]\nport="8087"',
                     '[geofence]\nenabled="true"', '[tak]\nprotocol="bogus"',
                     '[tak]\ntcp_mode="bogus"',
                     '[style]\nfill_opacity=23.5']:
            with tempfile.TemporaryDirectory() as temp:
                path = Path(temp) / "config.toml"
                path.write_text('[filters]\nall_event_types=true\n' + text)
                with self.assertRaises(ValueError):
                    b.load_config(path)

    def test_dry_run_exports_without_socket_or_delivery_state(self):
        with tempfile.TemporaryDirectory() as temp:
            cfg = config(temp)
            source = Path(temp) / "synthetic.json"
            source.write_text(json.dumps({"type": "FeatureCollection", "features": [
                alert(mapping(box(-84.5, 35.5, -84, 36)))]}))
            args = b.argparse.Namespace(once=True, dry_run=True, input=str(source),
                                       output_dir=str(Path(temp) / "preview"))
            with patch.object(b, "utcnow", return_value=NOW), patch.object(b, "send_packets") as send:
                self.assertEqual(b.run(args, cfg), 0)
            send.assert_not_called()
            self.assertFalse(Path(cfg["storage"]["state_file"]).exists())
            manifest = json.loads((Path(args.output_dir) / "manifest.json").read_text())
            self.assertEqual(len(manifest["files"]), 1)
            self.assertEqual(ET.parse(Path(args.output_dir) / manifest["files"][0]).getroot().tag, "event")


class SocketTests(unittest.TestCase):
    def test_udp_one_complete_event_per_datagram(self):
        cfg = config()
        cfg["tak"]["protocol"] = "udp"
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as server:
            server.bind(("127.0.0.1", 0))
            server.settimeout(3)
            cfg["tak"]["port"] = server.getsockname()[1]
            packets = three_polygon_packets(cfg)
            b.send_packets(packets, cfg)
            for packet in packets:
                data, _ = server.recvfrom(65535)
                self.assertEqual(data, packet)
                self.assertEqual(ET.fromstring(data).attrib["type"], b.TEMPORARY_POLYGON_TYPE)

    def test_tcp_single_sends_three_distinct_polygons_on_three_connections(self):
        cfg = config()
        cfg["tak"].update(protocol="tcp", tcp_mode="single")
        received, errors = [], []
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as server:
            server.bind(("127.0.0.1", 0))
            server.listen(3)
            server.settimeout(3)
            cfg["tak"]["port"] = server.getsockname()[1]
            def receive():
                try:
                    for _ in range(3):
                        conn, _ = server.accept()
                        with conn:
                            conn.settimeout(3)
                            chunks = []
                            while data := conn.recv(37):
                                chunks.append(data)
                            document = b"".join(chunks)
                            self.assertTrue(document.startswith(b"<?xml"))
                            self.assertTrue(document.endswith(b"</event>"))
                            # A single-document receiver rejects a batch of concatenated XML roots.
                            received.append(ET.fromstring(document))
                except Exception as exc:
                    errors.append(exc)
            thread = threading.Thread(target=receive, daemon=True)
            thread.start()
            packets = three_polygon_packets(cfg)
            expected = [ET.fromstring(p).get("uid") for p in packets]
            with self.assertLogs(b.LOG, level="DEBUG") as logs:
                b.send_packets(packets, cfg)
            thread.join(timeout=5)
            self.assertFalse(thread.is_alive() or errors)
            self.assertEqual([event.get("uid") for event in received], expected)
            self.assertEqual(len(set(expected)), 3)
            for index, uid in enumerate(expected, 1):
                self.assertTrue(any(f"event {index}/3 uid={uid}" in line for line in logs.output))

    def test_tcp_stream_preserves_three_distinct_complete_documents(self):
        cfg = config()
        cfg["tak"].update(protocol="tcp", tcp_mode="stream")
        chunks, errors = [], []
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as server:
            server.bind(("127.0.0.1", 0))
            server.listen(1)
            server.settimeout(3)
            cfg["tak"]["port"] = server.getsockname()[1]
            def receive():
                try:
                    conn, _ = server.accept()
                    with conn:
                        conn.settimeout(3)
                        while data := conn.recv(37):
                            chunks.append(data)
                except Exception as exc:
                    errors.append(exc)
            thread = threading.Thread(target=receive, daemon=True)
            thread.start()
            packets = three_polygon_packets(cfg)
            b.send_packets(packets, cfg)
            thread.join(timeout=5)
            self.assertFalse(thread.is_alive() or errors)
            events = parse_cot_stream(chunks)
            self.assertEqual([e.get("uid") for e in events], [ET.fromstring(p).get("uid") for p in packets])
            self.assertEqual(len({e.get("uid") for e in events}), 3)

    def test_stream_framing_handles_one_byte_reads_and_coalesced_events(self):
        cfg = config()
        packets = three_polygon_packets(cfg)
        wire = b"".join(b.cot_document(p) for p in packets)
        expected = [ET.fromstring(p).get("uid") for p in packets]
        for chunks in [[wire], [wire[i:i + 1] for i in range(len(wire))]]:
            events = parse_cot_stream(chunks)
            self.assertEqual([e.get("uid") for e in events], expected)
            self.assertIn("café", events[0].findtext("detail/remarks"))

    def test_stream_requires_declarations_and_no_separator_newline(self):
        packet = three_polygon_packets(config())[0]
        for wire in [packet + b"\n", b.cot_document(packet) + b"\n" + b.cot_document(packet)]:
            with self.assertRaises(AssertionError):
                parse_cot_stream([wire])

    def test_existing_xml_declaration_is_not_duplicated(self):
        document = b.cot_document(three_polygon_packets(config())[0])
        self.assertEqual(b.cot_document(document), document)

    def test_single_connection_mode_honors_inter_event_pacing(self):
        cfg = config()
        cfg["tak"].update(tcp_mode="single", send_interval_seconds=1.0)
        packets = three_polygon_packets(cfg)
        with patch.object(b, "connect_tcp") as connect, patch.object(b.STOP, "wait", return_value=False) as wait:
            b.send_packets(packets, cfg)
        self.assertEqual(connect.call_count, 3)
        self.assertEqual([call.args for call in wait.call_args_list], [(1.0,), (1.0,)])


@unittest.skipUnless(shutil.which("openssl"), "OpenSSL CLI needed for ephemeral local TLS certificates")
class TlsSocketTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.directory = Path(cls.temp.name)
        def openssl(*args):
            subprocess.run(["openssl", *args], cwd=cls.directory, check=True,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=30)
        openssl("req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", "ca.key",
                "-out", "ca.pem", "-days", "1", "-subj", "/CN=NWS TAK Local Test CA",
                "-addext", "basicConstraints=critical,CA:TRUE")
        openssl("req", "-newkey", "rsa:2048", "-nodes", "-keyout", "leaf.key", "-out", "leaf.csr",
                "-subj", "/CN=localhost")
        (cls.directory / "ext.cnf").write_text(
            "subjectAltName=DNS:localhost\nextendedKeyUsage=serverAuth,clientAuth\n")
        openssl("x509", "-req", "-in", "leaf.csr", "-CA", "ca.pem", "-CAkey", "ca.key",
                "-CAcreateserial", "-out", "leaf.pem", "-days", "1", "-extfile", "ext.cnf")

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def local_server(self, require_client=False, graceful_close=True):
        listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        listener.settimeout(3)
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(str(self.directory / "leaf.pem"), str(self.directory / "leaf.key"))
        if require_client:
            context.verify_mode = ssl.CERT_REQUIRED
            context.load_verify_locations(str(self.directory / "ca.pem"))
        received, peers, errors = [], [], []
        def receive():
            try:
                conn, _ = listener.accept()
                with conn:
                    conn.settimeout(3)
                    with context.wrap_socket(conn, server_side=True) as secure:
                        peers.append(secure.getpeercert())
                        while data := secure.recv(65536):
                            received.append(data)
                        if graceful_close:
                            secure.unwrap().close()
            except Exception as exc:
                errors.append(exc)
            finally:
                listener.close()
        thread = threading.Thread(target=receive, daemon=True)
        thread.start()
        cfg = config()
        cfg["tak"].update(protocol="tls", port=listener.getsockname()[1])
        cfg["tls"].update(ca_file=str(self.directory / "ca.pem"), server_hostname="localhost")
        return cfg, thread, received, peers, errors

    def test_mutual_tls_sends_complete_xml_and_authenticates_client(self):
        cfg, thread, received, peers, errors = self.local_server(require_client=True)
        cfg["tls"].update(cert_file=str(self.directory / "leaf.pem"), key_file=str(self.directory / "leaf.key"))
        packets = three_polygon_packets(cfg)
        b.send_packets(packets, cfg)
        thread.join(timeout=5)
        self.assertFalse(thread.is_alive() or errors)
        self.assertTrue(peers[0])
        events = parse_cot_stream(received)
        self.assertEqual([e.get("uid") for e in events], [ET.fromstring(p).get("uid") for p in packets])
        self.assertEqual(len(peers), 1)

    def test_tls_accepts_peer_tcp_close_without_close_notify_after_batch(self):
        cfg, thread, received, peers, errors = self.local_server(graceful_close=False)
        b.send_packets([b"<event/>"], cfg)
        thread.join(timeout=5)
        self.assertFalse(thread.is_alive() or errors)
        self.assertEqual(ET.fromstring(b"".join(received)).tag, "event")

    def test_tls_rejects_wrong_server_name(self):
        cfg, thread, received, peers, errors = self.local_server()
        cfg["tls"]["server_hostname"] = "wrong.example.invalid"
        with self.assertRaises(ssl.SSLCertVerificationError):
            b.send_packets([b"<event/>"], cfg)
        thread.join(timeout=5)
        self.assertFalse(thread.is_alive() or received)
        self.assertTrue(errors)

    def test_tls_rejects_untrusted_server_certificate(self):
        cfg, thread, received, peers, errors = self.local_server()
        cfg["tls"]["ca_file"] = ""
        with self.assertRaises(ssl.SSLCertVerificationError):
            b.send_packets([b"<event/>"], cfg)
        thread.join(timeout=5)
        self.assertFalse(thread.is_alive() or received)
        self.assertTrue(errors)


if __name__ == "__main__":
    unittest.main()
