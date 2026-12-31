"""The staff sync decides who can sign in (is_active, enforced since 2026-12-31).

A broken or empty Time-Off read must not lock the whole company out.
"""
import pytest

from app.services import sync_users as su


class _Pool:
    def __init__(self, active: list[str], employees: list[str]):
        self.active, self.employees, self.sql = set(active), employees, []

    async def fetch(self, sql, *a):
        return [{"email": e, "name": e, "firstName": None, "lastName": None, "department": "Ops",
                 "jobTitle": "x", "companyName": "U"} for e in self.employees]

    async def fetchrow(self, sql, *a):
        if "INSERT INTO users" in sql:
            is_new = a[0] not in self.active
            self.active.add(a[0])
            return {"id": a[0], "is_new": is_new}
        if "COUNT(*)" in sql:
            self.sql.append(sql)
            return {"active": len(self.active), "leaving": len(self.active - set(a[0]))}
        return None

    async def execute(self, sql, *a):
        if "SET is_active = FALSE" in sql:
            self.sql.append(sql)
            gone = self.active - set(a[0])
            self.active -= gone
            return f"UPDATE {len(gone)}"
        return "OK"

    async def close(self):
        pass


async def _sync(monkeypatch, active, employees):
    hub, timeoff = _Pool(active, []), _Pool([], employees)
    pools = iter([hub, timeoff])

    async def create_pool(*_a, **_k):
        return next(pools)

    monkeypatch.setattr(su.asyncpg, "create_pool", create_pool)
    monkeypatch.setattr(su.settings, "DATABASE_URL", "x", raising=False)
    monkeypatch.setattr(su.settings, "TIMEOFF_DATABASE_URL", "y", raising=False)
    return hub, await su.sync_users()


STAFF = [f"p{i}@unilinktransportation.com" for i in range(100)]


@pytest.mark.asyncio
async def test_a_normal_leaver_is_deactivated(monkeypatch):
    hub, out = await _sync(monkeypatch, STAFF, STAFF[:-3])
    assert out["deactivated"] == 3 and len(hub.active) == 97 and "deactivation_skipped" not in out


@pytest.mark.asyncio
async def test_count_and_update_pick_the_people_missing_from_time_off(monkeypatch):
    """The fake pool recomputes the answer, so the SQL itself is pinned here."""
    hub, _ = await _sync(monkeypatch, STAFF, STAFF[:-3])
    assert len(hub.sql) == 2
    for sql in hub.sql:
        assert "email != ALL($1::text[])" in sql and "WHERE is_active = TRUE" in sql


@pytest.mark.asyncio
@pytest.mark.parametrize("employees", [[], STAFF[:10], STAFF[:74]])
async def test_an_empty_or_partial_list_deactivates_nobody(monkeypatch, employees):
    hub, out = await _sync(monkeypatch, STAFF, employees)
    assert len(hub.active) == 100 and out["deactivated"] == 0
    assert "deactivation_skipped" in out


@pytest.mark.asyncio
async def test_the_largest_real_clean_up_still_passes(monkeypatch):
    """2026-12-10: about 20 people closed in one day."""
    hub, out = await _sync(monkeypatch, STAFF, STAFF[:78])
    assert out["deactivated"] == 22 and len(hub.active) == 78
