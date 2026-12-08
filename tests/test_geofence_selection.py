"""Geofence selectors choose the native drawing format without filtering alerts."""
from copy import deepcopy
from pathlib import Path
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import nws_to_tak as bridge
from test_bridge import NOW, FakeResolver, alert, config, cot_geometry
from shapely.geometry import box, mapping


class GeofenceSelectionTests(unittest.TestCase):
    def render(self, settings, event="Tornado Warning", severity="Severe"):
        cfg = config()
        cfg["filters"]["severities"] = list(bridge.SEVERITIES)
        # These tests exercise explicit selectors independently of defaults.
        cfg["geofence"].update(event_types=[], severities=[])
        cfg["geofence"].update(settings)
        feature = alert(mapping(box(-84.5, 35.5, -84, 36)), event=event, severity=severity)
        packets, records, failed, incomplete = bridge.compile_alerts([feature], cfg, FakeResolver(), NOW)
        self.assertEqual(len(packets), 1)
        self.assertFalse(failed or incomplete)
        root = ET.fromstring(next(iter(packets.values())))
        return root, records

    def test_disabled_suppresses_metadata_even_when_both_selectors_match(self):
        root, _ = self.render({"enabled": False, "event_types": ["Tornado Warning"], "severities": ["Severe"]})
        self.assertIsNone(root.find("detail/__geofence"))

    def test_empty_selectors_include_all_published_severities(self):
        for severity in bridge.SEVERITIES:
            with self.subTest(severity=severity):
                root, _ = self.render({"enabled": True}, event="Wind Advisory", severity=severity)
                self.assertIsNotNone(root.find("detail/__geofence"))

    def test_event_only_matches_event_name_without_severity_restriction(self):
        settings = {"enabled": True, "event_types": ["Tornado Warning"]}
        root, _ = self.render(settings, severity="Minor")
        self.assertIsNotNone(root.find("detail/__geofence"))
        root, _ = self.render(settings, event="Wind Advisory", severity="Extreme")
        self.assertIsNone(root.find("detail/__geofence"))

    def test_severity_only_matches_severity_without_event_restriction(self):
        settings = {"enabled": True, "severities": ["Extreme", "Severe"]}
        root, _ = self.render(settings, event="Wind Advisory", severity="Severe")
        self.assertIsNotNone(root.find("detail/__geofence"))
        root, _ = self.render(settings, severity="Moderate")
        self.assertIsNone(root.find("detail/__geofence"))

    def test_both_selectors_use_or_and_neither_match_omits_metadata(self):
        settings = {"enabled": True, "event_types": ["Tornado Warning"], "severities": ["Severe"]}
        for event, severity, expected in [
            ("Tornado Warning", "Moderate", True),
            ("Wind Advisory", "Severe", True),
            ("Tornado Warning", "Severe", True),
            ("Wind Advisory", "Moderate", False),
        ]:
            with self.subTest(event=event, severity=severity):
                root, _ = self.render(settings, event, severity)
                self.assertEqual(root.find("detail/__geofence") is not None, expected)

    def test_selection_changes_format_and_uid_but_preserves_geometry_and_lifetime(self):
        with_fence, fenced_records = self.render({"enabled": True, "severities": ["Severe"]})
        without_fence, plain_records = self.render({"enabled": True, "severities": ["Extreme"]})
        self.assertEqual(with_fence.get("type"), bridge.DRAWING_TYPE)
        self.assertEqual(without_fence.get("type"), bridge.TEMPORARY_POLYGON_TYPE)
        self.assertNotEqual(with_fence.get("uid"), without_fence.get("uid"))
        self.assertTrue(cot_geometry(with_fence).equals(cot_geometry(without_fence)))
        self.assertEqual(with_fence.get("stale"), without_fence.get("stale"))
        self.assertEqual(with_fence.findtext("detail/remarks"), without_fence.findtext("detail/remarks"))
        self.assertEqual(next(iter(fenced_records.values()))["expires"],
                         next(iter(plain_records.values()))["expires"])

    def test_geofence_selection_cannot_bypass_publication_filters(self):
        cfg = config()
        cfg["filters"].update(all_event_types=False, event_types=["Wind Advisory"])
        cfg["geofence"].update(enabled=True, event_types=["Tornado Warning"])
        geom = mapping(box(-84.5, 35.5, -84, 36))
        features = [alert(geom, identity="wind", event="Wind Advisory"),
                    alert(geom, identity="tornado", event="Tornado Warning")]
        packets, records, failed, incomplete = bridge.compile_alerts(features, cfg, FakeResolver(), NOW)
        self.assertEqual(len(packets), 1)
        self.assertEqual({record["alert_id"] for record in records.values()}, {"wind"})
        self.assertIsNone(ET.fromstring(next(iter(packets.values()))).find("detail/__geofence"))
        self.assertFalse(failed or incomplete)

    def test_every_part_of_a_matching_alert_gets_metadata(self):
        cfg = config()
        cfg["geofence"].update(enabled=True, event_types=["Tornado Warning"])
        geom = {"type": "MultiPolygon", "coordinates": [
            mapping(box(-84.8, 35.5, -84.7, 35.6))["coordinates"],
            mapping(box(-84.2, 35.5, -84.1, 35.6))["coordinates"]]}
        packets, _, failed, incomplete = bridge.compile_alerts([alert(geom)], cfg, FakeResolver(), NOW)
        self.assertEqual(len(packets), 2)
        self.assertFalse(failed or incomplete)
        self.assertTrue(all(ET.fromstring(packet).find("detail/__geofence") is not None
                            for packet in packets.values()))

    def test_event_names_are_case_sensitive(self):
        root, _ = self.render({"enabled": True, "event_types": ["tornado warning"]})
        self.assertIsNone(root.find("detail/__geofence"))
        root, _ = self.render({"enabled": True, "event_types": ["Tornado Warning"]})
        self.assertIsNotNone(root.find("detail/__geofence"))

    def test_unknown_severity_uses_the_same_fallback_as_the_feed_filter(self):
        root, _ = self.render({"enabled": True, "severities": ["Unknown"]}, severity="Unknown")
        self.assertIsNotNone(root.find("detail/__geofence"))
        settings = deepcopy(bridge.DEFAULTS["geofence"])
        settings.update(enabled=True, severities=["Unknown"])
        self.assertTrue(bridge.geofence_selected({}, settings))

    def test_omitted_selectors_default_to_tornado_and_flash_flood_warnings(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "config.toml"
            path.write_text('[filters]\nall_event_types=true\n[geofence]\nenabled=true\n')
            cfg = bridge.load_config(path)
        self.assertEqual(cfg["geofence"]["event_types"], ["Tornado Warning", "Flash Flood Warning"])
        self.assertEqual(cfg["geofence"]["severities"], [])
        self.assertFalse(bridge.geofence_selected({"event": "Wind Advisory", "severity": "Minor"}, cfg["geofence"]))
        for event in ("Tornado Warning", "Flash Flood Warning"):
            self.assertTrue(bridge.geofence_selected({"event": event, "severity": "Severe"}, cfg["geofence"]))

    def test_invalid_selector_values_are_rejected(self):
        for settings in [
            'event_types="Tornado Warning"', 'event_types=[123]', 'event_types=[""]',
            'event_types=["Tornado Warning "]', 'severities=["severe"]',
            'severities=[""]', 'severities=[123]', 'severities="Severe"',
        ]:
            with self.subTest(settings=settings), tempfile.TemporaryDirectory() as directory:
                path = Path(directory) / "config.toml"
                path.write_text('[filters]\nall_event_types=true\n[geofence]\nenabled=true\n' + settings + '\n')
                with self.assertRaises(ValueError):
                    bridge.load_config(path)


if __name__ == "__main__":
    unittest.main()
