# SPDX-FileCopyrightText: 2026 DEMOS plan GmbH
# SPDX-License-Identifier: Apache-2.0
"""Refuses an editable install of ocx-schemas, which would import the package from python/, without schemas/."""

from typing import Any

from hatchling.builders.hooks.plugin.interface import BuildHookInterface


class RefuseEditable(BuildHookInterface):
    def initialize(self, version: str, build_data: dict[str, Any]) -> None:
        if version == "editable":
            raise RuntimeError(
                "ocx-schemas cannot be installed editable: the wheel copies schemas/ into the package, an editable "
                "install would import it from python/, where schemas/ is not. Install it without -e."
            )
