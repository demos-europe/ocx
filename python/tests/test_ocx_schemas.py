# SPDX-FileCopyrightText: 2026 DEMOS plan GmbH
# SPDX-License-Identifier: Apache-2.0
"""Checks the built package against schemas/. Run from the repository root:
uv run --no-project --no-cache --with . python -m unittest discover -s python/tests"""

import json
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

import ocx_schemas

SCHEMAS = Path(__file__).resolve().parents[2] / "schemas"


class PackageTest(unittest.TestCase):
    def test_ships_every_schema(self) -> None:
        for directory in sorted(path for path in SCHEMAS.iterdir() if path.is_dir()):
            with self.subTest(version=directory.name):
                expected = (json.loads(path.read_text(encoding="utf-8")) for path in directory.rglob("*.schema.json"))
                self.assertEqual({schema["$id"]: schema for schema in expected}, ocx_schemas.schemas(directory.name))

    def test_refuses_a_version_not_shipped(self) -> None:
        for version in ("9.9", "0.1/modules", "0.1/", "..", ""):
            with self.subTest(version=version), self.assertRaisesRegex(LookupError, r"not shipped, only 0\.1$"):
                ocx_schemas.schemas(version)


class SchemaIdTest(unittest.TestCase):
    def ship(self, schemas: dict[str, dict[str, Any]]) -> None:
        """Let the package ship these schemas, by their path under schemas/, in place of its own."""
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        for path, schema in schemas.items():
            file = Path(directory.name, "schemas", path)
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_text(json.dumps(schema), encoding="utf-8")
        patcher = mock.patch.object(ocx_schemas, "files", return_value=Path(directory.name))
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_refuses_a_schema_without_an_id(self) -> None:
        self.ship({"0.1/modules/tags.schema.json": {"type": "object"}})
        with self.assertRaisesRegex(ValueError, r"^0\.1/modules/tags\.schema\.json has no \$id$"):
            ocx_schemas.schemas("0.1")

    def test_refuses_two_schemas_of_one_id(self) -> None:
        schema = {"$id": "https://example.org/a.schema.json"}
        self.ship({"0.1/a.schema.json": schema, "0.1/modules/b.schema.json": schema})
        with self.assertRaisesRegex(ValueError, r"has the \$id of 0\.1/.+: https://example\.org/a\.schema\.json$"):
            ocx_schemas.schemas("0.1")


if __name__ == "__main__":
    unittest.main()
