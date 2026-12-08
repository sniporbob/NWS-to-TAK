# Changelog

## 1.1.0

- With `tak.archive=false`, publish ordinary alerts as temporary polygons that
  are not restored after ATAK restarts. Names and details are accessed through
  their point markers; the boundary has no name and cannot be selected.
- Retain persistent drawings for geofenced alerts and for `tak.archive=true`.
  Document that clients missing their delete messages may need manual cleanup.
- Default geofence event selectors to Tornado Warning and Flash Flood Warning,
  with geofencing still disabled. Existing config selectors remain authoritative.
- Keep stable identities across refreshes/restarts, retire tracked old drawings
  during format changes, and preserve bounded delete retries and size limits.
- Report temporary/persistent polygon counts. Keep polling, stale-time defaults,
  dependencies, and command-line arguments unchanged.
- Add archive behavior guidance and regressions for hybrid geometry, restart
  migration, and geofence/archive setting changes.

## 1.0.2

- Use the NWS event `ends` time for drawing lifetime when present, falling back
  to CAP message `expires` only when `ends` is absent. This restores active river
  advisories whose information expiry precedes the event end.
- Show message expiry and event end separately in remarks, including a note when
  message information has expired. CoT stale times still use the refresh window.
- Add verbose diagnostics for filter and ended-event exclusions. Keep withdrawal,
  cancellation, scheduled-end cleanup, and bounded outage retention intact.
- Add lifetime regressions and verify both reported small advisories against the
  supplied configuration without contacting the user's TAK destination.

## 1.0.1

- Partition oversized alert polygons into complete CoT drawings under 60,000 bytes,
  preserving the full footprint and unsimplified detail. This addresses broad
  watches that could be submitted successfully yet exceed ATAK's stream buffer.
- Apply the compatibility ceiling to existing configs with larger TCP/TLS limits;
  honor lower limits, account for XML framing, and preflight the entire batch.
- Log the affected alert/office and partition count. Retain prior alert state if
  metadata or configured part limits prevent complete conversion.
- Cover alert expansion through cached zone boundaries and revised HTTP responses,
  partition geometry/IDs, cleanup, geofences, and a bounded loopback TCP receiver.

## 1.0.0 — Initial public release

- NWS active alert polygons and linked county/forecast/fire/marine boundaries.
- TCP, TLS/TCP, and UDP CoT delivery, with configurable event spacing.
- State/marine-area selection and optional DD, UTM, or MGRS bounding boxes.
- Complete alert-type list, CAP filters, severity/event styling, and ATAK geofence metadata with optional event/severity selection.
- Persistent drawing identities, expiration/removal tasks, zone caching, and retry handling.
- Dry-run exports, environment checks, tests, and Ubuntu CI.
- Automatic systemd unit generation, installation, boot startup, and removal.
