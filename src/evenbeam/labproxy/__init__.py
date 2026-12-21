"""The lab calls of the UI, through the studio: the project role, the
provider of the model and the files of the project are checked before the
call reaches the lab. The labs stay standalone services; a lab call makes
no run record."""

from .models import LabReply
from .service import LabProxyService

__all__ = ["LabProxyService", "LabReply"]
