"""Line diff of two prompt texts."""

import difflib

from .models import DiffLine


class TextDiff:
    @staticmethod
    def lines(base: str, head: str) -> list[DiffLine]:
        """Kept, removed and added lines; ndiff hint lines ("?") are left out."""
        return [
            DiffLine(op=line[:1], text=line[2:])
            for line in difflib.ndiff(base.splitlines(), head.splitlines())
            if line[:1] in (" ", "-", "+")
        ]
