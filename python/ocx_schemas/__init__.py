# SPDX-FileCopyrightText: 2026 DEMOS plan GmbH
# SPDX-License-Identifier: Apache-2.0
"""The OCX JSON Schemas (schemas/ of the OCX repository) for Python implementations. Data only, standard library only."""

import json
from importlib.resources import files
from typing import Any

__all__ = ["schemas"]


def schemas(version: str) -> dict[str, dict[str, Any]]:
    """Every schema of an OCX version (e.g. "0.1"), parsed, by its `$id`. FileNotFoundError for a version not shipped."""
    found: dict[str, dict[str, Any]] = {}
    pending = [files(__name__) / "schemas" / version]
    while pending:
        for child in pending.pop().iterdir():
            if child.is_dir():
                pending.append(child)
            elif child.name.endswith(".schema.json"):
                schema = json.loads(child.read_text(encoding="utf-8"))
                found[schema["$id"]] = schema
    return found
