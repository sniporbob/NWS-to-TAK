# Third-party notices

The project code is available under the [MIT license](LICENSE). This source
distribution does not bundle Python dependency binaries or upstream source code.
Installing dependencies downloads separately licensed projects and their bundled
libraries. Their license notices remain applicable.

| Project | Use | Upstream license / notices |
| --- | --- | --- |
| [Shapely](https://github.com/shapely/shapely) | Polygon operations | BSD 3-Clause; wheels include GEOS, which has its own LGPL notices. |
| [pyproj](https://github.com/pyproj4/pyproj) | WGS84/UTM transformations | MIT; bundled PROJ and its data retain their upstream notices. |
| [MGRS](https://pypi.org/project/mgrs/1.5.4/) | Decode MGRS coordinates | MIT wrapper; the GEOTRANS-derived conversion code retains its NGA notices. |
| [packaging](https://github.com/pypa/packaging) | Native-library selection support | Apache-2.0 or BSD-2-Clause. |
| [Tomli](https://github.com/hukkin/tomli) | TOML reader on Python 3.10 | MIT. |
| [NumPy](https://numpy.org/) | Shapely's array dependency | BSD 3-Clause; binary distributions may include additional separately licensed components. |
| [Python](https://www.python.org/) | Interpreter and standard library | Python Software Foundation license. |

Alert data and zone boundaries are supplied by the United States National Weather
Service, part of NOAA. See the [NWS API documentation](https://www.weather.gov/documentation/services-web-api)
and [NWS disclaimer](https://www.weather.gov/disclaimer). This independent community
project is not endorsed by NOAA, NWS, or the TAK Product Center.

The XML fields follow publicly documented CoT/TAK formats. Links to the relevant
TAK examples and handlers are in [format notes](docs/FORMAT.md); ATAK source and
applications are not included in this distribution. Optional Linux service
management uses the host's separately installed systemd tools.
