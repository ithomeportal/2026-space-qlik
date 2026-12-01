"""Customer groups — one customer brand that ships as many McLeod customers.

PCA (Packaging Corporation of America) is ~28 plants, each its own McLeod bill-to
customer named "PCA <PLANT>" ("PCA WACO", "PCA PHOENIX", ...). No parent / group
column exists in the datalake (checked 2026-12-01: v4, active_customers,
customer_team hold only id, name, team), so a group is a NAME PREFIX kept here.

Owner decision 2026-12-01 (CEO question "loads + total margin for all the PCAs"):
the PCA group is the "PCA " plants only — Central Texas Corrugated (CENTRATX) is
NOT part of it, even though the Space "PCA / CTC REPORT" mail pairs them. To add
a member that does not carry the prefix, list its exact customer name in
``extra_names`` (a code change, reviewed like any other).

Why the prefix includes the space: "PCA " never matches an unrelated customer
whose name merely starts with the letters PCA.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class CustomerGroup:
    key: str
    label: str
    name_prefix: str
    extra_names: tuple[str, ...] = ()

    @property
    def rule(self) -> str:
        """How membership is decided, in words the AI can quote."""
        extra = f" plus {', '.join(self.extra_names)}" if self.extra_names else ""
        return f"customer name starts with '{self.name_prefix}'{extra}"


CUSTOMER_GROUPS: dict[str, CustomerGroup] = {
    "PCA": CustomerGroup(
        key="PCA",
        label="PCA - Packaging Corporation of America (every PCA plant)",
        name_prefix="PCA ",
    ),
}


def resolve_group(value: str | None) -> CustomerGroup | None:
    """The group for a user/AI supplied key (case-insensitive), or None if unknown."""
    if not isinstance(value, str):
        return None
    return CUSTOMER_GROUPS.get(value.strip().upper())


def _like_escape(text: str) -> str:
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def group_predicate_sql(alias: str, group: CustomerGroup, params: list) -> str:
    """WHERE fragment selecting the group's customers; pushes its values onto ``params``."""
    params.append(_like_escape(group.name_prefix.upper()) + "%")
    parts = [f"UPPER(TRIM({alias}.customer_name)) LIKE ${len(params)}"]
    if group.extra_names:
        params.append([n.upper() for n in group.extra_names])
        parts.append(f"UPPER(TRIM({alias}.customer_name)) = ANY(${len(params)})")
    return "(" + " OR ".join(parts) + ")"
