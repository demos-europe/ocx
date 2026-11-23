# Changelog

## 0.1 (draft)

- Core: delivery manifest, entries document with `statement` and `response` entries, delivery status with per-entry results and warnings, problem details.
- Module `tags` 0.1.
- Intake API (OpenAPI 3.1): open, upload attachments, upload entries in parts, complete, status, abort.
- Examples `statements-with-sections` and `responses-roundtrip`, conformance check.
- Composer package `demos-europe/ocx` (data only) for implementations in PHP.
- Versioning rules (spec section 9): compatible and breaking changes, validation per declared version, several major versions in parallel, deprecation.
- `GET /capabilities` with schema `capabilities`, problem members `unsupportedVersion` and `supportedVersions`, `Deprecation` and `Sunset` headers.
- Reference sender in Python (`clients/python/`): standard library only, resumable, with tests against an in-process receiver.
