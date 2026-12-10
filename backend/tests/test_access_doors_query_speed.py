"""Access Log Doors: long ranges must load, and one person is one directory row.

2026-12-10: HR could not open 09-01 -> 12-10. The schedule lookup was evaluated
many times per punch and the query outlived the 42 s pool timeout.
"""

import re

from app.routers.hr_access_doors import _first_punch_cte

SQL = re.sub(r"\s+", " ", re.sub(r"--[^\n]*", "", _first_punch_cte("$1", "$2")))


def _cte(name: str) -> str:
    start = re.search(rf"\b{name} AS (MATERIALIZED )?\(", SQL)
    assert start, name
    depth, i = 1, start.end()
    while depth:
        depth += {"(": 1, ")": -1}.get(SQL[i], 0)
        i += 1
    return SQL[start.start():i]


class TestScheduleLookupRunsOncePerPerson:
    def test_lookup_exists_only_over_distinct_people(self):
        assert SQL.count("FROM public.late_arrival_schedule s ") == 1
        rule = _cte("person_rule")
        assert "FROM public.late_arrival_schedule s " in rule
        assert (
            "FROM (SELECT DISTINCT em, nm, jt, dep, ROW(k.nm, k.jt, k.dep)::text"
            " AS rule_key FROM punches k) p )"
        ) in rule

    def test_planner_cannot_inline_the_lookup_back_into_each_punch(self):
        for name in ("person_rule", "scheduled"):
            assert _cte(name).startswith(f"{name} AS MATERIALIZED (")

    def test_a_person_without_a_rule_or_title_is_kept(self):
        scheduled = _cte("scheduled")
        assert "LEFT JOIN person_rule pr" in scheduled
        assert "pr.em = p.em" in scheduled
        assert "pr.rule_key = (ROW(p.nm, p.jt, p.dep)::text)" in scheduled
        assert "ROW(k.nm, k.jt, k.dep)::text AS rule_key" in _cte("person_rule")


class TestOneDirectoryRowPerPerson:
    def test_punches_join_the_deduplicated_directory(self):
        assert SQL.count("public.timeoff_employee") == 1
        assert (
            "AND lower(btrim(m.scanner_name)) = lower(btrim(z.full_name)) "
            "JOIN directory e ON TRIM(COALESCE(m.email, z.email)) = e.email_key "
            "LEFT JOIN public.app_auth_users u"
        ) in _cte("punches")

    def test_live_record_wins_and_deleted_people_are_not_filtered(self):
        assert _cte("directory").endswith(
            "FROM public.timeoff_employee t WHERE COALESCE(t.email, '') <> '' "
            "ORDER BY TRIM(t.email), (NULLIF(TRIM(t.department), '') IS NULL), "
            "(t.is_deleted IS TRUE), (t.account_enabled IS TRUE) DESC, "
            "t.updated_at DESC NULLS LAST, t.id )"
        )
        assert "SELECT DISTINCT ON (TRIM(t.email)) TRIM(t.email) AS email_key" in SQL
