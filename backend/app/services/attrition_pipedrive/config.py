"""Who owns what, as data — verbatim from ``space Attrition - Follow up.pdf``.

People are identified to Pipedrive by their LOGIN E-MAIL (resolved to a user id
live, fail closed), never by a hardcoded id or a display name — "Sergio" is the
Pipedrive display name of Sergio Hidalgo.

TEAM5 has no KAM in the request: its customers are SKIPPED (logged), never
routed to a guess (operator decision 2026-10-22).
"""
from __future__ import annotations

from dataclasses import dataclass

# The Reactive tab's "5 to 9 Weeks" table is 29–63 days. A customer is acted on
# while it sits in that table, so a missed run is caught up the next day.
CREATE_MIN_DAYS = 29
CREATE_MAX_DAYS = 63
# 90 days → Sales. Only NEW crossings (90–96) are acted on: at go-live 18
# customers were already past 90 and the operator chose not to touch that
# backlog (2026-10-22). The 7-day span covers missed runs.
REASSIGN_MIN_DAYS = 90
REASSIGN_MAX_DAYS = 96
# The read window only has to reach the oldest last-load we act on.
READ_WINDOW_DAYS = REASSIGN_MAX_DAYS + 30

PIPELINE_NAME = "REACTIVATION"
STAGE_NAME = "Re-OnHold"
DEAL_FIELD_REACTIVATION = "Is Deal Reactivation?"
DEAL_FIELD_REACTIVATION_OPTION = "Reactivation"
FIELD_MCLEOD = "ID_McLeod"  # on both deals and organizations

# v4 is rewritten every 15 minutes. Older than this at 04:00 = a frozen feed,
# and every customer would drift toward 29/90 days on its own — refuse to act.
MAX_FEED_AGE_HOURS = 6

CC_ALWAYS: tuple[str, ...] = (
    "emendoza@unilinktransportation.com",
    "andy@unilinktransportation.com",
)


@dataclass(frozen=True)
class Person:
    name: str
    email: str


@dataclass(frozen=True)
class TeamRouting:
    team: str
    kam: Person
    sales: Person
    notify_to: tuple[str, ...]
    notify_cc: tuple[str, ...] = CC_ALWAYS
    # Who holds the deal in Pipedrive from day 29, when the KAM has no login there.
    deal_owner: Person | None = None

    @property
    def owner(self) -> Person:
        return self.deal_owner or self.kam

    @property
    def logins(self) -> frozenset[str]:
        """The Pipedrive logins this team cannot work without."""
        return frozenset({self.owner.email, self.sales.email})


JULIO = Person("Julio Rodriguez", "jrodriguez@unilinktransportation.com")
RUBEN = Person("Ruben Rodriguez", "lrodriguez@unilinktransportation.com")
SERGIO = Person("Sergio Hidalgo", "shidalgo@unilinktransportation.com")
CHRISTIAN = Person("Christian Mendoza", "christian@unilinktransportation.com")
MIGUEL = Person("Miguel Millan", "miguel@unilinktransportation.com")
EDUARDO = Person("Eduardo Valenzuela", "evalenzuela@unilinktransportation.com")
JENNIFER = Person("Jennifer Alanis", "jennifer@unilinktransportation.com")
JAIME = Person("Jaime Anaya", "janaya@unilinktransportation.com")  # "JAMES" in Pipedrive

ROUTING: dict[str, TeamRouting] = {
    r.team: r
    for r in (
        TeamRouting("TEAM1", JULIO, MIGUEL, (MIGUEL.email, JULIO.email, JAIME.email)),
        TeamRouting("TEAM2", RUBEN, MIGUEL, (MIGUEL.email, RUBEN.email, JAIME.email)),
        TeamRouting("TEAM3", SERGIO, EDUARDO, (EDUARDO.email, SERGIO.email, JAIME.email)),
        # Interim: Monica Perez left 2026-12-30; Jaime covers until a KAM is hired (owner, 2026-12-31).
        TeamRouting("TEAM4", JAIME, EDUARDO, (EDUARDO.email, JAIME.email)),
        TeamRouting(
            # Sales was Patricio Villarreal until 2026-12-28; Jennifer took over (owner, 2026-12-29).
            "TEAM-DFW", CHRISTIAN, JENNIFER,
            (JENNIFER.email, "ctorres@unilinktransportation.com", CHRISTIAN.email),
            # Christian answers for DFW but has no Pipedrive account, by choice (owner, 2026-12-31).
            deal_owner=JENNIFER,
        ),
    )
}

# Every login the job resolves. An inactive one blocks the teams that use it, not the run.
REQUIRED_USER_EMAILS: tuple[str, ...] = tuple(sorted(
    frozenset().union(*(r.logins for r in ROUTING.values()))
))
