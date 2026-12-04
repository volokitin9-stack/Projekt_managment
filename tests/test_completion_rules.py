"""Rule B of the KO completion policy: a project present in a confirmed month but absent from the
next confirmed month counts as handed over (server/completionRules.js). Operates purely on already-
synced data - these tests drive it through two real, approved monthly syncs (reusing the harness
from test_monthly_profile.py) and then call the new /api/plan-source/completion-review (preview) and
/api/plan-source/completion-apply (apply) endpoints directly, exactly as an administrator would.
"""
import openpyxl
import pytest
import requests

import make_fixtures

pytestmark = pytest.mark.usefixtures("backend")


def projects(url):
    return requests.get(url + "/api/projects").json()


def _month_workbook(path, sheet_name, tasks):
    wb = openpyxl.Workbook()
    ws = wb.create_sheet(sheet_name)
    make_fixtures.write_month_sheet(ws, tasks)
    wb.save(path)


def _sync_month(agent, backend, path, month, label):
    first = agent.receive(path, "cli", label, target_month=month)
    if first.status == "Approval required (dry run)":
        agent.store.approve("pytest")
        synced = agent.receive(path, "cli", label, target_month=month)
        assert synced.status == "Completed", synced.text
        return synced
    assert first.status == "Completed", first.text
    return first


def preview(backend):
    return requests.get(f"{backend}/api/plan-source/completion-review").json()


def apply(backend, ids, actor="tester"):
    r = requests.post(f"{backend}/api/plan-source/completion-apply", json={"project_ids": ids, "confirm": True, "actor": actor})
    assert r.status_code == 200, r.text
    return r.json()


def confirm_manual(backend, items, actor="tester"):
    r = requests.post(f"{backend}/api/plan-source/completion-confirm", json={"items": items, "confirm": True, "actor": actor})
    assert r.status_code == 200, r.text
    return r.json()


def _find(items, **kw):
    return next((i for i in items if all(i.get(k) == v for k, v in kw.items())), None)


def test_wey_v9x_disappears_next_month_and_is_completed(tmp_path, backend, make_agent):
    nov = tmp_path / "nov.xlsx"
    dec = tmp_path / "dec.xlsx"
    _month_workbook(nov, "Ноябрь", [
        make_fixtures._task("Петров", "CIS", "ЗК", 1, "WEY", "V9X", "Защита картера",
                            "Разработать", "Разработка", "Разработка", fact=5),
    ])
    _month_workbook(dec, "Декабрь", [
        make_fixtures._task("Сидоров", "CIS", "ЗК", 1, "Chery", "Tiggo 4", "Защита картера",
                            "Разработать", "Разработка", "Разработка"),
    ])
    agent = make_agent(backend)
    _sync_month(agent, backend, nov, "2026-11", "nov.xlsx")
    wey = next(p for p in projects(backend) if p["manufacturer"] == "WEY")
    assert not wey.get("completion_confirmed")

    _sync_month(agent, backend, dec, "2026-12", "dec.xlsx")
    assert not next(p for p in projects(backend) if p["manufacturer"] == "WEY").get("completion_confirmed")

    p = preview(backend)
    assert {"2026-11", "2026-12"} <= set(p["confirmed_months"])
    assert {"from": "2026-11", "to": "2026-12"} in p["pairs"]
    hit = _find(p["complete"], project_id=wey["id"])
    assert hit and hit["last_seen_month"] == "2026-11" and hit["missing_from_month"] == "2026-12"
    assert not p["review"] and not p["moved"]

    result = apply(backend, [wey["id"]])
    assert result["applied"] and result["applied"][0]["project_id"] == wey["id"]
    wey2 = next(p for p in projects(backend) if p["manufacturer"] == "WEY")
    assert wey2["completion_confirmed"] is True
    assert wey2["completion_reason"] == "removed_from_next_month"
    assert wey2["completion_last_seen_month"] == "2026-11"
    assert wey2["completion_detected_at"]
    assert not wey2.get("actual_completion_date")              # never a fabricated completion date

    rq = requests.get(f"{backend}/api/review-queue?kind=completion_event").json()
    assert any(r["payload"]["project_id"] == wey["id"] for r in rq)


def test_renamed_project_is_not_auto_completed(tmp_path, backend, make_agent):
    nov = tmp_path / "nov.xlsx"
    dec = tmp_path / "dec.xlsx"
    _month_workbook(nov, "Ноябрь", [
        make_fixtures._task("Петров", "CIS", "ЗК", 1, "WEY", "V9X", "Защита картера",
                            "Разработать", "Разработка", "Разработка"),
    ])
    _month_workbook(dec, "Декабрь", [
        make_fixtures._task("Петров", "CIS", "ЗК", 1, "WEY", "V9X Pro", "Защита картера",
                            "Разработать", "Разработка", "Разработка"),
    ])
    agent = make_agent(backend)
    _sync_month(agent, backend, nov, "2026-11", "nov.xlsx")
    old_id = next(p for p in projects(backend) if p["vehicle_model"] == "V9X")["id"]
    _sync_month(agent, backend, dec, "2026-12", "dec.xlsx")

    p = preview(backend)
    assert not _find(p["complete"], project_id=old_id)
    hit = _find(p["review"], project_id=old_id)
    assert hit and "V9X Pro" in (hit.get("similar_project_name") or "")
    # applying it anyway is refused - it is not in the complete list
    result = apply(backend, [old_id])
    assert result["skipped"] == [old_id] and not result["applied"]


def test_moved_to_additional_work_is_not_completed(tmp_path, backend, make_agent):
    nov = tmp_path / "nov.xlsx"
    dec = tmp_path / "dec.xlsx"
    _month_workbook(nov, "Ноябрь", [
        make_fixtures._task("Петров", "CIS", "ЗК", 1, "WEY", "V9X", "Защита картера",
                            "Разработать", "Разработка", "Разработка"),
    ])
    agent = make_agent(backend)
    _sync_month(agent, backend, nov, "2026-11", "nov.xlsx")
    old_id = next(p for p in projects(backend) if p["vehicle_model"] == "V9X")["id"]

    # December: WEY V9X continues, but as an explicit "ДОП РАБОТЫ" (additional_work) assignment -
    # built directly (not through write_month_sheet's own fixed extra-work rows) so its
    # manufacturer/model/product text matches November's main-section project exactly.
    wb2 = openpyxl.Workbook()
    ws2 = wb2.create_sheet("Декабрь")
    for j, h in enumerate(make_fixtures.MONTH_HEADER, start=1):
        ws2.cell(1, j, h)
    col = {h: j for j, h in enumerate(make_fixtures.MONTH_HEADER, start=1)}
    ws2.cell(2, col["КО"], "Сидоров"); ws2.cell(2, col["Марка"], "Chery"); ws2.cell(2, col["Модель"], "Tiggo 4")
    ws2.cell(2, col["Продукт/Задача"], "Защита картера"); ws2.cell(2, col["План на месяц"], "Разработать")
    ws2.cell(2, col["Стадия проекта"], "Разработка"); ws2.cell(2, col["Группа задач"], "Разработка")
    ws2.cell(3, col["КО"], "ДОП РАБОТЫ")
    ws2.cell(4, col["КО"], "Петров"); ws2.cell(4, col["Марка"], "WEY"); ws2.cell(4, col["Модель"], "V9X")
    ws2.cell(4, col["Продукт/Задача"], "Защита картера"); ws2.cell(4, col["Факт месяц"], 2)
    wb2.save(dec)

    _sync_month(agent, backend, dec, "2026-12", "dec.xlsx")
    p = preview(backend)
    assert not _find(p["complete"], project_id=old_id)
    assert not _find(p["review"], project_id=old_id)
    moved = _find(p["moved"], project_id=old_id)
    assert moved and moved["found_as_category"] == "additional_work"


def test_incomplete_month_plan_is_never_compared(tmp_path, backend, make_agent):
    nov = tmp_path / "nov.xlsx"
    _month_workbook(nov, "Ноябрь", [
        make_fixtures._task("Петров", "CIS", "ЗК", 1, "WEY", "V9X", "Защита картера",
                            "Разработать", "Разработка", "Разработка"),
    ])
    agent = make_agent(backend)
    _sync_month(agent, backend, nov, "2026-11", "nov.xlsx")
    p = preview(backend)
    assert p["confirmed_months"] == ["2026-11"]
    assert p["pairs"] == [] and p["complete"] == [] and p["review"] == []


def test_reapply_is_idempotent_and_reappearance_goes_to_review(tmp_path, backend, make_agent):
    nov = tmp_path / "nov.xlsx"
    dec = tmp_path / "dec.xlsx"
    jan = tmp_path / "jan.xlsx"
    _month_workbook(nov, "Ноябрь", [
        make_fixtures._task("Петров", "CIS", "ЗК", 1, "WEY", "V9X", "Защита картера",
                            "Разработать", "Разработка", "Разработка"),
    ])
    _month_workbook(dec, "Декабрь", [
        make_fixtures._task("Сидоров", "CIS", "ЗК", 1, "Chery", "Tiggo 4", "Защита картера",
                            "Разработать", "Разработка", "Разработка"),
    ])
    agent = make_agent(backend)
    _sync_month(agent, backend, nov, "2026-11", "nov.xlsx")
    wey_id = next(p for p in projects(backend) if p["manufacturer"] == "WEY")["id"]
    _sync_month(agent, backend, dec, "2026-12", "dec.xlsx")

    r1 = apply(backend, [wey_id])
    assert r1["applied"] and not r1["skipped"]
    before = requests.get(f"{backend}/api/review-queue?kind=completion_event&all=1").json()

    # re-running apply with the SAME id a second time: already completed, nothing to do, no duplicate event
    r2 = apply(backend, [wey_id])
    assert r2["skipped"] == [wey_id] and not r2["applied"]
    after = requests.get(f"{backend}/api/review-queue?kind=completion_event&all=1").json()
    assert len(after) == len(before)

    # January's confirmed plan brings WEY V9X back - must not silently reopen it
    _month_workbook(jan, "Январь", [
        make_fixtures._task("Петров", "CIS", "ЗК", 1, "WEY", "V9X", "Защита картера",
                            "Разработать", "Разработка", "Разработка", fact=3),
    ])
    jan_run = _sync_month(agent, backend, jan, "2027-01", "jan.xlsx")
    rep = {x["project"]: x for x in jan_run.report["projects"]}
    assert rep["WEY V9X Защита картера"]["change_type"] == "review"
    wey_after = next(p for p in projects(backend) if p["manufacturer"] == "WEY")
    assert wey_after["completion_confirmed"] is True            # kept, not reopened
    assert wey_after["id"] == wey_id


def test_manual_override_is_respected(tmp_path, backend, make_agent):
    nov = tmp_path / "nov.xlsx"
    dec = tmp_path / "dec.xlsx"
    _month_workbook(nov, "Ноябрь", [
        make_fixtures._task("Петров", "CIS", "ЗК", 1, "WEY", "V9X", "Защита картера",
                            "Разработать", "Разработка", "Разработка"),
    ])
    _month_workbook(dec, "Декабрь", [
        make_fixtures._task("Сидоров", "CIS", "ЗК", 1, "Chery", "Tiggo 4", "Защита картера",
                            "Разработать", "Разработка", "Разработка"),
    ])
    agent = make_agent(backend)
    _sync_month(agent, backend, nov, "2026-11", "nov.xlsx")
    wey = next(p for p in projects(backend) if p["manufacturer"] == "WEY")
    # simulate a person deciding, via a manual field edit, that this project is NOT actually done
    r = requests.patch(f"{backend}/api/projects/{wey['id']}", json={"completion_confirmed": False, "version": wey["version"]})
    assert r.status_code == 200

    _sync_month(agent, backend, dec, "2026-12", "dec.xlsx")
    p = preview(backend)
    assert not _find(p["complete"], project_id=wey["id"])
    assert not _find(p["review"], project_id=wey["id"])


def test_mass_disappearance_is_flagged_not_auto_completed(tmp_path, backend, make_agent):
    nov_tasks = [make_fixtures._task("Петров", "CIS", "ЗК", 1, f"Marque{i}", f"Model{i}", "Защита картера",
                                     "Разработать", "Разработка", "Разработка") for i in range(5)]
    nov = tmp_path / "nov.xlsx"
    dec = tmp_path / "dec.xlsx"
    _month_workbook(nov, "Ноябрь", nov_tasks)
    _month_workbook(dec, "Декабрь", [
        make_fixtures._task("Сидоров", "CIS", "ЗК", 1, "Marque0", "Model0", "Защита картера",
                            "Разработать", "Разработка", "Разработка"),
    ])
    agent = make_agent(backend)
    _sync_month(agent, backend, nov, "2026-11", "nov.xlsx")
    _sync_month(agent, backend, dec, "2026-12", "dec.xlsx")
    p = preview(backend)
    assert p["warnings"], "a 4-out-of-5 disappearance must be flagged, not silently trusted"
    assert not p["complete"]
    assert len(p["review"]) == 4


# ------------------------------------------------------------- manual confirmation of "review" items
# completion-apply() only ever reads from preview()'s "complete" list - it has no way to confirm a
# "review" candidate. completion-confirm is the dedicated, separate endpoint for that (admin UI's
# "Проверка сданных проектов" block, PR with the review-queue widget).

def test_manual_confirm_accepts_a_review_candidate(tmp_path, backend, make_agent):
    nov = tmp_path / "nov.xlsx"
    dec = tmp_path / "dec.xlsx"
    _month_workbook(nov, "Ноябрь", [
        make_fixtures._task("Петров", "CIS", "ЗК", 1, "WEY", "V9X", "Защита пневмокомпрессора",
                            "Разработать", "Разработка", "Разработка"),
    ])
    _month_workbook(dec, "Декабрь", [
        make_fixtures._task("Петров", "CIS", "ЗК", 1, "WEY", "V9X Pro", "Защита пневмокомпрессора",
                            "Разработать", "Разработка", "Разработка"),
    ])
    agent = make_agent(backend)
    _sync_month(agent, backend, nov, "2026-11", "nov.xlsx")
    wey = next(p for p in projects(backend) if p["vehicle_model"] == "V9X")
    _sync_month(agent, backend, dec, "2026-12", "dec.xlsx")

    # completion-apply must refuse it - it is a "review" candidate, not "complete"
    r = apply(backend, [wey["id"]])
    assert r["skipped"] == [wey["id"]] and not r["applied"]

    p = preview(backend)
    hit = _find(p["review"], project_id=wey["id"])
    assert hit

    # an administrator looks at it and explicitly confirms it anyway, with the version they last saw
    result = confirm_manual(backend, [{"project_id": wey["id"], "expected_version": hit["version"]}], actor="admin1")
    assert result["applied"] and result["applied"][0]["project_id"] == wey["id"]
    assert result["applied"][0]["confirmed_by"] == "admin1"
    wey2 = next(p for p in projects(backend) if p["id"] == wey["id"])
    assert wey2["completion_confirmed"] is True
    assert not wey2.get("actual_completion_date")               # never fabricated

    history = requests.get(f"{backend}/api/projects/{wey['id']}/history").json()
    hit_hist = next(h for h in history if h["action"] == "updated:completion_confirmed")
    assert hit_hist["source"] == "manual" and hit_hist["actor"] == "admin1"

    rq = requests.get(f"{backend}/api/review-queue?kind=completion_event&all=1").json()
    ev = next(r for r in rq if r["payload"]["project_id"] == wey["id"])
    assert ev["payload"]["manual"] is True and ev["payload"]["confirmed_by"] == "admin1"


def test_manual_confirm_rejects_stale_version(tmp_path, backend, make_agent):
    nov = tmp_path / "nov.xlsx"
    dec = tmp_path / "dec.xlsx"
    _month_workbook(nov, "Ноябрь", [
        make_fixtures._task("Петров", "CIS", "ЗК", 1, "WEY", "V9X", "Защита пневмокомпрессора",
                            "Разработать", "Разработка", "Разработка"),
    ])
    _month_workbook(dec, "Декабрь", [
        make_fixtures._task("Петров", "CIS", "ЗК", 1, "WEY", "V9X Pro", "Защита пневмокомпрессора",
                            "Разработать", "Разработка", "Разработка"),
    ])
    agent = make_agent(backend)
    _sync_month(agent, backend, nov, "2026-11", "nov.xlsx")
    wey = next(p for p in projects(backend) if p["vehicle_model"] == "V9X")
    _sync_month(agent, backend, dec, "2026-12", "dec.xlsx")

    # the admin's screen is stale: pass an expected_version one behind the real one
    stale_version = next(p for p in projects(backend) if p["id"] == wey["id"])["version"] - 1
    result = confirm_manual(backend, [{"project_id": wey["id"], "expected_version": stale_version}])
    assert result["skipped"] and result["skipped"][0]["reason"] == "stale_version"
    assert not result["applied"]
    wey_after = next(p for p in projects(backend) if p["id"] == wey["id"])
    assert not wey_after.get("completion_confirmed")


def test_manual_confirm_rejects_a_project_no_longer_a_candidate(tmp_path, backend, make_agent):
    nov = tmp_path / "nov.xlsx"
    dec = tmp_path / "dec.xlsx"
    _month_workbook(nov, "Ноябрь", [
        make_fixtures._task("Петров", "CIS", "ЗК", 1, "WEY", "V9X", "Защита пневмокомпрессора",
                            "Разработать", "Разработка", "Разработка"),
    ])
    _month_workbook(dec, "Декабрь", [
        make_fixtures._task("Сидоров", "CIS", "ЗК", 1, "Chery", "Tiggo 4", "Защита картера",
                            "Разработать", "Разработка", "Разработка"),
    ])
    agent = make_agent(backend)
    _sync_month(agent, backend, nov, "2026-11", "nov.xlsx")
    wey = next(p for p in projects(backend) if p["manufacturer"] == "WEY")
    _sync_month(agent, backend, dec, "2026-12", "dec.xlsx")

    # WEY V9X is genuinely gone (the "complete" list, not "review") - completion-confirm still
    # accepts it (an admin may prefer the explicit path for anything), but an ID that is in neither
    # list at all must be refused outright
    result = confirm_manual(backend, [{"project_id": "00000000-0000-0000-0000-000000000000"}])
    assert result["skipped"] and result["skipped"][0]["reason"] == "not_a_candidate"
    assert not result["applied"]

    # once genuinely applied via the normal "complete" path, confirming it again manually is also refused
    apply(backend, [wey["id"]])
    result2 = confirm_manual(backend, [{"project_id": wey["id"]}])
    assert result2["skipped"] and result2["skipped"][0]["reason"] == "not_a_candidate"
