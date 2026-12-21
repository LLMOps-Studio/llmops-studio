"""G8: plain notes on the agents, versions, gate runs and dataset versions
of a project."""

from .models import NoteCreate, NoteRecord, NoteTarget
from .service import NoteService

__all__ = ["NoteCreate", "NoteRecord", "NoteService", "NoteTarget"]
