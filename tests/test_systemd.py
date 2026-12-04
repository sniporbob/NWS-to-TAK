"""Service generation tests; systemctl is mocked and no services are installed."""
from contextlib import redirect_stdout
import getpass
import io
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT / "tools"))
import install_systemd as service


class UnitRenderingTests(unittest.TestCase):
    def test_exec_path_preserves_the_virtual_environment_symlink(self):
        with tempfile.TemporaryDirectory() as directory:
            python = Path(directory) / ".venv/bin/python"
            python.parent.mkdir(parents=True)
            python.symlink_to(sys.executable)
            selected = service.absolute_python(str(python))
            self.assertEqual(selected, python)
            self.assertNotEqual(selected, python.resolve())

    def test_unit_includes_paths_account_restart_policy_and_writable_storage(self):
        unit = service.render_unit("/opt/feed/.venv/bin/python", "/opt/feed/config.toml", "feed", "feed",
                                   ["/opt/feed/runtime", "/opt/feed/runtime/zones"])
        self.assertIn('User=feed', unit)
        self.assertIn('ExecStart=:"/opt/feed/.venv/bin/python" "-u"', unit)
        self.assertIn('"--config" "/opt/feed/config.toml"', unit)
        self.assertIn("Restart=on-failure", unit)
        self.assertIn("RestartPreventExitStatus=2", unit)
        self.assertIn('ReadWritePaths="/opt/feed/runtime" "/opt/feed/runtime/zones"', unit)
        self.assertIn("WantedBy=multi-user.target", unit)
        self.assertNotIn("EnvironmentFile=", unit)

    def test_paths_with_spaces_percent_and_dollar_are_escaped(self):
        unit = service.render_unit("/opt/feed space/$python%/.venv/bin/python", "/opt/config%/my feed.toml",
                                   "feed", "feed", ["/opt/state%/feed space"], "/opt/secrets%/feed.env")
        self.assertIn('ExecStart=:"/opt/feed space/$python%%/.venv/bin/python"', unit)
        self.assertIn('EnvironmentFile="/opt/secrets%%/feed.env"', unit)
        self.assertIn('"/opt/state%%/feed space"', unit)

    def test_invalid_unit_names_and_newlines_are_rejected(self):
        for name in ("../bad", "bad/name", "bad\nname", "", "x" * 65):
            with self.assertRaises(ValueError):
                service.unit_name(name)
        for value in ("line\nbreak", "nul\0byte", "carriage\rreturn"):
            with self.assertRaises(ValueError):
                service.quoted(value)
        self.assertEqual(service.unit_name("weather.service"), "weather.service")

    def test_unrelated_units_and_symlinks_are_not_overwritten(self):
        with tempfile.TemporaryDirectory() as directory:
            unit = Path(directory) / "feed.service"
            unit.write_text("[Service]\nExecStart=/bin/true\n")
            with self.assertRaises(ValueError):
                service.assert_managed(unit)
            link = Path(directory) / "link.service"
            link.symlink_to(unit)
            with self.assertRaises(ValueError):
                service.assert_managed(link)
            unit.write_text(service.MARKER + "\n[Service]\nExecStart=/bin/true\n")
            service.assert_managed(unit)

    @unittest.skipUnless(shutil.which("systemd-analyze"), "systemd unit verifier is optional")
    def test_generated_unit_passes_systemd_analyze_verify(self):
        import grp
        with tempfile.TemporaryDirectory() as directory:
            unit = Path(directory) / "nws-test.service"
            environment_file = Path(directory) / "feed.env"
            environment_file.write_text("NWS_TEST_VALUE=example\n")
            content = service.render_unit(sys.executable, PROJECT / "config.example.toml", getpass.getuser(),
                                           grp.getgrgid(os.getgid()).gr_name, [directory], environment_file)
            unit.write_text(content)
            result = subprocess.run(["systemd-analyze", "verify", str(unit)], capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)


@unittest.skipUnless(sys.platform == "linux", "systemd installer targets Linux")
class InstallerTests(unittest.TestCase):
    def test_dry_run_does_not_write_units_create_runtime_or_call_systemctl(self):
        with tempfile.TemporaryDirectory() as directory:
            config = Path(directory) / "feed.toml"
            text = (PROJECT / "config.example.toml").read_text()
            config.write_text(text)
            output = io.StringIO()
            with patch.object(service, "run_systemctl") as systemctl, redirect_stdout(output):
                result = service.main(["--config", str(config), "--unit-dir", str(Path(directory) / "units"),
                                       "--python", sys.executable, "--dry-run"])
            self.assertEqual(result, 0)
            systemctl.assert_not_called()
            self.assertFalse((Path(directory) / "units").exists())
            self.assertFalse((Path(directory) / "runtime").exists())
            self.assertIn("ExecStart=", output.getvalue())

    def test_install_and_uninstall_manage_only_the_unit(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)
            config = path / "config.toml"
            config.write_text("untouched local config")
            runtime = path / "runtime"
            runtime.mkdir()
            state = runtime / "state.json"
            state.write_text('{"kept":true}')
            account = SimpleNamespace(pw_name="feed", pw_uid=os.getuid(), pw_gid=os.getgid(), pw_dir=directory)
            settings = {"writable_paths": [str(runtime)]}
            def which(name):
                return "/usr/bin/systemctl" if name == "systemctl" else None
            with patch.object(service.os, "geteuid", return_value=0), \
                 patch.object(service, "service_account", return_value=(account, "feed")), \
                 patch.object(service, "read_settings", return_value=settings), \
                 patch.object(service, "make_owned_directory"), \
                 patch.object(service.shutil, "which", side_effect=which), \
                 patch.object(service, "run_systemctl") as systemctl, redirect_stdout(io.StringIO()):
                result = service.main(["--config", str(config), "--unit-dir", str(path / "units"),
                                       "--python", sys.executable])
                self.assertEqual(result, 0)
                target = path / "units/nws-to-tak.service"
                self.assertTrue(target.exists())
                self.assertEqual([call.args for call in systemctl.call_args_list],
                                 [("daemon-reload",), ("enable", str(target)),
                                  ("restart", "nws-to-tak.service")])
                systemctl.reset_mock()
                self.assertEqual(service.main(["--unit-dir", str(path / "units"), "--uninstall"]), 0)
                self.assertFalse(target.exists())
                self.assertEqual(systemctl.call_args_list[0].args, ("disable", "--now", "nws-to-tak.service"))
            self.assertEqual(config.read_text(), "untouched local config")
            self.assertEqual(state.read_text(), '{"kept":true}')

    def test_directory_setup_only_changes_ownership_of_new_directories(self):
        with tempfile.TemporaryDirectory() as directory:
            existing = Path(directory)
            target = existing / "runtime/zones"
            with patch.object(service.os, "chown") as chown:
                service.make_owned_directory(target, 1234, 1234)
            self.assertEqual([call.args[0] for call in chown.call_args_list],
                             [existing / "runtime", existing / "runtime/zones"])


if __name__ == "__main__":
    unittest.main()
