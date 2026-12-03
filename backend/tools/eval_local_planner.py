"""Eval: can a model PLAN the AI chat's tool calls? (2026-12-01, owner request)

The owner asked whether the local GPU model (llm.unilinkportal.com) could give the
analysts "more intelligence". Numbers are computed by the portal either way (report
SQL + the `compute` tool); what a model must do is PLAN: pick the right report,
section and filters. This harness measures exactly that, offline, with no database:

- the model gets Space's real system prompt and tool schemas (no drift — imported);
- discovery calls (list_reports / list_report_sections) are answered from the live
  catalog and route table, as the CEO (read-all) would see them;
- the FIRST data call (get_report_section / compute / daily_brief /
  ceo_cockpit_summary) is scored against tools/eval/planner_golden.json.

Gate (docs/SPEC-AI-CHAT.md §11; owner 2026-12-01: analysts run on the local GPU only, no
Sonnet): a candidate model may serve as planner only at >= 90 % of the golden set. Any
OpenAI-compatible endpoint works (--base-url / --model), so several candidates compare 1:1.

  python -m tools.eval_local_planner --provider openai \
      --base-url "$LOCAL_LLM_BASE_URL/analyst" --model mistral-small-24b   # token: LOCAL_LLM_TOKEN
  python -m tools.eval_local_planner --provider anthropic --model claude-sonnet-5-5  # baseline
  python -m tools.eval_local_planner --list                                          # show the set

Run from backend/. Never prints tokens. Results JSON to --out (default stdout summary).
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import ssl
import sys
from pathlib import Path
from typing import Any

GOLDEN = Path(__file__).parent / "eval" / "planner_golden.json"
HOLDOUT = Path(__file__).parent / "eval" / "planner_holdout.json"
DISCOVERY = frozenset({"list_reports", "list_report_sections"})
MAX_STEPS = 4
WILDCARD = "*"


# ---------------------------------------------------------------- scoring (pure)


def _value_matches(expected: Any, actual: Any) -> bool:
    if expected == WILDCARD:
        return actual not in (None, "")
    if isinstance(expected, dict):
        return isinstance(actual, dict) and all(_value_matches(v, actual.get(k)) for k, v in expected.items())
    if isinstance(expected, str) and isinstance(actual, str):
        return expected.strip().lower() == actual.strip().lower()
    return expected == actual


def call_matches(accept: dict, tool: str, args: dict) -> bool:
    return accept["tool"] == tool and _value_matches(accept.get("args") or {}, args or {})


def score_item(item: dict, plan: dict | None) -> bool:
    if not plan:
        return False
    return any(call_matches(a, plan["tool"], plan.get("args") or {}) for a in item["accept"])


def summarize(results: list[dict]) -> dict:
    passed = sum(1 for r in results if r["pass"])
    return {"total": len(results), "passed": passed,
            "accuracy": round(passed / len(results), 3) if results else 0.0,
            "failed_ids": [r["id"] for r in results if not r["pass"]]}


# ---------------------------------------------------------------- discovery answers


def _discovery_answer(name: str, args: dict) -> str:
    from app.main import app
    from app.services import ai_chat_tools as t

    if name == "list_reports":
        # Same shape and cap as ToolSession._list_reports for a read-all user.
        rows = [{"key": k, "title": t._SEED_TITLES[k],
                 "description": t._first_line(next(r.get("description") for r in t.CUSTOM_REPORTS if r["key"] == k))}
                for k in sorted(t.CATALOG_KEYS)
                if not t._is_denied(k, t.REPORT_ROUTE_PREFIX.get(k, k))]
        return t._dump(rows, t.LIST_REPORTS_MAX_CHARS)
    try:
        rows = t.readable_sections(args.get("report_key"), catalog_keys=t.CATALOG_KEYS,
                                   get_paths=t.get_route_table(app))
    except t.ToolInputError as exc:
        return str(exc)
    return t._dump({"report": args.get("report_key"), "sections": rows})


# ---------------------------------------------------------------- providers


def _openai_tools() -> list[dict]:
    from app.services.ai_chat_tools import TOOL_DEFINITIONS

    return [{"type": "function", "function": {"name": d["name"], "description": d["description"],
                                              "parameters": d["input_schema"]}} for d in TOOL_DEFINITIONS]


async def _plan_openai(client: Any, model: str, system: str, question: str) -> dict | None:
    messages: list[dict] = [{"role": "system", "content": system}, {"role": "user", "content": question}]
    for _ in range(MAX_STEPS):
        resp = await client.post("/v1/chat/completions", json={
            "model": model, "messages": messages, "tools": _openai_tools(), "tool_choice": "auto",
            "temperature": 0.0, "max_tokens": 800})
        resp.raise_for_status()
        msg = resp.json()["choices"][0]["message"]
        calls = msg.get("tool_calls") or []
        if not calls:
            return None
        messages.append({"role": "assistant", "content": msg.get("content") or "", "tool_calls": calls})
        for call in calls:
            name = call["function"]["name"]
            try:
                args = json.loads(call["function"].get("arguments") or "{}")
            except json.JSONDecodeError:
                args = {}
            if name not in DISCOVERY:
                return {"tool": name, "args": args}
            messages.append({"role": "tool", "tool_call_id": call["id"], "content": _discovery_answer(name, args)})
    return None


async def _plan_anthropic(client: Any, model: str, system: str, question: str) -> dict | None:
    from app.services.ai_chat_tools import TOOL_DEFINITIONS

    messages: list[dict] = [{"role": "user", "content": question}]
    for _ in range(MAX_STEPS):
        resp = await client.messages.create(model=model, max_tokens=2000, system=system,
                                            messages=messages, tools=TOOL_DEFINITIONS)
        uses = [b for b in resp.content if getattr(b, "type", None) == "tool_use"]
        if not uses:
            return None
        messages.append({"role": "assistant", "content": resp.content})
        results = []
        for use in uses:
            if use.name not in DISCOVERY:
                return {"tool": use.name, "args": dict(use.input or {})}
            results.append({"type": "tool_result", "tool_use_id": use.id,
                            "content": _discovery_answer(use.name, dict(use.input or {}))})
        messages.append({"role": "user", "content": results})
    return None


def _openai_client(base_url: str, timeout: float) -> Any:
    import httpx

    token = os.environ.get("LOCAL_LLM_TOKEN", "")
    if not token:
        raise SystemExit("LOCAL_LLM_TOKEN is not set")
    verify: Any = True
    ca = os.environ.get("LOCAL_LLM_CA_PEM", "")
    if ca:
        verify = ssl.create_default_context(cadata=ca)
    return httpx.AsyncClient(base_url=base_url.rstrip("/"), timeout=timeout, verify=verify,
                             headers={"Authorization": f"Bearer {token}"})


async def run(args: argparse.Namespace) -> dict:
    from app.services.ai_chat_agent import _system_prompt

    items = json.loads(Path(args.golden).read_text())["items"]
    if args.only:
        items = [i for i in items if i["id"] in set(args.only.split(","))]
    system = _system_prompt()
    if args.provider == "openai":
        client = _openai_client(args.base_url, args.timeout)
        plan_fn = _plan_openai
    else:
        import anthropic

        client = anthropic.AsyncAnthropic(timeout=args.timeout)
        plan_fn = _plan_anthropic
    results = []
    for item in items:
        try:
            plan = await plan_fn(client, args.model, system, item["q"])
            error = None
        except Exception as exc:  # noqa: BLE001 - one failure is one failed item, not a crash
            plan, error = None, type(exc).__name__
        ok = score_item(item, plan)
        results.append({"id": item["id"], "pass": ok, "plan": plan, "error": error})
        print(f"{'PASS' if ok else 'FAIL'} {item['id']}: {json.dumps(plan, ensure_ascii=False)[:200]}"
              + (f" [{error}]" if error else ""), file=sys.stderr)
    return {"provider": args.provider, "model": args.model, "summary": summarize(results), "results": results}


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("--provider", choices=("openai", "anthropic"), default="openai")
    p.add_argument("--base-url", default=os.environ.get("LOCAL_LLM_BASE_URL", ""))
    p.add_argument("--model", default="mistral-small-24b")
    p.add_argument("--timeout", type=float, default=120.0)
    p.add_argument("--golden", default=str(GOLDEN),
                   help="item set (default the golden set; tools/eval/planner_holdout.json = hold-out)")
    p.add_argument("--only", help="comma-separated item ids")
    p.add_argument("--out", help="write the full results JSON here")
    p.add_argument("--list", action="store_true", help="print the golden set and exit")
    args = p.parse_args(argv)
    if args.list:
        for item in json.loads(Path(args.golden).read_text())["items"]:
            print(f"{item['id']}: {item['q']}")
        return 0
    if args.provider == "openai" and not args.base_url:
        p.error("--base-url (or LOCAL_LLM_BASE_URL) is required for --provider openai")
    report = asyncio.run(run(args))
    if args.out:
        Path(args.out).write_text(json.dumps(report, indent=2, ensure_ascii=False, default=str))
    print(json.dumps(report["summary"], indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
