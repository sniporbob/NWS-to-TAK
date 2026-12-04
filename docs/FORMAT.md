# Data and CoT format

NWS active alerts are GeoJSON Features. The bridge uses the alert ID and a
deterministic polygon-part index for the drawing UID, under the configured
namespace. Point altitude and accuracy are unknown (`9999999.0`) rather than
invented terrain heights.

| Input / setting | Output |
| --- | --- |
| GeoJSON longitude, latitude | CoT `link point="latitude,longitude"`. |
| Polygon exterior ring | Closed `u-d-f` drawing; the first point is repeated at the end. |
| MultiPolygon / GeometryCollection | Recursive polygon extraction, then separate drawing parts. |
| `geometry:null` and affected zones | Published zone boundaries resolved via their NWS URLs. |
| Intersecting zone boundaries for one alert | Unioned to remove unnecessary internal zone seams. |
| Interior holes | Split into no-hole pieces, preserving excluded areas. |
| Dateline crossing | Unwrapped and split at ±180° before drawing. |
| Style RGB / opacity | Signed ARGB `strokeColor`, `fillColor`, `color`, plus `strokeWeight`. |
| Alert text and metadata | XML-escaped remarks, with XML 1.0-invalid control characters removed. |
| Optional geofence | ATAK `__geofence` detail for matching event/severity selectors (OR); monitoring is performed by receiving clients. |
| Expiration/removal | `t-x-d-d` with a link to the owned UID and `__forcedelete`. |

TCP/TLS documents have an XML declaration followed by a newline and the event.
The next stream document starts directly after the preceding `</event>`. UDP
carries one complete event per datagram. The output uses CoT XML and does not
negotiate protobuf. `--output-dir` writes polygon XML without requiring a network
connection; the manifest identifies the current export snapshot.

All NWS requests use HTTPS, the identifying User-Agent, and GeoJSON negotiation.
Linked zone/pagination requests are restricted to `api.weather.gov`. Zone cache
entries retain their source URL, fetch time, and GeoJSON. State retains owned UIDs,
alert identities, expiration times, representative points, and pending repeated
deletion tasks. It does not store a server/client delivery acknowledgment.

The `stale` timestamp is the earlier of alert lifetime and the configured refresh
window. Packet times are refreshed after source preparation. Repeated polls send
all currently selected polygons; existing state is used for cleanup and failure
recovery rather than suppressing active updates.

Sources:

- [NWS API](https://www.weather.gov/documentation/services-web-api)
- [NWS geolocation guide](https://www.weather.gov/media/documentation/docs/NWS_Geolocation.pdf)
- [TAK freeform drawing example](https://github.com/deptofdefense/AndroidTacticalAssaultKit-CIV/blob/main/takcot/examples/Drawing%20Shapes%20-%20Free%20Form.cot)
- [TAK XML framing](https://github.com/TAK-Product-Center/atak-civ/blob/main/takproto/README.txt)
- [ATAK geofence handler](https://github.com/deptofdefense/AndroidTacticalAssaultKit-CIV/blob/main/atak/ATAK/app/src/main/java/com/atakmap/android/geofence/data/GeoFenceDetailHandler.java)
- [ATAK geofence constants](https://github.com/deptofdefense/AndroidTacticalAssaultKit-CIV/blob/main/atak/ATAK/app/src/main/java/com/atakmap/android/geofence/data/GeoFenceConstants.java)
- [ATAK remote deletion](https://github.com/deptofdefense/AndroidTacticalAssaultKit-CIV/blob/main/atak/ATAK/app/src/main/java/com/atakmap/android/cotdelete/CotDeleteImporter.java)
