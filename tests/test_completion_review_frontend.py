"""Regression test for a frontend-only bug reported against the "Проверка сданных проектов" block
(public/index.html) after PR #16: GET /api/plan-source/completion-review answered correctly (200,
valid JSON with confirmed_months/pairs/complete/review/moved/warnings, 49 review + 2 moved + 0
complete in the production report this was filed against) but clicking "Проверить сданные по плану"
visibly did nothing - no table, no error, no console exception.

Root cause (confirmed by reading the code, not guessed): renderEngSubviewLists() skips re-rendering
#engImportView while DOM focus is still somewhere inside it
(`!(document.activeElement && im.contains(document.activeElement))`) - a focus-preservation guard
meant to avoid disrupting someone mid-typing in this same view's search/filter inputs. The clicked
button is itself inside that container and keeps focus for as long as its request is in flight (and
afterwards, until something else takes focus), so both the initial "Загрузка…" state and the actual
result, once the response arrives, were silently dropped on the floor - every single time, not just
intermittently. The fix (public/index.html's loadCompletionReview() and the completion-apply/confirm
handlers) blurs the active element immediately before each call to renderEngSubviewLists(), the same
pattern engSourceAction() already uses for its own buttons elsewhere in this exact view.

These tests drive the real dashboard in a real (headless) browser via
tests/fixtures/completion_review_browser.js, against a server seeded directly with a synthetic store
(bypassing Excel/plan_agent - completionRules.js's own module header says this feature works entirely
off already-synced data) that reproduces the reported composition: 49 review candidates (one of them
the "WEY 9X Защита пневмокомпрессора" project named in the ticket, seeded under its exact production
project_id), 2 moved, 0 complete.
"""
import json
import pathlib
import subprocess
import uuid

import requests

NOV, DEC = "2026-11", "2026-12"
WEY_PROJECT_ID = "a0bd7e82-36b8-4bda-ae2f-b4a19322daa2"
FIXTURE_SCRIPT = pathlib.Path(__file__).parent / "fixtures" / "completion_review_browser.js"


def _project(id_, data, version=1):
    return {"id": id_, "version": version, "record_category": "main_project", "data": data, "field_sources": {}}


def _activity(project_id, month):
    return {"id": str(uuid.uuid4()), "project_id": project_id, "plan_month": month, "removed_from_source": False}


def build_state():
    projects, activities = [], []

    # The control project named in the ticket, under its exact real project_id, as a "review"
    # candidate (same manufacturer+product, a different model text in December - a plausible rename
    # the rules cannot confirm automatically, same as a genuine WEY V9X/9X case elsewhere in this suite).
    wey_before = _project(WEY_PROJECT_ID, {"manufacturer": "WEY", "vehicle_model": "9X",
                                            "product_type": "Защита пневмокомпрессора",
                                            "project_name": "WEY 9X - Защита пневмокомпрессора",
                                            "work_status": "in_progress", "status": "development"})
    wey_after = _project(str(uuid.uuid4()), {"manufacturer": "WEY", "vehicle_model": "9X Pro",
                                              "product_type": "Защита пневмокомпрессора",
                                              "project_name": "WEY 9X Pro - Защита пневмокомпрессора",
                                              "work_status": "in_progress", "status": "development"})
    projects += [wey_before, wey_after]
    activities += [_activity(wey_before["id"], NOV), _activity(wey_after["id"], DEC)]

    for i in range(48):   # 48 more review candidates: 49 in total, matching the ticket's report
        m, prod = f"Maker{i % 10}", f"Product{i % 5}"
        before = _project(str(uuid.uuid4()), {"manufacturer": m, "vehicle_model": f"Old{i}", "product_type": prod,
                                               "project_name": f"{m} Old{i}", "work_status": "in_progress", "status": "development"})
        after = _project(str(uuid.uuid4()), {"manufacturer": m, "vehicle_model": f"New{i}", "product_type": prod,
                                              "project_name": f"{m} New{i}", "work_status": "in_progress", "status": "development"})
        projects += [before, after]
        activities += [_activity(before["id"], NOV), _activity(after["id"], DEC)]

    for i in range(2):   # 2 moved, matching the ticket
        m, model, prod = f"MovedMaker{i}", f"MovedModel{i}", f"MovedProduct{i}"
        before = _project(str(uuid.uuid4()), {"manufacturer": m, "vehicle_model": model, "product_type": prod,
                                               "project_name": f"{m} {model}", "work_status": "in_progress", "status": "development"})
        after = _project(str(uuid.uuid4()), {"manufacturer": m, "vehicle_model": model, "product_type": prod,
                                              "project_name": f"{m} {model}", "work_status": "in_progress", "status": "development"})
        projects += [before, after]
        activities += [_activity(before["id"], NOV), _activity(after["id"], DEC)]

    # Ordinary unaffected projects present in both months - 0 "complete" candidates, matching the
    # ticket, and gives the make/product filters more than one option to be meaningful. Kept large
    # enough (200) that the 51 "missing" projects above stay under the mass-change safety threshold
    # (missing >= 30% of that month's main_project total => treated as a likely incomplete import,
    # not a genuine mass hand-over - see MASS_CHANGE_FRACTION in completionRules.js): 51 of 251 is
    # ~20%, the same realistic proportion the real report this test reproduces had (51 of many more).
    for i in range(200):
        m, prod = f"Stable{i % 6}", f"StableProduct{i % 3}"
        p = _project(str(uuid.uuid4()), {"manufacturer": m, "vehicle_model": f"Model{i}", "product_type": prod,
                                          "project_name": f"{m} Model{i}", "work_status": "in_progress", "status": "development"})
        projects.append(p)
        activities += [_activity(p["id"], NOV), _activity(p["id"], DEC)]

    sync_runs = [
        {"id": str(uuid.uuid4()), "mode": "sync", "status": "Completed", "plan_month": NOV},
        {"id": str(uuid.uuid4()), "mode": "sync", "status": "Completed", "plan_month": DEC},
    ]
    return {
        "meta": {"format": "shturman-json", "schema_version": 1,
                 "created_at": "2026-12-01T00:00:00.000Z", "updated_at": "2026-12-01T00:00:00.000Z"},
        "projects": projects, "project_activities": activities, "sync_runs": sync_runs,
    }


def _seed(srv):
    srv.stop()
    srv.data_file.write_text(json.dumps(build_state(), ensure_ascii=False))
    srv.start()


def _run_browser(url, scenario):
    r = subprocess.run(["node", str(FIXTURE_SCRIPT), url, scenario], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, f"browser script failed:\nstdout={r.stdout}\nstderr={r.stderr}"
    return json.loads(r.stdout.strip().splitlines()[-1])


def test_api_reports_the_expected_data_the_ticket_was_filed_against(shturman):
    """Confirms the ticket's own diagnosis: the API side is fine. Isolates the bug to rendering."""
    _seed(shturman)
    p = requests.get(shturman.url + "/api/plan-source/completion-review", timeout=10).json()
    assert len(p["review"]) == 49
    assert len(p["moved"]) == 2
    assert len(p["complete"]) == 0
    assert any(i["project_id"] == WEY_PROJECT_ID for i in p["review"])
    assert all(k in p for k in ("confirmed_months", "pairs", "complete", "review", "moved", "warnings"))
    assert not p["warnings"]   # 51 missing out of 251 main_project rows stays under the mass-change threshold


def test_completion_review_table_renders_after_clicking_the_button(shturman):
    _seed(shturman)
    out = _run_browser(shturman.url, "happy_path")
    assert out["console_errors"] == [], out["console_errors"]
    assert any("Требуют проверки" in h for h in out["steps"]["first_render_headings"])
    assert out["steps"]["review_row_count"] == 49
    assert out["steps"]["complete_row_count"] == 0
    assert out["steps"]["wey_row_present"] is True
    assert "Перенесены" in (out["steps"]["moved_section_text"] or "")
    # search narrows the visible rows down to the one matching project
    assert out["steps"]["search_filtered_count"] == 1


def test_completion_review_reflects_a_repeat_click(shturman):
    """A second click ("Обновить") must refresh the panel again - the focus-trap bug this guards
    against would affect every click that leaves the button focused, not only the first."""
    _seed(shturman)
    out = _run_browser(shturman.url, "repeat_click")
    assert out["console_errors"] == [], out["console_errors"]
    assert out["steps"]["table_after_second_click"] is True
    assert out["steps"]["review_row_count_after_reload"] == 49


def test_completion_review_shows_an_error_message_not_a_blank_panel(shturman):
    _seed(shturman)
    out = _run_browser(shturman.url, "api_error")
    assert out["steps"]["table_appeared"] is False
    assert out["steps"]["has_error_text"] is True


def test_completion_review_confirm_flow_updates_the_panel(shturman):
    """End-to-end on this test's own throwaway server (never production): select the control
    project, acknowledge review, confirm via the existing completion-confirm endpoint, and see the
    panel actually reload to reflect it - rather than silently going stale."""
    _seed(shturman)
    out = _run_browser(shturman.url, "confirm_flow")
    assert out["console_errors"] == [], out["console_errors"]
    assert out["steps"]["wey_row_present_after_confirm"] is False
    assert "Готово" in (out["steps"]["panel_text_after_confirm"] or "")
