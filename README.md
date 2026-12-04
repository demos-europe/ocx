# OCX – Open Consultation Exchange

OCX is a vendor-neutral format and protocol for exchanging statements, sections, responses and attachments between the systems involved in consultation and approval procedures: authorities, project sponsors, participation platforms and pre-processing services.

**Status: 0.1 draft, not published.** Versions `0.x` may break compatibility. Governance is decided before 1.0.

## Contents

| Path | Content |
|---|---|
| [`spec/ocx.md`](spec/ocx.md) | Specification: terms, conventions, delivery lifecycle, processing rules, modules |
| [`schemas/0.1/`](schemas/0.1/) | JSON Schemas (draft 2020-12): `manifest`, `entries`, `delivery`, `problem`, `common`, `modules/tags` |
| [`openapi/ocx-intake-0.1.yaml`](openapi/ocx-intake-0.1.yaml) | Intake API of a receiving system (OpenAPI 3.1) |
| [`examples/0.1/`](examples/0.1/) | Synthetic example deliveries |
| [`tools/check-delivery.mjs`](tools/check-delivery.mjs) | Conformance check for deliveries on disk |
| [`clients/python/`](clients/python/) | Reference sender in Python (standard library only) |
| [`python/`](python/) | Python package `ocx-schemas`: the schemas for Python implementations |

## In short

A sending system opens a delivery for an existing procedure of the receiving system, uploads attachments and the entries document, and calls `complete`. The receiver processes the delivery asynchronously and reports a result for every entry.

Two kinds of entries:

- `statement` creates a statement (with sections, response, tags, attachments). It is skipped if the sender's id already exists in the procedure.
- `response` overwrites the response of a statement that already exists in the receiving system.

## Examples

- [`statements-with-sections`](examples/0.1/statements-with-sections/): a pre-processing service delivers split and tagged statements with their PDFs.
- [`responses-roundtrip`](examples/0.1/responses-roundtrip/): statements exported from a participation system were assessed elsewhere; the responses go back to the original procedure, and one statement that only arrived in the assessing system is created.

All example data is synthetic.

## Using the schemas

PHP implementations can require the package (private repository, until publication):

```json
"repositories": [{ "type": "vcs", "url": "git@github.com:demos-europe/ocx.git" }],
"require": { "demos-europe/ocx": "0.1.*" }
```

The schemas are then at `vendor/demos-europe/ocx/schemas/0.1/`.

Python implementations can install the package `ocx-schemas` from a tag, which is also its version:

```bash
uv add git+ssh://git@github.com/demos-europe/ocx.git --tag 0.1.5
pip install "ocx-schemas @ git+ssh://git@github.com/demos-europe/ocx.git@0.1.5"
```

Install it from git and without `-e`. A GitHub archive lacks `pyproject.toml` and `python/` (`.gitattributes` keeps Python out of Composer's dist) and the git history the version is read from. An editable install would import the package from `python/`, where `schemas/` is not, so the build refuses it; for a local checkout, a uv path dependency is rebuilt whenever a schema changes (`tool.uv.cache-keys`).

`ocx_schemas.schemas("0.1")` returns every schema of that version, parsed, by its `$id`, for the validator of your choice (for `jsonschema`: `referencing.Registry().with_contents(ocx_schemas.schemas("0.1").items())`), and raises `LookupError` for a version it does not ship. The package has no dependencies.

## Checks

```bash
npm install
npm test          # example deliveries against schemas and cross-document rules, OpenAPI lint
node tools/check-delivery.mjs path/to/delivery   # check your own delivery folder
uv run --no-project --no-cache --with . python -m unittest discover -s python/tests   # the Python package ships every schema, each by an $id of its own
```

A delivery folder holds `manifest.json`, `entries-<n>.json`, optional `delivery-*.json` status documents and `attachments/<id>/<filename>`.

## License

| Part | License |
|---|---|
| Specification text: `spec/`, this README, `CHANGELOG.md` | [CC BY 4.0](LICENSES/CC-BY-4.0.txt) |
| `schemas/`, `openapi/`, `examples/`, `clients/`, `tools/`, `python/` | [Apache 2.0](LICENSES/Apache-2.0.txt) |

Anyone may implement OCX. The licenses cover copying and adapting the files of this repository. [`REUSE.toml`](REUSE.toml) assigns every file its license.

When you copy or adapt the specification text, credit it like this:

> OCX – Open Consultation Exchange, © 2026 DEMOS plan GmbH, licensed under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). Changes: …

Copies of the schemas, the OpenAPI description or the clients keep the license text and [`NOTICE`](NOTICE), as Apache 2.0 requires.
