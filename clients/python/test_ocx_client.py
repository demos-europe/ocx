# SPDX-FileCopyrightText: 2026 DEMOS plan GmbH
# SPDX-License-Identifier: Apache-2.0
"""Tests for ocx_client.py against a minimal in-process receiver. Run: python3 -m unittest -v"""

from __future__ import annotations

import base64
import hashlib
import json
import threading
import unittest
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from unittest import mock

import ocx_client
from ocx_client import Attachment, OcxClient, OcxError, build_delivery, load_attachments, send

EXAMPLES = Path(__file__).resolve().parents[2] / "examples" / "0.1"
TOKEN = "test-token"


class FakeReceiver(BaseHTTPRequestHandler):
    """Just enough of the receiving side to exercise the client. State lives on the server."""

    def log_message(self, *args: Any) -> None:
        pass

    def do_GET(self) -> None:
        self._dispatch("GET")

    def do_POST(self) -> None:
        self._dispatch("POST")

    def do_PUT(self) -> None:
        self._dispatch("PUT")

    def do_DELETE(self) -> None:
        self._dispatch("DELETE")

    def _dispatch(self, method: str) -> None:
        state = self.server.state  # type: ignore[attr-defined]
        state["requests"].append((method, self.path))
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        state["auth"].append((self.headers.get("Authorization"), self.headers.get("OCX-Token")))
        token = self.headers.get("OCX-Token")
        if token is None:
            authorization = self.headers.get("Authorization") or ""
            token = authorization[7:] if authorization.startswith("Bearer ") else None
        if token != TOKEN:
            return self._send(401, {"type": "about:blank", "title": "Unauthorized", "status": 401})
        injected = state["inject"].pop((method, self.path.split("/")[-1]), None) or state["inject"].pop((method, self.path), None)
        if injected:
            status, headers = injected
            return self._send(status, {"type": "about:blank", "title": "injected", "status": status}, headers)

        parts = self.path.strip("/").split("/")[2:]  # drop ocx/v0
        if parts == ["capabilities"]:
            return self._send(200, {"ocxVersions": ["0.1"], "modules": [{"id": "tags", "versions": ["0.1"]}],
                                    "limits": state["limits"], "extensions": {}})
        if method == "POST" and parts[0] == "procedures":
            key = self.headers["Idempotency-Key"]
            if key in state["keys"]:
                known = state["deliveries"][state["keys"][key]]["manifest"]
                if any(known[k] != json.loads(body)[k] for k in ("counts", "attachments", "modules")):
                    return self._send(409, {"type": "about:blank", "title": "Conflict", "status": 409})
                return self._send(200, self._status(state["keys"][key]))
            delivery_id = str(uuid.uuid4())
            state["deliveries"][delivery_id] = {"manifest": json.loads(body), "parts": {}, "attachments": {}, "status": "open"}
            state["keys"][key] = delivery_id
            return self._send(201, self._status(delivery_id))
        delivery_id = parts[1]
        delivery = state["deliveries"][delivery_id]
        if method == "PUT":
            if not self._digest_ok(body):
                return self._send(422, {"type": "about:blank", "title": "digest", "status": 422})
            store = delivery["parts"] if parts[2] == "entries" else delivery["attachments"]
            name = int(parts[3]) if parts[2] == "entries" else parts[3]
            created = name not in store
            store[name] = body
            return self._send(201 if created else 200, self._status(delivery_id))
        if method == "POST":  # complete
            status = self._status(delivery_id)
            if status["missingParts"] or status["missingAttachments"]:
                return self._send(422, {"type": "about:blank", "title": "incomplete", "status": 422,
                                        "missingParts": status["missingParts"], "missingAttachments": status["missingAttachments"]})
            delivery["status"] = "processing" if state["processing_steps"] else "done"
            delivery["processed"] = 0
            return self._send(202, self._status(delivery_id))
        if method == "DELETE":
            delivery["status"] = "aborted"
            return self._send(204, None)
        if delivery["status"] == "processing" and not state["stalled"]:
            delivery["processed"] += 1
            if delivery["processed"] >= state["processing_steps"]:
                delivery["status"] = "done"
        headers = {"Retry-After": "1"} if delivery["status"] == "processing" else None
        return self._send(200, self._status(delivery_id), headers)

    def _digest_ok(self, body: bytes) -> bool:
        expected = "sha-256=:" + base64.b64encode(hashlib.sha256(body).digest()).decode() + ":"
        return self.headers.get("Content-Digest") == expected

    def _status(self, delivery_id: str) -> dict[str, Any]:
        delivery = self.server.state["deliveries"][delivery_id]  # type: ignore[attr-defined]
        manifest = delivery["manifest"]
        entries = [e for body in delivery["parts"].values() for e in json.loads(body)["entries"]]
        done = delivery["status"] == "done"
        total = manifest["counts"]["entries"]
        processed = total if done else delivery.get("processed", 0)
        return {
            "deliveryId": delivery_id,
            "procedureId": "p1",
            "status": delivery["status"],
            "failure": delivery.get("failure"),
            "missingParts": [i for i in range(1, manifest["counts"]["parts"] + 1) if i not in delivery["parts"]],
            "missingAttachments": [a["id"] for a in manifest["attachments"] if a["id"] not in delivery["attachments"]],
            "progress": None if "processed" not in delivery else {
                "processedEntries": processed, "totalEntries": total, "updatedAt": f"2026-11-23T10:00:{processed:02d}+01:00",
            },
            "counts": {"created": 0, "updated": len(entries) if done else 0, "skipped": 0, "failed": 0},
            "results": [
                {"senderId": e["senderId"], "outcome": "updated", "reason": None, "receiverId": None,
                 "receiptNumber": None, "detail": None, "warnings": []}
                for e in entries
            ] if done else [],
        }

    def _send(self, status: int, payload: Any, headers: dict[str, str] | None = None) -> None:
        raw = b"" if payload is None else json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/problem+json" if status >= 400 else "application/json")
        self.send_header("Content-Length", str(len(raw)))
        for name, value in (headers or {}).items():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(raw)


class OcxClientTest(unittest.TestCase):
    def setUp(self) -> None:
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), FakeReceiver)
        self.server.state = {  # type: ignore[attr-defined]
            "deliveries": {}, "keys": {}, "requests": [], "auth": [], "inject": {}, "processing_steps": 0, "stalled": False,
            "limits": {"maxEntriesPerDelivery": None, "maxEntriesPerPart": None, "maxPartBytes": None, "maxAttachmentBytes": None},
        }
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.client = OcxClient(f"http://127.0.0.1:{self.server.server_port}/ocx/v0", TOKEN, allow_http=True)
        self.client.max_retries = 3
        ocx_client._retry_delay = lambda attempt, retry_after: 0  # type: ignore[assignment]
        self.sleeps: list[float] = []
        patcher = mock.patch.object(ocx_client.time, "sleep", self.sleeps.append)
        patcher.start()
        self.addCleanup(patcher.stop)

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()

    @property
    def state(self) -> dict[str, Any]:
        return self.server.state  # type: ignore[attr-defined]

    def example(self, name: str, **options: Any) -> ocx_client.Delivery:
        directory = EXAMPLES / name
        manifest = json.loads((directory / "manifest.json").read_text())
        entries = json.loads((directory / "entries-1.json").read_text())["entries"]
        return build_delivery(entries, load_attachments(entries, directory / "attachments"),
                              system=manifest["sender"]["system"], modules=manifest["modules"], **options)

    def test_sends_an_example_to_done(self) -> None:
        delivery = self.example("statements-with-sections")

        status = send(self.client, "p1", delivery, poll_interval=0)

        self.assertEqual("done", status["status"])
        self.assertEqual(3, status["counts"]["updated"])
        stored = self.state["deliveries"][status["deliveryId"]]
        for attachment in delivery.attachments.values():
            self.assertEqual(attachment.path.read_bytes(), stored["attachments"][attachment.id])

    def test_waits_while_the_delivery_progresses_and_follows_retry_after(self) -> None:
        self.state["processing_steps"] = 3

        status = send(self.client, "p1", self.example("statements-with-sections"))

        self.assertEqual("done", status["status"])
        self.assertEqual({"processedEntries": 3, "totalEntries": 3}, {k: status["progress"][k] for k in ("processedEntries", "totalEntries")})
        self.assertIn(1.0, self.sleeps, "Retry-After of the receiver")

    def test_gives_up_only_when_the_delivery_stops_moving(self) -> None:
        self.state["processing_steps"] = 3
        self.state["stalled"] = True
        clock = iter(range(0, 10_000, 100))

        with mock.patch.object(ocx_client.time, "monotonic", lambda: float(next(clock))):
            with self.assertRaisesRegex(TimeoutError, "without progress for 600 s"):
                send(self.client, "p1", self.example("statements-with-sections"))

    def test_manifest_matches_the_example(self) -> None:
        delivery = self.example("statements-with-sections")
        expected = json.loads((EXAMPLES / "statements-with-sections" / "manifest.json").read_text())

        self.assertEqual(expected["counts"], delivery.manifest["counts"])
        self.assertEqual(expected["attachments"], delivery.manifest["attachments"])

    def test_resumes_with_the_same_key_and_uploads_only_what_is_missing(self) -> None:
        delivery = self.example("responses-roundtrip")
        status = self.client.open("p1", delivery.manifest, "resume-key")
        attachment = next(iter(delivery.attachments.values()))
        self.client.upload_attachment(status["deliveryId"], attachment)

        final = send(self.client, "p1", delivery, idempotency_key="resume-key", poll_interval=0)

        self.assertEqual(status["deliveryId"], final["deliveryId"])
        attachment_puts = [r for r in self.state["requests"] if r[0] == "PUT" and "/attachments/" in r[1]]
        self.assertEqual(1, len(attachment_puts))

    def test_splits_entries_into_parts(self) -> None:
        delivery = self.example("statements-with-sections", entries_per_part=2)

        self.assertEqual(2, delivery.manifest["counts"]["parts"])
        self.assertEqual("done", send(self.client, "p1", delivery, poll_interval=0)["status"])

    def test_part_size_follows_the_limits_of_the_receiver(self) -> None:
        self.state["limits"]["maxEntriesPerPart"] = 2
        options = ocx_client.part_options(self.client.capabilities())

        delivery = self.example("statements-with-sections", **options)

        self.assertEqual(2, delivery.manifest["counts"]["parts"])

    def test_refuses_a_delivery_beyond_the_limits_of_the_receiver(self) -> None:
        self.state["limits"]["maxEntriesPerDelivery"] = 2
        with self.assertRaisesRegex(RuntimeError, "several deliveries"):
            send(self.client, "p1", self.example("statements-with-sections"), poll_interval=0)

        self.state["limits"] = {**self.state["limits"], "maxEntriesPerDelivery": None, "maxAttachmentBytes": 1}
        with self.assertRaisesRegex(RuntimeError, "exceeds the 1 bytes"):
            send(self.client, "p1", self.example("statements-with-sections"), poll_interval=0)
        self.assertEqual({}, self.state["deliveries"], "nothing was opened")

    def test_same_key_for_another_delivery_is_explained(self) -> None:
        self.client.open("p1", self.example("responses-roundtrip").manifest, "used-key")

        with self.assertRaisesRegex(RuntimeError, "new key"):
            send(self.client, "p1", self.example("statements-with-sections"), idempotency_key="used-key", poll_interval=0)

    def test_summary_names_why_a_delivery_failed(self) -> None:
        status = send(self.client, "p1", self.example("responses-roundtrip"), poll_interval=0)
        status = {**status, "status": "failed", "failure": {"code": "stalled", "detail": None}}

        self.assertIn("failed as a whole: stalled", ocx_client.summarize(status))

    def test_rejects_identifiers_that_are_not_lower_case(self) -> None:
        entry = {"kind": "response", "senderId": str(uuid.uuid4()).upper(), "targetId": str(uuid.uuid4()), "response": "<p>x</p>", "extensions": {}}

        with self.assertRaisesRegex(ValueError, "lower case"):
            build_delivery([entry], system="test")

    def test_retries_on_too_many_requests(self) -> None:
        self.state["inject"][("GET", "capabilities")] = (429, {"Retry-After": "0"})

        self.assertEqual(["0.1"], self.client.capabilities()["ocxVersions"])

    def test_part_too_large_aborts_the_delivery(self) -> None:
        delivery = self.example("responses-roundtrip")
        self.state["inject"][("PUT", "1")] = (413, {})

        with self.assertRaisesRegex(RuntimeError, "too large"):
            send(self.client, "p1", delivery, poll_interval=0)
        self.assertEqual(["aborted"], [d["status"] for d in self.state["deliveries"].values()])

    def test_does_not_follow_redirects(self) -> None:
        self.state["inject"][("GET", "capabilities")] = (307, {"Location": "http://elsewhere.example/"})

        with self.assertRaises(OcxError) as raised:
            self.client.capabilities()
        self.assertEqual(307, raised.exception.status)

    def test_refuses_plain_http_unless_allowed(self) -> None:
        with self.assertRaises(ValueError):
            OcxClient("http://receiver.example/ocx/v0", TOKEN)

    def test_problem_details_are_exposed(self) -> None:
        client = OcxClient(self.client.base_url, "wrong", allow_http=True)

        with self.assertRaises(OcxError) as raised:
            client.capabilities()
        self.assertEqual(401, raised.exception.status)
        self.assertEqual("Unauthorized", raised.exception.problem["title"])

    def test_sends_bearer_token_by_default(self) -> None:
        self.client.capabilities()
        self.assertEqual([(f"Bearer {TOKEN}", None)], self.server.state["auth"])  # type: ignore[attr-defined]

    def test_sends_token_as_ocx_token_header(self) -> None:
        client = OcxClient(self.client.base_url, TOKEN, allow_http=True, token_header="ocx-token")

        client.capabilities()
        self.assertEqual([(None, TOKEN)], self.server.state["auth"])  # type: ignore[attr-defined]

    def test_basic_auth_for_an_intermediary_moves_the_token_to_ocx_token(self) -> None:
        client = OcxClient(self.client.base_url, TOKEN, allow_http=True, basic_auth="proxy:secret")

        client.capabilities()
        basic = "Basic " + base64.b64encode(b"proxy:secret").decode("ascii")
        self.assertEqual([(basic, TOKEN)], self.server.state["auth"])  # type: ignore[attr-defined]

    def test_refuses_unknown_token_header_and_malformed_basic_auth(self) -> None:
        with self.assertRaises(ValueError):
            OcxClient(self.client.base_url, TOKEN, allow_http=True, token_header="x-token")
        with self.assertRaises(ValueError):
            OcxClient(self.client.base_url, TOKEN, allow_http=True, basic_auth="no-colon")

    def test_rejects_duplicate_sender_ids_and_unreferenced_attachments(self) -> None:
        entry = {"kind": "response", "senderId": str(uuid.uuid4()), "targetId": str(uuid.uuid4()), "response": "<p>x</p>", "extensions": {}}
        with self.assertRaisesRegex(ValueError, "twice"):
            build_delivery([entry, entry], system="test")

        some_file = EXAMPLES / "responses-roundtrip" / "manifest.json"
        with self.assertRaisesRegex(ValueError, "not referenced"):
            build_delivery([entry], [Attachment(str(uuid.uuid4()), some_file)], system="test")

    def test_declares_the_tags_module_when_tags_are_used(self) -> None:
        entries = json.loads((EXAMPLES / "statements-with-sections" / "entries-1.json").read_text())["entries"]
        delivery = build_delivery(entries, load_attachments(entries, EXAMPLES / "statements-with-sections" / "attachments"), system="test")

        self.assertEqual([{"id": "tags", "version": "0.1", "required": True}], delivery.manifest["modules"])


if __name__ == "__main__":
    unittest.main()
