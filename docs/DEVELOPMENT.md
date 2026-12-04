# Development

Create a Python 3.10+ virtual environment and install `requirements.txt`. The
geospatial versions are pinned so MGRS cell interpretation and polygon operations
are consistent across supported interpreters. For the optional local TLS tests,
install the OpenSSL CLI.

```bash
python tools/check_environment.py --config config.example.toml
python -m unittest discover -s tests -v
```

`tools/check_environment.py` accepts `--config PATH` plus `-h`/`--help`. Without a
path it validates `config.toml` in the project if present, otherwise the bundled
example. It reports interpreter/dependency/TLS versions and optional system tools.
It sends no HTTP/TAK traffic and does not write delivery state. Exit 0 means the
environment/config check passed, 1 means a reported check failed, and argparse
uses exit 2 for invalid command syntax.

The suite uses synthetic weather features and loopback-only sockets. TLS tests
create temporary certificates; they skip if the OpenSSL CLI is absent. Service
tests render/verify units, mock systemctl calls, and stage files in temporary
directories. They do not enable a host service. The GitHub workflow runs the suite
on Ubuntu 22.04/Python 3.10 and Ubuntu 24.04/Python 3.12.

Configuration coverage is checked against every key in `DEFAULTS`. A key must be
shown as an active assignment or commented example in `config.example.toml`.
Tests also require all four style-override fields, explicit opacity directions,
the 0.05-second transport default, and a submission log without a receipt warning.
When adding a setting or CLI flag, update the example, validation, and docs together.

Use `python nws_to_tak.py --version` for the version. Keep the filename stable.
`runtime/state.json` is a durable protocol artifact with its own schema version;
do not change its identity/deletion semantics without migration planning. Changes
to clipping, coordinate interpretation, or hole decomposition can change drawings
and geofences and need geometry tests.

Report issues with the application/Python/OS versions, TAK implementation/input
protocol, redacted relevant config, and diagnostic log lines. Logs can contain
event UIDs, alert descriptions/areas, request URLs, and destinations; remove
private hostnames, contacts, credentials, and local paths before publishing them.
Do not commit a local config, runtime files, credentials, certificate/key files,
virtual environment, or generated preview output.
