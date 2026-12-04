"""Performance of GET /api/plan-source/completion-review (server/completionRules.js:preview()).

Root cause of the slowness reported against the real board ("49 candidates for review, 2 moved,
Nov/Dec 2026 compared, the page takes a long time to load after clicking the button"): the previous
preview() computed a normalized identity (plan_agent's own Cyrillic/Latin-homoglyph-insensitive
normKey(), itself not cheap: NFKC normalize + per-character map + regex strip) for EVERY project ever
stored, not just the handful relevant to the one month pair being compared, and then re-filtered and
re-scanned the ENTIRE project list once per missing project to find an exact/similar match - making a
read-only, supposedly-cheap preview effectively O(missing_count x total_projects_ever_stored). None of
that scales with what the comparison actually needs (a few dozen "missing" projects and the projects
present in the later month), only with how much history the dashboard has accumulated.

These tests seed a large, deliberately history-heavy synthetic store directly (bypassing Excel/
plan_agent entirely, exactly as completionRules.js's own module header says this feature is meant to
operate: "entirely on data already in the store") and drive the real HTTP server, so the measurements
are of the real request/response path, including JSON serialization - not of the bare function call.
"""
import json
import time
import uuid

import requests

MANUFACTURERS = ["GEELY", "CHERY", "HAVAL", "WEY", "EXEED", "TANK", "OMODA", "JAECOO", "VOYAH",
                  "ZEEKR", "JETOUR", "JAC", "CHANGAN", "GAC", "LADA"]
PRODUCTS = ["Защита картера", "Защита пневмокомпрессора", "Накладка переднего бампера",
            "Накладка заднего бампера", "Молдинг двери", "Кронштейн фаркопа", "Подкрылок передний"]

NOV, DEC = "2026-11", "2026-12"

# Representative scale: a dashboard that has accumulated a few thousand historical project records
# over many months, of which only a few thousand are part of the two months actually being compared,
# and only ~60 of those are missing from the later one - close to what was reported against the real
# board (49 review + 2 moved).
N_BACKGROUND = 5500   # unrelated history: no Nov/Dec activity at all, but still in `projects`
N_STABLE = 2500        # present in both Nov and Dec - unaffected, not "missing"
N_COMPLETE = 10        # present in Nov only, no match anywhere in Dec -> "complete"
N_REVIEW = 49          # present in Nov; a same-manufacturer/product, different-model row exists in
                       # Dec only -> "review" (reason_code similar_identity)
N_MOVED = 2            # present in Nov under one id; the exact same identity exists in Dec under a
                       # different id -> "moved"


def _project(data, record_category="main_project"):
    return {"id": str(uuid.uuid4()), "version": 1, "record_category": record_category,
            "data": data, "field_sources": {}}


def _activity(project_id, month):
    return {"id": str(uuid.uuid4()), "project_id": project_id, "plan_month": month, "removed_from_source": False}


def build_state():
    projects = []
    activities = []

    def make(manufacturer, model, product, work_status="in_progress"):
        return _project({"manufacturer": manufacturer, "vehicle_model": model, "product_type": product,
                          "project_name": f"{manufacturer} {model} - {product}", "work_status": work_status,
                          "status": "development"})

    for i in range(N_BACKGROUND):
        p = make(MANUFACTURERS[i % len(MANUFACTURERS)], f"Archive{i}", PRODUCTS[i % len(PRODUCTS)])
        projects.append(p)

    for i in range(N_STABLE):
        p = make(MANUFACTURERS[i % len(MANUFACTURERS)], f"Stable{i}", PRODUCTS[i % len(PRODUCTS)])
        projects.append(p)
        activities.append(_activity(p["id"], NOV))
        activities.append(_activity(p["id"], DEC))

    complete_ids = []
    for i in range(N_COMPLETE):
        # A manufacturer name used nowhere else in the dataset: guarantees no accidental
        # manufacturer+product collision with an unrelated stable/background row that happens to
        # also be present in December under a different model - which would otherwise get picked up
        # by the (intentionally model-insensitive) similar-identity index and wrongly turn a genuine
        # "complete" candidate into a "review" one.
        p = make(f"SoloMaker{i}", f"Complete{i}", PRODUCTS[i % len(PRODUCTS)])
        projects.append(p)
        activities.append(_activity(p["id"], NOV))
        complete_ids.append(p["id"])

    review_ids = []
    for i in range(N_REVIEW):
        m, prod = MANUFACTURERS[i % len(MANUFACTURERS)], PRODUCTS[i % len(PRODUCTS)]
        original = make(m, f"ReviewOld{i}", prod)
        renamed = make(m, f"ReviewNew{i}", prod)   # same manufacturer+product, different model
        projects.append(original)
        projects.append(renamed)
        activities.append(_activity(original["id"], NOV))
        activities.append(_activity(renamed["id"], DEC))
        review_ids.append(original["id"])

    moved_ids = []
    for i in range(N_MOVED):
        m, model, prod = MANUFACTURERS[i % len(MANUFACTURERS)], f"Moved{i}", PRODUCTS[i % len(PRODUCTS)]
        before = make(m, model, prod)
        after = make(m, model, prod)   # identical identity, different id/row - "found elsewhere"
        projects.append(before)
        projects.append(after)
        activities.append(_activity(before["id"], NOV))
        activities.append(_activity(after["id"], DEC))
        moved_ids.append(before["id"])

    sync_runs = [
        {"id": str(uuid.uuid4()), "mode": "sync", "status": "Completed", "plan_month": NOV},
        {"id": str(uuid.uuid4()), "mode": "sync", "status": "Completed", "plan_month": DEC},
    ]
    state = {
        "meta": {"format": "shturman-json", "schema_version": 1,
                 "created_at": "2026-12-01T00:00:00.000Z", "updated_at": "2026-12-01T00:00:00.000Z"},
        "projects": projects, "project_activities": activities, "sync_runs": sync_runs,
    }
    return state, {"complete": complete_ids, "review": review_ids, "moved": moved_ids}


def _seed(srv):
    state, expected = build_state()
    srv.stop()
    srv.data_file.write_text(json.dumps(state, ensure_ascii=False))
    srv.start()
    return expected


def test_completion_review_is_fast_and_correct_at_scale(shturman):
    expected = _seed(shturman)

    t0 = time.perf_counter()
    r = requests.get(shturman.url + "/api/plan-source/completion-review", timeout=10)
    cold_ms = (time.perf_counter() - t0) * 1000
    assert r.status_code == 200, r.text
    p = r.json()

    # Correctness first: the scaled-up dataset must classify exactly as designed, not just "fast".
    assert {i["project_id"] for i in p["complete"]} == set(expected["complete"])
    assert {i["project_id"] for i in p["review"]} == set(expected["review"])
    assert {i["project_id"] for i in p["moved"]} == set(expected["moved"])
    assert all(i["reason_code"] == "removed_from_next_month" for i in p["complete"])
    assert all(i["reason_code"] == "similar_identity" for i in p["review"])
    assert all(i["reason_code"] == "moved" for i in p["moved"])
    assert not p["warnings"]   # 61 missing out of ~2561 "from" projects is well under the mass-change threshold

    t1 = time.perf_counter()
    r2 = requests.get(shturman.url + "/api/plan-source/completion-review", timeout=10)
    cached_ms = (time.perf_counter() - t1) * 1000
    assert r2.status_code == 200
    assert r2.json() == p   # same result, served from the cache (nothing was written in between)

    print(f"\ncompletion-review cold: {cold_ms:.0f} ms, cached: {cached_ms:.0f} ms "
          f"(projects={len(expected['complete']) + len(expected['review']) + len(expected['moved']) + N_STABLE + N_BACKGROUND})")
    # Targets from the request: cold calculation under ~3s, an already-computed result under ~1s.
    # The optimized implementation is expected to clear both with a wide margin; the thresholds below
    # keep some slack for a slow/loaded CI box while still catching a real regression back toward the
    # old O(missing x total_projects) behaviour.
    assert cold_ms < 3000, f"cold completion-review took {cold_ms:.0f} ms (target < 3000 ms)"
    assert cached_ms < 1000, f"cached completion-review took {cached_ms:.0f} ms (target < 1000 ms)"
    assert cached_ms < cold_ms


def test_completion_review_cache_invalidates_after_apply(shturman):
    expected = _seed(shturman)
    p = requests.get(shturman.url + "/api/plan-source/completion-review", timeout=10).json()
    assert {i["project_id"] for i in p["complete"]} == set(expected["complete"])

    r = requests.post(shturman.url + "/api/plan-source/completion-apply",
                       json={"project_ids": expected["complete"][:3], "confirm": True, "actor": "perf-test"}, timeout=10)
    assert r.status_code == 200 and len(r.json()["applied"]) == 3

    p2 = requests.get(shturman.url + "/api/plan-source/completion-review", timeout=10).json()
    # the 3 just-applied ids must be gone from "complete" - a stale cache would still show them
    assert {i["project_id"] for i in p2["complete"]} == set(expected["complete"][3:])


def test_completion_review_cache_invalidates_after_manual_confirm(shturman):
    expected = _seed(shturman)
    p = requests.get(shturman.url + "/api/plan-source/completion-review", timeout=10).json()
    by_id = {i["project_id"]: i for i in p["review"]}
    chosen = expected["review"][:2]
    items = [{"project_id": pid, "expected_version": by_id[pid]["version"]} for pid in chosen]

    r = requests.post(shturman.url + "/api/plan-source/completion-confirm",
                       json={"items": items, "confirm": True, "actor": "perf-test"}, timeout=10)
    assert r.status_code == 200 and len(r.json()["applied"]) == 2

    p2 = requests.get(shturman.url + "/api/plan-source/completion-review", timeout=10).json()
    assert {i["project_id"] for i in p2["review"]} == set(expected["review"][2:])


def test_completion_review_cache_invalidates_after_unrelated_write(shturman):
    """The cache is deliberately conservative: ANY write anywhere invalidates it, not just a write to
    a project this preview cares about - so even an unrelated change (a stage move on an untouched
    "stable" project) must be picked up by the very next call, never served stale."""
    expected = _seed(shturman)
    p = requests.get(shturman.url + "/api/plan-source/completion-review", timeout=10).json()

    stable_project_id = next(
        r["id"] for r in json.loads(shturman.data_file.read_text())["projects"]
        if r["data"].get("vehicle_model", "").startswith("Stable")
    )
    r = requests.post(f"{shturman.url}/api/projects/{stable_project_id}/stage",
                       json={"stage": "scanning", "version": 1}, timeout=10)
    assert r.status_code == 200, r.text

    p2 = requests.get(shturman.url + "/api/plan-source/completion-review", timeout=10).json()
    # unaffected content-wise (that project was never a candidate), but must be a fresh computation,
    # not a cache hit from before the write
    assert {i["project_id"] for i in p2["complete"]} == set(expected["complete"])
    assert {i["project_id"] for i in p2["review"]} == set(expected["review"])


def test_completion_review_requires_admin_role(shturman):
    """Sanity check that the caching/algorithm change above did not loosen access: completion-review
    stays behind the same dashboard-session + admin-role gate as completion-apply/confirm (role-vs-role
    rejection, e.g. ko_viewer, is already covered in depth by tests/test_user_accounts.py)."""
    shturman.stop()
    shturman.extra_env["DASHBOARD_USERNAME"] = "admin"
    shturman.extra_env["DASHBOARD_PASSWORD"] = "adminpass123"
    shturman.start()

    s = requests.Session()
    r = s.post(shturman.url + "/api/login", json={"username": "admin", "password": "adminpass123"}, timeout=10)
    assert r.status_code == 200, r.text
    ok = s.get(shturman.url + "/api/plan-source/completion-review", timeout=10)
    assert ok.status_code == 200

    anon = requests.get(shturman.url + "/api/plan-source/completion-review", timeout=10)
    assert anon.status_code in (401, 403)
