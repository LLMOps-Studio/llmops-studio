"""Writes the OpenAPI document of the API without starting a server.

studio-ui generates its typed client from this file:
``python -m llmops_studio.openapi openapi.json``.
"""

import json
import sys
from pathlib import Path
from typing import Any

from llmops_studio.server import StudioApp


class OpenApiExport:
    def document(self) -> dict[str, Any]:
        # Without the legacy routes: the new UI does not call them.
        return StudioApp().build().openapi()

    def write(self, path: Path) -> None:
        text = json.dumps(self.document(), indent=2, sort_keys=True)
        path.write_text(text + "\n", encoding="utf-8")


if __name__ == "__main__":
    OpenApiExport().write(Path(sys.argv[1] if len(sys.argv) > 1 else "openapi.json"))
