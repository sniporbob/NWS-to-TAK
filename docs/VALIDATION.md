# Validation

All 100 automated checks pass locally on Linux with Python 3.10.22 and 3.12.16, including
the same pinned Shapely 2.1.2, pyproj 3.7.1, and MGRS 1.5.4 on both interpreters.
Python 3.10 uses Tomli; Python 3.12 uses its standard-library TOML parser.

Automated coverage includes coordinate conversion, true polygon intersection,
holes, dateline splitting, clipping, metric simplification, nested GeoJSON,
filtering, zone-cache reuse, conditional HTTP responses/pagination, partial-source
failures, expiration/deletion recovery, interrupted delivery journaling, config
coverage, startup errors, dry-run behavior, and instance locking.

Geofence tests cover optional event/severity lists, OR matching, disabled/empty
selectors, case-sensitive names, valid CAP severities, global-filter precedence,
multipart alerts, and unchanged geometry/lifetime when geofence selection changes
the output format. Configuration coverage includes all 60 settings.

Temporary-polygon regressions cover marker-owned shape XML, colors/opacity,
event lifetimes, complete size-limited geometry over TCP/TLS/UDP, hole exclusion,
stable refresh identities, old-state migration across restarts, switching formats,
delete target types, and bounded repeated deletes.

Local socket receivers verify three distinct polygon UIDs per send invocation
over UDP, streaming TCP, one-event-per-connection TCP, and mutual TLS. Streaming
tests cover coalesced documents, one-byte reads, declarations, and UTF-8 text.
Certificate/hostname verification, TLS shutdown, service-template validation,
installer dry runs, and mocked installation/removal are also checked. No services
are enabled during the suite.

Live read-only NWS checks have converted both a direct warning polygon and a
zone-based advisory. User testing with official TAK Server and ATAK received
three shapes using stream-mode event intervals of 0.05 and 1.0 seconds; 0.02 seconds
dropped shapes in that setup even though the local send log showed all writes.
This supports the 0.05-second default but does not establish a universal minimum
or identify which downstream component limited burst delivery.

User testing of the release candidate confirmed that ordinary non-archived
polygons are not restored after an ATAK restart. It also confirmed the display
tradeoffs: boundary names are absent and alert details are accessed through the
point marker instead of the line.

There is no automated end-to-end TAK Server/ATAK deployment in this source
release. Geofence handling, client remote-delete behavior, other server versions,
Windows/macOS execution, actual service boot/restart, and host-specific firewall
policies need checking on the target installation. The generated unit is validated
with `systemd-analyze verify`; full service lifecycle tests use mocked systemctl.
