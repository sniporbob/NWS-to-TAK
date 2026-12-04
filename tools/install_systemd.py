#!/usr/bin/env python3
"""Create, enable, and start a systemd service for an existing NWS to TAK checkout."""
from __future__ import annotations

import argparse
import getpass
import json
import os
from pathlib import Path
import re
import shutil
import string
import subprocess
import sys
import tempfile

PROJECT = Path(__file__).resolve().parents[1]
TEMPLATE = PROJECT / "packaging/systemd/nws-to-tak.service.in"
MARKER = "# Managed by nws-to-tak systemd installer."


def absolute_python(value):
    # Resolving the symlink would discard the virtual environment's interpreter path.
    return Path(os.path.abspath(os.path.expanduser(value)))


def unit_name(value):
    name = value[:-8] if value.endswith(".service") else value
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}", name):
        raise ValueError("Service name must use 1-64 letters, digits, dots, underscores, or hyphens")
    return name + ".service"


def quoted(value):
    value = str(value)
    if any(c in value for c in "\r\n\0"):
        raise ValueError("Unit values cannot contain newlines or NUL characters")
    value = value.replace("\\", "\\\\").replace('"', '\\"').replace("%", "%%")
    return '"' + value + '"'


def scalar(value):
    # Scalar directives do not remove shell-style quotes (unlike ExecStart lists).
    value = str(value)
    if any(c in value for c in "\r\n\0\\") or value != value.strip():
        raise ValueError("Scalar unit values cannot contain controls, backslashes, or outer whitespace")
    return value.replace("%", "%%")


def render_unit(python, config, user, group, writable_paths, environment_file=None):
    command = [python, "-u", PROJECT / "nws_to_tak.py", "--config", config]
    values = {
        "USER": scalar(user), "GROUP": scalar(group),
        "WORKING_DIRECTORY": scalar(PROJECT),
        # ':' disables systemd environment substitution in arguments, preserving
        # literal dollar signs in paths. Percent specifiers are escaped separately.
        "EXEC_START": ":" + " ".join(quoted(arg) for arg in command),
        "WRITABLE_PATHS": " ".join(quoted(p) for p in sorted(set(map(str, writable_paths)))),
        "ENVIRONMENT_FILE": "EnvironmentFile=" + quoted(environment_file) if environment_file else "",
    }
    return string.Template(TEMPLATE.read_text(encoding="utf-8")).substitute(values)


def service_account(requested):
    import grp
    import pwd
    name = requested or os.environ.get("SUDO_USER") or getpass.getuser()
    account = pwd.getpwnam(name)
    if account.pw_uid == 0:
        raise ValueError("Choose an existing non-root service account with --user USER")
    return account, grp.getgrgid(account.pw_gid).gr_name


def read_settings(python, config, account, probe=False):
    program = """import json, sys, tempfile
from pathlib import Path
sys.path.insert(0, sys.argv[1])
import nws_to_tak
cfg = nws_to_tak.load_config(sys.argv[2])
paths = sorted({str(Path(cfg['storage']['state_file']).parent), cfg['storage']['cache_dir']})
if sys.argv[3] == 'probe':
    for path in paths:
        with tempfile.TemporaryFile(dir=path):
            pass
print(json.dumps({'writable_paths': paths}))
"""
    environment = dict(os.environ, HOME=account.pw_dir, PYTHONDONTWRITEBYTECODE="1")
    kwargs = {}
    if os.geteuid() == 0:
        kwargs = {"user": account.pw_uid, "group": account.pw_gid,
                  "extra_groups": os.getgrouplist(account.pw_name, account.pw_gid)}
    elif os.geteuid() != account.pw_uid:
        raise ValueError("Use sudo to validate a different service user's environment")
    result = subprocess.run([str(python), "-c", program, str(PROJECT), str(config),
                             "probe" if probe else "read"], cwd=PROJECT, env=environment,
                            capture_output=True, text=True, **kwargs)
    if result.returncode:
        raise RuntimeError("Service-user preflight failed:\n" + result.stderr.strip())
    return json.loads(result.stdout)


def make_owned_directory(path, uid, gid):
    missing, current = [], Path(path)
    while not current.exists():
        missing.append(current)
        current = current.parent
    if not current.is_dir():
        raise ValueError(f"Not a directory: {current}")
    for item in reversed(missing):
        item.mkdir(mode=0o700)
        os.chown(item, uid, gid)
    if not Path(path).is_dir():
        raise ValueError(f"Not a directory: {path}")


def assert_managed(path):
    if path.is_symlink():
        raise ValueError(f"Refusing to replace a unit symlink: {path}")
    if path.exists() and not path.read_text(encoding="utf-8").startswith(MARKER + "\n"):
        raise ValueError(f"Unit is not managed by this installer: {path}; choose another --name")


def run_systemctl(*args):
    subprocess.run(["systemctl", *args], check=True)


def write_unit(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                     prefix=path.name + ".", delete=False) as handle:
        temporary = Path(handle.name)
        handle.write(content)
    try:
        temporary.chmod(0o644)
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def parser():
    result = argparse.ArgumentParser(description=__doc__)
    result.add_argument("--config", default="config.toml", help="Existing local config; paths remain relative to it")
    result.add_argument("--python", default=sys.executable, help="Interpreter/venv used by the service; defaults to this interpreter")
    result.add_argument("--user", help="Existing non-root service account; defaults to SUDO_USER or current user")
    result.add_argument("--name", default="nws-to-tak", help="Service name, with or without .service")
    result.add_argument("--unit-dir", default="/etc/systemd/system", help="Directory for the generated unit")
    result.add_argument("--environment-file", help="Optional systemd EnvironmentFile, e.g. for a TLS key password")
    result.add_argument("--no-start", action="store_true", help="Install and enable at boot without starting/restarting now")
    result.add_argument("--uninstall", action="store_true", help="Disable/stop and remove only the generated unit; retain code/config/runtime")
    result.add_argument("--dry-run", action="store_true", help="Print the unit/planned actions without writes or systemctl calls")
    return result


def main(argv=None):
    args = parser().parse_args(argv)
    try:
        if sys.platform != "linux":
            raise ValueError("This service installer requires Linux with systemd")
        name = unit_name(args.name)
        target = Path(args.unit_dir).expanduser().resolve() / name
        assert_managed(target)
        if not args.dry_run and os.geteuid() != 0:
            raise ValueError("Run with sudo to install/remove a system service, or use --dry-run")
        if not args.dry_run and not shutil.which("systemctl"):
            raise ValueError("systemctl is not available on this machine")
        if args.uninstall:
            if not target.exists():
                print(f"No managed unit at {target}")
                return 0
            if args.dry_run:
                print(f"Would disable/stop {name}, remove {target}, and reload systemd")
                return 0
            run_systemctl("disable", "--now", name)
            target.unlink()
            run_systemctl("daemon-reload")
            print(f"Removed {name}; code, configuration, certificates, and runtime data retained")
            return 0
        python = absolute_python(args.python)
        if not python.is_file() or not os.access(python, os.X_OK):
            raise ValueError(f"Python executable is unavailable: {python}")
        config = Path(args.config).expanduser().resolve(strict=True)
        environment_file = Path(args.environment_file).expanduser().resolve(strict=True) if args.environment_file else None
        account, group = service_account(args.user)
        settings = read_settings(python, config, account)
        paths = settings["writable_paths"]
        content = render_unit(python, config, account.pw_name, group, paths, environment_file)
        if args.dry_run:
            print(content, end="")
            print(f"\nWould write {target}, reload systemd, enable {name}" +
                  (", and start/restart it" if not args.no_start else " (without starting/restarting now)"))
            return 0
        for path in paths:
            make_owned_directory(path, account.pw_uid, account.pw_gid)
        read_settings(python, config, account, probe=True)
        if shutil.which("systemd-analyze"):
            with tempfile.TemporaryDirectory() as directory:
                candidate = Path(directory) / name
                candidate.write_text(content, encoding="utf-8")
                subprocess.run(["systemd-analyze", "verify", str(candidate)], check=True)
        write_unit(target, content)
        run_systemctl("daemon-reload")
        run_systemctl("enable", str(target))
        if not args.no_start:
            run_systemctl("restart", name)
        print(f"Installed {target}; service user: {account.pw_name}")
        print(f"Logs: journalctl -u {name} -f")
        return 0
    except (OSError, ValueError, KeyError, RuntimeError, subprocess.CalledProcessError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
