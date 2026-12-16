"""Customer groups — one customer brand that ships as many McLeod customers.

PCA (Packaging Corporation of America) is ~28 plants, each its own McLeod bill-to
customer named "PCA <PLANT>" ("PCA WACO", "PCA PHOENIX", ...). No parent / group
column exists in the datalake (checked 2026-12-01: v4, active_customers,
customer_team hold only id, name, team), so a group is a NAME PREFIX, exact names
and / or customer ids kept here.

🔄 Owner decision 2026-12-16 (reverses 2026-12-01): PCA INCLUDES Central Texas Corrugated
(CTC, CENTRATX) for everyone. The two are always shown as separate subtotals next to the
combined total, so nobody has to ask which one they are reading.

GM is ONE bill-to customer, "GM C/O CTSI", whose McLeod id is RYDERMI: General Motors
freight billed through Ryder. Asked for "Ryder" on 2026-12-06 the assistant said no such
customer existed, because only the name was visible. Names and ids verified on live v4
2026-12-16. (NEWELL BRANDS C/O RYDER, last load 2025-09, is not GM.)

Why the prefix includes the space: "PCA " never matches an unrelated customer
whose name merely starts with the letters PCA.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class CustomerGroup:
    key: str
    label: str
    name_prefix: str = ""
    extra_names: tuple[str, ...] = ()
    customer_ids: tuple[str, ...] = ()
    aliases: tuple[str, ...] = ()
    # Subtotal labels: (customers matching the prefix, all the others). Empty = no subtotals.
    segments: tuple[str, ...] = ()
    note: str = ""

    @property
    def rule(self) -> str:
        """How membership is decided, in words the AI can quote."""
        parts = []
        if self.name_prefix:
            parts.append(f"customer name starts with '{self.name_prefix}'")
        if self.extra_names:
            named = ", ".join(self.extra_names)
            parts.append(f"plus {named}" if parts else f"customer {named}")
        if self.customer_ids:
            parts.append(f"(customer id {', '.join(self.customer_ids)})")
        return " ".join(parts)

    def segment_of(self, customer: str | None) -> str | None:
        if not self.segments:
            return None
        first = (customer or "").strip().upper().startswith(self.name_prefix.upper())
        return self.segments[0 if first else 1]


CUSTOMER_GROUPS: dict[str, CustomerGroup] = {
    "PCA": CustomerGroup(
        key="PCA",
        label="PCA - Packaging Corporation of America (every PCA plant + Central Texas Corrugated)",
        name_prefix="PCA ",
        extra_names=("CENTRAL TEXAS CORRUGATED",),
        segments=("PCA plants", "CTC (Central Texas Corrugated)"),
    ),
    "HOME_DEPOT": CustomerGroup(
        key="HOME_DEPOT",
        label="Home Depot",
        extra_names=("HOME DEPOT",),
        customer_ids=("HOMEDEGA",),
        aliases=("HD", "THE_HOME_DEPOT"),
    ),
    "GM": CustomerGroup(
        key="GM",
        label="GM - General Motors",
        extra_names=("GM C/O CTSI",),
        customer_ids=("RYDERMI",),
        aliases=("GENERAL_MOTORS", "RYDER"),
        note="GM freight is billed through Ryder (customer id RYDERMI): GM already includes Ryder, "
             "there is no separate Ryder account to add.",
    ),
}


def resolve_group(value: str | None) -> CustomerGroup | None:
    """The group for a user/AI supplied key or alias (case-insensitive), or None if unknown."""
    if not isinstance(value, str):
        return None
    key = "_".join(value.replace("_", " ").replace("-", " ").upper().split())
    return CUSTOMER_GROUPS.get(key) or next((g for g in CUSTOMER_GROUPS.values() if key in g.aliases), None)


def _like_escape(text: str) -> str:
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def group_predicate_sql(alias: str, group: CustomerGroup, params: list) -> str:
    """WHERE fragment selecting the group's customers; pushes its values onto ``params``."""
    parts = []
    if group.name_prefix:  # an empty prefix would be LIKE '%': every customer
        params.append(_like_escape(group.name_prefix.upper()) + "%")
        parts.append(f"UPPER(TRIM({alias}.customer_name)) LIKE ${len(params)}")
    for column, values in (("customer_name", group.extra_names), ("customer_id", group.customer_ids)):
        if values:
            params.append([v.upper() for v in values])
            parts.append(f"UPPER(TRIM({alias}.{column})) = ANY(${len(params)})")
    if not parts:
        raise ValueError(f"customer group {group.key} has no membership rule")
    return "(" + " OR ".join(parts) + ")"
