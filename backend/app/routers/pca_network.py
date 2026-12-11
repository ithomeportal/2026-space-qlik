"""Code-made report: PCA Network (request 2026-12-11, Manus "PCAplantmap" port).

The PCA plant / transportation-manager network: 98 facility records from the
uploaded workbook (PCAPlantlocationsandtransportationmanagersmap.xlsx), each
geocoded once by the Manus build (U.S. Census geocoder, ZIP fallback) and
assigned a region. A frozen SNAPSHOT — there is no live source. Updating it means
replacing the three files in ``app/data/pca_network/`` (they are the Manus
``client/public/data`` + ``downloads`` files, byte for byte).

The data is served from here, behind the report gate, rather than from the
frontend's ``public/`` folder: a public file would hand every facility address and
manager assignment to anyone holding the URL. The US-states outline the map draws
IS public geography and stays a static frontend file.

READ-ONLY. Sections: ``/facilities`` (records + metadata, one envelope — the page
filters and aggregates in the browser, exactly like the original) · ``/summary``
(metadata only, for the AI assistant) · ``/workbook`` (the six-sheet Excel download). Spec: docs/SPEC-PCA-NETWORK.md.
"""
from __future__ import annotations

import json
import logging
from functools import lru_cache
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse

from app.routers.deps import require_report_access

logger = logging.getLogger(__name__)

REPORT_KEY = "pca-network"
DATA_DIR = Path(__file__).resolve().parents[1] / "data" / "pca_network"
FACILITIES_FILE = DATA_DIR / "facilities.json"
METADATA_FILE = DATA_DIR / "metadata.json"
WORKBOOK_FILE = DATA_DIR / "PCA_Transportation_Network.xlsx"
WORKBOOK_NAME = "PCA_Transportation_Network.xlsx"
XLSX_MEDIA_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
# Fields the page reads on every record; a file missing one would render blanks.
REQUIRED_FIELDS = frozenset({
    "id", "sourceRow", "plantNumber", "cims", "name", "address", "zip", "city",
    "state", "type", "manager", "region", "latitude", "longitude",
    "geocodeStatus", "geocodeSource", "matchedAddress", "notes", "siteKey",
    "coLocatedIds",
})

router = APIRouter(tags=[REPORT_KEY], prefix=f"/custom/{REPORT_KEY}")
_ACCESS = Depends(require_report_access(REPORT_KEY))


def validate_facilities(data: Any) -> list[dict[str, Any]]:
    """The snapshot must be a non-empty list of complete records with unique ids."""
    if not isinstance(data, list) or not data:
        raise ValueError("facilities.json must be a non-empty list")
    ids: set[str] = set()
    for i, row in enumerate(data):
        if not isinstance(row, dict):
            raise ValueError(f"facility #{i} is not an object")
        missing = REQUIRED_FIELDS - row.keys()
        if missing:
            raise ValueError(f"facility #{i} lacks {sorted(missing)}")
        if row["id"] in ids:
            raise ValueError(f"duplicate facility id {row['id']!r}")
        ids.add(row["id"])
    return data


def load_metadata() -> dict[str, Any] | None:
    """Optional, as in the original (a failed metadata fetch left the map working)."""
    try:
        metadata = json.loads(METADATA_FILE.read_text("utf-8"))
    except (OSError, ValueError) as exc:
        logger.error("pca-network metadata unreadable: %s", exc)
        return None
    return metadata if isinstance(metadata, dict) else None


@lru_cache(maxsize=1)
def load_snapshot() -> dict[str, Any]:
    """Read + validate once per process; the files only change with a deploy.

    ``metadata`` goes FIRST: the AI assistant truncates a section at
    ``TOOL_RESULT_MAX_CHARS`` and the counts must survive the cut.
    """
    facilities = validate_facilities(json.loads(FACILITIES_FILE.read_text("utf-8")))
    return {"metadata": load_metadata(), "facilities": facilities}


@router.get("/facilities", dependencies=[_ACCESS])
async def facilities() -> dict[str, Any]:
    try:
        data = load_snapshot()
    except (OSError, ValueError) as exc:
        logger.error("pca-network snapshot unreadable: %s", exc)
        raise HTTPException(status_code=503, detail="PCA facility data unavailable") from exc
    return {"success": True, "data": data}


@router.get("/summary", dependencies=[_ACCESS])
async def summary() -> dict[str, Any]:
    """The workbook's counts (per manager / region / type / state, geocode quality,
    region→state definitions) without the 98 records — small enough for the AI
    assistant to read whole. The page itself never calls it."""
    try:
        data = load_snapshot()
    except (OSError, ValueError) as exc:
        logger.error("pca-network snapshot unreadable: %s", exc)
        raise HTTPException(status_code=503, detail="PCA facility data unavailable") from exc
    if data["metadata"] is None:
        raise HTTPException(status_code=503, detail="PCA facility summary unavailable")
    return {"success": True, "data": data["metadata"]}


@router.get("/workbook", dependencies=[_ACCESS])
async def workbook() -> FileResponse:
    if not WORKBOOK_FILE.is_file():
        logger.error("pca-network workbook missing at %s", WORKBOOK_FILE)
        raise HTTPException(status_code=503, detail="PCA workbook unavailable")
    return FileResponse(WORKBOOK_FILE, media_type=XLSX_MEDIA_TYPE, filename=WORKBOOK_NAME)
