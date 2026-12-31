"""Attrition → Pipedrive reactivation deals (services/attrition_pipedrive, 2026-10-22).

Layers:
  1. config  — routing exactly as the request PDF (KAM, Sales, To/CC); TEAM5 skipped
  2. plan    — the 29–63 create window and the 90–96 reassign window, edges included
  3. mail    — the notice text verbatim, escaped
  4. client  — fail-closed resolution, McLeod-code match verified on the record,
               the token never in an error
  5. runner  — act once, adopt an existing deal, mail retry without a second
               write, one customer's failure isolated and the run still raising,
               dry run writes nothing, stale feed refused
  6. wiring  — main.py registers both jobs, the DDL and the router
  7. live    — every statement PREPAREs (gold + hub), skipped offline
"""
from __future__ import annotations

import asyncio
import dataclasses
import os
import re
import types
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx
import pytest

from app.services.attrition_pipedrive import candidates, mail, pipedrive, runner
from app.services.attrition_pipedrive import config as cfg
from app.services.attrition_pipedrive.candidates import Candidate
from app.services.attrition_pipedrive.pipedrive import Deal, Placement

CST = ZoneInfo("America/Chicago")
NOW = datetime(2026, 10, 23, 4, 0, tzinfo=CST)
TODAY = NOW.date()
MAIN = Path(__file__).resolve().parents[1] / "app" / "main.py"

USERS = {e: i for i, e in enumerate(cfg.REQUIRED_USER_EMAILS, start=100)}
NAMES = {
    USERS[cfg.JULIO.email]: "Julio Rodriguez", USERS[cfg.RUBEN.email]: "Ruben Rodriguez",
    USERS[cfg.MIGUEL.email]: "Miguel Millan", USERS[cfg.EDUARDO.email]: "Eduardo Valenzuela",
    USERS[cfg.JENNIFER.email]: "Jennifer Alanis", USERS[cfg.SERGIO.email]: "Sergio",
    USERS[cfg.JAIME.email]: "JAMES",  # Jaime Anaya's display name in Pipedrive
    999: "Daniela Nava",
}
PLACEMENT = Placement(
    pipeline_id=5, stage_id=24, users=USERS, user_names=NAMES,
    deal_reactivation_key="react", deal_reactivation_option=152,
    deal_mcleod_key="dmc", org_mcleod_key="omc",
)


def _cand(team="TEAM1", customer="WESTROCK CORONA", days=29, ids=("WESTROCA",)) -> Candidate:
    return Candidate(team=team, customer=customer, last_load_date=TODAY - timedelta(days=days),
                     days_since=days, mcleod_ids=ids)


# ---------------------------------------------------------------------------
# 1. config
# ---------------------------------------------------------------------------

def test_routing_is_the_request_pdf():
    r = cfg.ROUTING
    assert set(r) == {"TEAM1", "TEAM2", "TEAM3", "TEAM4", "TEAM-DFW"}  # no TEAM5
    assert [r[t].kam.name for t in ("TEAM1", "TEAM2", "TEAM3", "TEAM4", "TEAM-DFW")] == [
        "Julio Rodriguez", "Ruben Rodriguez", "Sergio Hidalgo", "Jaime Anaya", "Christian Mendoza"]
    assert [r[t].sales.name for t in ("TEAM1", "TEAM2", "TEAM3", "TEAM4", "TEAM-DFW")] == [
        "Miguel Millan", "Miguel Millan", "Eduardo Valenzuela", "Eduardo Valenzuela",
        "Jennifer Alanis"]
    u = "@unilinktransportation.com"
    assert r["TEAM1"].notify_to == (f"miguel{u}", f"jrodriguez{u}", f"janaya{u}")
    assert r["TEAM2"].notify_to == (f"miguel{u}", f"lrodriguez{u}", f"janaya{u}")
    assert r["TEAM3"].notify_to == (f"evalenzuela{u}", f"shidalgo{u}", f"janaya{u}")
    assert r["TEAM4"].notify_to == (f"evalenzuela{u}", f"janaya{u}")
    assert r["TEAM-DFW"].notify_to == (f"jennifer{u}", f"ctorres{u}", f"christian{u}")
    for t in r.values():
        assert t.notify_cc == (f"emendoza{u}", f"andy{u}")


def test_every_recipient_is_a_company_domain():
    from app.services.allowed_domains import partition_recipients

    for t in cfg.ROUTING.values():
        allowed, blocked = partition_recipients(list(t.notify_to) + list(t.notify_cc))
        assert not blocked and len(allowed) == len(t.notify_to) + 2
        assert len(set(allowed)) == len(allowed)  # nobody is listed twice


def test_christian_answers_for_dfw_without_a_pipedrive_login():
    """Owner 2026-12-31: no Pipedrive account for Christian, still responsible for DFW."""
    dfw = cfg.ROUTING["TEAM-DFW"]
    assert dfw.kam is cfg.CHRISTIAN and cfg.CHRISTIAN.email in dfw.notify_to
    assert dfw.owner is cfg.JENNIFER
    assert cfg.CHRISTIAN.email not in cfg.REQUIRED_USER_EMAILS
    for team in ("TEAM1", "TEAM2", "TEAM3", "TEAM4"):
        assert cfg.ROUTING[team].owner is cfg.ROUTING[team].kam


def test_people_who_left_are_nowhere_in_the_routing():
    everyone = {e for t in cfg.ROUTING.values()
                for e in (*t.notify_to, *t.notify_cc, t.kam.email, t.owner.email, t.sales.email)}
    for gone in ("mperezn@", "pvillarreal@", "iris@"):
        assert not any(e.startswith(gone) for e in everyone)


# ---------------------------------------------------------------------------
# 2. plan
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("days,expected", [
    (28, None), (29, "create"), (63, "create"), (64, None), (89, None),
    (90, "reassign"), (96, "reassign"), (97, None), (248, None),
])
def test_action_windows(days, expected):
    assert runner.action_for(days) == expected


def test_plan_skips_teams_without_routing_visibly():
    due, skipped = runner.plan([_cand(), _cand(team="TEAM5", customer="SEEK EQUIPMENT RENTALS", days=47),
                                _cand(customer="OLD", days=150)])
    assert [(c.customer, k) for c, k in due] == [("WESTROCK CORONA", "create")]
    assert skipped == [{"team": "TEAM5", "customer": "SEEK EQUIPMENT RENTALS", "days_since": 47,
                        "action": "create"}]


# ---------------------------------------------------------------------------
# 3. mail
# ---------------------------------------------------------------------------

def test_notice_text_is_verbatim():
    assert mail.subject_for("PCA ATLANTA SPECIALTY PLANT", "Miguel Millan") == (
        "PCA ATLANTA SPECIALTY PLANT has been reassigned to Miguel Millan")
    text = re.sub(r"<[^>]+>", "", mail.body_for(
        "PCA ATLANTA SPECIALTY PLANT", "Miguel Millan", "Ruben Rodriguez"))
    # Slide 5 of "Attrition Follow up_KAM's name" (Iris, 2026-11-12): "The company …" and the
    # KAM by name, after Erick noted the notice did not say who the KAM was.
    assert text == (
        "Team,"
        "The company PCA ATLANTA SPECIALTY PLANT has reached 90 days without any loads and has "
        "been reassigned to Miguel Millan."
        "Miguel Millan, please meet with Ruben Rodriguez, KAM of this account, to gather all "
        "relevant information before reaching out to the customer."
        "Thank you,"
    )
    assert "the KAM" not in text


def test_30_day_notice_text_is_the_request_pdf():
    assert mail.subject_30_days("PCA AKRON") == (
        "PCA AKRON | 30 days without loads \u2013 New PipeDrive deal created for account reactivation")
    text = re.sub(r"<[^>]+>", "", mail.body_30_days("PCA AKRON", "Ruben Rodriguez"))
    assert text == (
        "Team,"
        "The deal PCA AKRON has reached 30 days without any loads moved. A new deal has been "
        "created in PipeDrive to track the account reactivation process."
        "Ruben Rodriguez, please follow up with the customer and update the deal in PipeDrive "
        "with your progress."
        "Thank you,"
    )


def test_30_day_notice_escapes_names():
    body = mail.body_30_days("<script>x</script>", "A & B")
    assert "<script>" not in body and "A &amp; B" in body


def test_notice_escapes_names():
    assert "<script>" not in mail.body_for("<script>x</script>", "A & B", "K")
    assert "A &amp; B" in mail.body_for("x", "A & B", "K")
    body = mail.body_for("x", "S", "<i>O'Neil & Co</i>")
    assert "<i>" not in body and "&lt;i&gt;O&#x27;Neil &amp; Co&lt;/i&gt;" in body


# ---------------------------------------------------------------------------
# 4. client
# ---------------------------------------------------------------------------

def _pd_app(routes: dict[tuple[str, str], object], calls: list):
    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path.split("/api/", 1)[1]
        calls.append((request.method, path, dict(request.url.params), request.content))
        data = routes.get((request.method, path))
        if callable(data):
            data = data(request)
        if data is None:
            return httpx.Response(404, json={"success": False, "error": "not found"})
        return httpx.Response(200, json={"success": True, "data": data})
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


def _resolve_routes(stage="Re-OnHold"):
    return {
        ("GET", "v1/pipelines"): [{"id": 1, "name": "DEALS"}, {"id": 5, "name": "REACTIVATION"}],
        ("GET", "v1/stages"): [{"id": 24, "name": stage}, {"id": 25, "name": "Re-Lead"}],
        ("GET", "v1/users"): [{"id": i, "name": NAMES.get(i, ""), "email": e, "active_flag": True}
                              for e, i in USERS.items()],
        ("GET", "v1/dealFields"): [
            {"key": "react", "name": "Is Deal Reactivation?",
             "options": [{"id": 152, "label": "Reactivation"}, {"id": 153, "label": "New Deal"}]},
            {"key": "dmc", "name": "ID_McLeod"},
        ],
        ("GET", "v1/organizationFields"): [{"key": "omc", "name": "ID_McLeod"}],
    }


def test_resolve_by_name():
    calls: list = []
    client = pipedrive.PipedriveClient("acme", "SECRET-TOKEN", _pd_app(_resolve_routes(), calls))
    p = asyncio.run(client.resolve())
    assert (p.pipeline_id, p.stage_id, p.deal_reactivation_option) == (5, 24, 152)
    assert p.users == USERS and p.org_mcleod_key == "omc"


def test_resolve_fails_closed_on_a_renamed_stage():
    client = pipedrive.PipedriveClient("acme", "t", _pd_app(_resolve_routes(stage="On Hold"), []))
    with pytest.raises(pipedrive.PipedriveConfigError, match="Re-OnHold"):
        asyncio.run(client.resolve())


def test_resolve_reports_an_inactive_user_and_never_resolves_it():
    routes = _resolve_routes()
    routes[("GET", "v1/users")] = [u for u in routes[("GET", "v1/users")]
                                   if u["email"] != cfg.MIGUEL.email]
    client = pipedrive.PipedriveClient("acme", "t", _pd_app(routes, []))
    p = asyncio.run(client.resolve())
    assert p.missing_users == (cfg.MIGUEL.email,) and cfg.MIGUEL.email not in p.users


def test_resolve_treats_a_deactivated_login_as_missing():
    routes = _resolve_routes()
    routes[("GET", "v1/users")] = [{**u, "active_flag": u["email"] != cfg.JENNIFER.email}
                                   for u in routes[("GET", "v1/users")]]
    client = pipedrive.PipedriveClient("acme", "t", _pd_app(routes, []))
    assert asyncio.run(client.resolve()).missing_users == (cfg.JENNIFER.email,)


def test_resolve_fails_closed_when_no_routed_user_is_active():
    """An empty user list is a broken read, not five teams leaving on one day."""
    routes = _resolve_routes()
    routes[("GET", "v1/users")] = []
    client = pipedrive.PipedriveClient("acme", "t", _pd_app(routes, []))
    with pytest.raises(pipedrive.PipedriveConfigError, match="no routed"):
        asyncio.run(client.resolve())


def test_error_never_carries_the_token():
    client = pipedrive.PipedriveClient("acme", "SECRET-TOKEN", _pd_app({}, []))
    with pytest.raises(pipedrive.PipedriveError) as exc:
        asyncio.run(client.resolve())
    assert "SECRET-TOKEN" not in str(exc.value)


def test_find_org_verifies_the_mcleod_code_then_falls_back_to_exact_name():
    def search(req):
        if req.url.params["fields"] == "custom_fields":
            return {"items": [{"item": {"id": 7, "name": "Other"}}]}
        return {"items": [{"item": {"id": 9, "name": "Westrock Corona."}},
                          {"item": {"id": 3, "name": "WestRock Corona"}},
                          {"item": {"id": 4, "name": "WestRock Corona Mill"}}]}
    routes = {("GET", "v2/organizations/search"): search,
              # the search hit's McLeod field is a DIFFERENT code → not a match
              ("GET", "v2/organizations/7"): {"id": 7, "custom_fields": {"omc": "WESTROCX"}}}
    client = pipedrive.PipedriveClient("acme", "t", _pd_app(routes, []))
    m = asyncio.run(client.find_org(PLACEMENT, "WESTROCK CORONA", ("WESTROCA",)))
    assert (m.org_id, m.how) == (3, "name")


def test_find_org_by_mcleod_code():
    routes = {("GET", "v2/organizations/search"): {"items": [{"item": {"id": 5103}}]},
              ("GET", "v2/organizations/5103"): {"id": 5103, "custom_fields": {"omc": "westroca"}}}
    client = pipedrive.PipedriveClient("acme", "t", _pd_app(routes, []))
    m = asyncio.run(client.find_org(PLACEMENT, "anything", ("WESTROCA",)))
    assert (m.org_id, m.how, m.mcleod_on_org) == (5103, "mcleod", "westroca")


def test_create_deal_sends_pipeline_stage_owner_and_fields():
    import json

    calls: list = []
    routes = {("POST", "v2/deals"): {"id": 77, "title": "WESTROCK CORONA", "owner_id": 101,
                                     "org_id": 3, "pipeline_id": 5, "status": "open"}}
    client = pipedrive.PipedriveClient("acme", "t", _pd_app(routes, calls))
    deal = asyncio.run(client.create_deal(PLACEMENT, title="WESTROCK CORONA", org_id=3,
                                          owner_id=101, mcleod_id="WESTROCA"))
    body = json.loads(calls[0][3])
    assert deal.id == 77
    assert body == {"title": "WESTROCK CORONA", "org_id": 3, "owner_id": 101, "pipeline_id": 5,
                    "stage_id": 24, "custom_fields": {"react": 152, "dmc": "WESTROCA"}}


# ---------------------------------------------------------------------------
# 5. runner
# ---------------------------------------------------------------------------

class _Hub:
    """The two log tables, enough to honour every statement the runner sends."""

    def __init__(self):
        self.rows: dict[tuple, dict] = {}
        self.runs: list[dict] = []

    async def fetchval(self, sql, *a):
        if sql == runner.RUN_START_SQL:
            self.runs.append({"run_date": a[0], "mode": a[1], "status": "running"})
            return len(self.runs)
        if sql == runner.CLAIM_SQL:
            key = a[:4]
            row = self.rows.get(key)
            if row and row["status"] not in ("failed", "held"):
                return None
            self.rows[key] = {"team": a[0], "customer": a[1], "last_load_date": a[2],
                              "action": a[3], "status": "running", "deal_id": None,
                              "deal_title": None}
            return a[3]
        if sql == runner.NOTICE_DUE_SQL:
            rows = [r for r in self.rows.values() if (r["team"], r.get("deal_id")) == a]
            return (any(r["action"] == "create" and r["status"] in ("created", "mail_failed") for r in rows)
                    and not any(r["action"] == "reassign" and r["status"] == "reassigned" for r in rows))
        raise AssertionError(sql)

    async def fetchrow(self, sql, *a):
        assert sql == runner.CLAIM_MAIL_SQL
        row = self.rows.get(a)
        if not row or row["status"] != "mail_failed":
            return None
        row["status"] = "running"
        return row

    async def fetch(self, sql, *a):
        assert sql == runner.EXISTING_SQL
        return [dict(r) for r in self.rows.values() if r["last_load_date"] >= a[0]]

    async def execute(self, sql, *a):
        if sql == runner.RUN_FINISH_SQL:
            self.runs[a[0] - 1].update(status=a[1], error=a[3])
            return
        if sql == runner.STUCK_SQL:
            row = self.rows[a[:4]]
            row.update(org_id=a[4] or row.get("org_id"), deal_id=a[5] or row.get("deal_id"),
                       error=a[6])
            return
        assert sql == runner.FINISH_SQL
        row = self.rows[a[:4]]
        row.update(status=a[4])
        if a[5] is not None:
            row["org_id"] = a[5]
        if a[6] is not None:
            row["deal_id"] = a[6]
        if a[7] is not None:
            row["deal_title"] = a[7]
        if a[9] is not None:
            row["owner_to"] = a[9]


class _Gold:
    def __init__(self, cands: list[Candidate], as_of: datetime | None = None):
        self.cands, self.as_of = cands, as_of  # None = fresh relative to the run's clock
        self.now = NOW

    async def fetchval(self, sql, *a):
        assert sql == candidates.FRESHNESS_SQL
        return self.as_of or self.now.replace(tzinfo=None) - timedelta(minutes=20)

    async def fetch(self, sql, *a):
        return [{"team": c.team, "customer": c.customer, "last_load_date": c.last_load_date,
                 "mcleod_ids": list(c.mcleod_ids)} for c in self.cands]


class _FakePd:
    def __init__(self, orgs=None, open_deals=None, fail_on=(), write_error=None):
        self.orgs = dict(orgs or {})              # customer → org id
        self.open_deals = dict(open_deals or {})  # org id → Deal
        self.deals: dict[int, Deal] = {d.id: d for d in self.open_deals.values()}
        self.writes: list[tuple] = []
        self.fail_on = set(fail_on)
        self.write_error = write_error  # {"deal"|"owner": PipedriveError} raised AFTER/BEFORE the write
        self.searches = 0
        self.placement = PLACEMENT
        self.matches: dict = {}  # customer → OrgMatch override (similar / ambiguous)
        self._next = 1000

    async def resolve(self):
        return self.placement

    async def aclose(self):
        pass

    async def find_org(self, p, customer, ids):
        if customer in self.fail_on:
            raise pipedrive.PipedriveError("boom", 500)
        self.searches += 1
        if customer in self.matches:
            return self.matches[customer]
        org = self.orgs.get(customer)
        return pipedrive.OrgMatch(org, "name" if org else "none")

    async def set_org_mcleod(self, p, org_id, code):
        self.writes.append(("mcleod", org_id, code))

    async def create_org(self, p, name, owner_id, mcleod_id):
        self._next += 1
        self.writes.append(("org", name, owner_id, mcleod_id))
        self.orgs[name] = self._next
        return self._next

    async def open_reactivation_deal(self, p, org_id):
        return self.open_deals.get(org_id)

    async def get_deal(self, deal_id):
        return self.deals.get(deal_id)

    async def create_deal(self, p, *, title, org_id, owner_id, mcleod_id):
        err = (self.write_error or {}).pop("deal", None)
        if err is not None and err.status and err.status < 500:
            raise err  # rejected: nothing written
        self._next += 1
        d = Deal(self._next, title, owner_id, org_id, 5, "open")
        self.writes.append(("deal", title, owner_id, org_id, mcleod_id))
        self.deals[d.id] = self.open_deals[org_id] = d
        if err is not None:
            raise err  # timeout / 5xx: written, but the caller cannot know
        return d

    async def set_owner(self, deal_id, owner_id):
        old = self.deals[deal_id]
        d = Deal(old.id, old.title, owner_id, old.org_id, 5, "open")
        self.writes.append(("owner", deal_id, owner_id))
        self.deals[deal_id] = self.open_deals[old.org_id] = d
        err = (self.write_error or {}).pop("owner", None)
        if err is not None:
            raise err
        return d


@pytest.fixture
def env(monkeypatch):
    sent: list[dict] = []
    state = types.SimpleNamespace(pd=_FakePd(), sent=sent, mail_ok=True)

    async def fake_send_mail(**kw):
        sent.append(kw)
        return {"sent": True} if state.mail_ok else {"sent": False, "reason": "token_failed"}

    monkeypatch.setattr(runner, "send_mail", fake_send_mail)
    monkeypatch.setattr(runner, "PipedriveClient", lambda *a, **k: state.pd)
    return state


def _app(hub, gold):
    return types.SimpleNamespace(state=types.SimpleNamespace(pool=hub, savings_pool=gold))


def _run(hub, gold, live=True, record=True, now=NOW):
    gold.now = now
    return asyncio.run(runner.run_daily(_app(hub, gold), live=live, record=record, now=now))


def test_create_makes_org_and_deal_owned_by_the_deal_owner_once(env):
    hub, gold = _Hub(), _Gold([_cand(team="TEAM-DFW", customer="AZTECA MILLING RACKS", ids=("AZTEMIRA",))])
    res = _run(hub, gold)
    assert [o.status for o in res.outcomes] == ["created"]
    owner = USERS[cfg.JENNIFER.email]
    assert env.pd.writes == [("org", "AZTECA MILLING RACKS", owner, "AZTEMIRA"),
                             ("deal", "AZTECA MILLING RACKS", owner, 1001, "AZTEMIRA")]
    again = _run(hub, gold)
    assert [o.status for o in again.outcomes] == ["done_before"] and len(env.pd.writes) == 2
    assert [r["status"] for r in hub.runs] == ["ok", "ok"]
    # The 30-day notice left exactly once, to the team's list, asking the person who holds the deal.
    (m,) = env.sent
    assert m["subject"].startswith("AZTECA MILLING RACKS | 30 days without loads")
    assert m["to"] == list(cfg.ROUTING["TEAM-DFW"].notify_to)
    assert m["cc"] == list(cfg.ROUTING["TEAM-DFW"].notify_cc)
    assert "Jennifer Alanis, please follow up" in m["html_body"]


def test_an_existing_open_reactivation_deal_is_adopted_not_duplicated(env):
    env.pd = _FakePd(orgs={"COPPEL SA DE CV": 5068},
                     open_deals={5068: Deal(9148, "Coppel SA de CV", 999, 5068, 5, "open")})
    res = _run(_Hub(), _Gold([_cand(team="TEAM2", customer="COPPEL SA DE CV", days=40)]))
    o = res.outcomes[0]
    assert (o.status, o.deal_id, o.owner) == ("adopted", 9148, "Daniela Nava") and env.pd.writes == []
    # Operator 2026-11-03: the text says "a new deal has been created" - false for a kept deal.
    assert env.sent == []


def test_reassign_moves_the_tracked_deal_to_sales_and_mails_the_team(env):
    hub = _Hub()
    c29 = _cand(team="TEAM2", customer="PCA ATLANTA SPECIALTY PLANT", days=29, ids=("PCAATLGA",))
    _run(hub, _Gold([c29]))
    deal_id = max(env.pd.deals)
    # same lapse (same last load), 61 days later
    res = _run(hub, _Gold([c29]), now=NOW + timedelta(days=61))
    assert res.outcomes[0].days_since == 90
    assert [o.status for o in res.outcomes] == ["reassigned"]
    assert env.pd.writes[-1] == ("owner", deal_id, USERS[cfg.MIGUEL.email])
    (first, m) = env.sent
    assert "30 days without loads" in first["subject"]
    assert m["subject"] == "PCA ATLANTA SPECIALTY PLANT has been reassigned to Miguel Millan"
    assert m["to"] == list(cfg.ROUTING["TEAM2"].notify_to)
    assert m["cc"] == list(cfg.ROUTING["TEAM2"].notify_cc)
    assert "please meet with <b>Ruben Rodriguez</b>, KAM of this account" in m["html_body"]


@pytest.mark.parametrize("team", sorted(cfg.ROUTING))
def test_every_team_notice_names_its_own_kam(env, team):
    res = _run(_Hub(), _Gold([_cand(team=team, customer="ACME FOODS", days=90)]))
    assert res.outcomes[0].status == "reassigned"
    route = cfg.ROUTING[team]
    body = env.sent[-1]["html_body"]
    assert f"please meet with <b>{route.kam.name}</b>, KAM of this account" in body
    assert route.kam.email in env.sent[-1]["to"]  # slide 4: the named KAM is on the To line


def test_a_retried_reassign_notice_still_names_the_kam(env):
    hub = _Hub()
    env.mail_ok = False
    gold = _Gold([_cand(team="TEAM3", customer="ACME FOODS", days=90)])
    with pytest.raises(runner.RunFailed) as exc:
        _run(hub, gold)
    assert [o.status for o in exc.value.result.outcomes] == ["mail_failed"]
    env.mail_ok = True
    res = _run(hub, gold)
    assert [o.status for o in res.outcomes] == ["reassigned"]
    assert len([w for w in env.pd.writes if w[0] == "owner"]) <= 1  # mail only, no 2nd move
    assert "please meet with <b>Sergio Hidalgo</b>, KAM of this account" in env.sent[-1]["html_body"]


def test_reassign_uses_a_hand_made_deal_and_keeps_its_title(env):
    env.pd = _FakePd(orgs={"PCA ATLANTA SPECIALTY PLANT": 5054},
                     open_deals={5054: Deal(9001, "PCA Atlanta Specialty", USERS[cfg.RUBEN.email],
                                            5054, 5, "open")})
    res = _run(_Hub(), _Gold([_cand(team="TEAM2", customer="PCA ATLANTA SPECIALTY PLANT", days=90)]))
    assert res.outcomes[0].status == "reassigned"
    assert env.pd.writes == [("owner", 9001, USERS[cfg.MIGUEL.email])]
    assert env.sent[0]["subject"] == "PCA Atlanta Specialty has been reassigned to Miguel Millan"


def test_a_deal_already_owned_by_sales_is_not_touched_or_mailed(env):
    env.pd = _FakePd(orgs={"X": 1}, open_deals={1: Deal(5, "X", USERS[cfg.EDUARDO.email], 1, 5, "open")})
    res = _run(_Hub(), _Gold([_cand(team="TEAM3", customer="X", days=91)]))
    assert res.outcomes[0].status == "already_sales" and env.pd.writes == [] and env.sent == []


def test_no_deal_at_90_days_creates_one_owned_by_sales(env):
    res = _run(_Hub(), _Gold([_cand(team="TEAM4", customer="NEW CO", days=92, ids=())]))
    assert res.outcomes[0].status == "reassigned"
    sales = USERS[cfg.EDUARDO.email]
    assert env.pd.writes == [("org", "NEW CO", sales, None), ("deal", "NEW CO", sales, 1001, None)]
    assert len(env.sent) == 1


def _dfw_90_days_after_our_create(env, hub):
    c29 = _cand(team="TEAM-DFW", customer="AZTECA MILLING RACKS", days=29)
    _run(hub, _Gold([c29]))
    env.sent.clear()
    env.pd.writes.clear()
    return _Gold([c29]), NOW + timedelta(days=61)


def test_dfw_90_day_notice_is_sent_although_sales_already_holds_the_deal(env):
    """Jennifer holds a DFW deal from day 29, so at day 90 there is no owner to change.
    The team must still hear about it: once, and without a Pipedrive write."""
    hub = _Hub()
    gold, later = _dfw_90_days_after_our_create(env, hub)
    preview = _run(hub, gold, live=False, record=False, now=later)
    assert [o.status for o in preview.outcomes] == ["would_reassign"] and env.sent == []
    res = _run(hub, gold, now=later)
    assert [o.status for o in res.outcomes] == ["reassigned"] and env.pd.writes == []
    (m,) = env.sent
    assert m["subject"] == "AZTECA MILLING RACKS has been reassigned to Jennifer Alanis"
    assert m["to"] == list(cfg.ROUTING["TEAM-DFW"].notify_to)
    assert "please meet with <b>Christian Mendoza</b>, KAM of this account" in m["html_body"]
    again = _run(hub, gold, now=later)
    assert [o.status for o in again.outcomes] == ["done_before"] and len(env.sent) == 1


def test_dfw_90_day_notice_that_fails_is_retried(env):
    hub = _Hub()
    gold, later = _dfw_90_days_after_our_create(env, hub)
    env.mail_ok = False
    with pytest.raises(runner.RunFailed):
        _run(hub, gold, now=later)
    env.mail_ok = True
    res = _run(hub, gold, now=later)
    assert [o.status for o in res.outcomes] == ["reassigned"]
    assert env.pd.writes == [] and len(env.sent) == 2


def test_a_dfw_deal_sales_opened_by_hand_is_still_not_mailed(env):
    env.pd = _FakePd(orgs={"X": 1}, open_deals={1: Deal(5, "X", USERS[cfg.JENNIFER.email], 1, 5, "open")})
    res = _run(_Hub(), _Gold([_cand(team="TEAM-DFW", customer="X", days=91)]))
    assert res.outcomes[0].status == "already_sales" and env.pd.writes == [] and env.sent == []


def test_our_deal_moved_to_sales_by_hand_on_another_team_is_not_mailed(env):
    """Only a team whose Sales exec holds the deal from day 29 gets the notice-only path."""
    hub, gold = _Hub(), _Gold([_cand(team="TEAM1", customer="X", days=29)])
    _run(hub, gold)
    deal = max(env.pd.deals.values(), key=lambda d: d.id)
    moved = dataclasses.replace(deal, owner_id=USERS[cfg.MIGUEL.email])
    env.pd.deals[deal.id] = env.pd.open_deals[deal.org_id] = moved
    env.sent.clear()
    res = _run(hub, gold, now=NOW + timedelta(days=61))
    assert [o.status for o in res.outcomes] == ["already_sales"] and env.sent == []


def _dfw_lapse(days_after_now: int) -> _Gold:
    """A DFW customer whose last load is ``days_after_now`` days after NOW."""
    return _Gold([_cand(team="TEAM-DFW", customer="AZTECA MILLING RACKS", days=-days_after_now)])


def test_a_dfw_customer_that_lapses_again_before_the_notice_still_gets_it_once(env):
    """Shipped again before day 90, our deal stayed open: the new lapse ADOPTS it."""
    hub = _Hub()
    _dfw_90_days_after_our_create(env, hub)
    for shipped in (10, 200):  # two more lapses on the same open deal
        gold = _dfw_lapse(shipped)
        res = _run(hub, gold, now=NOW + timedelta(days=shipped + 29))
        assert [o.status for o in res.outcomes] == ["adopted"]
        res = _run(hub, gold, now=NOW + timedelta(days=shipped + 90))
        assert [o.status for o in res.outcomes] == [
            "reassigned" if shipped == 10 else "already_sales"]  # once per deal, as on every team
    assert len(env.sent) == 1 and env.pd.writes == []


def test_a_hand_made_dfw_deal_adopted_at_day_29_is_not_mailed_at_day_90(env):
    env.pd = _FakePd(orgs={"X": 1}, open_deals={1: Deal(5, "X", USERS[cfg.JENNIFER.email], 1, 5, "open")})
    hub, gold = _Hub(), _Gold([_cand(team="TEAM-DFW", customer="X", days=29)])
    assert _run(hub, gold).outcomes[0].status == "adopted"
    res = _run(hub, gold, now=NOW + timedelta(days=61))
    assert res.outcomes[0].status == "already_sales" and env.sent == []


def test_our_dfw_deal_replaced_by_a_hand_made_one_is_not_mailed(env):
    hub = _Hub()
    gold, later = _dfw_90_days_after_our_create(env, hub)
    ours = max(env.pd.deals.values(), key=lambda d: d.id)
    env.pd.deals[ours.id] = dataclasses.replace(ours, status="lost")
    env.pd.open_deals[ours.org_id] = env.pd.deals[5] = dataclasses.replace(ours, id=5)
    res = _run(hub, gold, now=later)
    assert (res.outcomes[0].status, res.outcomes[0].deal_id) == ("already_sales", 5)
    assert env.sent == []


def test_the_log_records_who_the_deal_was_given_to(env):
    hub = _Hub()
    _run(hub, _Gold([_cand(team="TEAM-DFW", customer="D"), _cand(team="TEAM4", customer="F")]))
    assert {k[1]: r["owner_to"] for k, r in hub.rows.items()} == {
        "D": USERS[cfg.JENNIFER.email], "F": USERS[cfg.JAIME.email]}


def test_a_mail_only_retry_does_not_rewrite_the_recorded_owner(env):
    env.mail_ok = False
    hub, gold = _Hub(), _Gold([_cand(team="TEAM4", customer="F")])
    with pytest.raises(runner.RunFailed):
        _run(hub, gold)
    (row,) = hub.rows.values()
    row["owner_to"] = 23420540  # created for the previous KAM
    env.mail_ok = True
    assert _run(hub, gold).outcomes[0].status == "created" and row["owner_to"] == 23420540


def test_the_blocked_alert_names_the_customer_and_its_last_day(env):
    _without(env, cfg.JENNIFER.email)
    with pytest.raises(runner.RunFailed) as exc:
        _run(_Hub(), _Gold([_cand(team="TEAM-DFW", customer="D", days=95),
                            _cand(team="TEAM-DFW", customer="E", days=29)]))
    text = str(exc.value)
    assert f"D (by {TODAY + timedelta(days=1)})" in text and f"E (by {TODAY + timedelta(days=34)})" in text
    assert "Other teams were not blocked" in text


def test_the_alert_does_not_claim_other_teams_when_all_are_blocked(env):
    _without(env, cfg.MIGUEL.email, cfg.EDUARDO.email, cfg.JENNIFER.email)
    with pytest.raises(runner.RunFailed) as exc:
        _run(_Hub(), _Gold([_cand()]))
    assert "Other teams" not in str(exc.value)


def test_the_preview_shows_a_pending_notice_even_for_a_blocked_team(env):
    env.mail_ok = False
    hub, gold = _Hub(), _Gold([_cand(team="TEAM-DFW", customer="D")])
    with pytest.raises(runner.RunFailed):
        _run(hub, gold)
    _without(env, cfg.JENNIFER.email)
    sent = len(env.sent)
    with pytest.raises(runner.RunFailed) as exc:
        _run(hub, gold, live=False, record=False)
    assert [o.status for o in exc.value.result.outcomes] == ["would_resend_notice"]
    assert len(env.sent) == sent


def _without(env, *emails):
    env.pd.placement = dataclasses.replace(
        PLACEMENT, users={e: i for e, i in USERS.items() if e not in emails},
        missing_users=tuple(emails))


def test_an_inactive_login_blocks_only_its_own_team(env):
    _without(env, cfg.JENNIFER.email)
    hub = _Hub()
    gold = _Gold([_cand(team="TEAM-DFW", customer="D"), _cand(team="TEAM2", customer="W", days=91)])
    with pytest.raises(runner.RunFailed, match="TEAM-DFW.*jennifer@") as exc:
        _run(hub, gold)
    assert {o.customer: o.status for o in exc.value.result.outcomes} == {"D": "blocked",
                                                                         "W": "reassigned"}
    assert "TEAM2" not in str(exc.value)
    assert hub.runs[-1]["status"] == "failed" and "jennifer@" in hub.runs[-1]["error"]
    assert all(k[1] != "D" for k in hub.rows)  # not claimed, so the next run takes it
    env.pd.placement = PLACEMENT
    res = _run(hub, gold)
    assert {o.customer: o.status for o in res.outcomes} == {"D": "created", "W": "done_before"}


def test_a_blocked_team_with_nothing_due_still_raises(env):
    _without(env, cfg.JENNIFER.email)
    with pytest.raises(runner.RunFailed, match="TEAM-DFW"):
        _run(_Hub(), _Gold([_cand(team="TEAM2", customer="W", days=91)]))
    assert len(env.sent) == 1  # TEAM2 was served


def test_a_shared_login_blocks_every_team_that_uses_it(env):
    _without(env, cfg.EDUARDO.email)
    with pytest.raises(runner.RunFailed) as exc:
        _run(_Hub(), _Gold([_cand(team=t, customer=t) for t in cfg.ROUTING]))
    assert {o.team for o in exc.value.result.outcomes if o.status == "blocked"} == {"TEAM3", "TEAM4"}


def test_a_blocked_team_still_gets_its_pending_notice(env):
    env.mail_ok = False
    hub, gold = _Hub(), _Gold([_cand(team="TEAM-DFW", customer="D")])
    with pytest.raises(runner.RunFailed):
        _run(hub, gold)
    env.mail_ok = True
    _without(env, cfg.JENNIFER.email)
    with pytest.raises(runner.RunFailed) as exc:
        _run(hub, gold)
    assert [o.status for o in exc.value.result.outcomes] == ["created"]


def test_a_failed_notice_is_retried_without_a_second_owner_change(env):
    env.pd = _FakePd(orgs={"X": 1}, open_deals={1: Deal(5, "X", USERS[cfg.JULIO.email], 1, 5, "open")})
    env.mail_ok = False
    hub, gold = _Hub(), _Gold([_cand(team="TEAM1", customer="X", days=90)])
    with pytest.raises(runner.RunFailed):
        _run(hub, gold)
    assert hub.runs[-1]["status"] == "failed" and len(env.pd.writes) == 1
    env.mail_ok = True
    res = _run(hub, gold)
    assert [o.status for o in res.outcomes] == ["reassigned"]
    assert len(env.pd.writes) == 1 and len(env.sent) == 2


def test_a_failed_30_day_notice_keeps_the_deal_and_retries_the_mail_only(env):
    env.mail_ok = False
    hub, gold = _Hub(), _Gold([_cand(team="TEAM3", customer="X", days=29, ids=())])
    with pytest.raises(runner.RunFailed) as exc:
        _run(hub, gold)
    assert [o.status for o in exc.value.result.outcomes] == ["mail_failed"]
    deals = [w for w in env.pd.writes if w[0] == "deal"]
    assert len(deals) == 1 and hub.runs[-1]["status"] == "failed"
    env.mail_ok = True
    res = _run(hub, gold)
    assert [o.status for o in res.outcomes] == ["created"]
    # No second deal, the second attempt carries the 30-day text and the KAM's name.
    assert [w for w in env.pd.writes if w[0] == "deal"] == deals and len(env.sent) == 2
    assert "30 days without loads" in env.sent[1]["subject"]
    assert "Sergio Hidalgo, please follow up" in env.sent[1]["html_body"]
    again = _run(hub, gold)
    assert [o.status for o in again.outcomes] == ["done_before"] and len(env.sent) == 2


def test_deals_logged_before_the_30_day_notice_are_not_mailed(env):
    """No flood: a row already `created` by an earlier release stays done."""
    c = _cand(team="TEAM1", customer="OLD", days=40)
    hub = _Hub()
    hub.rows[(c.team, c.customer, c.last_load_date, "create")] = {
        "team": c.team, "customer": c.customer, "last_load_date": c.last_load_date,
        "action": "create", "status": "created", "deal_id": 7, "deal_title": "OLD"}
    res = _run(hub, _Gold([c]))
    assert [o.status for o in res.outcomes] == ["done_before"] and env.sent == []


def test_one_customer_failing_does_not_stop_the_next_and_the_run_raises(env):
    env.pd = _FakePd(fail_on={"BAD"})
    hub = _Hub()
    with pytest.raises(runner.RunFailed) as exc:
        _run(hub, _Gold([_cand(customer="BAD"), _cand(customer="GOOD")]))
    statuses = {o.customer: o.status for o in exc.value.result.outcomes}
    assert statuses == {"BAD": "failed", "GOOD": "created"}
    # nothing was written for BAD → the next run retakes it
    env.pd.fail_on.clear()
    res = _run(hub, _Gold([_cand(customer="BAD"), _cand(customer="GOOD")]))
    assert {o.customer: o.status for o in res.outcomes} == {"BAD": "created", "GOOD": "done_before"}


def test_a_stuck_claim_is_reported_and_never_retaken(env):
    hub = _Hub()
    c = _cand()
    hub.rows[(c.team, c.customer, c.last_load_date, "create")] = {
        "team": c.team, "customer": c.customer, "last_load_date": c.last_load_date,
        "action": "create", "status": "running", "deal_id": None}
    with pytest.raises(runner.RunFailed, match="stuck"):
        _run(hub, _Gold([c]))
    assert env.pd.writes == []


def test_dry_run_writes_nothing(env):
    hub = _Hub()
    res = _run(hub, _Gold([_cand(), _cand(team="TEAM3", customer="Y", days=90)]), live=False,
               record=False)
    assert [o.status for o in res.outcomes] == ["would_create", "would_reassign"]
    assert env.pd.writes == [] and env.sent == [] and hub.rows == {} and hub.runs == []


def test_a_stale_feed_is_refused_before_pipedrive_is_touched(env):
    hub = _Hub()
    gold = _Gold([_cand()], as_of=NOW.replace(tzinfo=None) - timedelta(hours=7))
    with pytest.raises(candidates.StaleFeedError):
        _run(hub, gold)
    assert env.pd.writes == [] and hub.runs[-1]["status"] == "failed"


def test_nothing_due_never_calls_pipedrive(env, monkeypatch):
    monkeypatch.setattr(runner, "PipedriveClient", lambda *a, **k: pytest.fail("called"))
    res = _run(_Hub(), _Gold([_cand(days=10), _cand(customer="Z", days=150)]))
    assert res.outcomes == []


def test_claim_sql_retakes_only_failed_rows():
    assert "WHERE l.status IN ('failed', 'held')" in runner.CLAIM_SQL
    assert "'running'" not in runner.CLAIM_SQL.split("WHERE", 1)[1]  # a stuck row is never retaken
    assert "status = 'mail_failed'" in runner.CLAIM_MAIL_SQL
    assert "action = $4" in runner.CLAIM_MAIL_SQL  # create and reassign retry their own notice


# ---------------------------------------------------------------------------
# 6. wiring
# ---------------------------------------------------------------------------

def test_main_registers_jobs_ddl_and_router():
    src = MAIN.read_text()
    for job in ("daily_attrition_pipedrive", "daily_attrition_pipedrive_watch"):
        assert f'id="{job}"' in src and f'"{job}":' in src  # add_job + EXPECTED_JOBS
    assert 'CronTrigger(hour=4, minute=0, timezone="America/Chicago")' in src
    assert "attrition_pipedrive.runner import LOG_DDL" in src
    assert "app.include_router(attrition_pipedrive.router" in src


def test_scheduled_wrapper_reraises():
    src = MAIN.read_text()
    body = src.split("async def _scheduled_attrition_pipedrive():", 1)[1].split("\nasync def ", 1)[0]
    assert "\n        raise\n" in body


def test_routes_are_admin_only_and_unreachable_by_the_assistant():
    from app.main import app
    from app.services import ai_chat_tools

    paths = {r.path for r in app.routes}
    assert {"/api/custom/attrition-pipedrive/preview", "/api/custom/attrition-pipedrive/run",
            "/api/custom/attrition-pipedrive/log"} <= paths
    assert "attrition-pipedrive" not in ai_chat_tools.CATALOG_KEYS
    assert "attrition-pipedrive" not in ai_chat_tools.REPORT_ROUTE_PREFIX.values()


def test_live_flag_defaults_off():
    from app.config import Settings

    assert Settings.model_fields["ATTRITION_PIPEDRIVE_LIVE"].default is False


# ---------------------------------------------------------------------------
# 7. live
# ---------------------------------------------------------------------------

_GOLD = os.environ.get("SAVINGS_DATABASE_URL", "")
_HUB = os.environ.get("DATABASE_URL", "")


def _connect(url):
    import asyncpg

    return asyncpg.connect(re.sub(r"[?&]sslmode=\w+", "", url), ssl="require")


@pytest.mark.skipif(not _GOLD, reason="SAVINGS_DATABASE_URL not set — offline run")
def test_live_gold_statements_parse():
    """§81: PREPARE exactly what production runs."""
    async def run():
        conn = await _connect(_GOLD)
        try:
            await conn.prepare(candidates.FRESHNESS_SQL)
            sql, _ = candidates.candidates_sql()
            await conn.prepare(sql)
        finally:
            await conn.close()
    asyncio.run(run())


@pytest.mark.skipif(not _HUB, reason="DATABASE_URL not set — offline run")
def test_live_hub_statements_parse_inside_a_rolled_back_ddl():
    async def run():
        conn = await _connect(_HUB)
        tx = conn.transaction()
        await tx.start()
        try:
            await conn.execute(runner.LOG_DDL)
            for sql in (runner.CLAIM_SQL, runner.CLAIM_MAIL_SQL, runner.FINISH_SQL, runner.STUCK_SQL,
                        runner.EXISTING_SQL, runner.RUN_START_SQL, runner.RUN_FINISH_SQL,
                        runner.LOG_SQL, runner.RUNS_SQL, runner.TODAY_RUNS_SQL,
                        runner.NOTICE_DUE_SQL):
                await conn.prepare(sql)
        finally:
            await tx.rollback()
            await conn.close()
    asyncio.run(run())


# ---------------------------------------------------------------------------
# review fixes 2026-10-22
# ---------------------------------------------------------------------------

def test_an_owner_change_that_times_out_is_stuck_never_silently_already_sales(env):
    """The PATCH landed but the response timed out. Retaking it would find the deal with
    Sales, record 'already_sales' and NEVER mail — so it must stay stuck, ids recorded."""
    env.pd = _FakePd(orgs={"X": 1}, open_deals={1: Deal(5, "X", USERS[cfg.JULIO.email], 1, 5, "open")},
                     write_error={"owner": pipedrive.PipedriveError("PATCH /v2/deals/5: ReadTimeout")})
    hub, gold = _Hub(), _Gold([_cand(team="TEAM1", customer="X", days=90)])
    with pytest.raises(runner.RunFailed, match="stuck"):
        _run(hub, gold)
    (row,) = hub.rows.values()
    assert row["status"] == "running" and row["deal_id"] == 5 and env.sent == []
    with pytest.raises(runner.RunFailed, match="stuck"):
        _run(hub, gold)  # never retaken
    assert len(env.pd.writes) == 1


def test_a_rejected_deal_after_a_new_org_reuses_that_org_on_the_retake(env):
    env.pd = _FakePd(write_error={"deal": pipedrive.PipedriveError("POST /v2/deals: HTTP 400", 400)})
    hub, gold = _Hub(), _Gold([_cand(customer="NEWCO", ids=("NEWCOTX",))])
    with pytest.raises(runner.RunFailed):
        _run(hub, gold)
    (row,) = hub.rows.values()
    assert row["status"] == "failed" and row["org_id"] == 1001
    env.pd.orgs.clear()  # search index has not caught up
    res = _run(hub, gold)
    assert res.outcomes[0].status == "created"
    assert [w[0] for w in env.pd.writes] == ["org", "deal"]  # ONE org, ever


def test_a_customer_on_two_teams_is_acted_on_once_under_its_latest_team(env):
    old = _cand(team="TEAM1", customer="DUAL CO", days=40)
    new = _cand(team="TEAM3", customer="Dual Co", days=30)
    due, _ = runner.plan([old, new])
    assert [(c.team, k) for c, k in due] == [("TEAM3", "create")]
    # moved teams and still trading under the new one → not lapsed at all
    due, _ = runner.plan([old, _cand(team="TEAM2", customer="DUAL CO", days=3)])
    assert due == []


def test_a_database_error_on_one_customer_does_not_stop_the_rest(env):
    class _Flaky(_Hub):
        async def fetchval(self, sql, *a):
            if sql == runner.CLAIM_SQL and a[1] == "BAD":
                raise ConnectionError("hub dropped")
            return await super().fetchval(sql, *a)

    with pytest.raises(runner.RunFailed) as exc:
        _run(_Flaky(), _Gold([_cand(customer="BAD"), _cand(customer="GOOD")]))
    assert {o.customer: o.status for o in exc.value.result.outcomes} == {"BAD": "error",
                                                                         "GOOD": "created"}


def test_a_pipedrive_error_in_the_preview_is_isolated_per_customer(env):
    env.pd = _FakePd(fail_on={"BAD"})
    with pytest.raises(runner.RunFailed) as exc:
        _run(_Hub(), _Gold([_cand(customer="BAD"), _cand(customer="GOOD")]), live=False, record=False)
    assert {o.customer: o.status for o in exc.value.result.outcomes} == {"BAD": "error",
                                                                         "GOOD": "would_create"}


def test_the_token_travels_in_a_header_never_the_url():
    calls: list = []
    seen: list = []

    def handler(request):
        seen.append((str(request.url), request.headers.get("x-api-token")))
        return httpx.Response(200, json={"success": True, "data": []})

    client = pipedrive.PipedriveClient(
        "acme", "SECRET-TOKEN", httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    asyncio.run(client._request("GET", "v1", "pipelines"))
    assert seen == [("https://acme.pipedrive.com/api/v1/pipelines", "SECRET-TOKEN")]
    assert not calls


def test_a_429_is_retried_after_retry_after_then_succeeds(monkeypatch):
    waits: list = []

    async def no_sleep(sec):
        waits.append(sec)

    monkeypatch.setattr(pipedrive.asyncio, "sleep", no_sleep)
    hits = {"n": 0}

    def handler(request):
        hits["n"] += 1
        if hits["n"] <= 2:
            return httpx.Response(429, headers={"retry-after": "3"}, json={"success": False})
        return httpx.Response(200, json={"success": True, "data": {"items": []}})

    client = pipedrive.PipedriveClient("acme", "t", httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    assert asyncio.run(client.find_org(PLACEMENT, "X", ())).how == "none"
    assert waits == [3.0, 3.0] and hits["n"] == 3


def test_a_persistent_429_surfaces_as_a_failure_after_bounded_retries(monkeypatch):
    async def no_sleep(sec):
        pass

    monkeypatch.setattr(pipedrive.asyncio, "sleep", no_sleep)
    calls = {"n": 0}

    def handler(request):
        calls["n"] += 1
        return httpx.Response(429, json={"success": False})

    client = pipedrive.PipedriveClient("acme", "t", httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    with pytest.raises(pipedrive.PipedriveError) as exc:
        asyncio.run(client.find_org(PLACEMENT, "X", ()))
    assert exc.value.status == 429 and calls["n"] == pipedrive.RATE_LIMIT_RETRIES + 1


# ---------------------------------------------------------------------------
# similar organizations (operator rule 2026-10-22: attach to ONE similar, hold on several)
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("a,b,similar", [
    ("AZTECA MILLING RACKS", "Azteca Milling", True),
    ("PCA PEARL MS", "PCA PEARL", True),
    ("MAGNOLIA BRUSH MFRS. LTD", "Magnolia Brush Manufacturers", True),
    ("INDUSTRIAS METALICAS LOZANO, S.A. DE C.V", "Industrias Metalicas Lozano", True),
    ("PCA AKRON", "PCA ATLANTA SPECIALTY PLANT", False),   # one shared token = a brand
    ("PCA DALLAS FULL LINE", "PCA Dallas Corrugated", False),
    ("SEEK", "Seek Equipment Rentals", False),            # < 2 significant tokens
])
def test_similar_names(a, b, similar):
    assert pipedrive.is_similar(a, b) is similar


def _search_client(similar_items, mcleod_by_id):
    def search(req):
        if req.url.params["exact_match"] == "true":
            return {"items": []}
        return {"items": [{"item": {"id": i, "name": n}} for i, n in similar_items]}
    routes = {("GET", "v2/organizations/search"): search}
    for oid, code in mcleod_by_id.items():
        routes[("GET", f"v2/organizations/{oid}")] = {"id": oid, "custom_fields": {"omc": code}}
    return pipedrive.PipedriveClient("acme", "t", _pd_app(routes, []))


def test_find_org_one_similar():
    client = _search_client([(1278, "Azteca Milling"), (7, "Azteca Foods")], {1278: None})
    m = asyncio.run(client.find_org(PLACEMENT, "AZTECA MILLING RACKS", ("AZTECAT1",)))
    assert (m.org_id, m.how, m.candidates) == (1278, "similar", ((1278, "Azteca Milling"),))


def test_find_org_several_similar_is_ambiguous():
    client = _search_client([(5359, "PCA PEARL"), (3096, "PCA Pearl")], {})
    m = asyncio.run(client.find_org(PLACEMENT, "PCA PEARL MS", ()))
    assert (m.org_id, m.how) == (None, "ambiguous") and len(m.candidates) == 2


def test_one_similar_org_gets_the_deal_and_its_empty_mcleod_code(env):
    env.pd.matches["AZTECA MILLING RACKS"] = pipedrive.OrgMatch(
        1278, "similar", ((1278, "Azteca Milling"),), None)
    res = _run(_Hub(), _Gold([_cand(team="TEAM-DFW", customer="AZTECA MILLING RACKS",
                                    ids=("AZTECAT1",))]))
    owner = USERS[cfg.JENNIFER.email]
    assert res.outcomes[0].status == "created" and "Azteca Milling" in res.outcomes[0].note
    assert env.pd.writes == [("mcleod", 1278, "AZTECAT1"),
                             ("deal", "AZTECA MILLING RACKS", owner, 1278, "AZTECAT1")]


def test_a_similar_org_with_its_own_mcleod_code_is_not_overwritten(env):
    env.pd.matches["X CO"] = pipedrive.OrgMatch(9, "similar", ((9, "X Co Inc"),), "OTHERCOD")
    _run(_Hub(), _Gold([_cand(customer="X CO", ids=("XCOTX",))]))
    assert [w[0] for w in env.pd.writes] == ["deal"]


def test_several_similar_orgs_hold_write_nothing_notify_and_retry(env, monkeypatch):
    alerts: list = []

    async def fake_alert(subject, detail):
        alerts.append((subject, detail))
        return {"sent": True}

    monkeypatch.setattr(runner, "send_alert", fake_alert)
    env.pd.matches["PCA PEARL MS"] = pipedrive.OrgMatch(
        None, "ambiguous", ((3096, "PCA Pearl"), (5359, "PCA PEARL")))
    hub, gold = _Hub(), _Gold([_cand(team="TEAM2", customer="PCA PEARL MS", ids=("PCAPEAMS",))])
    res = _run(hub, gold)  # not a failure
    assert res.outcomes[0].status == "held" and env.pd.writes == []
    (subject, detail), = alerts
    assert "PCA PEARL MS" in detail and "PCAPEAMS" in detail and "(5359)" in detail
    # a human sets ID_McLeod on 5359 → the next run matches by code and creates the deal
    env.pd.matches["PCA PEARL MS"] = pipedrive.OrgMatch(5359, "mcleod", (), "PCAPEAMS")
    res = _run(hub, gold)
    assert res.outcomes[0].status == "created" and env.pd.writes[-1][3] == 5359


def test_dry_run_reports_a_hold_without_mailing(env, monkeypatch):
    monkeypatch.setattr(runner, "send_alert", lambda *a: pytest.fail("mailed"))
    env.pd.matches["PCA PEARL MS"] = pipedrive.OrgMatch(None, "ambiguous", ((1, "a"), (2, "b")))
    res = _run(_Hub(), _Gold([_cand(team="TEAM2", customer="PCA PEARL MS")]), live=False, record=False)
    assert res.outcomes[0].status == "would_hold"
