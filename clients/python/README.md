# OCX reference sender (Python)

`ocx_client.py` delivers statements, responses and attachments to a receiving system through the OCX Intake API 0.1 (`openapi/ocx-intake-0.1.yaml`). A single file, standard library only, Python 3.10 or later.

## Command line

The token comes from an environment variable (default `OCX_TOKEN`), never from an argument, so it does not end up in the shell history or the process list.

```sh
export OCX_TOKEN=...   # issued by the operator of the receiving system
BASE=https://receiver.example/ocx/v0

python3 ocx_client.py --base-url $BASE capabilities

# own entries: a JSON list of entries (or an entries document), attachments as <dir>/<attachment id>/<file>
python3 ocx_client.py --base-url $BASE send --procedure <procedureId> \
    --entries entries.json --attachments-dir attachments/ --system "My system"

# one of the examples of this repository
python3 ocx_client.py --base-url $BASE send-example ../../examples/0.1/statements-with-sections --procedure <procedureId>

python3 ocx_client.py --base-url $BASE status <deliveryId>
python3 ocx_client.py --base-url $BASE abort <deliveryId>

# receiver behind a proxy with HTTP Basic authentication: the token moves to the OCX-Token header
export PROXY_AUTH=user:password
python3 ocx_client.py --base-url $BASE --basic-auth-env PROXY_AUTH capabilities
```

`send` prints the final counts and every failed entry with its reason; `--json` prints the complete status. Exit codes: `0` all entries succeeded, `2` finished with failed entries (or the delivery failed), `1` any other error.

## As a module

```python
from ocx_client import OcxClient, build_delivery, load_attachments, send

client = OcxClient("https://receiver.example/ocx/v0", token)
delivery = build_delivery(entries, load_attachments(entries, Path("attachments")), system="My system")
status = send(client, procedure_id, delivery, idempotency_key=run_id)
for result in status["results"]:
    store_receiver_id(result["senderId"], result["receiverId"])   # needed for later `response` entries
```

## Behaviour

- Reads `capabilities` first and refuses to send a version or required module the receiver does not list, more entries than the receiver accepts per delivery, or an attachment beyond its size limit.
- Splits the entries into parts of at most 1,000 entries and about 20 MB (`--entries-per-part`, `--max-part-bytes`), lowered to the receiver's `limits` when it states smaller ones. It does not split into several deliveries. If the receiver answers `413` for a part, the delivery is aborted, because the number of parts is fixed in the manifest; send again with smaller parts.
- Every upload carries an RFC 9530 `Content-Digest`. Attachments are streamed from disk, not loaded into memory.
- Retries connection errors, `429` (honouring `Retry-After`) and `502`/`503`/`504` with exponential backoff. All requests of the protocol are safe to repeat.
- **Waiting:** polls the delivery after `complete`, following `Retry-After`, and prints its progress. It waits as long as the delivery moves and gives up only when neither status nor `progress` changed for `--stall-timeout` seconds (default 600). A stalled delivery keeps its state on the receiver; `status <deliveryId>` reads it later.
- **Resuming:** run `send` again with the same `--idempotency-key` and unchanged entries. The receiver returns the same delivery and the client uploads only what is still missing. A key that belongs to a delivery with other counts, attachments or modules is refused (`409`).
- **Failed deliveries:** prints `failure.code` and `detail`. Entries applied before the failure stay applied; sending again as a new delivery skips them as `already_exists`.
- Checks before sending: unique `senderId`, every attachment referenced by an entry, every referenced attachment present, identifiers in lower case.
- Sends the token as `Authorization: Bearer` by default, as `OCX-Token` with `--token-header ocx-token` or whenever `--basic-auth-env` is given (spec section 4).
- Does not follow redirects (they would carry the token elsewhere) and refuses plain HTTP unless `--allow-http` is given for local development.
- Does not validate entries against the JSON Schemas; the receiver does and answers `422` with `violations`, which the command line prints. For a local check use `tools/check-delivery.mjs`.

## Tests

```sh
python3 -m unittest -v
```

The tests run the client against a small in-process receiver.
