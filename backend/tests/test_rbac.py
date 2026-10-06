from __future__ import annotations

import uuid

import pytest

from app.auth.permissions import ROLE_PERMISSIONS, Perm, Role

from .conftest import Harness, World, event_message, make_device




def test_permission_matrix_matches_api_doc() -> None:
    assert ROLE_PERMISSIONS[Role.OWNER] == frozenset(Perm)
    hr = ROLE_PERMISSIONS[Role.HR_VIEWER]
    assert hr == {Perm.REPORTS_WORKFORCE, Perm.REPORTS_WORKFORCE_INDIVIDUAL}
    assert Perm.CLIPS_VIEW not in hr
    assert Perm.EVENTS_MANAGE not in ROLE_PERMISSIONS[Role.ANALYST]
    assert Perm.REPORTS_WORKFORCE not in ROLE_PERMISSIONS[Role.ADMIN]
    assert Perm.ZONES_MANAGE in ROLE_PERMISSIONS[Role.STORE_MANAGER] and Perm.ZONES_MANAGE not in ROLE_PERMISSIONS[Role.AREA_MANAGER]
    assert Perm.REPORTS_COMPARISON not in ROLE_PERMISSIONS[Role.STORE_MANAGER]
    assert Perm.SHIFTS_MANAGE not in ROLE_PERMISSIONS[Role.ADMIN]


async def _event(h: Harness, store_id: uuid.UUID) -> str:
    token, device = await make_device(h, store_id)
    eid = uuid.uuid4()
    r = await h.client.post("/api/v1/edge/ingest", json={"messages": [event_message(store_id, eid, device_id=device["device_id"])]}, headers={"Authorization": f"Bearer {token}"})
    assert r.json()["accepted"] == 1, r.text
    return str(eid)


async def test_store_manager_of_a_on_b_is_store_forbidden(harness: Harness, world: World) -> None:
    h = await harness.headers(world.users["manager_a"])
    for path in (f"/api/v1/stores/{world.store_b}", f"/api/v1/stores/{world.store_b}/dashboard", f"/api/v1/stores/{world.store_b}/floors", f"/api/v1/cameras?store_id={world.store_b}"):
        r = await harness.client.get(path, headers=h)
        assert r.status_code == 403, path
        assert r.json()["error"]["code"] == "store_forbidden"
    r = await harness.client.get(f"/api/v1/stores/{world.store_a}", headers=h)
    assert r.status_code == 200
    owner = await harness.headers(world.users["owner"])
    assert (await harness.client.get(f"/api/v1/stores/{world.store_b}", headers=owner)).status_code == 200
    # nonexistent store -> 404 for org-wide users
    assert (await harness.client.get(f"/api/v1/stores/{uuid.uuid4()}", headers=owner)).status_code == 404


async def test_hr_viewer_cannot_view_clips(harness: Harness, world: World) -> None:
    eid = await _event(harness, world.store_a)
    hr = await harness.headers(world.users["hr"])
    r = await harness.client.get(f"/api/v1/events/{eid}/media/clip", headers=hr)
    assert r.status_code == 403 and r.json()["error"]["code"] == "forbidden"
    r = await harness.client.get(f"/api/v1/events/{eid}", headers=hr)
    assert r.status_code == 403


async def test_analyst_cannot_transition_events(harness: Harness, world: World) -> None:
    eid = await _event(harness, world.store_a)
    analyst = await harness.headers(world.users["analyst"])
    assert (await harness.client.get(f"/api/v1/events/{eid}", headers=analyst)).status_code == 200
    r = await harness.client.post(f"/api/v1/events/{eid}/transition", json={"to": "acknowledged"}, headers=analyst)
    assert r.status_code == 403 and r.json()["error"]["code"] == "forbidden"
    manager = await harness.headers(world.users["manager_a"])
    assert (await harness.client.post(f"/api/v1/events/{eid}/transition", json={"to": "acknowledged"}, headers=manager)).status_code == 200


async def test_admin_cannot_see_workforce_reports(harness: Harness, world: World) -> None:
    admin = await harness.headers(world.users["admin"])
    r = await harness.client.get(f"/api/v1/reports/workforce?store_id={world.store_a}", headers=admin)
    assert r.status_code == 403 and r.json()["error"]["code"] == "forbidden"
    hr = await harness.headers(world.users["hr"])
    assert (await harness.client.get(f"/api/v1/reports/workforce?store_id={world.store_a}", headers=hr)).status_code == 200


async def test_list_endpoints_filter_to_accessible_stores(harness: Harness, world: World) -> None:
    await _event(harness, world.store_a)
    await _event(harness, world.store_b)
    ma = await harness.headers(world.users["manager_a"])
    stores = (await harness.client.get("/api/v1/stores", headers=ma)).json()
    assert [s["id"] for s in stores] == [str(world.store_a)]
    page = (await harness.client.get("/api/v1/events", headers=ma)).json()
    assert {e["store_id"] for e in page["items"]} == {str(world.store_a)}
    # explicitly asking for store B silently filters it out
    page = (await harness.client.get(f"/api/v1/events?store_ids={world.store_b}", headers=ma)).json()
    assert page["items"] == []
    owner = await harness.headers(world.users["owner"])
    page = (await harness.client.get("/api/v1/events", headers=owner)).json()
    assert {e["store_id"] for e in page["items"]} == {str(world.store_a), str(world.store_b)}
    rules = (await harness.client.get("/api/v1/rules", headers=ma)).json()
    assert {r["store_id"] for r in rules} == {str(world.store_a)}


async def test_org_level_permissions(harness: Harness, world: World) -> None:
    ma = await harness.headers(world.users["manager_a"])
    assert (await harness.client.patch("/api/v1/org", json={"name": "X"}, headers=ma)).status_code == 403
    assert (await harness.client.get("/api/v1/users", headers=ma)).status_code == 403
    assert (await harness.client.get("/api/v1/audit-logs", headers=ma)).status_code == 403
    assert (await harness.client.put("/api/v1/retention", json={}, headers=ma)).status_code in (403, 422)
    admin = await harness.headers(world.users["admin"])
    assert (await harness.client.get("/api/v1/users", headers=admin)).status_code == 200
    assert (await harness.client.get("/api/v1/audit-logs", headers=admin)).status_code == 200
    r = await harness.client.post("/api/v1/stores", json={"name": "C", "code": "C"}, headers=ma)
    assert r.status_code == 403
    area = await harness.headers(world.users["area"])
    r = await harness.client.get("/api/v1/reports/comparison", headers=area)
    assert r.status_code == 200 and len(r.json()["stores"]) == 2
    r = await harness.client.get("/api/v1/reports/comparison", headers=ma)
    assert r.status_code == 403
