"""Configuration completeness and public log behavior."""
from pathlib import Path
import re
import sys
import tempfile
import unittest
from unittest.mock import patch

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT))
import nws_to_tak as bridge


class ReleaseTests(unittest.TestCase):
    def test_every_setting_is_present_in_config_or_commented_examples(self):
        text = (PROJECT / "config.example.toml").read_text()
        documented, table = set(), ()
        for raw in text.splitlines():
            line = raw.strip()
            if line.startswith("#"):
                line = line[1:].lstrip()
            if line.startswith("[") and line.endswith("]"):
                parsed = bridge.tomllib.loads(line + "\n__key__=true")
                parts = []
                while isinstance(parsed, dict) and "__key__" not in parsed:
                    key = next(iter(parsed))
                    parts.append(key)
                    parsed = parsed[key]
                table = tuple(parts)
                for end in range(1, len(table) + 1):
                    documented.add(table[:end])
            else:
                match = re.match(r"([A-Za-z_][A-Za-z0-9_]*)\s*=", line)
                if match:
                    documented.add(table + (match.group(1),))
        missing = [(section, key) for section, values in bridge.DEFAULTS.items()
                   for key in values if (section, key) not in documented]
        self.assertEqual(missing, [])

    def test_default_and_example_use_fifty_millisecond_event_spacing(self):
        cfg = bridge.load_config(PROJECT / "config.example.toml")
        self.assertEqual(bridge.DEFAULTS["tak"]["send_interval_seconds"], 0.05)
        self.assertEqual(cfg["tak"]["send_interval_seconds"], 0.05)

    def test_opacity_directions_and_all_override_fields_are_documented(self):
        text = (PROJECT / "config.example.toml").read_text()
        self.assertIn("0 = fully transparent; 255 = fully opaque", text)
        example = text.split('# [style.by_event."Winter Storm Warning"]', 1)[1].split("[geofence]", 1)[0]
        for key in ("stroke_color", "fill_color", "stroke_weight", "fill_opacity"):
            self.assertRegex(example, rf"(?m)^# {key} =")

    def test_submission_log_does_not_imply_an_expected_receipt(self):
        with tempfile.TemporaryDirectory() as directory:
            cfg = bridge.load_config(PROJECT / "config.example.toml")
            cfg["storage"]["state_file"] = str(Path(directory) / "state.json")
            with patch.object(bridge, "send_packets"), self.assertLogs(bridge.LOG, level="INFO") as logs:
                bridge.deliver(bridge.new_state(cfg), {}, {}, set(), False, cfg, bridge.utcnow())
            message = " ".join(logs.output)
            self.assertIn("Submitted 0 polygon updates", message)
            self.assertNotIn("acknowledgment", message)
            self.assertNotIn("receipt", message)


if __name__ == "__main__":
    unittest.main()
