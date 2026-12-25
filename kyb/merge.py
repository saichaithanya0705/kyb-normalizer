"""Merge per-vendor fragments into one profile, recording every disagreement.

Rules:

* For each field there is a source-priority list. The registry of record
  (Companies House for GB) beats an aggregator (GLEIF) because it is the
  primary source; GLEIF data is self-reported and refreshed yearly.
* Values are compared with a *field-specific* equality (see ``_SAME``), so
  formatting differences are not reported as conflicts.
* A real difference becomes a ``Conflict`` with every value, its source and
  which one we kept. Nothing is silently dropped.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from kyb.normalize import company_key, person_key, postcode_key
from kyb.schemas import Conflict, EntityStatus, Sourced, UnifiedProfile

DEFAULT_PRIORITY = ["companies_house", "gleif", "opensanctions"]

_SCALAR_FIELDS = [
    "legal_name",
    "status",
    "jurisdiction",
    "registration_number",
    "lei",
    "incorporation_date",
    "registered_address",
    "industry_codes",
]


def _status_group(s: EntityStatus) -> str | None:
    # GLEIF only knows ACTIVE/INACTIVE and keeps a company in liquidation
    # ACTIVE until it is dissolved, so "insolvency" vs "active" is expected,
    # but "dissolved" vs "active" means one source is stale.
    if s in (EntityStatus.active, EntityStatus.insolvency):
        return "exists"
    if s in (EntityStatus.dissolved, EntityStatus.inactive):
        return "gone"
    return None


_SAME: dict[str, Callable[[Any, Any], bool]] = {
    "legal_name": lambda a, b: company_key(a) == company_key(b),
    "registration_number": lambda a, b: a.replace(" ", "").upper() == b.replace(" ", "").upper(),
    "jurisdiction": lambda a, b: a[:2].upper() == b[:2].upper(),
    "status": lambda a, b: None in (_status_group(a), _status_group(b)) or _status_group(a) == _status_group(b),
    "registered_address": lambda a, b: postcode_key(a.postal_code) == postcode_key(b.postal_code),
}


def _show(field: str, value: Any) -> str:
    if field == "registered_address":
        return value.one_line()
    if isinstance(value, EntityStatus):
        return value.value
    return str(value)


def merge(fragments: list[UnifiedProfile], priority: list[str] | None = None) -> UnifiedProfile:
    order = {name: i for i, name in enumerate(priority or DEFAULT_PRIORITY)}
    rank = lambda sourced: order.get(sourced.source, len(order))  # noqa: E731

    out = UnifiedProfile()
    for field in _SCALAR_FIELDS:
        candidates: list[Sourced] = [getattr(f, field) for f in fragments if getattr(f, field) is not None]
        if not candidates:
            continue
        candidates.sort(key=rank)
        kept = candidates[0]
        setattr(out, field, kept)

        same = _SAME.get(field, lambda a, b: a == b)
        disagreeing = [c for c in candidates[1:] if not same(kept.value, c.value)]
        if disagreeing:
            out.conflicts.append(
                Conflict(
                    field=field,
                    values=[Sourced(value=_show(field, c.value), source=c.source) for c in [kept, *disagreeing]],
                    resolution=f"kept {kept.source} (higher source priority)",
                )
            )

    # List fields: union, de-duplicated.
    seen_people: set[tuple[str, str]] = set()
    for f in fragments:
        for attr in ("officers", "beneficial_owners"):
            for p in getattr(f, attr):
                k = (person_key(p.name), p.role)
                if k not in seen_people:
                    seen_people.add(k)
                    getattr(out, attr).append(p)
        out.screening_hits.extend(f.screening_hits)
        out.flags.extend(f.flags)
    return out
