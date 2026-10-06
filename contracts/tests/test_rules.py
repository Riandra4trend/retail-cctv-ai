import uuid

import pytest
from pydantic import ValidationError

from cctv_contracts.enums import AlertChannel, Severity, ZoneType
from cctv_contracts.rules import (
    METRICS,
    RULE_TEMPLATES,
    Operator,
    RuleAction,
    RuleDefinition,
    RuleMetric,
    RuleSpec,
    RuleSubject,
    compare,
    describe_rule,
    format_duration,
    normalize_role,
)


def base(**kw):
    data = dict(
        name="Phone",
        subject=RuleSubject.EMPLOYEE,
        metric=RuleMetric.PHONE_USE,
        operator=Operator.EQ,
        threshold=True,
        duration_seconds=180,
    )
    data.update(kw)
    return data


def test_templates_are_valid_and_cover_starter_rules():
    starters = {k for k, t in RULE_TEMPLATES.items() if t.starter}
    assert starters == {"employee_outside_zone", "employee_phone_use", "store_occupancy_high", "outside_food"}
    assert RULE_TEMPLATES["outside_food"].spec.enabled is False  # P2 ships disabled
    for t in RULE_TEMPLATES.values():
        d = t.to_dict()
        assert d["description_en"] and d["description_id"]
        RuleSpec.model_validate(d["spec"])  # round-trips


def test_metric_subject_compatibility():
    with pytest.raises(ValidationError, match="does not apply to subject"):
        RuleSpec(**base(subject=RuleSubject.STORE))
    with pytest.raises(ValidationError, match="does not apply"):
        RuleSpec(**base(metric=RuleMetric.OCCUPANCY_PCT, subject=RuleSubject.EMPLOYEE, operator=">", threshold=80))


def test_operator_must_match_value_type():
    with pytest.raises(ValidationError, match="operator"):
        RuleSpec(**base(operator=Operator.GT))
    with pytest.raises(ValidationError, match="operator"):
        RuleSpec(**base(metric=RuleMetric.OCCUPANCY_PCT, subject=RuleSubject.STORE, operator="in", threshold=["1"]))


def test_threshold_coercion():
    assert RuleSpec(**base(threshold="true")).threshold is True
    assert RuleSpec(**base(threshold="tidak")).threshold is False
    assert RuleSpec(**base(threshold=1)).threshold is True
    occ = RuleSpec(**base(metric=RuleMetric.OCCUPANCY_PCT, subject=RuleSubject.STORE, operator=">", threshold="80%"))
    assert occ.threshold == 80.0
    with pytest.raises(ValidationError, match="numeric"):
        RuleSpec(**base(metric=RuleMetric.OCCUPANCY_PCT, subject=RuleSubject.STORE, operator=">", threshold=True))
    with pytest.raises(ValidationError, match="at most"):
        RuleSpec(**base(metric=RuleMetric.OCCUPANCY_PCT, subject=RuleSubject.STORE, operator=">", threshold=5000))
    with pytest.raises(ValidationError, match="true/false"):
        RuleSpec(**base(threshold="maybe"))


def test_enum_threshold():
    r = RuleSpec(**base(metric=RuleMetric.ACTIVITY_STATE, operator="in", threshold=["Idle", "sitting", "idle"]))
    assert r.threshold == ["idle", "sitting"]
    r2 = RuleSpec(**base(metric=RuleMetric.ACTIVITY_STATE, operator="==", threshold=["idle"]))
    assert r2.threshold == "idle"
    with pytest.raises(ValidationError, match="not a valid value"):
        RuleSpec(**base(metric=RuleMetric.ACTIVITY_STATE, operator="==", threshold="dancing"))
    with pytest.raises(ValidationError, match="'in' operator"):
        RuleSpec(**base(metric=RuleMetric.ACTIVITY_STATE, operator="==", threshold=["idle", "sitting"]))


def test_zone_scope_requirements():
    with pytest.raises(ValidationError, match="zone or zone type"):
        RuleSpec(**base(metric=RuleMetric.IN_ZONE, subject=RuleSubject.CUSTOMER))
    ok = RuleSpec(**base(metric=RuleMetric.IN_ZONE, subject=RuleSubject.CUSTOMER, scope={"zone_types": ["staff_only"]}))
    assert ok.scope.zone_types == [ZoneType.STAFF_ONLY]
    with pytest.raises(ValidationError, match="only applies to zones"):
        RuleSpec(**base(metric=RuleMetric.QUEUE_LENGTH, subject=RuleSubject.ZONE, operator=">", threshold=5, scope={"zone_types": ["seating"]}))


def test_custom_schedule_needs_windows():
    with pytest.raises(ValidationError, match="time window"):
        RuleSpec(**base(schedule={"mode": "custom"}))
    r = RuleSpec(**base(schedule={"mode": "custom", "windows": [{"days": [0], "start": "08:00", "end": "12:00"}]}))
    assert r.schedule.windows[0].days == [0]


def test_actions_validation_and_dedupe():
    r = RuleSpec(**base(actions=[{"channel": "in_app", "target": "ignored"}, {"channel": "in_app"}, {"channel": "telegram", "target": "-1001234567"}]))
    assert len(r.actions) == 2
    assert r.actions[0].target is None
    with pytest.raises(ValidationError, match="webhook"):
        RuleAction(channel=AlertChannel.WEBHOOK, target="ftp://x")
    with pytest.raises(ValidationError, match="E.164"):
        RuleAction(channel=AlertChannel.WHATSAPP, target="0812345")
    with pytest.raises(ValidationError, match="e-mail"):
        RuleAction(channel=AlertChannel.EMAIL, target="not-an-email")
    assert RuleAction(channel=AlertChannel.TELEGRAM, target="@store_alerts").target == "@store_alerts"


def test_roles_normalized():
    assert normalize_role("  Barista ") == "barista"
    assert normalize_role("Head  Cashier") == "head cashier"
    with pytest.raises(ValueError):
        normalize_role("bad/role")
    r = RuleSpec(**base(scope={"roles": ["Barista", "barista"]}))
    assert r.scope.roles == ["barista"]


def test_rule_definition_requires_id():
    d = RuleDefinition(id=uuid.uuid4(), version=3, **base())
    assert d.version == 3
    with pytest.raises(ValidationError):
        RuleDefinition(**base())


@pytest.mark.parametrize(
    ("value", "op", "thr", "expected"),
    [
        (None, ">", 1, False),
        (5, ">", 4, True),
        (4, ">", 4, False),
        (4, ">=", 4, True),
        (3, "<", 4, True),
        (4, "<=", 4, True),
        (0, "==", 0, True),
        (0.1 + 0.2, "==", 0.3, True),
        (True, "==", True, True),
        (False, "==", True, False),
        (True, "!=", True, False),
        ("idle", "==", "IDLE", True),
        ("idle", "in", ["sitting", "idle"], True),
        ("walking", "in", ["sitting", "idle"], False),
        ("abc", ">", 1, False),  # non-numeric never matches
        (True, ">", 0, False),  # bools are not numbers here
        (float("nan"), ">", 0, False),
    ],
)
def test_compare(value, op, thr, expected):
    assert compare(value, op, thr) is expected


def test_describe_rule_both_languages():
    phone = RULE_TEMPLATES["employee_phone_use"].spec
    assert describe_rule(phone, "en") == "Employee: using phone for more than 3 min during shift"
    assert describe_rule(phone, "id") == "Karyawan: menggunakan ponsel selama lebih dari 3 mnt selama shift"
    occ = RULE_TEMPLATES["store_occupancy_high"].spec
    assert "above 80%" in describe_rule(occ, "en")
    assert "lebih dari 80%" in describe_rule(occ, "id-ID")


def test_format_duration():
    assert format_duration(45) == "45 s"
    assert format_duration(300) == "5 min"
    assert format_duration(90) == "1 min 30 s"
    assert format_duration(3600 + 300 + 7) == "1 h 5 min"
    assert format_duration(0) == "0 s"
    assert format_duration(120, "id") == "2 mnt"


def test_catalog_serializable():
    for spec in METRICS.values():
        d = spec.to_dict()
        assert d["operators"]
        assert d["label_id"]
    assert Severity.HIGH in {t.spec.severity for t in RULE_TEMPLATES.values()}
