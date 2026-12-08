"""Hybrid output, restart migration, and complete on-wire geometry regressions.

ATAK rendering/expiry still requires a device test. These tests validate the
CoT and bridge state that exercise the client's ShapeDetailHandler lifecycle.
"""
from datetime import timedelta
import hashlib
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
import xml.etree.ElementTree as ET

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import nws_to_tak as bridge
from test_bridge import NOW, FakeResolver, alert, config, cot_geometry
from shapely.geometry import Point, Polygon, box, mapping
from shapely.ops import unary_union


class TemporaryPolygonTests(unittest.TestCase):
    def compile(self, cfg=None, feature=None):
        cfg = cfg or config()
        feature = feature or alert(mapping(box(-84.5, 35.5, -84, 36)), event="Flood Advisory")
        packets, records, failed, incomplete = bridge.compile_alerts([feature], cfg, FakeResolver(), NOW)
        self.assertFalse(failed or incomplete)
        self.assertTrue(packets)
        return packets, records

    def test_unarchived_polygon_uses_marker_shape_and_bounded_stale_lifetime(self):
        cfg = config()
        packets, records = self.compile(cfg)
        uid, packet = next(iter(packets.items()))
        root = ET.fromstring(packet)
        self.assertEqual(root.get("type"), bridge.TEMPORARY_POLYGON_TYPE)
        self.assertEqual(root.get("uid"), uid)
        self.assertIsNone(root.find("detail/archive"))
        self.assertIsNone(root.find("detail/__geofence"))
        self.assertFalse(root.findall("detail/link"))
        shape = root.find("detail/shape/polyline")
        self.assertEqual(shape.get("closed"), "true")
        self.assertTrue(cot_geometry(root).equals(box(-84.5, 35.5, -84, 36)))
        self.assertEqual(bridge.date(root.get("stale")), NOW + timedelta(seconds=300))
        self.assertEqual(records[uid]["cot_type"], root.get("type"))

    def test_marker_styles_include_fill_opacity_and_existing_override_priority(self):
        cfg = config()
        cfg["tak"]["labels"] = False
        cfg["style"]["by_severity"] = {"Severe": {"stroke_color": "#001122", "fill_opacity": 0}}
        cfg["style"]["by_event"] = {"Flood Advisory": {"stroke_color": "#123456",
                                                  "fill_color": "#ABCDEF", "fill_opacity": 200}}
        packet = next(iter(self.compile(cfg)[0].values()))
        root = ET.fromstring(packet)
        shape = root.find("detail/shape/polyline")
        self.assertEqual(int(shape.get("color")) & 0xffffffff, 0xff123456)
        self.assertEqual(int(shape.get("fillColor")) & 0xffffffff, 0xc8abcdef)
        self.assertEqual(root.find("detail/labels_on").get("value"), "false")

    def test_default_fence_selectors_keep_other_alerts_temporary(self):
        cfg = config()
        self.assertFalse(cfg["geofence"]["enabled"])
        cfg["geofence"]["enabled"] = True
        for event, cot_type in [("Tornado Warning", bridge.DRAWING_TYPE),
                                ("Flash Flood Warning", bridge.DRAWING_TYPE),
                                ("Flood Warning", bridge.TEMPORARY_POLYGON_TYPE),
                                ("Flood Advisory", bridge.TEMPORARY_POLYGON_TYPE),
                                ("Tornado Watch", bridge.TEMPORARY_POLYGON_TYPE)]:
            with self.subTest(event=event):
                feature = alert(mapping(box(-84.5, 35.5, -84, 36)), event=event)
                root = ET.fromstring(next(iter(self.compile(cfg, feature)[0].values())))
                self.assertEqual(root.get("type"), cot_type)
                self.assertEqual(root.find("detail/__geofence") is not None, cot_type == bridge.DRAWING_TYPE)
                self.assertIsNone(root.find("detail/archive"))

    def test_explicit_archive_retains_standalone_drawing_and_configured_weight(self):
        cfg = config()
        cfg["tak"]["archive"] = True
        cfg["style"]["stroke_weight"] = 4.5
        root = ET.fromstring(next(iter(self.compile(cfg)[0].values())))
        self.assertEqual(root.get("type"), bridge.DRAWING_TYPE)
        self.assertIsNotNone(root.find("detail/archive"))
        self.assertIsNone(root.find("detail/shape"))
        self.assertEqual(root.find("detail/strokeWeight").get("value"), "4.5")
        self.assertTrue(cot_geometry(root).equals(box(-84.5, 35.5, -84, 36)))

    def test_marker_refresh_keeps_uid_and_updates_vertices(self):
        feature = alert(mapping(box(-84.5, 35.5, -84, 36)), event="Flood Advisory")
        old = self.compile(feature=feature)[0]
        feature["geometry"] = mapping(box(-84.7, 35.5, -83.9, 36.1))
        new = self.compile(feature=feature)[0]
        self.assertEqual(set(new), set(old))
        self.assertNotEqual(list(new.values()), list(old.values()))
        self.assertTrue(cot_geometry(ET.fromstring(next(iter(new.values())))).equals(box(-84.7, 35.5, -83.9, 36.1)))

    def test_holes_stay_unfilled_in_marker_owned_pieces(self):
        polygon = Polygon(box(-84.8, 35.2, -83.2, 36.8).exterior.coords,
                          [box(-84.4, 35.6, -83.6, 36.4).exterior.coords])
        feature = alert(mapping(polygon), event="Flood Advisory")
        packets, _ = self.compile(feature=feature)
        rebuilt = unary_union([cot_geometry(ET.fromstring(p)) for p in packets.values()])
        self.assertLess(rebuilt.symmetric_difference(polygon).area, 1e-10)

    def test_size_partition_preserves_full_geometry_in_both_formats_and_transports(self):
        polygon = Point(-84, 36).buffer(0.15, quad_segs=1024)
        feature = alert(mapping(polygon), event="Flood Advisory")
        for protocol in ("tcp", "tls", "udp"):
            for archived in (False, True):
                with self.subTest(protocol=protocol, archived=archived):
                    cfg = config()
                    cfg["tak"].update(protocol=protocol, archive=archived,
                                      max_event_bytes=1000000, udp_max_bytes=60000)
                    packets, records = self.compile(cfg, feature)
                    self.assertGreater(len(packets), 1)
                    self.assertEqual(set(packets), set(records))
                    self.assertTrue(all(bridge.packet_size(p, cfg) <= 60000 for p in packets.values()))
                    rebuilt = unary_union([cot_geometry(ET.fromstring(p)) for p in packets.values()])
                    self.assertLess(rebuilt.symmetric_difference(polygon).area, 1e-7)

    def test_oversized_marker_metadata_fails_without_partitioning_forever(self):
        feature = alert(mapping(box(-84.5, 35.5, -84, 36)), description="x" * 60000)
        packets, records, failed, _ = bridge.compile_alerts([feature], config(), FakeResolver(), NOW)
        self.assertFalse(packets or records)
        self.assertEqual(failed, {feature["id"]})

    def test_event_end_and_message_expiry_remain_distinct_in_temporary_output(self):
        feature = alert(mapping(box(-84.5, 35.5, -84, 36)), event="Flood Advisory",
                        expires=bridge.iso(NOW - timedelta(minutes=5)),
                        ends=bridge.iso(NOW + timedelta(hours=2)))
        packets, records = self.compile(feature=feature)
        root = ET.fromstring(next(iter(packets.values())))
        self.assertEqual(bridge.date(root.get("stale")), NOW + timedelta(seconds=300))
        self.assertEqual(bridge.date(next(iter(records.values()))["expires"]), NOW + timedelta(hours=2))
        self.assertIn("Message information is past its expiry", root.findtext("detail/remarks"))

    def test_stale_is_capped_at_imminent_event_end(self):
        feature = alert(mapping(box(-84.5, 35.5, -84, 36)), ends=bridge.iso(NOW + timedelta(seconds=20)))
        root = ET.fromstring(next(iter(self.compile(feature=feature)[0].values())))
        self.assertEqual(bridge.date(root.get("stale")), NOW + timedelta(seconds=20))

    def test_old_drawing_state_migrates_with_bounded_deletes_across_restarts(self):
        with tempfile.TemporaryDirectory() as directory:
            cfg = config(directory)
            packets, records = self.compile(cfg)
            marker_uid, record = next(iter(records.items()))
            digest = hashlib.sha256(record["alert_id"].encode()).hexdigest()[:24]
            old_uid = f"{cfg['tak']['namespace']}-{digest}-0"
            legacy_record = {k: v for k, v in record.items() if k != "cot_type"}
            bridge.atomic_json(cfg["storage"]["state_file"],
                               {**bridge.new_state(cfg), "known": {old_uid: legacy_record}})
            self.assertNotEqual(marker_uid, old_uid)
            with patch.object(bridge, "send_packets") as send:
                for remaining in (2, 1, 0):
                    state = bridge.deliver(bridge.read_state(cfg), packets, records, set(), False, cfg, NOW)
                    deletion = ET.fromstring(send.call_args.args[0][0])
                    self.assertEqual(deletion.find("detail/link").attrib,
                                     {"uid": old_uid, "relation": "p-p", "type": bridge.DRAWING_TYPE})
                    self.assertEqual(set(state["known"]), {marker_uid})
                    self.assertEqual(state["deletes"].get(old_uid, {}).get("remaining", 0), remaining)
                bridge.deliver(bridge.read_state(cfg), packets, records, set(), False, cfg, NOW)
                self.assertEqual(send.call_args.args[0], list(packets.values()))

    def test_geofence_setting_changes_delete_old_format_and_restore_original_uid(self):
        with tempfile.TemporaryDirectory() as directory:
            cfg = config(directory)
            feature = alert(mapping(box(-84.5, 35.5, -84, 36)))
            marker_packets, marker_records = self.compile(cfg, feature)
            marker_uid = next(iter(marker_records))
            state = {**bridge.new_state(cfg), "known": marker_records}
            cfg["geofence"]["enabled"] = True
            drawing_packets, drawing_records = self.compile(cfg, feature)
            drawing_uid = next(iter(drawing_records))
            with patch.object(bridge, "send_packets") as send:
                state = bridge.deliver(state, drawing_packets, drawing_records, set(), False, cfg, NOW)
                self.assertEqual(ET.fromstring(send.call_args.args[0][0]).find("detail/link").get("type"),
                                 bridge.TEMPORARY_POLYGON_TYPE)
                cfg["geofence"]["enabled"] = False
                state = bridge.deliver(state, marker_packets, marker_records, set(), False, cfg, NOW)
                self.assertEqual(set(state["known"]), {marker_uid})
                self.assertNotIn(marker_uid, state["deletes"])
                self.assertIn(drawing_uid, state["deletes"])

    def test_marker_state_survives_restart_without_duplicates_and_deletes_owner(self):
        with tempfile.TemporaryDirectory() as directory:
            cfg = config(directory)
            packets, records = self.compile(cfg)
            with patch.object(bridge, "send_packets") as send:
                bridge.deliver(bridge.new_state(cfg), packets, records, set(), False, cfg, NOW)
                state = bridge.read_state(cfg)
                bridge.deliver(state, *self.compile(cfg), set(), False, cfg, NOW)
                self.assertEqual(len(send.call_args.args[0]), len(packets))
                state = bridge.deliver(bridge.read_state(cfg), {}, {}, set(), False, cfg, NOW)
                deletion = ET.fromstring(send.call_args.args[0][0])
                self.assertEqual(deletion.find("detail/link").get("uid"), next(iter(records)))
                self.assertEqual(deletion.find("detail/link").get("type"), bridge.TEMPORARY_POLYGON_TYPE)
                self.assertFalse(state["known"])


if __name__ == "__main__":
    unittest.main()
