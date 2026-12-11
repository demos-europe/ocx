# Changelog

## 0.1.6 (draft)

- Token header `OCX-Token` as an alternative to `Authorization: Bearer` (spec 4, security scheme `ocxToken`): receivers accept both and prefer `OCX-Token`, so a sender can pass an intermediary that uses `Authorization` itself, such as HTTP Basic authentication in front of a test system.
- Python client: `--token-header ocx-token` and `--basic-auth-env` (credentials for such an intermediary, read from the environment).

## 0.1.5 (draft)

- Python package `ocx-schemas` (data only, no dependencies, Apache 2.0), installed from the git tag, which is its version, and never editable: `ocx_schemas.schemas(version)` returns the schemas of a version by `$id`.
- Archive exclusions move from `composer.json` (`archive.exclude`) to `.gitattributes` (`export-ignore`), which GitHub's archives, the dist Composer downloads, honour as well as `composer archive`.

## 0.1.4 (draft)

- License: specification text under CC BY 4.0; schemas, OpenAPI description, examples, clients and tools under Apache 2.0 (`LICENSES/`, `REUSE.toml`, `NOTICE`).

## 0.1.3 (draft)

- Capabilities: `limits` (`maxEntriesPerDelivery`, `maxEntriesPerPart`, `maxPartBytes`, `maxAttachmentBytes`); spec 5: larger volumes go into several deliveries, one after the other.
- Delivery status: `failure` (`code`, `detail`), `null` unless the delivery failed; spec 5: a receiver gives up a stalled delivery as `failed`, the sender may then deliver again.
- Warnings are mandatory for receivers (spec 7).
- UUIDs are lower case (schema pattern), so identifiers compare as plain strings.
- `Idempotency-Key` with a manifest announcing other counts, attachments or modules is answered with `409`.
- Python client: follows the receiver's `limits`, prints `failure`, rejects identifiers that are not lower case, explains a `409` on opening.
- Uploads of one delivery may run in parallel; receivers must record all of them.

## 0.1.2 (draft)

- Delivery status: `progress` (`processedEntries`, `totalEntries`, `updatedAt`), `null` until the delivery is completed; `counts` and `results` stay final-only.
- `Retry-After` on `GET /deliveries/{id}` while queued or processing; spec 5: senders detect a stalled delivery by `progress.updatedAt` instead of a fixed total wait.
- Python client: waits as long as the delivery progresses, prints progress.

## 0.1 (draft)

- Core: delivery manifest, entries document with `statement` and `response` entries, delivery status with per-entry results and warnings, problem details.
- Module `tags` 0.1.
- Intake API (OpenAPI 3.1): open, upload attachments, upload entries in parts, complete, status, abort.
- Examples `statements-with-sections` and `responses-roundtrip`, conformance check.
- Composer package `demos-europe/ocx` (data only) for implementations in PHP.
- Versioning rules (spec section 9): compatible and breaking changes, validation per declared version, several major versions in parallel, deprecation.
- `GET /capabilities` with schema `capabilities`, problem members `unsupportedVersion` and `supportedVersions`, `Deprecation` and `Sunset` headers.
- Reference sender in Python (`clients/python/`): standard library only, resumable, with tests against an in-process receiver.
