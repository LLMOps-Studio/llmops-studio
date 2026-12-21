"""Datasets and corpora of a project.

The service is in ``assets.service``: it needs the gate suites, and the
nodes import this package, so the package itself imports no service.
"""

from .checks import UploadRules
from .models import (
    ASSET_NAME,
    AppendRows,
    AssetDetail,
    AssetKind,
    AssetRecord,
    AssetRows,
    AssetVersionCreated,
    AssetVersionRecord,
    MediaType,
    OfficialMark,
    RowsVersion,
)
from .refs import AssetRefs
from .storage import UploadStorage

__all__ = [
    "ASSET_NAME",
    "AppendRows",
    "AssetDetail",
    "AssetKind",
    "AssetRecord",
    "AssetRefs",
    "AssetRows",
    "AssetVersionCreated",
    "AssetVersionRecord",
    "MediaType",
    "OfficialMark",
    "RowsVersion",
    "UploadRules",
    "UploadStorage",
]
