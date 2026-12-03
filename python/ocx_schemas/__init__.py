# SPDX-FileCopyrightText: 2026 DEMOS plan GmbH
# SPDX-License-Identifier: Apache-2.0
"""The OCX JSON Schemas (schemas/ of the OCX repository) for Python implementations. Data only, standard library only."""

import json
from importlib.resources import files
from typing import Any

__all__ = ["schemas"]


def schemas(version: str) -> dict[str, dict[str, Any]]:
    """Every schema of an OCX version (e.g. "0.1"), parsed, by its `$id`. LookupError for a version not shipped,
    ValueError naming the file for a schema without `$id` or with the `$id` of another."""
    shipped = {child.name: child for child in (files(__name__) / "schemas").iterdir() if child.is_dir()}
    if version not in shipped:
        raise LookupError(f"OCX {version!r} is not shipped, only {', '.join(sorted(shipped))}")

    found: dict[str, dict[str, Any]] = {}
    sources: dict[str, str] = {}
    pending = [(shipped[version], version)]
    while pending:
        directory, location = pending.pop()
        for child in directory.iterdir():
            path = f"{location}/{child.name}"
            if child.is_dir():
                pending.append((child, path))
            elif child.name.endswith(".schema.json"):
                schema = json.loads(child.read_text(encoding="utf-8"))
                if not (schema_id := schema.get("$id")):
                    raise ValueError(f"{path} has no $id")
                if schema_id in sources:
                    raise ValueError(f"{path} has the $id of {sources[schema_id]}: {schema_id}")
                sources[schema_id] = path
                found[schema_id] = schema
    return found
