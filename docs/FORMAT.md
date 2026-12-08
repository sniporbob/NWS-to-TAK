# Data and CoT format

NWS active alerts are GeoJSON Features. The bridge uses the alert ID and a
deterministic polygon-part index for the CoT UID, under the configured namespace.
Temporary polygons add a `-marker` component to distinguish them from persistent
drawings. Point altitude and accuracy are unknown (`9999999.0`) rather than
invented terrain heights.

| Input / setting | Output |
| --- | --- |
| Ordinary polygon with `tak.archive=false` | A `b-m-p-s-p` marker with a closed `detail/shape/polyline` and `vertex lat="..." lon="..."` children; no archive tag. |
| Geofenced polygon or `tak.archive=true` | A `u-d-f` drawing with `link point="latitude,longitude"` vertices; explicit archiving adds `<archive/>`. |
| Polygon exterior ring | The first point is repeated at the end in either format. |
| MultiPolygon / GeometryCollection | Recursive polygon extraction, then separate drawing parts. |
| `geometry:null` and affected zones | Published zone boundaries resolved via their NWS URLs. |
| Intersecting zone boundaries for one alert | Unioned to remove unnecessary internal zone seams. |
| Interior holes | Split into no-hole pieces, preserving excluded areas. |
| Dateline crossing | Unwrapped and split at ±180° before drawing. |
| Style RGB / opacity | Signed ARGB; temporary polylines use `color`/`fillColor` attributes, drawings use style detail elements including `strokeWeight`. ATAK fixes temporary polyline weight at 2. |
| Alert text and metadata | XML-escaped remarks, with XML 1.0-invalid control characters removed. |
| Optional geofence | ATAK `__geofence` detail for matching event/severity selectors (OR); monitoring is performed by receiving clients. |
| Expiration/removal | `t-x-d-d` with a link to the owned UID/type and `__forcedelete`. |

TCP/TLS documents have an XML declaration followed by a newline and the event.
The next stream document starts directly after the preceding `</event>`. UDP
carries one complete event per datagram. The output uses CoT XML and does not
negotiate protobuf. `--output-dir` writes polygon XML without requiring a network
connection; the manifest identifies the current export snapshot.

All NWS requests use HTTPS, the identifying User-Agent, and GeoJSON negotiation.
Linked zone/pagination requests are restricted to `api.weather.gov`. Zone cache
entries retain their source URL, fetch time, and GeoJSON. State retains owned UIDs,
alert identities, expiration times, representative points, CoT types, and pending
repeated deletion tasks. Older state records without a CoT type are treated as
drawings. Format changes retire the old UID through normal bounded deletion
retries. It does not store a server/client delivery acknowledgment.

The `stale` timestamp is the earlier of alert lifetime and the configured refresh
window. Packet times are refreshed after source preparation. Repeated polls send
all currently selected polygons; existing state is used for cleanup and failure
recovery rather than suppressing active updates.

For display, restart persistence, and geofence exceptions, see
[archive behavior](../README.md#archive-behavior).

Sources:

- [NWS API](https://www.weather.gov/documentation/services-web-api)
- [NWS geolocation guide](https://www.weather.gov/media/documentation/docs/NWS_Geolocation.pdf)
- [TAK freeform drawing example](https://github.com/deptofdefense/AndroidTacticalAssaultKit-CIV/blob/main/takcot/examples/Drawing%20Shapes%20-%20Free%20Form.cot)
- [TAK XML framing](https://github.com/TAK-Product-Center/atak-civ/blob/main/takproto/README.txt)
- [ATAK geofence handler](https://github.com/deptofdefense/AndroidTacticalAssaultKit-CIV/blob/main/atak/ATAK/app/src/main/java/com/atakmap/android/geofence/data/GeoFenceDetailHandler.java)
- [ATAK geofence constants](https://github.com/deptofdefense/AndroidTacticalAssaultKit-CIV/blob/main/atak/ATAK/app/src/main/java/com/atakmap/android/geofence/data/GeoFenceConstants.java)
- [ATAK remote deletion](https://github.com/deptofdefense/AndroidTacticalAssaultKit-CIV/blob/main/atak/ATAK/app/src/main/java/com/atakmap/android/cotdelete/CotDeleteImporter.java)
- [ATAK marker-owned shapes](https://github.com/TAK-Product-Center/atak-civ/blob/main/atak/ATAK/app/src/main/java/com/atakmap/android/cot/detail/ShapeDetailHandler.java)
