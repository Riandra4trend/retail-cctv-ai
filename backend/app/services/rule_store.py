"""Rule persistence helpers: ORM <-> ``RuleSpec`` conversion, applicability, templates."""

from __future__ import annotations

import logging
import uuid
from typing import Any

from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from cctv_contracts.rules import RULE_TEMPLATES, RuleSpec

from app.models import RULE_SPEC_FIELDS, Rule

log = logging.getLogger(__name__)


def rule_to_spec(rule: Rule) -> RuleSpec | None:
    data = {f: getattr(rule, f) for f in RULE_SPEC_FIELDS}
    try:
        return RuleSpec.model_validate(data)
    except ValidationError:
        log.error("stored rule %s no longer validates; it is excluded from edge configs", rule.id)
        return None


def spec_to_columns(spec: RuleSpec) -> dict[str, Any]:
    dumped = spec.model_dump(mode="json")
    return {f: dumped[f] for f in RULE_SPEC_FIELDS}


def rule_applies_to_store(rule: Rule, store_id: uuid.UUID) -> bool:
    if rule.store_id is not None:
        return rule.store_id == store_id
    store_ids = [str(s) for s in ((rule.scope or {}).get("store_ids") or [])]
    return not store_ids or str(store_id) in store_ids


def new_rule_from_spec(
    spec: RuleSpec, *, org_id: uuid.UUID, store_id: uuid.UUID | None, created_by: str | None
) -> Rule:
    return Rule(id=uuid.uuid4(), org_id=org_id, store_id=store_id, version=1, created_by=created_by, **spec_to_columns(spec))


def add_template_rules(
    session: AsyncSession,
    *,
    org_id: uuid.UUID,
    store_id: uuid.UUID,
    keys: list[str] | None = None,
    created_by: str | None = "system",
    locale: str = "en",
    actions: list[dict[str, Any]] | None = None,
) -> list[Rule]:
    """Create rules from templates for a store (``keys=None`` -> the ``auto_create`` templates)."""
    templates = [t for t in RULE_TEMPLATES.values() if (t.auto_create if keys is None else t.key in keys)]
    created: list[Rule] = []
    for tpl in templates:
        data = tpl.spec.model_dump()
        data["name"] = tpl.name_id if locale.startswith("id") else tpl.name_en
        if actions is not None:
            data["actions"] = actions
        spec = RuleSpec.model_validate(data)
        rule = new_rule_from_spec(spec, org_id=org_id, store_id=store_id, created_by=created_by)
        session.add(rule)
        created.append(rule)
    return created
