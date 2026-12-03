# SPDX-FileCopyrightText: 2026 DEMOS plan GmbH
# SPDX-License-Identifier: Apache-2.0
"""Checks that the built package ships every schema of schemas/. Run from the repository root:
uv run --no-project --no-cache --with . python -m unittest discover -s python/tests"""

import json
import unittest
from pathlib import Path

import ocx_schemas

SCHEMAS = Path(__file__).resolve().parents[2] / "schemas"


class PackageTest(unittest.TestCase):
    def test_ships_every_schema(self) -> None:
        for directory in sorted(path for path in SCHEMAS.iterdir() if path.is_dir()):
            with self.subTest(version=directory.name):
                expected = (json.loads(path.read_text(encoding="utf-8")) for path in directory.rglob("*.schema.json"))
                self.assertEqual({schema["$id"]: schema for schema in expected}, ocx_schemas.schemas(directory.name))

    def test_refuses_a_version_not_shipped(self) -> None:
        with self.assertRaises(FileNotFoundError):
            ocx_schemas.schemas("9.9")


if __name__ == "__main__":
    unittest.main()
