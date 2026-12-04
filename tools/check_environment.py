#!/usr/bin/env python3
"""Check the Python environment and configuration without contacting NWS or TAK."""
from __future__ import annotations

import argparse
from importlib import metadata
from pathlib import Path
import platform
import shutil
import ssl
import sys

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", help="Config to validate; defaults to local config.toml or the bundled example")
    args = parser.parse_args(argv)
    try:
        import nws_to_tak as bridge
        default = PROJECT / "config.toml"
        config = Path(args.config).expanduser() if args.config else (
            default if default.exists() else PROJECT / "config.example.toml")
        cfg = bridge.load_config(config)
        print(f"NWS to TAK {bridge.VERSION}")
        print(f"Python: {platform.python_version()} ({sys.executable})")
        for name in ("shapely", "pyproj", "mgrs", "packaging"):
            print(f"{name}: {metadata.version(name)}")
        print(f"TOML parser: {bridge.tomllib.__name__}")
        print(f"TLS: {ssl.OPENSSL_VERSION}")
        print(f"Configuration: valid ({config.resolve()})")
        print(f"TAK event spacing: {cfg['tak']['send_interval_seconds']} seconds")
        print(f"systemctl: {'available' if shutil.which('systemctl') else 'not installed (optional)'}")
        print(f"OpenSSL CLI: {'available' if shutil.which('openssl') else 'not installed (optional TLS tests)'}")
        print("Checks passed; no NWS requests or TAK traffic were sent")
        return 0
    except (Exception, SystemExit) as exc:
        print(f"Environment check failed: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
