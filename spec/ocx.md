# Open Consultation Exchange (OCX) 0.1

Status: draft. Versions `0.x` may contain breaking changes. Not yet published.

The key words MUST, MUST NOT, SHOULD, SHOULD NOT and MAY are to be interpreted as described in RFC 2119.

## 1. Purpose and scope

OCX is a vendor-neutral format and protocol for exchanging the content of consultation and approval procedures between systems. Typical parties are approval authorities, project sponsors, the systems that run public participation, and the service providers that pre-process or evaluate statements.

OCX 0.1 covers one use case: a **sending system** delivers statements, their sections, responses and attachments into an **existing procedure** of a **receiving system**. Creating procedures, reading data back and archive packages are out of scope for 0.1. They are expected as later modules or protocol parts.

## 2. Terms

| Term | Meaning |
|---|---|
| Procedure | A consultation or approval procedure in the receiving system, addressed by its identifier. |
| Statement | A submission by a person or organisation, with its text, submitter and attachments. |
| Section | A part of a statement, created when a statement is split for assessment. Sections are ordered. |
| Response | The processing authority's reply to a statement or section (German: "Erwiderung", "Abwägung"). |
| Attachment | A file belonging to a statement. The `original` is the statement as submitted (e.g. the PDF). |
| Delivery | One transfer from a sender into one procedure: a manifest, attachments and entries, closed by `complete`. |
| Entry | One unit of work inside a delivery: a `statement` entry (create) or a `response` entry (update a response). |
| Sender id | Identifier of an object in the sending system (`senderId`). |
| Receiver id | Identifier of an object in the receiving system (`receiverId`, `targetId`). |

## 3. General conventions

- Documents are JSON (RFC 8259), UTF-8.
- **Every property defined by the schema is present.** A missing value is `null`, an empty list is `[]`. Empty strings MUST NOT occur. This keeps documents self-describing and makes "unknown" distinguishable from "not sent".
- Core objects do not allow undeclared properties. Additional data goes into `extensions` (section 8).
- Timestamps are RFC 3339 with time zone offset.
- Identifiers chosen by a sender are UUIDs, written in lower case so that they compare as plain strings. Identifiers of the receiving system (procedure, statement) are opaque strings; for 0.1 statement identifiers are UUIDs.

### Rich text

Properties of type `html` contain an HTML fragment limited to:

`p`, `br`, `strong`, `b`, `em`, `i`, `u`, `s`, `sub`, `sup`, `ul`, `ol`, `li`, `table`, `thead`, `tbody`, `tr`, `th`, `td`, `caption`, `a` (attribute `href` with `http`, `https` or `mailto`), `img` (attributes `src`, `alt`).

- `img/@src` MUST be `attachment:<id>`, referencing an attachment announced in the manifest. External image sources are not allowed.
- Receivers MUST sanitise rich text and MAY drop elements outside this subset. Senders SHOULD NOT rely on anything beyond it.

## 4. Roles and security

- The receiving system issues a bearer token to the sending organisation. A token gives access to the procedures of that organisation only. How tokens are issued is up to the receiver.
- The sender sends the token as `Authorization: Bearer <token>` or as `OCX-Token: <token>`. Receivers MUST accept both. When `OCX-Token` is present, receivers MUST use it and ignore `Authorization`, which then belongs to an intermediary (e.g. a proxy with HTTP Basic authentication in front of a test system). Senders SHOULD use `Authorization` unless such an intermediary requires it.
- Requests for procedures or deliveries outside the token's scope MUST be answered with `404`, indistinguishable from "does not exist".
- Transport is HTTPS only.
- Deliveries usually contain personal data (`containsPersonalData`). Receivers SHOULD NOT write request bodies to logs. `detail` texts in results MUST NOT contain statement content.

## 5. Delivery lifecycle

```
sender                                               receiver
  POST /procedures/{procedureId}/deliveries   ──►   201 delivery (status open)
  PUT  /deliveries/{id}/attachments/{attId}   ──►   201 per attachment (any order, may be parallel)
  PUT  /deliveries/{id}/entries/{part}        ──►   201 per part
  POST /deliveries/{id}/complete              ──►   202 queued   |  422 incomplete
  GET  /deliveries/{id}                       ──►   200 queued / processing / done (+ results)
```

1. **Open.** The manifest announces counts, all attachments with size and SHA-256, the modules used, and the sender. `Idempotency-Key` makes opening repeatable: the same key returns the delivery opened before (`200`). A manifest that announces other `counts`, `attachments` or `modules` under a key already used is answered with `409`; differences elsewhere (e.g. `createdAt`) are ignored and the first manifest stays in effect.
2. **Fill.** Attachments and parts of the entries document are uploaded individually, each with an RFC 9530 `Content-Digest`. Senders MAY upload them in parallel and in any order; receivers MUST record every upload regardless of what else is uploaded at the same time. Re-sending identical content returns `200`; different content under the same id returns `409`. A body beyond the receiver's limits (section 9.4) is answered with `413`; senders then use more, smaller parts.
3. **Complete.** The receiver checks that every announced part and attachment is present and matches the manifest. If something is missing it answers `422` with `missingParts` / `missingAttachments`; the delivery stays open. Otherwise it queues the delivery (`202`).
4. **Process.** Processing is asynchronous. Each entry is processed on its own: a failing entry MUST NOT prevent the others (no all-or-nothing).
5. **Progress.** From `complete` on, the status carries `progress` with `processedEntries`, `totalEntries` and `updatedAt`. While the delivery is `processing`, the receiver SHOULD update it at least every 30 seconds and whenever it advances by a noticeable share. `counts` and `results` stay final-only: they are not filled step by step.
6. **Result.** When `status` is `done`, `results` holds exactly one result per entry, and `progress.processedEntries` equals `progress.totalEntries`.
7. **Abort.** An open delivery can be discarded with `DELETE`. Receivers SHOULD discard deliveries that stay open for more than 7 days.

A sender that loses track of a delivery (timeout, restart) reads its state with `GET` and continues with what is missing.

**Limits.** A receiver states in its capabilities (section 9.4) how many entries it accepts per delivery and per part and how large a part and an attachment may be. A manifest beyond these limits is rejected on opening with `422`. What does not fit into one delivery is sent as several deliveries into the same procedure, one after the other; an attachment travels in the delivery of the statement that references it.

**Waiting for the result.** A delivery of many entries can take long to process, so a sender SHOULD NOT give up after a fixed total time. It polls `GET /deliveries/{id}` and follows `Retry-After` if the receiver sends it with a `queued` or `processing` status. It treats the delivery as stalled only when `progress.updatedAt` has not changed for a while (for example 10 minutes); a stalled delivery is a matter for the receiver, not a reason to send it again.

**Failed deliveries.** A receiver that cannot process a delivery as a whole, or gives up a stalled one, sets its status to `failed` and names the cause in `failure`. A receiver SHOULD NOT leave a delivery `queued` or `processing` without progress for more than a few hours. Entries applied before the failure stay applied, and `results` does not list them. After `failed` the sender MAY send the same entries again in a new delivery (with a new `Idempotency-Key`); statement entries already applied are then skipped as `already_exists`.

## 6. Entries

### 6.1 `statement` entry: create

- The receiver creates the statement in the procedure, with submitter, attachments, sections and response.
- If a statement with the same `senderId` already exists in the procedure, the entry is **skipped** (`skipped` / `already_exists`) and the result carries the existing `receiverId`. OCX 0.1 never modifies or deletes existing statements through a `statement` entry.
- A statement has at most one attachment with role `original`.
- `sections` are ordered by `order`. If a statement is not split, `sections` is `[]`.
- The `receiverId` in the result is the identifier a later `response` entry uses as `targetId`.

### 6.2 `response` entry: set the response

- The receiver sets the response of the statement `targetId` in the procedure and **overwrites** any existing response. Receivers SHOULD keep a version history.
- `targetId` comes from an earlier result (`receiverId`) or from an earlier export of the receiving system that carried its identifiers.
- Outcomes: `updated`; `failed` with `unknown_target`, `foreign_procedure` (the statement belongs to a different procedure) or `target_not_updatable` (e.g. deleted or moved); `skipped` with `empty_response` if the sanitised response is empty.

### 6.3 Within a delivery

- A `senderId` MUST occur at most once per delivery. A receiver answers repeated ones with `skipped` / `duplicate_in_delivery`.
- Attachments announced in the manifest MUST be referenced by at least one statement entry.

## 7. Results

| outcome | reason | receiverId |
|---|---|---|
| `created` | `null` | new statement |
| `updated` | `null` | target statement |
| `skipped` | `already_exists`, `duplicate_in_delivery`, `empty_response` | existing statement if known |
| `failed` | `unknown_target`, `foreign_procedure`, `target_not_updatable`, `invalid_entry`, `attachment_missing`, `not_permitted`, `internal_error` | `null` or target |

`not_permitted` means the token may not perform this kind of entry in this procedure (e.g. a token that may create statements but not set responses).

**Warnings.** An entry can succeed although the receiver could not apply every part of it as sent. Receivers MUST report each such deviation in `warnings` as `{ code, pointer, detail }`, with `pointer` a JSON Pointer (RFC 6901) into the entry. Codes in 0.1:

| code | meaning |
|---|---|
| `tag_dropped` | A tag could not be assigned and was left out (e.g. no category and no matching tag in the procedure). |
| `planning_reference_unresolved` | The referenced planning document is unknown; the receiver used its default (e.g. the statement as a whole). |
| `section_number_changed` | The receiver assigned a different section number (e.g. because the number was taken). |
| `markup_removed` | Rich text contained markup outside the OCX subset, which was removed. |

Senders SHOULD show warnings to their users. Warnings never change `outcome`.

## 8. Modules and extensions

OCX consists of a **core** and **modules**. 0.1 defines one module, `tags`.

- A document declares the modules it uses in `modules` with `id`, `version` and `required`.
- A receiver that does not support a module declared with `required: true` MUST reject the delivery on opening (`422`, `unsupportedModules`). Modules with `required: false` MAY be ignored.
- Properties that belong to a module (e.g. `tags`) MUST be `[]` or `null` when the module is not declared.
- Unqualified module ids (`tags`) are reserved for OCX. Publishers use qualified ids (`de.example.something`).
- `extensions` holds publisher-specific data under reverse-DNS keys (`de.example.customFields`). Receivers MUST ignore keys they do not understand. Extensions MUST NOT change the meaning of core properties.

### Module `tags` 0.1

- Tags are attached to statements and sections as a list of `{ title, category, centralId }`.
- A tag is identified by `title` within `category`. A receiver creates tags it does not know.
- If `category` is `null` and the receiver needs a category, it looks the tag up by `title` across its categories. If none or several match, it leaves the tag out and reports `tag_dropped`. A receiver MUST NOT invent a category.
- `centralId` is reserved for identifiers from a central catalogue (e.g. of an authority); `null` otherwise.

## 9. Versioning

### 9.1 Version numbers

- `ocxVersion` is `major.minor`. In `0.x` every minor version may break compatibility. From `1.0` on, minor versions are backwards compatible and breaking changes need a new major version.
- Modules are versioned independently, by the same rules. A module in `0.x` may break with every minor version.
- Schemas carry their version in their `$id`. The `$id` base `https://demos-europe.github.io/ocx/` is provisional until publication.
- Every published version stays in the repository under `schemas/<version>/` and is never changed after its release. Corrections are released as a new version.

### 9.2 Compatible and breaking changes

A minor version MAY:

- add properties, entry kinds, outcomes, reason codes and warnings,
- add optional endpoints or optional request headers,
- loosen a constraint (e.g. raise a maximum length).

Anything else needs a new major version, in particular:

- removing or renaming a property, entry kind, outcome, reason code or endpoint,
- changing the meaning, type or format of a property,
- tightening a constraint (e.g. making a nullable property non-nullable),
- changing the delivery lifecycle or the meaning of an HTTP status.

### 9.3 Validation and responses

- A document is validated against the schema of the version it declares. Properties added in a later minor version are therefore not expected in documents of an earlier one.
- All parts of the entries document declare the same `ocxVersion` as the manifest. The version is fixed when a delivery is opened. A part with a different version is rejected with `422`.
- The receiver answers in the version of the delivery. It MUST NOT use properties, outcomes, reason codes or warnings that this version does not define. Where a later version would use a more specific reason code, the receiver uses the closest one defined in the delivery's version.

### 9.4 Supported versions

- A receiver accepts every minor version of a major it supports, up to the highest minor it implements. A delivery with a higher minor version is rejected on opening with `422`, `unsupportedVersion` (the version of the delivery) and `supportedVersions` (the versions the receiver accepts).
- Each major version has its own base path (e.g. `ocx/v1`, `ocx/v2`). A receiver MAY serve several major versions at the same time on their base paths.
- `GET {basePath}/capabilities` returns the OCX versions and the module versions the receiver supports, across all major versions it serves, and its `limits` per delivery (section 5); a limit of `null` means the receiver states none. Senders SHOULD read it before choosing the version of a delivery and MUST NOT send a version the receiver does not list.

### 9.5 Deprecation

- After a new major version is published, receivers SHOULD keep supporting the previous major version for at least 12 months. There is no limit on how many major versions a receiver serves at once.
- The same rules apply to major versions of a module: after a new major version of a module is published, receivers SHOULD keep supporting the previous one for at least 12 months.
- The core is meant to change slowly. Fast-moving functionality belongs in modules, which can break in their own major versions without a new OCX major version, and new modules start in `0.x`.
- A receiver announces the end of a major version with the `Deprecation` (RFC 9745) and `Sunset` (RFC 8594) headers on every response of that base path, at least 6 months before the date in `Sunset`.
- Deliveries opened before the sunset date are processed to the end in their version.
- Versions `0.x` have no deprecation period.

## 10. Open for later versions

- Updating statements and sections beyond the response.
- Reading back procedures available to a token (e.g. to choose a target procedure).
- Modules: location, archive packages, custom fields, commitments, richer tag catalogues.
- Governance and the publishing organisation (with 1.0).
