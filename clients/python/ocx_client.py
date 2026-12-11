#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 DEMOS plan GmbH
# SPDX-License-Identifier: Apache-2.0
"""Reference sender for the OCX Intake API 0.1 (Open Consultation Exchange).

Delivers statements, responses and attachments into a procedure of a receiving system:
open a delivery with a manifest, upload attachments and parts of the entries document,
complete it, and wait for the result per entry. See spec/ocx.md and
openapi/ocx-intake-0.1.yaml in the OCX repository.

Standard library only, Python 3.10 or later. Use it as a module (OcxClient, build_delivery,
send) or from the command line:

    export OCX_TOKEN=...                      # never pass the token as an argument
    python3 ocx_client.py --base-url https://receiver.example/ocx/v0 capabilities
    python3 ocx_client.py --base-url ... send --procedure <id> --entries entries.json \\
        --attachments-dir attachments/ --system "My system"
    python3 ocx_client.py --base-url ... send-example ../../examples/0.1/responses-roundtrip --procedure <id>
    python3 ocx_client.py --base-url ... status <deliveryId>

Attachments are read from <attachments-dir>/<attachment id>/<filename>, the layout of the
examples. The exit code is 0 when every entry succeeded, 2 when the delivery finished with
failed entries or as failed, 1 on any other error.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import mimetypes
import os
import random
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, BinaryIO, Iterable, Mapping

OCX_VERSION = "0.1"
MODULE_VERSIONS = {"tags": "0.1"}
USER_AGENT = "ocx-python-client/0.1"
TOKEN_HEADERS = ("authorization", "ocx-token")

FINAL_STATUSES = ("done", "failed", "aborted")
RETRY_STATUSES = (429, 502, 503, 504)
CHUNK = 1024 * 1024


class OcxError(Exception):
    """A request the receiver refused. `problem` is the parsed problem+json body, if any."""

    def __init__(self, method: str, path: str, status: int, problem: dict[str, Any] | None):
        self.status = status
        self.problem = problem or {}
        detail = self.problem.get("detail") or self.problem.get("title") or ""
        super().__init__(f"{method} {path}: HTTP {status} {detail}".rstrip())


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Redirects are not followed: they would carry the bearer token to another location."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: D102
        return None


@dataclass
class Attachment:
    """A file announced in the manifest and uploaded with the delivery."""

    id: str
    path: Path
    filename: str = ""
    media_type: str = ""
    size: int = 0
    sha256: str = ""

    def __post_init__(self) -> None:
        self.path = Path(self.path)
        self.filename = self.filename or self.path.name
        self.media_type = self.media_type or mimetypes.guess_type(self.filename)[0] or "application/octet-stream"
        self.size = self.path.stat().st_size
        self.sha256 = _sha256_file(self.path)

    def manifest_entry(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "filename": self.filename,
            "mediaType": self.media_type,
            "size": self.size,
            "sha256": self.sha256,
        }


@dataclass
class Delivery:
    """A delivery ready to send: the manifest and the serialised parts of the entries document."""

    manifest: dict[str, Any]
    parts: list[bytes]
    attachments: dict[str, Attachment] = field(default_factory=dict)


class OcxClient:
    """Thin client for the six intake endpoints plus capabilities.

    Retries connection errors, 429 (honouring Retry-After) and 502/503/504 with exponential
    backoff. Every request of the protocol is safe to repeat: opening is idempotent through the
    Idempotency-Key, uploads answer identical content with 200, and complete is repeatable.
    """

    def __init__(
        self,
        base_url: str,
        token: str,
        *,
        timeout: float = 120,
        max_retries: int = 6,
        allow_http: bool = False,
        token_header: str = "authorization",
        basic_auth: str | None = None,
    ) -> None:
        scheme = urllib.parse.urlsplit(base_url).scheme
        if scheme != "https" and not (allow_http and scheme == "http"):
            raise ValueError("OCX requires HTTPS; pass allow_http=True only for local development")
        if not token:
            raise ValueError("token is empty")
        if token_header not in TOKEN_HEADERS:
            raise ValueError(f"token_header must be one of {', '.join(TOKEN_HEADERS)}")
        self.base_url = base_url.rstrip("/")
        # An intermediary's Basic authentication occupies Authorization, so the token moves to OCX-Token.
        if basic_auth is not None:
            if ":" not in basic_auth:
                raise ValueError("basic_auth must be 'user:password'")
            self._auth_headers = {
                "Authorization": "Basic " + base64.b64encode(basic_auth.encode()).decode("ascii"),
                "OCX-Token": token,
            }
        elif token_header == "ocx-token":
            self._auth_headers = {"OCX-Token": token}
        else:
            self._auth_headers = {"Authorization": f"Bearer {token}"}
        self.timeout = timeout
        self.max_retries = max_retries
        self._opener = urllib.request.build_opener(_NoRedirect)

    # --- endpoints -------------------------------------------------------------------------

    def capabilities(self) -> dict[str, Any]:
        return self._request("GET", "/capabilities")[1]

    def open(self, procedure_id: str, manifest: dict[str, Any], idempotency_key: str) -> dict[str, Any]:
        path = f"/procedures/{urllib.parse.quote(procedure_id, safe='')}/deliveries"
        return self._request("POST", path, _json_bytes(manifest), {"Idempotency-Key": idempotency_key})[1]

    def upload_attachment(self, delivery_id: str, attachment: Attachment) -> int:
        path = f"/deliveries/{delivery_id}/attachments/{attachment.id}"
        headers = {
            "Content-Type": "application/octet-stream",
            "Content-Digest": _content_digest(attachment.sha256),
            "Content-Length": str(attachment.size),
        }
        return self._request("PUT", path, attachment.path, headers)[0]

    def upload_part(self, delivery_id: str, index: int, body: bytes) -> int:
        headers = {"Content-Digest": _content_digest(hashlib.sha256(body).hexdigest())}
        return self._request("PUT", f"/deliveries/{delivery_id}/entries/{index}", body, headers)[0]

    def complete(self, delivery_id: str) -> dict[str, Any]:
        return self._request("POST", f"/deliveries/{delivery_id}/complete")[1]

    def get(self, delivery_id: str) -> dict[str, Any]:
        return self._request("GET", f"/deliveries/{delivery_id}")[1]

    def get_with_retry_after(self, delivery_id: str) -> tuple[dict[str, Any], float | None]:
        """The delivery status plus the receiver's Retry-After in seconds, if it sent one."""
        _, status, headers = self._request("GET", f"/deliveries/{delivery_id}")
        retry_after = headers.get("Retry-After")
        return status, float(retry_after) if retry_after and retry_after.isdigit() else None

    def abort(self, delivery_id: str) -> None:
        self._request("DELETE", f"/deliveries/{delivery_id}")

    def wait(self, delivery_id: str, *, poll_interval: float = 5, stall_timeout: float = 600) -> dict[str, Any]:
        """Polls the delivery until it is done, failed or aborted.

        Gives up only when the delivery stops moving: neither its status nor its progress changed
        for `stall_timeout` seconds. Follows the receiver's Retry-After, otherwise backs off up to
        `poll_interval`.
        """
        interval = min(poll_interval, 1.0)
        last_seen: tuple[Any, ...] | None = None
        last_change = time.monotonic()
        while True:
            status, retry_after = self.get_with_retry_after(delivery_id)
            if status["status"] in FINAL_STATUSES:
                return status
            progress = status.get("progress")
            seen = (status["status"], progress and progress["processedEntries"], progress and progress["updatedAt"])
            if seen != last_seen:
                last_seen, last_change = seen, time.monotonic()
                if progress:
                    print(f"  {status['status']} {progress['processedEntries']}/{progress['totalEntries']}", file=sys.stderr)
            elif time.monotonic() - last_change > stall_timeout:
                raise TimeoutError(
                    f"delivery {delivery_id} still {status['status']} without progress for {stall_timeout:.0f} s"
                )
            time.sleep(retry_after if retry_after is not None else interval)
            interval = min(interval * 2, poll_interval)

    # --- transport -------------------------------------------------------------------------

    def _request(
        self,
        method: str,
        path: str,
        body: bytes | Path | None = None,
        headers: dict[str, str] | None = None,
    ) -> tuple[int, dict[str, Any], Mapping[str, str]]:
        all_headers = {
            **self._auth_headers,
            "Accept": "application/json, application/problem+json",
            "User-Agent": USER_AGENT,
            **({"Content-Type": "application/json"} if isinstance(body, bytes) else {}),
            **(headers or {}),
        }
        for attempt in range(self.max_retries + 1):
            stream: BinaryIO | None = None
            try:
                data: bytes | BinaryIO | None = body
                if isinstance(body, Path):
                    stream = data = body.open("rb")
                request = urllib.request.Request(self.base_url + path, data=data, headers=all_headers, method=method)
                with self._opener.open(request, timeout=self.timeout) as response:
                    return response.status, _parse_json(response.read()), response.headers
            except urllib.error.HTTPError as error:
                payload = _parse_json(error.read())
                error.close()
                if error.code in RETRY_STATUSES and attempt < self.max_retries:
                    time.sleep(_retry_delay(attempt, error.headers.get("Retry-After")))
                    continue
                raise OcxError(method, path, error.code, payload) from None
            except (urllib.error.URLError, TimeoutError, ConnectionError) as error:
                if attempt >= self.max_retries:
                    raise
                print(f"  retrying {method} {path} after {error}", file=sys.stderr)
                time.sleep(_retry_delay(attempt, None))
            finally:
                if stream is not None:
                    stream.close()
        raise AssertionError("unreachable")


# --- building a delivery -------------------------------------------------------------------


def build_delivery(
    entries: list[dict[str, Any]],
    attachments: Iterable[Attachment] = (),
    *,
    system: str,
    instance: str | None = None,
    contains_personal_data: bool = True,
    modules: list[dict[str, Any]] | None = None,
    entries_per_part: int = 1000,
    max_part_bytes: int = 20 * 1024 * 1024,
) -> Delivery:
    """Splits the entries into parts and writes the manifest for them.

    Parts hold at most `entries_per_part` entries and, as far as single entries allow, at most
    `max_part_bytes` bytes. Without explicit `modules`, the `tags` module is declared as required
    as soon as an entry carries tags.
    """
    attachment_map = {a.id: a for a in attachments}
    _check_entries(entries, attachment_map)

    chunks: list[list[dict[str, Any]]] = [[]]
    size = 0
    for entry in entries:
        entry_size = len(_json_bytes(entry))
        if chunks[-1] and (len(chunks[-1]) >= entries_per_part or size + entry_size > max_part_bytes):
            chunks.append([])
            size = 0
        chunks[-1].append(entry)
        size += entry_size
    parts = [
        _json_bytes({"ocxVersion": OCX_VERSION, "part": {"index": i + 1, "total": len(chunks)}, "entries": chunk})
        for i, chunk in enumerate(chunks)
    ]

    if modules is None:
        modules = [{"id": "tags", "version": MODULE_VERSIONS["tags"], "required": True}] if _uses_tags(entries) else []

    manifest = {
        "ocxVersion": OCX_VERSION,
        "modules": modules,
        "sender": {"system": system, "instance": instance},
        "createdAt": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "containsPersonalData": contains_personal_data,
        "counts": {"entries": len(entries), "parts": len(parts), "attachments": len(attachment_map)},
        "attachments": [a.manifest_entry() for a in attachment_map.values()],
        "extensions": {},
    }
    return Delivery(manifest, parts, attachment_map)


def send(
    client: OcxClient,
    procedure_id: str,
    delivery: Delivery,
    *,
    idempotency_key: str | None = None,
    poll_interval: float = 5,
    stall_timeout: float = 600,
) -> dict[str, Any]:
    """Sends a delivery and returns its final status.

    Resumable: called again with the same idempotency key after an interruption, it reopens the
    same delivery and uploads only what the receiver still reports as missing.
    """
    _check_capabilities(client.capabilities(), delivery.manifest)
    key = idempotency_key or str(uuid.uuid4())

    try:
        status = client.open(procedure_id, delivery.manifest, key)
    except OcxError as error:
        if error.status == 409:
            raise RuntimeError(
                f"Idempotency-Key {key} belongs to a delivery with other counts, attachments or modules; "
                "resume with unchanged entries or send with a new key"
            ) from error
        raise
    delivery_id = status["deliveryId"]
    print(f"delivery {delivery_id} ({status['status']}), Idempotency-Key {key}", file=sys.stderr)

    if status["status"] == "open":
        _upload_missing(client, delivery_id, delivery, status)
        try:
            status = client.complete(delivery_id)
        except OcxError as error:
            if error.status != 422 or not (error.problem.get("missingParts") or error.problem.get("missingAttachments")):
                raise
            # lost between upload and complete: send what is missing once more
            _upload_missing(client, delivery_id, delivery, error.problem)
            status = client.complete(delivery_id)

    if status["status"] == "aborted":
        raise RuntimeError(f"delivery {delivery_id} was aborted; send again with a new idempotency key")
    return client.wait(delivery_id, poll_interval=poll_interval, stall_timeout=stall_timeout)


def _upload_missing(client: OcxClient, delivery_id: str, delivery: Delivery, missing: dict[str, Any]) -> None:
    for attachment_id in missing.get("missingAttachments", []):
        attachment = _find_attachment(delivery, attachment_id)
        print(f"  attachment {attachment.id} ({attachment.size} bytes)", file=sys.stderr)
        client.upload_attachment(delivery_id, attachment)
    for index in missing.get("missingParts", []):
        print(f"  part {index}/{len(delivery.parts)}", file=sys.stderr)
        try:
            client.upload_part(delivery_id, index, delivery.parts[index - 1])
        except OcxError as error:
            if error.status == 413:
                # the number of parts is fixed by the manifest, so smaller parts need a new delivery
                client.abort(delivery_id)
                raise RuntimeError(
                    f"part {index} is too large for the receiver ({error}); the delivery was aborted, "
                    "send again with smaller parts (--entries-per-part, --max-part-bytes)"
                ) from error
            raise


def _find_attachment(delivery: Delivery, attachment_id: str) -> Attachment:
    if attachment_id in delivery.attachments:
        return delivery.attachments[attachment_id]
    raise KeyError(f"receiver asks for attachment {attachment_id}, which is not part of this delivery")


def _check_capabilities(capabilities: dict[str, Any], manifest: dict[str, Any]) -> None:
    if manifest["ocxVersion"] not in capabilities.get("ocxVersions", []):
        raise RuntimeError(f"receiver does not accept OCX {manifest['ocxVersion']}: {capabilities.get('ocxVersions')}")
    supported = {m["id"]: m["versions"] for m in capabilities.get("modules", [])}
    for module in manifest["modules"]:
        if module["required"] and module["version"] not in supported.get(module["id"], []):
            raise RuntimeError(f"receiver does not support required module {module['id']} {module['version']}")
    limits = capabilities.get("limits") or {}
    max_entries = limits.get("maxEntriesPerDelivery")
    if max_entries is not None and manifest["counts"]["entries"] > max_entries:
        raise RuntimeError(
            f"{manifest['counts']['entries']} entries exceed the {max_entries} the receiver accepts per delivery; "
            "send them as several deliveries, one after the other"
        )
    max_attachment = limits.get("maxAttachmentBytes")
    for attachment in manifest["attachments"]:
        if max_attachment is not None and attachment["size"] > max_attachment:
            raise RuntimeError(f"attachment {attachment['id']} exceeds the {max_attachment} bytes the receiver accepts")


def part_options(capabilities: dict[str, Any], entries_per_part: int = 1000, max_part_bytes: int = 20 * 1024 * 1024) -> dict[str, int]:
    """The part size for `build_delivery`, lowered to the limits the receiver states."""
    limits = capabilities.get("limits") or {}
    if limits.get("maxEntriesPerPart") is not None:
        entries_per_part = min(entries_per_part, limits["maxEntriesPerPart"])
    if limits.get("maxPartBytes") is not None:
        # leaves room for the envelope around the entries
        max_part_bytes = min(max_part_bytes, max(1, limits["maxPartBytes"] - 1024))
    return {"entries_per_part": entries_per_part, "max_part_bytes": max_part_bytes}


def _check_entries(entries: list[dict[str, Any]], attachments: dict[str, Attachment]) -> None:
    """The cross-document rules of spec section 6.3 that a schema cannot express."""
    seen: set[str] = set()
    referenced: set[str] = set()
    for i, entry in enumerate(entries):
        sender_id = entry.get("senderId")
        if sender_id in seen:
            raise ValueError(f"entry {i}: senderId {sender_id} occurs twice")
        seen.add(sender_id)
        for identifier in (sender_id, entry.get("targetId"), *(ref["id"] for ref in entry.get("attachments") or [])):
            if isinstance(identifier, str) and identifier != identifier.lower():
                raise ValueError(f"entry {i}: identifier {identifier} must be lower case")
        for ref in entry.get("attachments") or []:
            if ref["id"] not in attachments:
                raise ValueError(f"entry {i}: attachment {ref['id']} is not part of the delivery")
            referenced.add(ref["id"])
    unreferenced = set(attachments) - referenced
    if unreferenced:
        raise ValueError(f"attachments not referenced by any entry: {sorted(unreferenced)}")


def _uses_tags(entries: list[dict[str, Any]]) -> bool:
    return any(
        entry.get("tags") or any(section.get("tags") for section in entry.get("sections") or [])
        for entry in entries
    )


# --- helpers --------------------------------------------------------------------------------


def _json_bytes(data: Any) -> bytes:
    return json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def _parse_json(raw: bytes) -> dict[str, Any]:
    if not raw:
        return {}
    try:
        data = json.loads(raw)
    except ValueError:
        return {"detail": raw[:200].decode("utf-8", "replace")}
    return data if isinstance(data, dict) else {}


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while chunk := stream.read(CHUNK):
            digest.update(chunk)
    return digest.hexdigest()


def _content_digest(sha256_hex: str) -> str:
    """RFC 9530 Content-Digest with a sha-256 member."""
    return "sha-256=:" + base64.b64encode(bytes.fromhex(sha256_hex)).decode("ascii") + ":"


def _retry_delay(attempt: int, retry_after: str | None) -> float:
    if retry_after and retry_after.isdigit():
        return min(float(retry_after), 300.0)
    return min(2.0 ** attempt, 60.0) * (0.5 + random.random() / 2)


def load_attachments(entries: list[dict[str, Any]], directory: Path | None) -> list[Attachment]:
    """Finds every attachment the entries reference in <directory>/<id>/<single file>."""
    ids = list(dict.fromkeys(ref["id"] for entry in entries for ref in entry.get("attachments") or []))
    if ids and directory is None:
        raise ValueError("entries reference attachments; pass --attachments-dir")
    attachments = []
    for attachment_id in ids:
        files = [p for p in (directory / attachment_id).iterdir() if p.is_file()] if (directory / attachment_id).is_dir() else []
        if len(files) != 1:
            raise ValueError(f"expected exactly one file in {directory / attachment_id}")
        attachments.append(Attachment(attachment_id, files[0]))
    return attachments


def summarize(status: dict[str, Any]) -> str:
    lines = [f"delivery {status['deliveryId']}: {status['status']}, counts {json.dumps(status['counts'])}"]
    failure = status.get("failure")
    if failure:
        lines.append(f"  failed as a whole: {failure['code']} {failure['detail'] or ''}".rstrip())
        lines.append("  entries applied before stay applied; send again as a new delivery, they are skipped as already_exists")
    for result in status.get("results", []):
        if result["outcome"] == "failed" or result["warnings"]:
            reason = result["reason"] or ""
            warnings = ", ".join(w["code"] for w in result["warnings"])
            lines.append(f"  {result['senderId']} {result['outcome']} {reason} {result['detail'] or ''} {warnings}".rstrip())
    return "\n".join(lines)


def _exit_code(status: dict[str, Any]) -> int:
    return 0 if status["status"] == "done" and status["counts"]["failed"] == 0 else 2


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--base-url", required=True, help="e.g. https://receiver.example/ocx/v0")
    parser.add_argument("--token-env", default="OCX_TOKEN", help="environment variable holding the token")
    parser.add_argument("--token-header", choices=TOKEN_HEADERS, default="authorization",
                        help="send the token as 'Authorization: Bearer' (default) or as 'OCX-Token'")
    parser.add_argument("--basic-auth-env", help="environment variable holding user:password for an intermediary "
                        "with HTTP Basic authentication; the token is then sent as OCX-Token")
    parser.add_argument("--allow-http", action="store_true", help="permit plain HTTP (local development only)")
    parser.add_argument("--json", action="store_true", help="print the final status as JSON")
    commands = parser.add_subparsers(dest="command", required=True)

    commands.add_parser("capabilities")
    for name in ("status", "abort"):
        commands.add_parser(name).add_argument("delivery_id")

    for name in ("send", "send-example"):
        command = commands.add_parser(name)
        if name == "send":
            command.add_argument("--entries", type=Path, required=True, help="JSON list of entries or an entries document")
            command.add_argument("--attachments-dir", type=Path)
            command.add_argument("--system", required=True, help="sender.system in the manifest")
            command.add_argument("--instance", help="sender.instance in the manifest")
            command.add_argument("--no-personal-data", action="store_true")
        else:
            command.add_argument("example_dir", type=Path, help="folder with manifest.json, entries-*.json, attachments/")
        command.add_argument("--procedure", required=True, help="procedure id in the receiving system")
        command.add_argument("--idempotency-key", help="reuse to resume an interrupted delivery")
        command.add_argument("--entries-per-part", type=int, default=1000)
        command.add_argument("--max-part-bytes", type=int, default=20 * 1024 * 1024)
        command.add_argument("--poll-interval", type=float, default=5)
        command.add_argument("--stall-timeout", type=float, default=600,
                             help="give up waiting when the delivery shows no progress for this many seconds")

    args = parser.parse_args(argv)
    token = os.environ.get(args.token_env, "")
    if not token:
        parser.error(f"set the token in the environment variable {args.token_env}")
    basic_auth = None
    if args.basic_auth_env:
        basic_auth = os.environ.get(args.basic_auth_env, "")
        if not basic_auth:
            parser.error(f"set user:password in the environment variable {args.basic_auth_env}")

    try:
        client = OcxClient(args.base_url, token, allow_http=args.allow_http,
                           token_header=args.token_header, basic_auth=basic_auth)
        if args.command == "capabilities":
            print(json.dumps(client.capabilities(), indent=2))
            return 0
        if args.command == "abort":
            client.abort(args.delivery_id)
            return 0
        if args.command == "status":
            status = client.get(args.delivery_id)
        else:
            delivery = _delivery_from_args(args, client.capabilities())
            status = send(
                client,
                args.procedure,
                delivery,
                idempotency_key=args.idempotency_key,
                poll_interval=args.poll_interval,
                stall_timeout=args.stall_timeout,
            )
    except (OcxError, ValueError, RuntimeError, TimeoutError, OSError) as error:
        print(f"error: {error}", file=sys.stderr)
        if isinstance(error, OcxError) and error.problem.get("violations"):
            for violation in error.problem["violations"][:20]:
                print(f"  {violation['pointer']}: {violation['message']}", file=sys.stderr)
        return 1

    print(json.dumps(status, indent=2, ensure_ascii=False) if args.json else summarize(status))
    return _exit_code(status) if status["status"] in FINAL_STATUSES else 0


def _delivery_from_args(args: argparse.Namespace, capabilities: dict[str, Any]) -> Delivery:
    options = part_options(capabilities, args.entries_per_part, args.max_part_bytes)
    if args.command == "send":
        data = json.loads(args.entries.read_text(encoding="utf-8"))
        entries = data["entries"] if isinstance(data, dict) else data
        return build_delivery(
            entries,
            load_attachments(entries, args.attachments_dir),
            system=args.system,
            instance=args.instance,
            contains_personal_data=not args.no_personal_data,
            **options,
        )

    manifest = json.loads((args.example_dir / "manifest.json").read_text(encoding="utf-8"))
    entries = []
    for part in sorted(args.example_dir.glob("entries-*.json"), key=lambda p: int(p.stem.split("-")[1])):
        entries.extend(json.loads(part.read_text(encoding="utf-8"))["entries"])
    attachments_dir = args.example_dir / "attachments"
    return build_delivery(
        entries,
        load_attachments(entries, attachments_dir if attachments_dir.is_dir() else None),
        system=manifest["sender"]["system"],
        instance=manifest["sender"]["instance"],
        contains_personal_data=manifest["containsPersonalData"],
        modules=manifest["modules"],
        **options,
    )


if __name__ == "__main__":
    sys.exit(main())
