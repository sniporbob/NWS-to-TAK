# Changelog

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
