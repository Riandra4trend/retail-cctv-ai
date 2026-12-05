"""``python -m app.cli seed-demo``: the demo organization, both pilot stores and synthetic history.

Idempotent: entities are looked up by natural keys (org name, store code, camera/zone names,
rule templates, user e-mails) and history inside the window is replaced deterministically
(seeded random generator, deterministic event ids). Existing cameras and zones are never reset:
a demo camera switched to a real CCTV or a phone in the web app keeps its stream URL, settings,
calibration, masks and zones across re-runs (``--reset`` recreates everything).
"""

from __future__ import annotations

import io
import logging
import math
import random
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from typing import TYPE_CHECKING, Any

from sqlalchemy import delete, select

from cctv_contracts.demo import DEMO_SCENE, DEMO_STORES, TABLE_CENTERS
from cctv_contracts.rules import RULE_TEMPLATES, RuleSpec
from cctv_contracts.schedule import get_zone

from app.models import (
    AlertDelivery,
    Camera,
    EdgeDevice,
    Event,
    EventHistory,
    Floor,
    ManualCount,
    Organization,
    Region,
    RoleAssignment,
    Rule,
    Shift,
    Store,
    Summary,
    User,
    Zone,
    ZoneVersion,
    utcnow,
)
from app.services import edge_tokens, secrets
from app.services.calibration import calibration_json, compute_calibration
from app.services.edge_config import project_zone
from app.services.org_settings import default_org_settings
from app.services.rule_store import new_rule_from_spec

from .floorplan import render_floor_plan

if TYPE_CHECKING:
    from app.context import AppContext

log = logging.getLogger(__name__)

ORG_NAME = "Kopi Senja Group"
REGION_NAME = "Jakarta Selatan"
NAMESPACE = uuid.UUID("6f1d2c3a-0b5e-4c7d-9a8b-1c2d3e4f5a6b")
EXTRA_RULES = ("queue_long", "work_zone_unstaffed", "customer_in_staff_area")
TELEGRAM_ACTIONS = [{"channel": "in_app"}, {"channel": "telegram"}]
DEMO_USERS = (
    ("owner@demo.local", "Demo Owner", "owner", "org", None),
    ("area.manager@demo.local", "Area Manager Jaksel", "area_manager", "region", None),
    ("manager.kemang@demo.local", "Manager Kemang", "store_manager", "store", "kemang"),
    ("manager.senopati@demo.local", "Manager Senopati", "store_manager", "store", "senopati"),
    ("hr@demo.local", "HR Lead", "hr_viewer", "org", None),
    ("analyst@demo.local", "Data Analyst", "analyst", "org", None),
    ("admin@demo.local", "System Admin", "admin", "org", None),
)
CAMERA_SHORT = {"cam_entrance": "ent", "cam_bar": "bar", "cam_seating": "sea"}

# Weekday customer arrivals per local hour (peaks 7-9, 12-13, 16-18).
HOURLY_ARRIVALS = {7: 40, 8: 55, 9: 36, 10: 22, 11: 27, 12: 50, 13: 46, 14: 26, 15: 25, 16: 38, 17: 46, 18: 40, 19: 30, 20: 22, 21: 14}


@dataclass
class StoreSeed:
    key: str
    store: Store
    floor: Floor
    cameras: dict[str, Camera] = field(default_factory=dict)
    zones: dict[str, Zone] = field(default_factory=dict)
    shifts: dict[str, Shift] = field(default_factory=dict)
    rules: dict[str, Rule] = field(default_factory=dict)
    scale: float = 1.0


def did(*parts: object) -> uuid.UUID:
    return uuid.uuid5(NAMESPACE, ":".join(str(p) for p in parts))


# ====================================================================================== setup
async def _org(session: Any, reset: bool, ctx: AppContext, out: Callable[[str], None]) -> Organization:
    org = (await session.execute(select(Organization).where(Organization.name == ORG_NAME))).scalar_one_or_none()
    if org is not None and reset:
        store_ids = list((await session.execute(select(Store.id).where(Store.org_id == org.id))).scalars())
        out(f"reset: removing demo organization ({len(store_ids)} stores)")
        if store_ids:
            await ctx.analytics.delete_range(store_ids=store_ids, start=datetime(2000, 1, 1, tzinfo=UTC), end=datetime(2100, 1, 1, tzinfo=UTC))
        await session.execute(delete(User).where(User.org_id == org.id))
        await session.delete(org)
        await session.commit()
        org = None
    if org is None:
        settings = default_org_settings()
        settings.update({"staff_roles": ["barista", "cashier"], "hr_individual_reports": False, "gemini_enabled": True, "default_timezone": "Asia/Jakarta"})
        org = Organization(id=uuid.uuid4(), name=ORG_NAME, default_locale="id", settings=settings)
        session.add(org)
        await session.flush()
        out(f"created organization {ORG_NAME}")
    return org


async def _region(session: Any, org: Organization) -> Region:
    region = (await session.execute(select(Region).where(Region.org_id == org.id, Region.name == REGION_NAME))).scalar_one_or_none()
    if region is None:
        region = Region(id=uuid.uuid4(), org_id=org.id, name=REGION_NAME)
        session.add(region)
        await session.flush()
    return region


async def _store(session: Any, ctx: AppContext, org: Organization, region: Region, spec: dict[str, Any]) -> StoreSeed:
    store = (
        await session.execute(select(Store).where(Store.org_id == org.id, Store.code == spec["code"], Store.deleted_at.is_(None)))
    ).scalar_one_or_none()
    opening = [{"days": [0, 1, 2, 3, 4, 5, 6], "start": DEMO_SCENE.opening[0].strftime("%H:%M"), "end": DEMO_SCENE.opening[1].strftime("%H:%M")}]
    if store is None:
        store = Store(id=uuid.uuid4(), org_id=org.id, code=str(spec["code"]), name=str(spec["name"]))
        session.add(store)
    store.name = str(spec["name"])
    store.region_id = region.id
    store.timezone = DEMO_SCENE.timezone
    store.opening_hours = opening
    store.capacity = int(spec["capacity"])  # type: ignore[arg-type]
    store.occupancy_mode = "hybrid"
    store.day_reset_time = "04:00"
    store.staff_roles = []
    store.address = "Jl. Kemang Raya No. 8, Jakarta Selatan" if spec["key"] == "kemang" else "Jl. Senopati No. 21, Jakarta Selatan"
    await session.flush()

    floor = (await session.execute(select(Floor).where(Floor.store_id == store.id, Floor.deleted_at.is_(None)).order_by(Floor.level))).scalars().first()
    if floor is None:
        floor = Floor(id=uuid.uuid4(), store_id=store.id, name="Lantai dasar", level=0, width_m=DEMO_SCENE.width_m, height_m=DEMO_SCENE.height_m)
        session.add(floor)
        await session.flush()
    floor.width_m, floor.height_m = DEMO_SCENE.width_m, DEMO_SCENE.height_m
    png, w, h = render_floor_plan()
    key = f"floors/{floor.id}/plan-demo.png"
    await ctx.storage.put(key, png, "image/png")
    floor.plan_key, floor.plan_content_type, floor.plan_width_px, floor.plan_height_px = key, "image/png", w, h
    seed = StoreSeed(key=str(spec["key"]), store=store, floor=floor, scale=1.0 if spec["key"] == "kemang" else 0.88)

    # The seed runs on every `docker compose --profile demo up`. Cameras and zones it created
    # earlier are left exactly as users changed them in the web app (stream URL - e.g. a real
    # CCTV or a phone -, enabled, analysis fps, floor, calibration, privacy masks, zone edits and
    # deletions); only missing ones get the simulator defaults. `--reset` starts from scratch.
    for dcam in DEMO_SCENE.cameras:
        cam = (
            await session.execute(
                select(Camera)
                .where(Camera.store_id == store.id, Camera.name == dcam.name, Camera.deleted_at.is_(None))
                .order_by(Camera.created_at)
                .limit(1)
            )
        ).scalars().first()
        if cam is None:
            url = f"sim://{dcam.key}"
            img_pts, floor_pts = dcam.camera.calibration_points()
            calib = compute_calibration(
                floor_id=floor.id,
                floor_width_m=floor.width_m,
                floor_height_m=floor.height_m,
                image_points=img_pts,
                floor_points=floor_pts,
                calibrated_at=utcnow(),
                calibrated_by="seed-demo",
                locale="en",
            )
            cam = Camera(
                id=uuid.uuid4(), store_id=store.id, name=dcam.name, status="unknown", health_flags=[], privacy_masks=[], overlaps_with=[],
                stream_url_enc=secrets.encrypt(url), stream_url_masked=secrets.mask_url(url), floor_id=floor.id, enabled=True,
                analysis_fps=5.0, calibration=calibration_json(calib),
            )
            session.add(cam)
            await session.flush()
        seed.cameras[dcam.key] = cam

    for dcam in DEMO_SCENE.cameras:
        cam = seed.cameras[dcam.key]
        for zkey in dcam.zone_keys:
            points = DEMO_SCENE.zone_image_points(dcam.key, zkey)
            if points is None:
                continue
            dz = DEMO_SCENE.zone(zkey)
            # Deleted (inactive) zones count as existing, so a zone removed in the web app stays removed.
            zone = (
                await session.execute(
                    select(Zone).where(Zone.camera_id == cam.id, Zone.name == dz.name).order_by(Zone.active.desc(), Zone.created_at).limit(1)
                )
            ).scalars().first()
            if zone is not None:
                seed.zones[zkey] = zone
                continue
            pts = [[float(x), float(y)] for x, y in points]
            # Lines: in_side is screen-space, so derive it from this camera's projection.
            in_side = DEMO_SCENE.line_in_side(dcam.key, zkey) if dz.type.is_line else dz.in_side
            floor_points, area = project_zone(pts, dz.type.value, cam.calibration)
            fields = {
                "type": dz.type.value,
                "points": pts,
                "in_side": in_side,
                "counting_group": dz.counting_group,
                "capacity": dz.capacity,
                "role": dz.role,
                "is_table": dz.is_table,
                "seats": dz.seats,
                "phone_exempt": dz.type.value == "break_room",
                "color": dz.color,
                "floor_points": floor_points,
                "area_m2": area,
            }
            zone = Zone(id=uuid.uuid4(), store_id=store.id, camera_id=cam.id, name=dz.name, version=1, active=True, **fields)
            session.add(zone)
            await session.flush()
            session.add(
                ZoneVersion(
                    id=uuid.uuid4(), zone_id=zone.id, version=1, type=dz.type.value, points=pts, in_side=in_side,
                    floor_points=floor_points, valid_from=utcnow() - timedelta(days=400), created_by="seed-demo",
                )
            )
            seed.zones[zkey] = zone
    await session.flush()

    for ds in DEMO_SCENE.shifts:
        shift = (await session.execute(select(Shift).where(Shift.store_id == store.id, Shift.name == ds.name, Shift.deleted_at.is_(None)))).scalar_one_or_none()
        if shift is None:
            shift = Shift(id=uuid.uuid4(), store_id=store.id, name=ds.name)
            session.add(shift)
        shift.role = ds.role
        shift.zone_ids = [str(seed.zones[k].id) for k in ds.zone_keys if k in seed.zones and seed.zones[k].active]
        shift.days = list(ds.days)
        shift.start, shift.end = ds.start.strftime("%H:%M"), ds.end.strftime("%H:%M")
        shift.breaks = [{"start": a.strftime("%H:%M"), "end": b.strftime("%H:%M")} for a, b in ds.breaks]
        shift.required_staff = ds.required_staff
        shift.active = True
        await session.flush()
        seed.shifts[ds.key] = shift

    existing = {r.template: r for r in (await session.execute(select(Rule).where(Rule.store_id == store.id, Rule.deleted_at.is_(None)))).scalars()}
    wanted = [t.key for t in RULE_TEMPLATES.values() if t.auto_create] + list(EXTRA_RULES)
    for key in wanted:
        if key in existing:
            seed.rules[key] = existing[key]
            continue
        tpl = RULE_TEMPLATES[key]
        data = tpl.spec.model_dump()
        data["name"] = tpl.name_id
        if key in EXTRA_RULES:
            data["actions"] = TELEGRAM_ACTIONS
        rule = new_rule_from_spec(RuleSpec.model_validate(data), org_id=org.id, store_id=store.id, created_by="seed-demo")
        session.add(rule)
        seed.rules[key] = rule
    await session.flush()
    return seed


async def _edge_device(session: Any, seed: StoreSeed, token: str) -> None:
    tok = edge_tokens.from_configured(token)
    device_name = f"edge-{seed.key}"
    device = (await session.execute(select(EdgeDevice).where(EdgeDevice.device_id == device_name))).scalar_one_or_none()
    if device is None:
        other = (await session.execute(select(EdgeDevice).where(EdgeDevice.token_prefix == tok.prefix))).scalar_one_or_none()
        if other is not None:
            other.token_prefix = f"x{uuid.uuid4().hex[:7]}"
            other.revoked_at = utcnow()
            await session.flush()
        device = EdgeDevice(id=uuid.uuid4(), store_id=seed.store.id, name=f"Edge box {seed.store.name}", device_id=device_name, token_prefix=tok.prefix, token_hash=tok.token_hash)
        session.add(device)
    device.store_id = seed.store.id
    device.token_prefix, device.token_hash, device.revoked_at = tok.prefix, tok.token_hash, None
    await session.flush()


async def _users(session: Any, org: Organization, region: Region, seeds: dict[str, StoreSeed]) -> None:
    for email, name, role, scope_type, store_key in DEMO_USERS:
        user = (await session.execute(select(User).where(User.email == email))).scalar_one_or_none()
        if user is None:
            user = User(id=uuid.uuid4(), email=email, name=name, locale="id", is_active=True, invited=True, invited_by="seed-demo")
            session.add(user)
        user.org_id = org.id
        user.is_active = True
        await session.flush()
        scope_id = org.id if scope_type == "org" else region.id if scope_type == "region" else seeds[str(store_key)].store.id
        exists = (
            await session.execute(
                select(RoleAssignment.id).where(
                    RoleAssignment.user_id == user.id, RoleAssignment.role == role, RoleAssignment.scope_type == scope_type, RoleAssignment.scope_id == scope_id
                )
            )
        ).first()
        if exists is None:
            session.add(RoleAssignment(id=uuid.uuid4(), user_id=user.id, role=role, scope_type=scope_type, scope_id=scope_id))
    await session.flush()


# ====================================================================================== history
@dataclass
class Customer:
    arrive: float  # minutes since open
    wait: float
    order: float
    dine_in: bool
    dwell: float
    depart: float
    table: int | None = None
    track: str = ""


@dataclass
class Track:
    track_id: str
    role_zone: str  # "bar" | "counter"
    shift_key: str
    segments: list[tuple[float, float, str, bool | None, str | None]] = field(default_factory=list)  # start,end,state,in_zone,zone


def _poisson(rng: random.Random, lam: float) -> int:
    if lam <= 0:
        return 0
    l_exp, k, p = math.exp(-lam), 0, 1.0
    while True:
        p *= rng.random()
        if p <= l_exp:
            return k
        k += 1


def _minutes(t: time) -> int:
    return t.hour * 60 + t.minute


def simulate_customers(rng: random.Random, scale: float, weekend: bool, open_minutes: int) -> tuple[list[Customer], list[int], list[float]]:
    """Group arrivals through the day with a single-queue counter and table seating."""
    factor = scale * (1.3 if weekend else 1.0)
    customers: list[Customer] = []
    queue_len = [0] * open_minutes
    queue_wait = [0.0] * open_minutes
    queue: list[int] = []
    service_rate = 1.6  # customers per minute at the counter
    table_free = [0.0] * len(TABLE_CENTERS)
    for m in range(open_minutes):
        hour = 7 + m // 60
        lam = HOURLY_ARRIVALS.get(hour, 10) * factor / 60.0
        if weekend and hour in (10, 11, 14, 15):
            lam *= 1.25
        groups = _poisson(rng, lam / 1.6)
        for _ in range(groups):
            size = rng.choices([1, 2, 3, 4], weights=[50, 35, 10, 5])[0]
            dine_in = rng.random() < (0.62 if weekend else 0.55)
            table = None
            arrive = m + rng.random()
            wait = len(queue) / service_rate + rng.uniform(0.1, 0.6)
            order = rng.uniform(0.6, 1.5)
            if dine_in:
                dwell = min(95.0, max(8.0, rng.lognormvariate(math.log(26), 0.45)))
                seat_at = arrive + wait + order + 2.5
                free = [i for i, t in enumerate(table_free) if t <= seat_at]
                if free:
                    table = rng.choice(free)
                    table_free[table] = seat_at + dwell
            else:
                dwell = rng.uniform(2.0, 4.5)
            depart = arrive + wait + order + dwell + (2.5 if dine_in else 0)
            for _ in range(size):
                customers.append(Customer(arrive, wait, order, dine_in, dwell, depart, table))
            queue.append(size)
        served = 0.0
        capacity = service_rate + rng.uniform(-0.3, 0.3)
        while queue and served + 1 <= capacity:
            queue.pop(0)
            served += 1
        total_in_queue = sum(queue)
        queue_len[m] = total_in_queue
        queue_wait[m] = round(60.0 * total_in_queue / service_rate, 1) if total_in_queue else 0.0
    return customers, queue_len, queue_wait


def simulate_staff(rng: random.Random, day_key: str, shifts: dict[str, Shift]) -> list[Track]:
    tracks: list[Track] = []
    n = 1
    for key, shift in shifts.items():
        start = _minutes(time.fromisoformat(shift.start)) - 7 * 60
        end = _minutes(time.fromisoformat(shift.end)) - 7 * 60
        zone_key = "bar" if shift.role == "barista" else "counter"
        staff = shift.required_staff + (1 if rng.random() < 0.35 and zone_key == "bar" else 0)
        breaks = [(_minutes(time.fromisoformat(b["start"])) - 420, _minutes(time.fromisoformat(b["end"])) - 420) for b in shift.breaks or []]
        for i in range(staff):
            # Bar and counter are both covered by CAM-02, so employee tracks carry its prefix.
            tr = Track(track_id=f"bar:{n}", role_zone=zone_key, shift_key=key)
            n += 1
            phone_eps = sorted(rng.uniform(start + 20, end - 20) for _ in range(rng.randint(0, 3)))
            outside_eps = sorted(rng.uniform(start + 20, end - 20) for _ in range(rng.randint(1, 3)))
            events: list[tuple[float, float, str]] = []
            for p in phone_eps:
                events.append((p, p + rng.choice([1.5, 2.0, 3.5, 4.0, 5.0]), "using_phone"))
            for o in outside_eps:
                events.append((o, o + rng.choice([2.0, 3.0, 6.0, 7.5]), "outside_zone"))
            # The person on break (one at a time) sits in the break corner.
            if i == 0:
                for bs, be in breaks:
                    events.append((bs, be, "break"))
            events.sort()
            t = float(start)
            for es, ee, kind in events:
                if es < t:
                    continue
                t = _fill_normal(rng, tr, t, es, zone_key)
                if kind == "break":
                    tr.segments.append((es, ee, "sitting", False, "break_room"))
                elif kind == "outside_zone":
                    tr.segments.append((es, ee, "outside_zone", False, None))
                else:
                    tr.segments.append((es, ee, "using_phone", True, zone_key))
                t = ee
            _fill_normal(rng, tr, t, float(end), zone_key)
            tracks.append(tr)
    return tracks


def _fill_normal(rng: random.Random, tr: Track, t: float, until: float, zone_key: str) -> float:
    states = ["working", "standing", "walking", "idle", "working", "working"]
    weights = [55, 16, 15, 7, 5, 2]
    while t < until - 0.05:
        state = rng.choices(states, weights=weights)[0]
        dur = min(until - t, rng.uniform(1.0, 7.0) if state == "working" else rng.uniform(0.5, 3.0))
        tr.segments.append((t, t + dur, state, True, zone_key))
        t += dur
    return until


def _cell_weights() -> tuple[list[tuple[int, int, float, float]], list[tuple[int, int, float, float]]]:
    cell = 0.5
    cust: dict[tuple[int, int], tuple[float, float]] = {}
    emp: dict[tuple[int, int], tuple[float, float]] = {}

    def add(target: dict[tuple[int, int], tuple[float, float]], x: float, y: float, w: float, speed: float) -> None:
        ix, iy = int(x / cell), int(y / cell)
        if 0 <= ix < 28 and 0 <= iy < 18:
            old = target.get((ix, iy), (0.0, speed))
            target[(ix, iy)] = (old[0] + w, speed)

    def path(target: dict[tuple[int, int], tuple[float, float]], pts: list[tuple[float, float]], w: float, speed: float) -> None:
        for (x1, y1), (x2, y2) in zip(pts, pts[1:], strict=False):
            steps = max(1, int(math.hypot(x2 - x1, y2 - y1) / 0.25))
            for s in range(steps + 1):
                add(target, x1 + (x2 - x1) * s / steps, y1 + (y2 - y1) * s / steps, w, speed)

    def rect(target: dict[tuple[int, int], tuple[float, float]], x1: float, y1: float, x2: float, y2: float, w: float, speed: float) -> None:
        y = y1
        while y < y2:
            x = x1
            while x < x2:
                add(target, x + 0.25, y + 0.25, w, speed)
                x += cell
            y += cell

    path(cust, [(2.0, 8.9), (2.6, 7.4), (4.8, 6.8), (7.3, 6.4)], 0.6, 0.9)
    rect(cust, 6.1, 2.2, 8.5, 6.4, 1.0, 0.15)
    rect(cust, 6.0, 2.0, 8.6, 2.6, 1.6, 0.1)
    rect(cust, 2.0, 2.0, 6.0, 3.0, 0.5, 0.25)
    path(cust, [(8.6, 3.0), (9.4, 4.0), (9.4, 6.0)], 0.3, 0.8)
    for cx, cy in TABLE_CENTERS:
        rect(cust, cx - 0.9, cy - 0.9, cx + 0.9, cy + 0.9, 1.8, 0.02)
    rect(emp, 0.5, 0.4, 6.0, 2.0, 1.0, 0.3)
    rect(emp, 6.0, 0.4, 8.6, 2.0, 1.0, 0.2)
    for target in (cust, emp):
        total = sum(v[0] for v in target.values())
        for k, (w, s) in list(target.items()):
            target[k] = (w / total, s)
    return [(k[0], k[1], w, s) for k, (w, s) in cust.items()], [(k[0], k[1], w, s) for k, (w, s) in emp.items()]


CUSTOMER_CELLS, EMPLOYEE_CELLS = _cell_weights()


@dataclass
class DayData:
    rollups: list[dict[str, Any]] = field(default_factory=list)
    visits: list[dict[str, Any]] = field(default_factory=list)
    segments: list[dict[str, Any]] = field(default_factory=list)
    crossings: list[dict[str, Any]] = field(default_factory=list)
    heatmap: list[dict[str, Any]] = field(default_factory=list)
    tables: list[dict[str, Any]] = field(default_factory=list)
    phone_episodes: list[tuple[Track, float, float]] = field(default_factory=list)
    outside_episodes: list[tuple[Track, float, float]] = field(default_factory=list)
    queue_len: list[int] = field(default_factory=list)
    occupancy: list[int] = field(default_factory=list)
    entries: int = 0


def build_day(seed: StoreSeed, day: date, until: datetime) -> DayData:
    tz = get_zone(seed.store.timezone)
    rng = random.Random(f"{seed.key}:{day.isoformat()}")
    open_dt = datetime.combine(day, time(7, 0), tzinfo=tz).astimezone(UTC)
    open_minutes = 15 * 60
    weekend = day.weekday() >= 5
    customers, queue_len, queue_wait = simulate_customers(rng, seed.scale, weekend, open_minutes)
    tracks = simulate_staff(rng, day.isoformat(), seed.shifts)
    z = seed.zones
    store_id = seed.store.id
    capacity = seed.store.capacity or 45
    data = DayData(queue_len=queue_len)

    def ts(minute: float) -> datetime:
        return open_dt + timedelta(minutes=minute)

    horizon = min(open_minutes + 30, int((until - open_dt).total_seconds() // 60))
    if horizon <= 0:
        return data
    # Per-minute counts.
    entries = [0] * (open_minutes + 30)
    exits = [0] * (open_minutes + 30)
    present = [0] * (open_minutes + 30)
    seated = [0] * (open_minutes + 30)
    for i, c in enumerate(customers):
        a = int(c.arrive)
        d = min(int(c.depart), open_minutes + 29)
        entries[a] += 1
        exits[d] += 1
        for m in range(a, d):
            present[m] += 1
        if c.dine_in:
            seat_start = int(c.arrive + c.wait + c.order + 2.5)
            for m in range(seat_start, min(d, open_minutes + 29)):
                seated[m] += 1
        c.track = f"ent:{i + 1}"
    span = open_minutes + 30
    staff_in_zone = {"bar": [0] * span, "counter": [0] * span}
    employees = [0] * span
    for tr in tracks:
        present_minutes: set[int] = set()
        zone_minutes: dict[str, set[int]] = {"bar": set(), "counter": set()}
        for s, e, state, in_zone, zone_key in tr.segments:
            minutes = range(int(s), min(int(math.ceil(e)), span))
            if zone_key != "break_room":
                present_minutes.update(minutes)
            if in_zone and zone_key in zone_minutes and state != "outside_zone":
                zone_minutes[zone_key].update(minutes)
        for m in present_minutes:
            employees[m] += 1
        for zk, mins in zone_minutes.items():
            for m in mins:
                staff_in_zone[zk][m] += 1
    required = {"bar": 2, "counter": 1}

    def point(metric: str, minute: int, value: float, *, zone: Zone | None = None, counter: bool = False) -> dict[str, Any]:
        return {
            "store_id": store_id,
            "ts": ts(minute),
            "bucket_seconds": 60,
            "metric": metric,
            "camera_id": zone.camera_id if zone else None,
            "zone_id": zone.id if zone else None,
            "zone_version": zone.version if zone else None,
            "avg": float(value),
            "min": float(value),
            "max": float(value),
            "last": float(value),
            "sum": float(value) if counter else 0.0,
            "samples": 60,
        }

    occupancy_series: list[int] = []
    for m in range(horizon):
        occ = present[m] + employees[m]
        occupancy_series.append(occ)
        cov = []
        rows = data.rollups
        rows.append(point("entries", m, entries[m], counter=True))
        rows.append(point("exits", m, exits[m], counter=True))
        emp_in = sum(1 for tr in tracks if tr.segments and int(tr.segments[0][0]) == m)
        emp_out = sum(1 for tr in tracks if tr.segments and int(tr.segments[-1][1]) == m)
        rows.append(point("employee_entries", m, emp_in, counter=True))
        rows.append(point("employee_exits", m, emp_out, counter=True))
        rows.append(point("store_occupancy", m, occ))
        rows.append(point("customers", m, present[m]))
        rows.append(point("employees", m, employees[m]))
        rows.append(point("occupancy_pct", m, round(100.0 * occ / capacity, 1)))
        for zk in ("bar", "counter"):
            zone = z.get(zk)
            if zone is None:
                continue
            staff = staff_in_zone[zk][m]
            on_shift = any(
                _minutes(time.fromisoformat(sh.start)) - 420 <= m < _minutes(time.fromisoformat(sh.end)) - 420
                for sh in seed.shifts.values()
                if (sh.role == "barista") == (zk == "bar")
            )
            rows.append(point("occupancy", m, staff, zone=zone))
            rows.append(point("employees", m, staff, zone=zone))
            if on_shift:
                pct = round(100.0 * min(staff, required[zk]) / required[zk], 1)
                cov.append(pct)
                rows.append(point("staff_coverage_pct", m, pct, zone=zone))
        if cov:
            rows.append(point("staff_coverage_pct", m, round(sum(cov) / len(cov), 1)))
        if (zq := z.get("queue")) is not None and m < open_minutes:
            rows.append(point("queue_length", m, queue_len[m], zone=zq))
            rows.append(point("queue_wait_seconds", m, queue_wait[m], zone=zq))
            rows.append(point("occupancy", m, queue_len[m], zone=zq))
            rows.append(point("customers", m, queue_len[m], zone=zq))
        if (zs := z.get("seating")) is not None:
            tables_occ = min(len(TABLE_CENTERS), math.ceil(seated[m] / 2.0)) if seated[m] else 0
            rows.append(point("occupancy", m, seated[m], zone=zs))
            rows.append(point("customers", m, seated[m], zone=zs))
            rows.append(point("tables_occupied", m, tables_occ, zone=zs))
            rows.append(point("occupancy_pct", m, round(100.0 * seated[m] / (zs.capacity or 24), 1), zone=zs))
        if (zl := z.get("entrance")) is not None:
            rows.append(point("entries", m, entries[m], zone=zl, counter=True))
            rows.append(point("exits", m, exits[m], zone=zl, counter=True))
    data.occupancy = occupancy_series
    data.entries = sum(entries[:horizon])

    end_cutoff = until
    line = z.get("entrance")
    for c in customers:
        arrive_at = ts(c.arrive)
        if arrive_at >= end_cutoff:
            continue
        if line is not None:
            data.crossings.append(
                {"store_id": store_id, "line_id": line.id, "zone_version": line.version, "camera_id": line.camera_id, "counting_group": "main-door",
                 "direction": "in", "ts": arrive_at, "track_id": c.track, "person_id": None, "role": "customer", "duplicate_of": None}
            )
            if ts(c.depart) < end_cutoff:
                data.crossings.append(
                    {"store_id": store_id, "line_id": line.id, "zone_version": line.version, "camera_id": line.camera_id, "counting_group": "main-door",
                     "direction": "out", "ts": ts(c.depart), "track_id": c.track, "person_id": None, "role": "customer", "duplicate_of": None}
                )
        visits = []
        if (zq := z.get("queue")) is not None and c.wait > 0.15:
            visits.append((zq, c.arrive, c.arrive + c.wait))
        if (zc := z.get("counter")) is not None:
            visits.append((zc, c.arrive + c.wait, c.arrive + c.wait + c.order))
        if c.dine_in and (zs := z.get("seating")) is not None:
            start = c.arrive + c.wait + c.order + 2.5
            visits.append((zs, start, start + c.dwell))
        for zone, s, e in visits:
            if ts(e) > end_cutoff:
                continue
            data.visits.append(
                {"store_id": store_id, "zone_id": zone.id, "zone_version": zone.version, "camera_id": zone.camera_id, "track_id": c.track,
                 "person_id": None, "role": "customer", "entered_at": ts(s), "exited_at": ts(e), "duration_seconds": round((e - s) * 60, 1)}
            )
    seen_tables: set[tuple[int, float]] = set()
    group_sizes: dict[tuple[int, float], int] = {}
    for c in customers:
        if c.table is not None:
            group_sizes[(c.table, c.arrive)] = group_sizes.get((c.table, c.arrive), 0) + 1
    for c in customers:
        if c.table is None:
            continue
        start = c.arrive + c.wait + c.order + 2.5
        key = (c.table, round(start, 3))
        if key in seen_tables or ts(start + c.dwell) > end_cutoff:
            continue
        seen_tables.add(key)
        zt = z.get(f"table_{c.table + 1}")
        if zt is None:
            continue
        group = group_sizes.get((c.table, c.arrive), 1)
        data.tables.append(
            {"store_id": store_id, "zone_id": zt.id, "zone_version": zt.version, "camera_id": zt.camera_id, "occupied_at": ts(start),
             "vacated_at": ts(start + c.dwell), "duration_seconds": round(c.dwell * 60, 1), "max_people": group}
        )
    shift_ids = {k: s.id for k, s in seed.shifts.items()}
    cam_bar = seed.cameras["cam_bar"].id
    for tr in tracks:
        assigned = z.get(tr.role_zone)
        for s, e, state, in_zone, zone_key in tr.segments:
            if ts(e) > end_cutoff:
                continue
            zone = z.get(zone_key) if zone_key else None
            data.segments.append(
                {"store_id": store_id, "track_id": tr.track_id, "person_id": None, "camera_id": cam_bar, "role": "employee", "state": state,
                 "started_at": ts(s), "ended_at": ts(e), "confidence": round(0.75 + 0.2 * rng.random(), 2), "zone_id": zone.id if zone else None,
                 "assigned_zone_id": assigned.id if assigned else None, "in_assigned_zone": in_zone, "shift_id": shift_ids[tr.shift_key]}
            )
            if state == "using_phone":
                data.phone_episodes.append((tr, s, e))
            elif state == "outside_zone":
                data.outside_episodes.append((tr, s, e))
    floor_id = seed.floor.id
    for b in range(0, horizon, 15):
        end_b = min(b + 15, horizon)
        if ts(end_b) > end_cutoff:
            break
        avg_customers = sum(present[b:end_b]) / max(1, end_b - b)
        avg_employees = sum(employees[b:end_b]) / max(1, end_b - b)
        for role, cells, total in (("customer", CUSTOMER_CELLS, avg_customers * 900), ("employee", EMPLOYEE_CELLS, avg_employees * 900)):
            if total <= 0:
                continue
            for ix, iy, w, speed in cells:
                value = total * w * rng.uniform(0.8, 1.2)
                if value < 2.0:
                    continue
                data.heatmap.append(
                    {"store_id": store_id, "bucket_start": ts(b), "bucket_seconds": 900, "space": "floor", "floor_id": floor_id, "camera_id": None,
                     "cell_size": 0.5, "grid_w": 28, "grid_h": 18, "role": role, "ix": ix, "iy": iy, "value": round(value, 1),
                     "speed_sum": round(value * speed * rng.uniform(0.8, 1.2), 2)}
                )
    return data


def build_events(seed: StoreSeed, day: date, data: DayData, now: datetime, org_id: uuid.UUID) -> list[tuple[Event, list[AlertDelivery], list[EventHistory]]]:
    tz = get_zone(seed.store.timezone)
    rng = random.Random(f"events:{seed.key}:{day.isoformat()}")
    open_dt = datetime.combine(day, time(7, 0), tzinfo=tz).astimezone(UTC)
    z, cams = seed.zones, seed.cameras
    candidates: list[dict[str, Any]] = []
    for tr, s, e in data.phone_episodes:
        if (e - s) * 60 >= 180:
            candidates.append({"rule": "employee_phone_use", "type": "phone_use", "subject": "employee", "role": "employee", "zone": z.get(tr.role_zone), "camera": cams["cam_bar"], "track": tr.track_id, "start": s, "end": e, "dur": 180, "value": True, "threshold": True})
    for tr, s, e in data.outside_episodes:
        if (e - s) * 60 >= 300:
            candidates.append({"rule": "employee_outside_zone", "type": "outside_assigned_zone", "subject": "employee", "role": "employee", "zone": z.get(tr.role_zone), "camera": cams["cam_bar"], "track": tr.track_id, "start": s, "end": e, "dur": 300, "value": True, "threshold": True})
    run = 0
    for m, q in enumerate(data.queue_len):
        run = run + 1 if q > 6 else 0
        if run == 2:
            end = m
            while end < len(data.queue_len) and data.queue_len[end] > 6:
                end += 1
            peak = max(data.queue_len[m - 1 : end + 1])
            candidates.append({"rule": "queue_long", "type": "queue_length", "subject": "zone", "role": None, "zone": z.get("queue"), "camera": cams["cam_bar"], "track": None, "start": m - 1, "end": end + 1, "dur": 120, "value": float(peak), "threshold": 6.0, "peak": float(peak)})
    capacity = seed.store.capacity or 45
    run = 0
    for m, occ in enumerate(data.occupancy):
        run = run + 1 if occ > 0.8 * capacity else 0
        if run == 2:
            end = m
            while end < len(data.occupancy) and data.occupancy[end] > 0.8 * capacity:
                end += 1
            peak = max(data.occupancy[m - 1 : end + 1])
            candidates.append({"rule": "store_occupancy_high", "type": "occupancy_pct", "subject": "store", "role": None, "zone": None, "camera": None, "track": None, "start": m - 1, "end": end + 1, "dur": 60, "value": round(100.0 * peak / capacity, 1), "threshold": 80.0, "peak": round(100.0 * peak / capacity, 1)})
    if rng.random() < 0.3:
        s = rng.uniform(60, 800)
        candidates.append({"rule": "customer_in_staff_area", "type": "in_zone", "subject": "customer", "role": "customer", "zone": z.get("staff_only"), "camera": cams["cam_bar"], "track": f"bar:{rng.randint(200, 900)}", "start": s, "end": s + rng.uniform(0.3, 1.0), "dur": 10, "value": True, "threshold": True})
    if rng.random() < 0.12:
        s = rng.uniform(60, 800)
        candidates.append({"rule": "work_zone_unstaffed", "type": "staff_count", "subject": "zone", "role": None, "zone": z.get("counter"), "camera": cams["cam_bar"], "track": None, "start": s, "end": s + rng.uniform(5.5, 9.0), "dur": 300, "value": 0.0, "threshold": 0.0})
    if rng.random() < 0.08:
        s = rng.uniform(30, 850)
        candidates.append({"rule": "camera_offline", "type": "camera_offline", "subject": "camera", "role": None, "zone": None, "camera": cams["cam_seating"], "track": None, "start": s, "end": s + rng.uniform(2.5, 12.0), "dur": 120, "value": True, "threshold": True})
    rng.shuffle(candidates)
    target = rng.randint(3, 8)
    chosen = sorted(candidates[:target], key=lambda c: c["start"])
    out = []
    for i, c in enumerate(chosen):
        started = open_dt + timedelta(minutes=c["start"])
        triggered = started + timedelta(seconds=c["dur"])
        ended = open_dt + timedelta(minutes=c["end"])
        if ended <= triggered:
            ended = triggered + timedelta(seconds=rng.randint(5, 90))
        if triggered > now:
            continue
        closed = ended <= now
        rule = seed.rules.get(c["rule"])
        ev_id = did(seed.store.id, day.isoformat(), i, c["type"])
        severity = RULE_TEMPLATES[c["rule"]].spec.severity.value
        age = now - triggered
        if age > timedelta(hours=24):
            status = "false_positive" if rng.random() < 0.12 else "resolved"
        else:
            status = rng.choices(["new", "acknowledged", "resolved", "false_positive"], weights=[40, 30, 25, 5])[0]
        ev = Event(
            id=ev_id, org_id=org_id, store_id=seed.store.id, camera_id=c["camera"].id if c["camera"] else None,
            zone_id=c["zone"].id if c["zone"] else None, zone_version=c["zone"].version if c["zone"] else None,
            rule_id=rule.id if rule else None, rule_version=rule.version if rule else None, rule_name=rule.name if rule else None,
            type=c["type"], severity=severity, status=status, subject=c["subject"], subject_role=c["role"], track_id=c["track"],
            started_at=started, triggered_at=triggered, ended_at=ended if closed else None,
            duration_seconds=round((ended - started).total_seconds(), 1) if closed else None,
            confidence=round(rng.uniform(0.72, 0.97), 2), value=c["value"], threshold=c["threshold"], peak_value=c.get("peak"),
            bbox=[0.42, 0.31, 0.55, 0.78] if c["track"] else None, edge_clip_status="none", edge_snapshot_status="none",
            clip_status="none", snapshot_status="none", attributes={"demo": True}, last_action="closed" if closed else "opened",
            device_id=f"edge-{seed.key}", received_at=triggered + timedelta(seconds=rng.uniform(0.4, 1.5)), updated_at=triggered, comment_count=0,
        )
        history: list[EventHistory] = []
        if status != "new":
            ack = triggered + timedelta(minutes=rng.uniform(1, 14))
            ev.acknowledged_at, ev.acknowledged_by = ack, "Manager " + seed.store.name.split(" - ")[-1]
            history.append(EventHistory(id=did(ev_id, "ack"), event_id=ev_id, at=ack, user_name=ev.acknowledged_by, from_status="new", to_status="acknowledged", note=None))
            if status in ("resolved", "false_positive"):
                res = ack + timedelta(minutes=rng.uniform(1, 20))
                ev.resolved_at, ev.resolved_by = res, ev.acknowledged_by
                if status == "false_positive":
                    ev.false_positive_reason = rng.choice(["Salah deteksi ponsel (memegang tablet POS)", "Pelanggan salah dikenali sebagai staf", "Bayangan terdeteksi sebagai orang"])
                history.append(EventHistory(id=did(ev_id, "close"), event_id=ev_id, at=res, user_name=ev.resolved_by, from_status="acknowledged", to_status=status, note=ev.false_positive_reason))
        deliveries = []
        actions = (rule.actions if rule else None) or [{"channel": "in_app"}]
        for a in actions:
            ch = a.get("channel", "in_app")
            latency = int(rng.uniform(1000, 3000) if ch == "in_app" else rng.uniform(1500, 9000))
            deliveries.append(
                AlertDelivery(
                    id=did(ev_id, "delivery", ch), event_id=ev_id, store_id=seed.store.id, kind="opened", channel=ch,
                    target_masked="-100******4321" if ch == "telegram" else None, target_hash=secrets.target_hash(ch), status="sent",
                    attempts=1, sent_at=triggered + timedelta(milliseconds=latency), latency_ms=latency, locale="id",
                    created_at=triggered, updated_at=triggered,
                )
            )
        out.append((ev, deliveries, history))
    return out


def _snapshot_jpeg(text: str) -> bytes:
    from PIL import Image, ImageDraw

    img = Image.new("RGB", (640, 360), (48, 52, 60))
    d = ImageDraw.Draw(img)
    d.rectangle([260, 110, 340, 300], outline=(250, 204, 21), width=3)
    d.text((16, 16), "DEMO SNAPSHOT (blurred)", fill=(230, 230, 230))
    d.text((16, 330), text[:80], fill=(200, 200, 200))
    out = io.BytesIO()
    img.save(out, format="JPEG", quality=70)
    return out.getvalue()


async def seed_history(ctx: AppContext, seed: StoreSeed, org: Organization, history_days: int, now: datetime, out: Callable[[str], None]) -> dict[str, int]:
    tz = get_zone(seed.store.timezone)
    today = now.astimezone(tz).date()
    first = today - timedelta(days=history_days)
    start = datetime.combine(first, time(0, 0), tzinfo=tz).astimezone(UTC)
    await ctx.analytics.delete_range(store_ids=[seed.store.id], start=start, end=now + timedelta(days=1))
    totals = {"rollups": 0, "visits": 0, "segments": 0, "crossings": 0, "heatmap": 0, "tables": 0, "events": 0}
    async with ctx.db.session() as session:
        old = list(
            (await session.execute(select(Event).where(Event.store_id == seed.store.id, Event.triggered_at >= start))).scalars()
        )
        for ev in old:
            if (ev.attributes or {}).get("demo"):
                await session.delete(ev)
        await session.commit()
    daily_entries: dict[date, int] = {}
    day = first
    while day <= today:
        data = build_day(seed, day, now)
        daily_entries[day] = data.entries
        for table, rows in (
            ("metric_rollups", data.rollups),
            ("zone_visits", data.visits),
            ("activity_segments", data.segments),
            ("line_crossings", data.crossings),
            ("heatmap_cells", data.heatmap),
            ("table_sessions", data.tables),
        ):
            if rows:
                await ctx.analytics.bulk_insert(table, rows)
        totals["rollups"] += len(data.rollups)
        totals["visits"] += len(data.visits)
        totals["segments"] += len(data.segments)
        totals["crossings"] += len(data.crossings)
        totals["heatmap"] += len(data.heatmap)
        totals["tables"] += len(data.tables)
        events = build_events(seed, day, data, now, org.id)
        async with ctx.db.session() as session:
            for ev, deliveries, history in events:
                if now - ev.triggered_at < timedelta(days=2) and ev.track_id:
                    key = f"events/{seed.store.id}/{ev.triggered_at:%Y/%m}/{ev.id}/snapshot.jpg"
                    data_jpg = _snapshot_jpeg(f"{ev.type} {ev.triggered_at.astimezone(tz):%Y-%m-%d %H:%M}")
                    await ctx.storage.put(key, data_jpg, "image/jpeg")
                    ev.snapshot_key, ev.snapshot_size, ev.snapshot_status, ev.edge_snapshot_status = key, len(data_jpg), "ready", "ready"
                session.add(ev)
                await session.flush()
                session.add_all(deliveries)
                session.add_all(history)
            await session.commit()
        totals["events"] += len(events)
        day += timedelta(days=1)
    # Manual counts on a few complete days (within +-3 %).
    async with ctx.db.session() as session:
        rng = random.Random(f"manual:{seed.key}")
        complete_days = [d for d in daily_entries if d < today][-10:]
        for d in rng.sample(complete_days, k=min(4, len(complete_days))):
            auto = daily_entries[d]
            manual = max(0, int(round(auto * (1 + rng.uniform(-0.03, 0.03)))))
            row = (await session.execute(select(ManualCount).where(ManualCount.store_id == seed.store.id, ManualCount.date == d))).scalar_one_or_none()
            if row is None:
                session.add(ManualCount(id=uuid.uuid4(), store_id=seed.store.id, date=d, entries=manual, note="Hitung manual (demo)", created_by="manager.demo"))
            else:
                row.entries = manual
        await session.commit()
    out(f"  {seed.store.name}: " + ", ".join(f"{k}={v}" for k, v in totals.items()))
    return totals


async def seed_summaries(ctx: AppContext, seed: StoreSeed, now: datetime, days: int = 7) -> int:
    from app.llm.summaries import compute_metrics, period_bounds, template_summary

    tz = get_zone(seed.store.timezone)
    today = now.astimezone(tz).date()
    n = 0
    async with ctx.db.session() as session:
        store = await session.get(Store, seed.store.id)
        assert store is not None
        for i in range(1, days + 1):
            day = today - timedelta(days=i)
            metrics = await compute_metrics(ctx, session, store, "daily", day)
            content = template_summary(metrics, "id")
            start_d, end_d, _, _ = period_bounds(store, "daily", day)
            row = (
                await session.execute(
                    select(Summary).where(Summary.store_id == store.id, Summary.period == "daily", Summary.period_start == start_d, Summary.locale == "id")
                )
            ).scalar_one_or_none()
            if row is None:
                row = Summary(id=uuid.uuid4(), store_id=store.id, period="daily", period_start=start_d, period_end=end_d, locale="id")
                session.add(row)
            row.headline, row.highlights, row.concerns, row.recommendations = content.headline, content.highlights, content.concerns, content.recommendations
            row.source, row.model, row.metrics, row.period_end = "template", None, metrics, end_d
            row.created_at = datetime.combine(day + timedelta(days=1), time(6, 0), tzinfo=tz).astimezone(UTC)
            n += 1
        await session.commit()
    return n


async def seed_demo(
    ctx: AppContext, *, history_days: int = 28, reset: bool = False, now: datetime | None = None, out: Callable[[str], None] | None = None
) -> dict[str, Any]:
    out = out or (lambda msg: log.info(msg))
    now = now or utcnow()
    async with ctx.db.session() as session:
        org = await _org(session, reset, ctx, out)
        region = await _region(session, org)
        seeds: dict[str, StoreSeed] = {}
        for spec in DEMO_STORES:
            seeds[str(spec["key"])] = await _store(session, ctx, org, region, spec)
        tokens = {
            "kemang": ctx.settings.demo_edge_token_kemang.get_secret_value(),
            "senopati": ctx.settings.demo_edge_token_senopati.get_secret_value(),
        }
        for key, seed in seeds.items():
            await _edge_device(session, seed, tokens[key])
        await _users(session, org, region, seeds)
        await session.commit()
        org_id = org.id
    out(f"seeded organization, region, {len(seeds)} stores, cameras, zones, shifts, rules, edge devices and {len(DEMO_USERS)} users")
    result: dict[str, Any] = {"org_id": str(org_id), "stores": {k: str(s.store.id) for k, s in seeds.items()}}
    if history_days > 0:
        out(f"generating {history_days} days of synthetic history ...")
        async with ctx.db.session() as session:
            org = await session.get(Organization, org_id)
        assert org is not None
        result["history"] = {k: await seed_history(ctx, s, org, history_days, now, out) for k, s in seeds.items()}
        result["summaries"] = sum([await seed_summaries(ctx, s, now, days=min(7, history_days)) for s in seeds.values()])
    return result
