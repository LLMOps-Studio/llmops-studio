"""Light checks of uploaded files before studio-core stores them (Faz S0).

Studio-core stores datasets, corpora and trace files. These checks refuse
content that none of them can be: archives, programs, pickles, and PDF
files with active content or with too much compressed data.
"""

from .audit import RejectedUploads
from .guard import UploadGuard
from .pdf import PdfInspector
from .reader import UploadReader
from .sniffer import ContentSniffer

__all__ = [
    "ContentSniffer",
    "PdfInspector",
    "RejectedUploads",
    "UploadGuard",
    "UploadReader",
]
