#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 DEMOS plan GmbH
# SPDX-License-Identifier: Apache-2.0
"""Generates a large statement delivery for load tests, derived from examples/0.1/statements-with-sections.

Writes a delivery folder (manifest.json, entries-1.json, attachments/<id>/<file>) that
clients/python/ocx_client.py send-example can send; the client splits it into parts itself.

    python3 tools/generate_load.py --statements 10000 --sections 25000 --out /tmp/load-10k
"""

from __future__ import annotations

import argparse
import hashlib
import json
import random
import shutil
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

EXAMPLE = Path(__file__).resolve().parent.parent / "examples" / "0.1" / "statements-with-sections"

TAGS = [
    ("Lärmschutz", "Immissionen"),
    ("Luftschadstoffe", "Immissionen"),
    ("Artenschutz", "Natur und Landschaft"),
    ("Ausgleichsflächen", "Natur und Landschaft"),
    ("Verkehrsführung", None),
    ("Bauzeit", None),
    ("Entschädigung", "Eigentum"),
]

SENTENCES = [
    "Ich wende mich gegen die geplante Trasse, da sie unmittelbar an meinem Grundstück vorbeiführt.",
    "Außerdem fehlt eine Umleitung während der Bauzeit.",
    "Der Verband weist auf ein Brutvorkommen im Bereich Bau-km 2+300 hin.",
    "Die Lärmberechnung berücksichtigt den Schwerlastverkehr nicht ausreichend.",
    "Wir bitten um Prüfung einer Variante mit Tieflage.",
    "Die Ausgleichsflächen liegen zu weit vom Eingriffsort entfernt.",
    "Für die Zufahrt zu den landwirtschaftlichen Flächen ist eine Lösung erforderlich.",
]


def section_counts(statements: int, sections: int) -> list[int]:
    base, extra = divmod(sections, statements)
    return [base + (1 if i < extra else 0) for i in range(statements)]


def paragraph(rng: random.Random) -> str:
    return "<p>" + " ".join(rng.sample(SENTENCES, rng.randint(1, 3))) + "</p>"


def tag(rng: random.Random) -> dict:
    title, category = rng.choice(TAGS)
    return {"title": title, "category": category, "centralId": None}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--statements", type=int, default=10000)
    parser.add_argument("--sections", type=int, default=25000, help="total over all statements")
    parser.add_argument("--attachment-every", type=int, default=500, help="every n-th statement gets an original PDF, 0 = none")
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()

    if args.out.exists():
        parser.error(f"{args.out} exists")
    rng = random.Random(args.seed)
    run = uuid.UUID(int=rng.getrandbits(128), version=4).hex[:8]
    template = json.loads((EXAMPLE / "entries-1.json").read_text(encoding="utf-8"))["entries"][0]
    pdf = next((EXAMPLE / "attachments").glob("*/*.pdf"))
    start = datetime(2026, 10, 1, 8, 0, tzinfo=timezone(timedelta(hours=2)))

    def new_id() -> str:
        return str(uuid.UUID(int=rng.getrandbits(128), version=4))

    entries = []
    attachment_files = []
    for i, count in enumerate(section_counts(args.statements, args.sections)):
        sections = [
            {
                "senderId": new_id(),
                "number": str(n),
                "order": n,
                "text": paragraph(rng),
                "response": None,
                "tags": [tag(rng)] if rng.random() < 0.6 else [],
                "extensions": {},
            }
            for n in range(1, count + 1)
        ]
        attachments = []
        if args.attachment_every and i % args.attachment_every == 0:
            attachment_id = new_id()
            target = args.out / "attachments" / attachment_id
            target.mkdir(parents=True)
            shutil.copyfile(pdf, target / f"Stellungnahme-{i + 1}.pdf")
            attachment_files.append((attachment_id, target / f"Stellungnahme-{i + 1}.pdf"))
            attachments.append({"id": attachment_id, "role": "original"})
        entries.append({
            **template,
            "senderId": new_id(),
            "receiptNumber": f"LT-{run}-{i + 1:05d}",
            "submittedAt": (start + timedelta(minutes=7 * i)).isoformat(),
            "authoredAt": None,
            "text": "".join(s["text"] for s in sections) or paragraph(rng),
            "submitter": {**template["submitter"], "name": f"Testperson {i + 1}", "email": None},
            "planningReference": {"documentCategory": None, "document": None, "paragraph": None},
            "attachments": attachments,
            "sections": sections,
            "tags": [tag(rng)] if rng.random() < 0.3 else [],
        })

    args.out.mkdir(parents=True, exist_ok=True)
    manifest = json.loads((EXAMPLE / "manifest.json").read_text(encoding="utf-8"))
    manifest["sender"] = {"system": "OCX-Lasttest", "instance": run}
    manifest["counts"] = {"entries": len(entries), "parts": 1, "attachments": len(attachment_files)}
    manifest["attachments"] = [
        {
            "id": attachment_id,
            "filename": path.name,
            "mediaType": "application/pdf",
            "size": path.stat().st_size,
            "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
        }
        for attachment_id, path in attachment_files
    ]
    (args.out / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    (args.out / "entries-1.json").write_text(
        json.dumps({"ocxVersion": "0.1", "part": {"index": 1, "total": 1}, "entries": entries}, ensure_ascii=False),
        encoding="utf-8",
    )
    print(f"{args.out}: {len(entries)} statements, {sum(len(e['sections']) for e in entries)} sections, "
          f"{sum(len(e['attachments']) for e in entries)} attachments, run {run}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
