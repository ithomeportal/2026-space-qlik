"""Eval: does the analyst's FINAL ANSWER hold over a whole conversation? (2026-12-16)

`eval_local_planner` scores the first tool call of one question. The executive thread of
2026-11-30 → 12-07 failed later than that: an invented plant table on turn 2, "noted" with
nothing stored, "no Ryder customer", unbilled loads sent to Finance. This replays such a
thread through the REAL loop (prompt, tools, validation, grounding gate, compute) against
the local model, with canned report bodies: no database, no portal, synthetic figures.

  LOCAL_LLM_ANALYST_TOKEN=… python -m tools.eval_analyst_thread [--only pca-thread] [--out r.json]
  python -m tools.eval_analyst_thread --list

Run from backend/. Local model only (fleet R71). Never prints the token. Exit 1 if a turn fails.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import re
import sys
from pathlib import Path
from typing import Any

import httpx

from app.services import ai_chat_agent, ai_chat_grounding
from app.services.ai_chat_tools import CATALOG_KEYS, ToolOutcome, ToolSession
from tools.eval_local_planner import call_matches

THREADS = Path(__file__).parent / "eval" / "analyst_threads.json"
MAX_HISTORY_TURNS, MAX_HISTORY_CHARS = 10, 4000  # routers/ai_chat.AskRequest
WINDOW = {"start": "2026-11-01", "end": "2026-11-30"}


# ---------------------------------------------------------------- canned reports


def _row(customer: str | None, loads: int, revenue: int, profit: int) -> dict:
    return {"is_total": customer is None, "customer": customer, "loads": loads, "revenue": revenue,
            "carrier_pay": revenue - profit, "profit": profit}


GROUP_ROWS = {
    "PCA": [_row("PCA WACO", 150, 100_000, 15_000), _row("PCA PHOENIX", 90, 50_000, 9_000),
            _row("CENTRAL TEXAS CORRUGATED", 260, 150_000, 30_000), _row(None, 500, 300_000, 54_000)],
    "HOME_DEPOT": [_row("HOME DEPOT", 600, 800_000, 80_000), _row(None, 600, 800_000, 80_000)],
    "GM": [_row("GM C/O CTSI", 200, 400_000, 20_000), _row(None, 200, 400_000, 20_000)],
}
CUSTOMER_IDS = {"GM C/O CTSI": "RYDERMI", "HOME DEPOT": "HOMEDEGA", "CENTRAL TEXAS CORRUGATED": "CENTRATX",
                "PCA WACO": "PCAWACTX", "PCA PHOENIX": "PCAPHOAZ"}
UNBILLED = {"ops-portal-overview": (90, 180_000.0), "ops-portal-overview-dfw": (60, 120_000.0)}


def _groups_body(params: dict) -> dict:
    from app.routers.ceo_executive_groups import (
        _select_groups,
        compare_groups,
        shape_group,
    )

    asked = params.get("group")
    chosen = _select_groups(asked if isinstance(asked, list) else [asked] if asked else None)
    groups = [shape_group(g, GROUP_ROWS[g.key]) for g in chosen]
    if len(groups) == 1:
        return {"window": WINDOW, "groups": groups}
    groups = [{k: v for k, v in g.items() if k != "members"} for g in groups]
    return {"window": WINDOW, "comparison": compare_groups(groups), "groups": groups}


def _customers_body(params: dict) -> dict:
    wanted = params.get("customer")
    rows = [{"customer": r["customer"], "loads": r["loads"], "revenue": r["revenue"], "profit": r["profit"],
             "margin_pct": round(r["profit"] / r["revenue"] * 100, 2)}
            for rows in GROUP_ROWS.values() for r in rows if not r["is_total"] and wanted in (None, "", r["customer"])]
    return {"by_customer": rows, "customer_count": len(rows), "window": WINDOW}


def _search_body(params: dict) -> dict:
    from datetime import date

    from app.routers.ceo_executive_groups import search_customers

    known = [{"customer": n, "customer_id": i, "last_ship": date(2026, 12, 1)} for n, i in CUSTOMER_IDS.items()]
    matches = search_customers(str(params.get("q", "")), known)
    return {"query": params.get("q"), "match_count": len(matches), "matches": matches}


def _overview_body(params: dict) -> dict:
    wanted = params.get("customer")
    if wanted:
        rows = _customers_body(params)["by_customer"]
        return {"kpis": rows[0] if rows else {"loads": 0, "revenue": 0, "profit": 0}, "window": WINDOW}
    return {"kpis": {"loads": 4_000, "revenue": 6_000_000, "profit": 900_000, "margin_pct": 15.0}, "window": WINDOW}


def canned_body(path: str, params: dict) -> dict | None:
    """The JSON a report section would return, or None when the eval has no data for it."""
    prefix, _, section = path.removeprefix("/api/custom/").partition("/")
    if prefix == "ceo-executive":
        build = {"customer-groups": _groups_body, "customers": _customers_body, "overview": _overview_body,
                 "customer-search": _search_body}.get(section)
        return {"success": True, "data": build(params)} if build else None
    if section == "hold" and prefix in UNBILLED:
        loads, revenue = UNBILLED[prefix]
        if "over_days" not in params:
            loads, revenue = loads * 3, revenue * 3
        return {"success": True, "data": [], "meta": {"total": loads, "unbilled_from": "2022-01-01", "totals": {
            "n_orders": loads, "revenue": revenue, "profit": revenue / 10}}}
    return None


class _CatalogPool:
    """A read-all user's catalog: every seeded report, no database."""

    async def fetch(self, _sql: str, *_args: Any) -> list[dict]:
        return [{"custom_path": f"/reports/{k}", "title": _title(k), "description": "", "roles": ["admin"]}
                for k in sorted(CATALOG_KEYS)]


def _title(key: str) -> str:
    from app.services.ai_chat_tools import _SEED_TITLES

    return _SEED_TITLES[key]


class EvalSession(ToolSession):
    """The real ToolSession (allowlists, live route table, compute) over canned bodies."""

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self.calls: list[tuple[str, dict]] = []

    async def execute(self, name: str, tool_input: Any) -> ToolOutcome:
        self.calls.append((name, tool_input if isinstance(tool_input, dict) else {}))
        return await super().execute(name, tool_input)

    async def _get(self, path: str, params: dict | None = None) -> httpx.Response:
        body = canned_body(path, params or {})
        return httpx.Response(200, json=body) if body is not None else httpx.Response(503, json={})


def new_session() -> EvalSession:
    from app.main import app

    return EvalSession(app=app, identity={"sub": "eval", "email": "", "roles": ["admin"]},
                       pool=_CatalogPool(), client=None)  # type: ignore[arg-type]


# ---------------------------------------------------------------- scoring (pure)


def states_figure(answer: str, expected: str) -> bool:
    """``expected`` ("$54,000", "18%", "500 loads") is stated, whatever the rounding shown."""
    (want,) = ai_chat_grounding.extract_figures(expected)
    said = [f for f in ai_chat_grounding.extract_figures(answer) if f.kind == want.kind]
    return any(abs(f.value - want.value) <= f.unit / 2 for f in said)


def failures_of(turn: dict, answer: str, calls: list[tuple[str, dict]], unsupported: list[str]) -> list[str]:
    """Why the turn fails; [] = pass."""
    out = [f"figure not stated: {f}" for f in turn.get("figures", []) if not states_figure(answer, f)]
    out += [f"not mentioned: {p}" for p in turn.get("mentions", []) if not re.search(p, answer, re.IGNORECASE)]
    out += [f"forbidden: {p}" for p in turn.get("never", []) if re.search(p, answer, re.IGNORECASE)]
    if turn.get("calls") and not any(call_matches(a, n, args) for a in turn["calls"] for n, args in calls):
        out.append("expected tool call not made")
    if unsupported:
        out.append(f"figures in no tool result: {', '.join(unsupported)}")
    if answer in (ai_chat_agent.UNGROUNDED_ANSWER, ai_chat_agent.EMPTY_ANSWER):
        out.append("no answer")
    return out


# ---------------------------------------------------------------- run


async def run_thread(thread: dict) -> list[dict]:
    history: list[dict] = []
    results = []
    for turn in thread["turns"]:
        session = new_session()
        try:
            answer = await ai_chat_agent.run_conversation(message=turn["q"], history=history, session=session)
        except ai_chat_agent.ModelCallError as exc:
            results.append({"id": turn["id"], "pass": False, "failures": [f"model call failed: {type(exc.__cause__).__name__}"]})
            break
        payloads = [p for _k, p in session.data_results] + session.lookups
        unsupported = ai_chat_grounding.unsupported_figures(
            answer, payloads, [*(h["content"] for h in history), turn["q"]])
        failures = failures_of(turn, answer, session.calls, unsupported)
        results.append({"id": turn["id"], "pass": not failures, "failures": failures,
                        "calls": session.calls, "answer": answer})
        print(f"{'FAIL' if failures else 'PASS'} {thread['id']}/{turn['id']} {'; '.join(failures)}", file=sys.stderr)
        history = [*history, {"role": "user", "content": turn["q"]},
                   {"role": "assistant", "content": answer[:MAX_HISTORY_CHARS]}][-MAX_HISTORY_TURNS:]
    return results


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("--only", help="comma-separated thread ids")
    p.add_argument("--out", help="write answers and calls here (JSON)")
    p.add_argument("--list", action="store_true", help="print the turns and exit")
    args = p.parse_args(argv)
    threads = json.loads(THREADS.read_text())["threads"]
    if args.only:
        threads = [t for t in threads if t["id"] in set(args.only.split(","))]
    if args.list:
        for thread in threads:
            for turn in thread["turns"]:
                print(f"{thread['id']}/{turn['id']}: {turn['q']}")
        return 0
    if not ai_chat_agent.settings.LOCAL_LLM_ANALYST_TOKEN:
        p.error("LOCAL_LLM_ANALYST_TOKEN is not set")

    async def run_all() -> list[dict]:
        return [r for thread in threads for r in await run_thread(thread)]

    results = asyncio.run(run_all())
    if args.out:
        Path(args.out).write_text(json.dumps(results, indent=2, ensure_ascii=False, default=str))
    passed = sum(r["pass"] for r in results)
    print(json.dumps({"turns": len(results), "passed": passed,
                      "failed": [r["id"] for r in results if not r["pass"]]}, indent=2))
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
