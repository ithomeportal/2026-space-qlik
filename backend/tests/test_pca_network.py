"""PCA Network (request 2026-12-11) — port of the Manus "PCAplantmap" app.

Offline. Pinned here:
  * the snapshot is the Manus workbook data one-for-one: 98 records, 95 sites,
    the manager / region / type counts its metadata states, the 10 approximate
    points, plant 302 shared, ZIP leading zeros kept;
  * both sections are GET-only and behind the report gate (a request with no
    identity never reaches the data), and an unreadable snapshot is a 503;
  * the Excel download is served as a real xlsx attachment;
  * the 4-place mirror + the owner-chosen roles (CEO, admin, Sales, OPs Manager);
  * the AI assistant may read the facility list but never the binary workbook;
  * the frontend runs its ported Manus tests (node:test) — run here when node exists.
"""
from __future__ import annotations

import inspect
import json
import shutil
import subprocess
from collections import Counter
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.routers import pca_network as pn

ROOT = Path(__file__).resolve().parents[2]
FRONTEND = ROOT / "frontend"


@pytest.fixture(scope="module")
def snapshot():
    pn.load_snapshot.cache_clear()
    return pn.load_snapshot()


# ------------------------------------------------------------------ the data
def test_snapshot_keeps_every_workbook_record(snapshot):
    rows = snapshot["facilities"]
    assert len(rows) == 98
    assert len({r["id"] for r in rows}) == 98
    assert len({r["siteKey"] for r in rows}) == 95
    assert {r["sourceRow"] for r in rows} == set(range(2, 100))


def test_counts_match_the_metadata(snapshot):
    rows, meta = snapshot["facilities"], snapshot["metadata"]
    assert meta["totalRecords"] == len(rows) and meta["uniqueSites"] == 95
    assert dict(Counter(r["manager"] for r in rows)) == meta["managerCounts"]
    assert dict(Counter(r["region"] for r in rows)) == meta["regionCounts"]
    assert dict(Counter(r["type"] for r in rows)) == meta["typeCounts"]
    assert dict(Counter(r["geocodeStatus"] for r in rows)) == meta["geocodeCounts"]
    assert sum(1 for r in rows if not r["cims"]) == meta["missingCims"] == 2
    assert meta["managerCounts"] == {"HULSE": 35, "GALAT": 28, "MICHELSEN": 28, "KLOBUCAR": 7}


def test_regions_follow_the_state_definitions_and_texas_is_separate(snapshot):
    region_states = snapshot["metadata"]["regionStates"]
    assert region_states["Texas"] == ["TX"]
    for r in snapshot["facilities"]:
        assert r["state"] in region_states[r["region"]], r["id"]


def test_shared_plant_number_and_zip_zeros_survive(snapshot):
    rows = snapshot["facilities"]
    assert sum(1 for r in rows if r["plantNumber"] == "302") > 1
    assert all(isinstance(r["zip"], str) for r in rows)
    assert any(r["zip"].startswith("0") for r in rows)
    for r in rows:  # co-location links are symmetric and point at real records
        ids = {x["id"] for x in rows if x["siteKey"] == r["siteKey"] and x["id"] != r["id"]}
        assert set(r["coLocatedIds"]) == ids


def test_validator_rejects_incomplete_or_duplicate_records(snapshot):
    good = snapshot["facilities"][0]
    with pytest.raises(ValueError):
        pn.validate_facilities([])
    with pytest.raises(ValueError):
        pn.validate_facilities([{k: v for k, v in good.items() if k != "manager"}])
    with pytest.raises(ValueError):
        pn.validate_facilities([good, dict(good)])


# ------------------------------------------------------------------ the routes
def _client(allowed: bool = True) -> TestClient:
    from app.main import app

    if allowed:
        app.dependency_overrides[pn._ACCESS.dependency] = lambda: {"email": "t@unilinkportal.com"}
    return TestClient(app)


@pytest.fixture(autouse=True)
def _clear_overrides():
    yield
    from app.main import app

    app.dependency_overrides.pop(pn._ACCESS.dependency, None)


def test_routes_are_read_only_and_gated():
    from app.main import app

    routes = [r for r in app.routes if getattr(r, "path", "").startswith("/api/custom/pca-network")]
    assert {r.path for r in routes} == {
        "/api/custom/pca-network/facilities",
        "/api/custom/pca-network/summary",
        "/api/custom/pca-network/workbook",
    }
    assert all(r.methods == {"GET"} for r in routes)
    for r in routes:
        assert any(d.call is pn._ACCESS.dependency for d in r.dependant.dependencies), r.path
    src = inspect.getsource(pn)
    assert "_ACCESS = Depends(require_report_access(REPORT_KEY))" in src


@pytest.mark.parametrize("section", ["facilities", "summary", "workbook"])
def test_no_identity_never_reaches_the_data(section):
    res = _client(allowed=False).get(f"/api/custom/pca-network/{section}")
    assert res.status_code in (401, 403, 422)  # 422 = the Authorization header is required
    assert b"HULSE" not in res.content


def _as(roles: list[str]) -> dict[str, str]:
    return {"Authorization": "Bearer " + json.dumps({"sub": "t", "email": "t@unilinktransportation.com", "roles": roles})}


@pytest.fixture
def seeded_grants(monkeypatch):
    """The live gate, with the report's seeded TagRoles standing in for role_report_access."""
    from app.config import settings
    from app.routers import deps
    from app.services.seed import CUSTOM_REPORTS

    entry = next(r for r in CUSTOM_REPORTS if r["key"] == pn.REPORT_KEY)
    granted = frozenset(r.lower() for r in entry["roles"])

    async def allowed(_pool, key):
        return granted if key == pn.REPORT_KEY else frozenset()

    monkeypatch.setattr(deps, "get_allowed_roles_for_report", allowed)
    monkeypatch.setattr(deps, "get_pool", lambda _request: None)
    monkeypatch.setattr(settings, "PROXY_SHARED_SECRET", "")


@pytest.mark.parametrize("section", ["facilities", "summary", "workbook"])
def test_a_role_without_a_grant_is_403(seeded_grants, section):
    res = _client(allowed=False).get(f"/api/custom/pca-network/{section}", headers=_as(["Pricing"]))
    assert res.status_code == 403
    assert b"HULSE" not in res.content


@pytest.mark.parametrize("roles", [["Sales"], ["OPs Manager"], ["CEO"], ["admin"]])
def test_each_requested_audience_gets_in(seeded_grants, roles):
    """Andy / Iris / Miguel (Sales), Jaime (OPs Manager), Erick (CEO), every admin."""
    res = _client(allowed=False).get("/api/custom/pca-network/facilities", headers=_as(roles))
    assert res.status_code == 200, res.text


def test_facilities_envelope(snapshot):
    res = _client().get("/api/custom/pca-network/facilities")
    assert res.status_code == 200
    body = res.json()
    assert body["success"] is True
    assert len(body["data"]["facilities"]) == 98
    assert body["data"]["metadata"]["sourceFilename"].endswith(".xlsx")


def test_metadata_leads_the_envelope_for_the_truncating_ai(snapshot):
    """The AI assistant cuts a section at TOOL_RESULT_MAX_CHARS — the counts go first."""
    from app.services.ai_chat_tools import TOOL_RESULT_MAX_CHARS

    text = _client().get("/api/custom/pca-network/facilities").text
    assert text.index('"metadata"') < text.index('"facilities"')
    assert '"managerCounts"' in text[:TOOL_RESULT_MAX_CHARS]


def test_summary_is_the_metadata_alone_and_fits_the_ai_budget(snapshot):
    from app.services.ai_chat_tools import TOOL_RESULT_MAX_CHARS

    res = _client().get("/api/custom/pca-network/summary")
    assert res.status_code == 200
    assert res.json()["data"] == snapshot["metadata"]
    assert len(res.text) < TOOL_RESULT_MAX_CHARS


def test_unreadable_metadata_keeps_the_map_working(monkeypatch, tmp_path):
    """As in the original: a failed metadata fetch left the page usable (metadata null)."""
    bad = tmp_path / "metadata.json"
    bad.write_text("{not json")
    monkeypatch.setattr(pn, "METADATA_FILE", bad)
    pn.load_snapshot.cache_clear()
    try:
        res = _client().get("/api/custom/pca-network/facilities")
        assert res.status_code == 200
        assert res.json()["data"]["metadata"] is None and len(res.json()["data"]["facilities"]) == 98
        assert _client().get("/api/custom/pca-network/summary").status_code == 503
    finally:
        monkeypatch.undo()
        pn.load_snapshot.cache_clear()


def test_workbook_is_an_xlsx_attachment():
    res = _client().get("/api/custom/pca-network/workbook")
    assert res.status_code == 200
    assert res.headers["content-type"] == pn.XLSX_MEDIA_TYPE
    assert "PCA_Transportation_Network.xlsx" in res.headers["content-disposition"]
    assert res.content[:2] == b"PK"  # a zip container, i.e. a real xlsx


def test_unreadable_snapshot_is_503_not_empty(monkeypatch, tmp_path):
    bad = tmp_path / "facilities.json"
    bad.write_text(json.dumps([]))
    monkeypatch.setattr(pn, "FACILITIES_FILE", bad)
    pn.load_snapshot.cache_clear()
    try:
        res = _client().get("/api/custom/pca-network/facilities")
        assert res.status_code == 503
    finally:
        monkeypatch.undo()
        pn.load_snapshot.cache_clear()


def test_missing_workbook_is_503(monkeypatch, tmp_path):
    monkeypatch.setattr(pn, "WORKBOOK_FILE", tmp_path / "nope.xlsx")
    assert _client().get("/api/custom/pca-network/workbook").status_code == 503


# ------------------------------------------------------------------ the mirror
def test_four_place_mirror_and_roles():
    from app.services.seed import CUSTOM_REPORTS

    entry = next(r for r in CUSTOM_REPORTS if r["key"] == pn.REPORT_KEY)
    assert entry["title"] == "PCA Network"
    assert set(entry["roles"]) == {"CEO", "admin", "Sales", "OPs Manager"}
    icons = (FRONTEND / "components/ReportIcons.tsx").read_text()
    assert '"PCA Network":' in icons
    page = (FRONTEND / "app/reports/pca-network/page.tsx").read_text()
    assert 'reportKey="pca-network"' in page
    assert "FavoriteToggle" in (FRONTEND / "app/reports/pca-network/PcaNetworkApp.tsx").read_text()


def test_ai_assistant_reads_the_list_never_the_workbook():
    from app.services.ai_chat_tools import DENIED_SECTIONS, SECTION_ALLOWLIST

    assert "facilities" in SECTION_ALLOWLIST and "facilities" not in DENIED_SECTIONS
    assert "summary" in SECTION_ALLOWLIST
    assert "workbook" in DENIED_SECTIONS and "workbook" not in SECTION_ALLOWLIST


def test_frontend_never_ships_the_facility_data_publicly():
    """Only the public state outline may live in public/; addresses stay behind the gate."""
    public = FRONTEND / "public/pca-network"
    assert sorted(p.name for p in public.iterdir()) == ["us-states.json"]
    src = "\n".join(p.read_text() for p in (FRONTEND / "app/reports/pca-network").glob("*.tsx"))
    assert "/data/facilities.json" not in src
    assert "/api/proxy/custom/pca-network/facilities" in (FRONTEND / "lib/pca-network.ts").read_text()


def test_workbook_download_checks_the_response_before_saving():
    """A bare <a download> through the proxy would save a 401/503 body as a file."""
    src = (FRONTEND / "app/reports/pca-network/workbookDownload.ts").read_text()
    assert "event.preventDefault()" in src and "if (!res.ok)" in src and "toast.error" in src
    for name in ("PcaNetworkApp.tsx", "DataNotes.tsx"):
        page = (FRONTEND / "app/reports/pca-network" / name).read_text()
        assert page.count("href={WORKBOOK_URL}") == page.count("downloadWorkbook(e)") == 1, name


def test_scoped_css_leaks_no_global_keyframes_or_theme_vars():
    css = (FRONTEND / "app/reports/pca-network/pca-network.css").read_text()
    import re

    assert set(re.findall(r"@keyframes\s+([\w-]+)", css)) == {"pca-spin", "pca-drawer-in"}
    assert not re.search(r"^\s*--(background|foreground|primary|radius)\s*:", css, re.M)


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_frontend_ported_manus_tests_pass():
    res = subprocess.run(
        ["node", "scripts/run-node-tests.cjs"],
        cwd=FRONTEND, capture_output=True, text=True, timeout=180,
    )
    assert res.returncode == 0, res.stdout[-3000:] + res.stderr[-3000:]
