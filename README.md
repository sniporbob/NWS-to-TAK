# NWS to TAK

Send National Weather Service (NWS) alert polygons to a TAK Server as CoT
polygons. The bridge polls the NWS API, resolves linked zone boundaries
when an alert has no polygon, filters the results, and submits them to a
configured hostname/IP and port over TCP, TLS/TCP, or UDP.

<img src=https://github.com/sniporbob/NWS-to-TAK/blob/main/images/ReadmeImg.png>

Version **1.1.0**.
Check with `python nws_to_tak.py --version`.
Python **3.10+** is required.

Features include optional DD/UTM/MGRS bounding boxes, state/marine-area
selection, the full NWS event-type list, CAP severity/status filters, per-event
colors, optional ATAK geofence metadata, persistent cleanup state, and automatic
systemd setup. This is an independent community project.

New in V1.1.0: Non-archived polygons are no longer restored after ATAK restarts.
See [archive behavior](#archive-behavior) for the display differences and geofence
exception.

## All command-line options

Use `python nws_to_tak.py [OPTIONS]`. Geographic, filter, appearance, and
transport settings live in TOML instead of expanding the command line.

| Option | Default | Purpose and example |
| --- | --- | --- |
| `-h`, `--help` | — | Show usage: `python nws_to_tak.py --help`. |
| `--version` | — | Print the application version. |
| `--config PATH` | `config.toml` in current directory | Load TOML: `--config /opt/nws-to-tak/config.toml`. |
| `--once` | Off | Poll/convert/send once and exit: `--config config.toml --once`. |
| `--dry-run` | Off | No TAK traffic or delivery-state changes: `--once --dry-run`. Zone cache may be updated. |
| `--input GEOJSON` | Live API | Read an alert Feature/FeatureCollection; implies `--once`: `--input saved_alerts.geojson --dry-run`. Linked zones may need network access unless cached. |
| `--output-dir PATH` | No export | Write current polygon `.cot` files and manifest: `--once --dry-run --output-dir preview`. |
| `--check-config` | Off | Validate without network: `--config config.toml --check-config`. |
| `--list-alert-types` | Off | Fetch current NWS event names as a TOML list. |
| `--verbose` | Off | Log each submitted event's UID/type/size/destination and detailed errors. |

CLI paths are relative to the terminal's working directory. Paths inside TOML
are relative to the config file. The script reads config at startup so restart
after editing it. Exit codes are 0 for successful one-shot/validation, 1 for a
one-shot source/conversion/delivery error, and 2 for startup/configuration
errors. Continuous mode logs recoverable poll errors and retries.

`--output-dir` exports current polygons for inspection, not a server-import
package or deletion audit. The manifest lists current files; older unlisted
files may remain.

## Configuration file map

Every configurable key is shown as an active value or commented example in
`config.example.toml`. Defaults in code are used only for omitted settings.

| Section | Contents |
| --- | --- |
| `[api]` | User-Agent, areas, polling/HTTP timeouts, retries, request pacing, zone workers/cache, zone resolution. |
| `[region]` | Enable flag, DD/UTM/MGRS format, box/corners, clipping. |
| `[filters]` | Event types/all-events, severity, status, urgency, certainty. |
| `[tak]` | Protocol/TCP mode, host/port, timeout, namespace, labels/callsign, stale time, persistence, size caps, spacing, delete repeats. |
| `[tls]` | CA/client certificate/key paths, password environment-variable name, expected server hostname. |
| `[geometry]` | Optional metric simplification and maximum polygon parts. |
| `[style]` | Base colors, fill opacity, line width, severity and event overrides. |
| `[geofence]` | Enable flag, optional event/severity selectors, tracking, triggers, monitored types/UIDs, search radius, height limits. |
| `[storage]` | Delivery-state file and zone-cache directory. |

## Installation on Ubuntu 22.04 or 24.04

Start in a downloaded or cloned copy of this project, called `nws-to-tak/` in
these examples:

```bash
sudo apt update
sudo apt install python3 python3-venv python3-pip ca-certificates
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
cp config.example.toml config.toml
python tools/check_environment.py --config config.toml
```

Edit `config.toml` before sending: **identify your application/contact in**
`api.user_agent`, set `tak.host`, `tak.port`, and `tak.protocol` for your
server's CoT input, and choose your area and alert filters. The supplied box is
an East Tennessee example, and the supplied host is localhost.

The pinned Shapely, pyproj, and MGRS packages give both supported Python
versions the same coordinate behavior. Their wheels supply the needed
geometry/projection libraries. `packaging` supports the MGRS native-library
loader. Python 3.10 also installs Tomli; Python 3.11+ uses `tomllib`.

| Dependency | Installed by | Purpose |
| --- | --- | --- |
| Python 3.10+ and venv | Ubuntu packages | Run the script in an isolated environment. |
| Shapely 2.1.2 | `requirements.txt` | Polygon intersection, clipping, repair, and splitting. |
| pyproj 3.7.1 | `requirements.txt` | WGS84, UTM, and metric simplification. |
| MGRS 1.5.4 | `requirements.txt` | MGRS corner conversion, using the southwest cell position. |
| packaging | `requirements.txt` | Locate the MGRS native library. |
| Tomli, Python 3.10 only | `requirements.txt` | Read TOML configuration. |
| CA certificates | Ubuntu package | Verify HTTPS/TLS connections. |
| systemd tools, optional | Linux host | Automatic startup and service management. |
| OpenSSL CLI, optional | `sudo apt install openssl` | Generate temporary certificates for local TLS tests. |

In a later terminal, reactivate with `source .venv/bin/activate`. Windows and
macOS can use a Python 3.10+ virtual environment and the same requirements;
their service managers are outside this project's systemd setup.

## NWS User-Agent

The [NWS API documentation](https://www.weather.gov/documentation/services-web-api)
requires an identifying HTTP `User-Agent`. Choose an application name/version
and include your contact email or project URL. In the existing `[api]` section
of the config.toml file, set:

```toml
user_agent = "nws-to-tak/1.1 (contact: weather-admin@example.org)"
```

Replace the example contact with your own. A project URL is also suitable, such
as `"nws-to-tak/1.1 (https://your-project.example.org)"`. The script sends this
value with every API request; it is unrelated to TAK login credentials. Use a
contact intended for identifying your API traffic. This is so the NWS can
contact you if there is a severe misconfiguration that is causing problems.
Presumably you will be banned from the API if there is a problem with no way to
contact you.

## First run

Check and preview the selected alerts without TAK traffic:

```bash
python nws_to_tak.py --config config.toml --check-config
python nws_to_tak.py --config config.toml --once --dry-run --output-dir preview
```

Send one snapshot or run continuously:

```bash
python nws_to_tak.py --config config.toml --once
python nws_to_tak.py --config config.toml
```

Stop with Ctrl+C. Keep the bridge running for refreshes and timely removal of
expired/withdrawn alerts. Connected TAK clients receive the shapes through the
server; no alert files need to be copied to the phone.

## Select states, a box, or both

For state/marine-area selection alone, set these values in the existing
sections:

```toml
[api]
areas = ["TN", "NC", "VA"]

[region]
enabled = false
```

Do not create duplicate section headers in the same TOML file. `areas=[]` means
no state/marine-area restriction. A missing/empty `[region]` also disables the
local box. With no area restriction and no enabled box, alerts are selected
nationwide, subject to the other filters. An explicitly disabled region ignores
its coordinate and clipping values. Supplying coordinates without an `enabled`
setting implicitly enables the box.

With `[region] enabled=true`, choose one WGS84 coordinate format:

| Format | Configuration under `[region]` | Meaning |
| --- | --- | --- |
| DD | `format="dd"`, `bbox=[-84.5,35.5,-83.0,36.6]` | West longitude, south latitude, east longitude, north latitude. |
| UTM | `format="utm"`, `corners=[{zone=16,hemisphere="N",easting=726756.37,northing=3931367.30},{zone=17,hemisphere="N",easting=321109.46,northing=4052362.55}]` | Southwest then northeast; easting/northing in meters. |
| MGRS | `format="mgrs"`, `corners=["16SGE2675631367","17SLA2110952362"]` | Southwest then northeast; spaces are accepted. |

The examples describe approximately the same box. UTM hemisphere `N`/`S` means
northern/southern hemisphere, not the MGRS latitude band. Corners may use
different UTM zones. MGRS uses the southwest position of each precision cell
with the pinned backend, not the cell's full extent; use 1-meter precision when
practical.

UTM/MGRS corners are converted to decimal degrees and form a box aligned to
latitude/longitude lines, not a rotated UTM-grid rectangle. `bbox` is ignored in
UTM/MGRS mode and `corners` is ignored in DD mode. Only one `format` assignment
should be active. A DD box may cross the antimeridian with west greater than
east, e.g. `[170,50,-170,65]`.

Selection uses actual polygon intersection, including edge crossings and
polygons that enclose the box without any vertex inside it. A box entirely
inside a polygon hole does not match. With `clip=false`, full intersecting
components are sent, including portions extending outside the box; disconnected
components outside the box are omitted. With `clip=true`, drawings and any
geofences are cropped to the box. Boundary-only contact produces no area when
clipping.

`api.areas` and an enabled region box can be combined (and is preferable for
efficiency). Include every state/marine area relevant to the box when
restricting areas. NWS area queries return matching alerts rather than cropping
geometry to a state boundary. A single-point query does not replace a general
box filter.

## NWS data and alert filters

The bridge reads `/alerts/active` as GeoJSON and handles FeatureCollections,
Features, GeometryCollections, Polygons, and MultiPolygons. Some warnings
contain exact polygons; many watches/advisories instead have `geometry:null` and
`affectedZones` links. `api.resolve_zones=true` retrieves those published
county, forecast, fire, or marine boundaries. They describe the alert's
published zone area, not a more precise storm boundary. `false` logs and skips
these alerts.

The API itself has no general bounding-box argument, so the default requests
active alerts nationally and filters locally. A first run can make many zone
requests and take several minutes. Zone boundaries are cached and refreshed
according to `zone_cache_hours`; state-only selection can reduce this work.
Requests are paced, transient errors are retried, active responses use
validators when supplied, and linked API pagination is followed if present.

`config.example.toml` includes the full event-type list from `/alerts/types`,
with routine administrative/test entries commented out. Exact names and
capitalization matter. Get the current list with:

```bash
python nws_to_tak.py --config config.toml --list-alert-types
```

Review the printed TOML list and replace the existing `event_types` list as
needed. `all_event_types=true` accepts new names automatically. The defaults
accept Actual alerts with Extreme, Severe, Moderate, or Minor severity; Unknown
is disabled. Event type and severity must both match. CAP severity is separate
from whether the event name says Watch, Warning, or Advisory. Optional urgency
and certainty lists further restrict selection. Cancellation messages are not
drawn.

## TCP, TLS, UDP, and event spacing

Set `tak.host` to an IP/hostname without a scheme or port, and set `tak.port`
separately. IPv6 literals use no brackets. Match your server's configured CoT
input and its authentication/group rules; this script does not create the
listener.

| Protocol/mode | Connection behavior |
| --- | --- |
| `protocol="tcp"`, `tcp_mode="stream"` | Default: one connection per polling batch, carrying all events. |
| `protocol="tcp"`, `tcp_mode="single"` | Optional compatibility mode: one event per connection. |
| `protocol="tls"` | Certificate-verified TLS/TCP stream, one connection per polling batch. |
| `protocol="udp"` | One complete CoT XML event per datagram. |

A TAK Server `stcp` listener uses `protocol="tcp"`, `tcp_mode="stream"` here.
Streaming connections close after each batch; the bridge does not maintain a
connection across polling cycles. Each TCP/TLS event has its own XML declaration
and ends at `</event>`. TCP can split or combine writes into different reads.

`send_interval_seconds=0.05` pauses **between individual CoT events**, including
deletions, in every mode. For three events that adds two pauses: about 0.10
seconds plus write time. It does not control NWS polling; `api.poll_seconds`
does. Increase the spacing if a receiver drops burst traffic. First try changing
only the interval, e.g. to `1.0`; use `single` mode only if the input needs it.
Some server implementations may need longer spacing. Successful socket
submission does not prove server ingestion or client rendering; use `--verbose`
to correlate event UIDs, sizes, and timestamps with server logs.

TLS uses existing PEM CA, client certificate, and private-key files. It does not
perform username/password enrollment or convert `.p12`/`.pfx` bundles.
Certificate and hostname verification stay enabled. Set `tls.server_hostname`
when connecting to an IP whose certificate names a DNS host. `key_password_env`
names an environment variable containing an encrypted key's password; the
password itself does not go in the TOML config. See
[systemd setup](docs/SYSTEMD.md) for a service environment file. `tcp_mode` is
ignored for UDP/TLS.

Large boundaries work best over TCP/TLS. UDP may require IP fragmentation below
the configured 60,000-byte limit, making loss more likely. Large polygons are
split into complete pieces within that limit, preserving their full footprint.
Lower configured size limits are honored; oversized metadata or too many pieces
are logged as conversion failures. `geometry.simplify_meters` optionally reduces
detail; zero preserves detail. The server may impose an additional message-size
limit.

## Archive behavior

Set `archive` in the existing `[tak]` section to choose cleanup or drawing-style
interaction:

| Setting | After an ATAK restart | Labels and alert details |
| --- | --- | --- |
| `archive = false` (default) | Ordinary polygons are not restored. Active alerts return when the feed reconnects. | No name on the boundary. Select the point marker inside the polygon for its name and details. |
| `archive = true` | Drawings remain until deleted. | Names appear on the boundary when `labels = true`; select the line for details. |

**Geofenced alerts always use persistent drawings**, even with `archive = false`.
Users who are offline when those alerts end can miss their delete messages and
may need to remove them manually. To limit that cleanup, the supplied geofence
event list contains only Tornado Warning and Flash Flood Warning; geofencing is
disabled by default.

Temporary polygons retain configured colors and fill opacity, but their outline
weight is fixed at 2. `stroke_weight` applies to persistent drawings. Temporary
polygons can also expire during a feed interruption according to
`tak.stale_seconds` and ATAK's expiration handling; the default remains 300
seconds.

When upgrading, keep your config and runtime folder. The bridge removes tracked
old drawings as it replaces them. Existing config values override the new
defaults, so review your geofence lists; both lists empty still selects every
published alert when geofencing is enabled.

## Styling and geofences

Colors use `#RRGGBB`. Fill opacity 0 is fully transparent, 255 is fully opaque,
and values in between vary the transparency. Stroke colors are opaque.

Base style applies first, severity overrides second, and exact event-name
overrides last. Each override can set any of `stroke_color`, `fill_color`,
`stroke_weight`, and `fill_opacity`; a complete commented example is in the
config. Setting only a stroke color leaves the fill color inherited. See
[archive behavior](#archive-behavior) for line-width and selection differences.

Remarks carry the alert headline, area, severity, timing, description,
instructions, and geometry source. `geofence.enabled=true` adds ATAK metadata
for Entry/Exit/Both, TAKUsers/Friendly/Hostile/All/Custom monitoring, tracking,
custom UIDs, and optional height limits in **meters above the ellipsoid**, not
feet or MSL.

Optionally limit geofences by event type and/or CAP severity. For example, edit
the existing `[geofence]` section. By default, only the two named warnings are
selected; adding severities expands that selection:

```toml
enabled = true
event_types = ["Tornado Warning", "Flash Flood Warning"]
severities = ["Extreme", "Severe"]
```

Populated lists use **OR**: this example adds a geofence to either named warning
at any severity, and to any other published alert with Extreme or Severe
severity. It is not an event-and-severity intersection. Names are
case-sensitive. Severity values are Extreme, Severe, Moderate, Minor, and
Unknown.

| Geofence configuration | Which published alerts get geofence metadata |
| --- | --- |
| `enabled=false` | None, regardless of the lists. |
| Enabled, both lists empty | All. |
| Only `event_types` populated | Matching event names. |
| Only `severities` populated | Matching severities. |
| Both populated | A match in either list. |

These lists do not change which polygons are published and do not override
`[filters]`: an alert must first pass the ordinary feed filters. Other polygons
are still sent with their usual styling, without added geofence metadata.

Monitoring and notifications run on receiving clients. Verify imported-fence
behavior and notification settings on your ATAK version. The bounding sphere is
a nearby-object search radius, not a buffer around the hazard; the script
enlarges it to cover the polygon, up to ATAK's 5,000 km limit. If an old geofence
remains after changing these settings, remove it on the client.

Disjoint areas become separate shapes. Freeform CoT has one ring, so holes are
preserved by splitting the polygon into pieces. This can add internal lines;
each piece becomes its own geofence, and crossing piece boundaries may generate
entry/exit events. Clipping and simplification also affect the fence perimeter.

## State, cleanup, and operation

The script gives each alert/part a stable UID in `tak.namespace`, so refreshes
update existing polygons. Component ordering is deterministic; changes in
geometry can reuse some part UIDs for different pieces and delete unused parts.
The NWS event `ends` time limits its lifetime when present; otherwise the message
`expires` time is used. Switching an alert between temporary and persistent
formats replaces the tracked old object. CoT timestamps are refreshed after
preparation, so a long first zone fetch does not consume their stale window
before sending.

The bridge sends deletes for expired, withdrawn, filtered-out, or out-of-region
polygons for up to `tak.delete_repeats` successful send cycles (default 3), then
forgets them. Connected clients normally receive cleanup on the next poll plus
processing time. Clients that miss all delete attempts may need manual cleanup
of persistent drawings; see [archive behavior](#archive-behavior).

An incomplete API request retains previous unexpired drawings. An individual
conversion/zone failure retains that alert's prior unexpired drawings. Known
expiration times still trigger cleanup during API outages. A write-ahead state
record preserves potentially sent UIDs across failed batches.

Keep `runtime/state.json` across restarts to retain ownership/deletion history.
A fresh runtime folder can still publish all current alerts, but cannot remove
older drawings whose IDs it no longer knows. The zone cache only accelerates
boundary retrieval. Use a separate namespace and state file per independent feed
or server destination. A lock prevents simultaneous use of the same state file.

## Run automatically with systemd

After your manual test works, the included installer creates the service file,
checks the interpreter/config as the service account, creates writable runtime
directories, and enables startup at boot. It also starts/restarts the service:

```bash
sudo .venv/bin/python tools/install_systemd.py --config config.toml
```

Stop a manually running copy first so it releases the state-file lock. Keep the
checkout and virtual environment at that path. The service runs as the original
sudo user, not root. No manual unit-file editing is required. Preview without
writing/enabling anything:

```bash
.venv/bin/python tools/install_systemd.py --config config.toml --dry-run
```

Use `systemctl status nws-to-tak.service` and
`journalctl -u nws-to-tak.service -f` to inspect it. After editing the config,
run `sudo systemctl restart nws-to-tak.service`. For all installer flags, TLS
environment files, updates, removal, and service behavior, see
[systemd instructions](docs/SYSTEMD.md).

## Development, publishing, and license

See [development](docs/DEVELOPMENT.md), [format](docs/FORMAT.md),
[validation](docs/VALIDATION.md), and [publishing](docs/PUBLISHING.md). The
source release excludes local runtime, output, credentials, and personal
configuration. Code is [MIT licensed](LICENSE); dependencies and data retain
their [third-party notices](THIRD_PARTY_NOTICES.md).

## Typical full usage

Assume `~/nws-to-tak/` already has an installed `.venv/` and your edited config:

| Folder/file | What goes there |
| --- | --- |
| `~/nws-to-tak/` | Stable script, `config.toml`, and existing `.venv/`. |
| `~/nws-to-tak/runtime/` | Automatically generated delivery state and zone cache. |
| `~/nws-to-tak/preview/` | Optional CoT inspection exports. |
| `~/nws-to-tak/certs/` | Your existing PEM files if using TLS. |

```bash
cd "$HOME/nws-to-tak"
source .venv/bin/activate
python nws_to_tak.py --config config.toml --check-config
python nws_to_tak.py --config config.toml --once --dry-run --output-dir preview
python nws_to_tak.py --config config.toml
```

Connect ATAK to the same TAK Server and inspect the received NWS shapes/remarks.

If successful, the typical next step is to have it run automatically with
systemd. Stop the foreground process before enabling its systemd service.

## Troubleshooting

| Symptom | Next step |
| --- | --- |
| Missing Python module / native library | Activate the intended venv, install requirements with that interpreter, then run `python tools/check_environment.py --config config.toml`. |
| Invalid config / duplicate TOML keys | Edit the existing sections rather than appending duplicate section headings; use `--check-config`. |
| Only some shapes appear | Increase `send_interval_seconds`, e.g. `0.5`, and use `--once --verbose`; correlate UIDs with server logs. Check listener/client limits. `tcp_mode=single` may improve compatibility |
| CoT is too large | Prefer TCP/TLS or choose a nonzero `simplify_meters`; inspect the logged size and server cap. |
| No name on the boundary / cannot select the line | With `archive = false`, select the point marker for alert details. Use `archive = true` for boundary labels and line selection; see [archive behavior](#archive-behavior). |
| TLS validation error | Check CA/client files, certificate lifetime, and expected hostname; verification remains enabled. |
| Another bridge is using the state file | Stop the running manual/service instance; use distinct state files for independent feeds. |
| Service does not start | Inspect `journalctl`; verify checkout/venv/config permissions and the service account. Rerun the installer if paths changed. |
| Shapes remain after stopping | Resume the bridge with its existing state for deletes. Ordinary non-archived polygons are not restored after an ATAK restart; geofenced or archived drawings may need manual removal. |

For a reproducible report, run one cycle with `--once --verbose`, note the
application/Python/TAK versions and transport settings, and include the relevant
log lines with private contacts, destinations, paths, and credentials removed.
