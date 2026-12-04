# Contributing

Read the [development guide](docs/DEVELOPMENT.md), reproduce the problem with a
redacted config or synthetic alert, and run the regression suite. Keep config
examples and CLI documentation complete when adding a setting. Avoid committing
personal configuration, credentials, live alert snapshots, or generated output.

For a bug report, include the application/Python/OS versions, TAK implementation
and transport mode, relevant configuration, observed behavior, and diagnostic log
lines with private contacts, hostnames, and credentials removed. Distinguish local
socket submission from server ingestion and client rendering.

Geometry and cleanup changes should include tests that show the expected shape
or lifetime behavior. New service options should include generated-unit and dry-run
coverage. Contributions are provided under the repository's [MIT license](LICENSE).
