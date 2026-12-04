"""Monthly work-plan profile (structure of the department's real workbook; synthetic content)."""
import hashlib
from datetime import date

import openpyxl
import pytest
import requests

import make_fixtures
from plan_agent.config import load_vocabulary
from plan_agent.pipeline import analyze_file

KEY = "secret-test-key"


@pytest.fixture(scope="module")
def wb(tmp_path_factory):
    d = tmp_path_factory.mktemp("monthly")
    make_fixtures.make_monthly_workbook(d / "work_plan_2026.xlsx", 1)
    make_fixtures.make_monthly_workbook(d / "work_plan_2026_v2.xlsx", 2)
    make_fixtures.make_monthly_workbook(d / "two_novembers_2026.xlsx", 1, duplicate_november=True)
    make_fixtures.make_monthly_workbook(d / "work_plan_2026_dec.xlsx", 1, december=True)
    return d


def run(path, month="2026-11", approved=None):
    return analyze_file(path, load_vocabulary(), approved, display_name=path.name, target_month=month)


def one(a, name, category="main_project"):
    found = [r for r in a.records if r.project_name == name and r.record_category == category]
    assert len(found) == 1, (name, [r.project_name for r in a.records])
    return found[0]


# --------------------------------------------------------------------------- sheet selection
def test_selects_only_november_sheet(wb):
    a = run(wb / "work_plan_2026.xlsx")
    p = a.profile
    assert p.analysis["source_sheet"] == "Ноябрь" and not p.blocking
    roles = {s["name"]: s["role"] for s in p.analysis["sheets"]}
    assert roles["Сводная Ноябрь"] == "target_month_derived_summary" and roles["Октябрь"] == "other_month_plan"
    assert not any("Tiggo 9" in (r.project_name or "") for r in a.records)
    assert all(r.source_sheet == "Ноябрь" and r.last_plan_month == "2026-11" for r in a.records)


def test_month_is_configurable_and_auto(wb):
    a = run(wb / "work_plan_2026.xlsx", month="2026-10")
    assert a.profile.analysis["source_sheet"] == "Октябрь"
    assert [r.project_name for r in a.records if r.record_category == "main_project"] == \
        ["Chery Tiggo 9 Защита картера"]
    from plan_agent.profiles.monthly_plan import resolve_month
    assert resolve_month("auto", {}, today=date(2026, 11, 9)) == (2026, 11)
    assert resolve_month(None, {"target_month": "auto"}, today=date(2027, 1, 3)) == (2027, 1)


def test_two_november_plan_sheets_block_synchronisation(wb):
    a = run(wb / "two_novembers_2026.xlsx")
    assert a.profile.analysis["source_sheet"] is None
    assert "several worksheets look like the ноябрь plan" in a.profile.blocking[0]


def test_year_mismatch_is_flagged(wb):
    assert any("year" in b for b in run(wb / "work_plan_2026.xlsx", month="2027-11").profile.blocking)


# --------------------------------------------------------------------------- categories & accounting
def test_three_categories_and_every_row_accounted(wb):
    a = run(wb / "work_plan_2026.xlsx")
    cats = {c: [r for r in a.records if r.record_category == c] for c in ("main_project", "additional_work",
                                                                          "backlog")}
    aw = {r.project_name: r for r in cats["additional_work"]}
    assert set(aw) == {"Упаковка защит", "Техподдержка"}       # ДОП РАБОТЫ + planned operational work
    assert aw["Упаковка защит"].assigned_engineer == "Иванов"
    assert aw["Упаковка защит"].extra_attributes["actual_hours"] == 3
    bl = cats["backlog"][0]
    assert bl.project_name == "JETOUR X50 Сетки" and bl.extra_attributes["scheduling_note"] == "На Август"
    assert bl.project_status is None and bl.current_stage is None          # not active, never "done"
    an = a.profile.analysis
    covered = {row for r in a.records for row in r.source_rows}
    assert not [row for row in an["nonempty_rows"] if row not in covered and row not in an["ledger"]]
    assert sum(len(r.source_rows) for r in a.records) == len(covered)         # no row counted twice
    assert any(v["kind"] == "empty_placeholder" for v in an["ledger"].values())
    ids = [r.external_project_id for r in a.records if r.external_project_id]
    assert len(ids) == len(set(ids))


def test_identity_cycles_kits_and_review(wb):
    a = run(wb / "work_plan_2026.xlsx")
    honda = one(a, "Honda CR-V (1995-2001) Защита картера+КПП")
    assert [x.details["cycle"] for x in honda.activities] == [1, 1, 1, 2, 2, 2]
    assert [x.details["sequence"] for x in honda.activities] == [1, 2, 3, 4, 5, 6]
    shtamp = [r for r in a.records if r.project_name == "Проверка, перевод штампованых защит"]
    assert len(shtamp) == 2 and all(r.needs_review() for r in shtamp)          # never merged
    tech = one(a, "Техподдержка", "additional_work")         # operational, moved to Additional Work
    assert not tech.needs_review() and tech.assigned_engineer == "Иванов"
    assert tech.source_rows == [tech.activities[0].source_row] and tech.extra_attributes["source_section"]
    assert tech.external_project_id.startswith("AW-")
    assert one(a, "GAC S9 Комплект защит").external_project_id.startswith("PRJ-")


# --------------------------------------------------------------------------- engineers, priority, progress
def test_engineers_are_design_engineers_only(wb):
    a = run(wb / "work_plan_2026.xlsx")
    gac = one(a, "GAC S9 Комплект защит")
    assert gac.assigned_engineer == "Иванов"
    assert gac.activities[0].details["assignee"] == "Орлов/Соколов"            # fit team on the activity
    fit_only = one(a, "Tenet T4 Защита картера")
    assert fit_only.assigned_engineer is None and fit_only.activities[0].details["assignee"] == "Орлов/Соколов"
    audi = one(a, "AUDI A5 long Комплект защит")
    assert audi.needs_review() and audi.assigned_engineer is None
    assert audi.activities[0].details["assignee_original"] == "Н"


def test_priorities(wb):
    a = run(wb / "work_plan_2026.xlsx")
    assert one(a, "GAC S9 Комплект защит").priority == "high"
    assert one(a, "Honda CR-V (1995-2001) Защита картера+КПП").priority == "low"
    lynk = one(a, "Lynk & Co 900 Комплект защит")
    assert lynk.priority is None and lynk.extra_attributes["priority_original"] == "0"
    assert any(i.code == "priority_undefined" for i in lynk.issues) and not lynk.needs_review()


def test_no_completion_from_hours_or_ok(wb):
    a = run(wb / "work_plan_2026.xlsx")
    belgee = one(a, "Belgee X80 (P145) Защита батареи")
    x = belgee.activities[0]
    assert x.details["items_ok"] == "1" and x.details["actual_hours"] == x.details["planned_hours"] == 4
    assert x.details["progress_status"] == "in_progress" and x.details["effort_ratio"] == 1.0
    assert belgee.project_status == "in_progress"
    assert all(xx.details["progress_status"] != "done" for r in a.records for xx in r.activities)
    assert all(r.project_status != "completed" for r in a.records)
    assert belgee.article_number == "XX10TEST01"
    # the "ОК"=1 here sits on a "1С" task inside "Серия перевод", not on the "Оформление" row itself -
    # confirmed rule below only ever looks at the literal "Оформление"/"Выгрузка в PDM" evidence.
    # Belgee's actual "Оформление" row (its second activity) carries no "ОК": explicit False, not None.
    assert belgee.activities[1].details["task_group"] == "Выгрузка в PDM"
    assert belgee.completion_confirmed is False


# --------------------------------------------------------------------------- confirmed КО completion rule
def _one_project_workbook(path, ok_value, measurement_fact=0, model="S11"):
    """Single main-project row pair: an unfinished measurement activity + the "Оформление"/"Выгрузка
    в PDM" row whose "ОК" column drives the confirmed completion rule (config/workflow_automation.json,
    docs/KO_COMPLETION_STATUS.md)."""
    wb = openpyxl.Workbook()
    nov = wb.create_sheet("Ноябрь")
    make_fixtures.write_month_sheet(nov, [
        make_fixtures._task("Петров", "CIS", "ЗК", 1, "GAC", model, "Защита картера",
                            "Примерить", "Примерка", "Замеры", fact=measurement_fact),
        make_fixtures._task("Петров", "CIS", "ЗК", 1, "GAC", model, "Защита картера",
                            "Прочее", "Оформление", "Выгрузка в PDM", ok=ok_value, plan=1),
    ])
    wb.save(path)


def test_documentation_ok_confirms_completion_and_resync_is_idempotent(tmp_path, backend, make_agent):
    v1 = tmp_path / "ok_v1.xlsx"
    _one_project_workbook(v1, ok_value=1, measurement_fact=5)      # measurement is IN PROGRESS, not done
    agent = make_agent(backend)
    first = agent.receive(v1, "cli", v1.name, target_month="2026-11")
    assert first.status == "Approval required (dry run)"
    agent.store.approve("pytest")
    synced = agent.receive(v1, "cli", v1.name, target_month="2026-11")
    assert synced.status == "Completed"

    def gac_of(db):
        rows = [r for r in db if r["manufacturer"] == "GAC" and r["record_category"] == "main_project"]
        assert len(rows) == 1, rows
        return rows[0]

    db = projects(backend)
    p = gac_of(db)
    assert p["completion_confirmed"] is True
    assert p["work_status"] == "completed"              # independent of measurement being unfinished
    assert not p.get("actual_completion_date")          # never fabricated - no date column in this profile

    # resync of the exact same bytes: no duplicate, no spurious "update"
    again = agent.receive(v1, "cli", v1.name, target_month="2026-11")
    assert (again.report["counts"]["new"], again.report["counts"]["updated"]) == (0, 0)
    gac_of(projects(backend))      # still exactly one

    # a later version of the SAME month's file where "ОК" is gone (removed/replaced) and the hours
    # also changed: the department rule says a project once confirmed is never reopened OR silently
    # updated at all just because the file proposes a change - the whole record is held for review
    # instead (plan_agent/sync.py's build_plan), not only the completion field.
    v2 = tmp_path / "ok_v2.xlsx"
    _one_project_workbook(v2, ok_value=None, measurement_fact=8)
    second = agent.receive(v2, "cli", v2.name, target_month="2026-11")
    assert second.status == "Completed"
    rep2 = {p2["project"]: p2 for p2 in second.report["projects"]}
    assert rep2["GAC S11 Защита картера"]["change_type"] == "review"
    p2 = gac_of(projects(backend))         # still exactly one, same identity
    assert p2["id"] == p["id"]
    assert p2["completion_confirmed"] is True        # kept
    assert p2["work_status"] == "completed"          # kept, not reopened
    assert p2["workload"]["actual_hours"] == p["workload"]["actual_hours"] == 5   # v2's hours (8) never applied
    assert p2["completion_reason"] == "ko_ok" and p2["completion_detected_at"]
    rq = requests.get(f"{backend}/api/review-queue?kind=plan_record").json()
    hit = next(r for r in rq if r["payload"]["external_project_id"] == p["external_project_id"])
    assert "подтверждён как сданный" in hit["reason"]


def test_documentation_ok_completion_survives_absence_from_next_month(tmp_path, backend, make_agent):
    nov_only = tmp_path / "nov_only.xlsx"
    wb = openpyxl.Workbook()
    nov = wb.create_sheet("Ноябрь")
    make_fixtures.write_month_sheet(nov, [
        make_fixtures._task("Петров", "CIS", "ЗК", 1, "GAC", "S12", "Защита картера",
                            "Примерить", "Примерка", "Замеры", fact=5),
        make_fixtures._task("Петров", "CIS", "ЗК", 1, "GAC", "S12", "Защита картера",
                            "Прочее", "Оформление", "Выгрузка в PDM", ok=1, plan=1),
    ])
    dec = wb.create_sheet("Декабрь")
    make_fixtures.write_month_sheet(dec, [
        make_fixtures._task("Сидоров", "CIS", "ЗК", 1, "Chery", "Tiggo 4", "Защита картера",
                            "Разработать", "Разработка", "Разработка"),
    ])
    wb.save(nov_only)

    agent = make_agent(backend)
    agent.receive(nov_only, "cli", nov_only.name, target_month="2026-11")
    agent.store.approve("pytest")
    nov_run = agent.receive(nov_only, "cli", nov_only.name, target_month="2026-11")
    assert nov_run.status == "Completed"
    db = projects(backend)
    gac = next(p for p in db if p["manufacturer"] == "GAC")
    assert gac["completion_confirmed"] is True and gac["work_status"] == "completed"

    # December's sheet never mentions this project at all - the file never clears a dashboard value
    dec_run = agent.receive(nov_only, "cli", nov_only.name, target_month="2026-12")
    assert dec_run.status == "Completed"
    db2 = projects(backend)
    gac_rows = [p for p in db2 if p["manufacturer"] == "GAC"]
    assert len(gac_rows) == 1 and gac_rows[0]["id"] == gac["id"]      # not duplicated, not deleted
    assert gac_rows[0]["completion_confirmed"] is True
    assert gac_rows[0]["work_status"] == "completed"                 # preserved


def test_transfer_extension_is_additional_type(wb):
    a = run(wb / "work_plan_2026.xlsx")
    tenet = one(a, "Tenet L4 Комплект защит")
    ext = tenet.activities[0]
    assert ext.details["activity_type"] == "transfer_extension" and ext.details["stage"] is None
    assert tenet.activities[1].details["activity_type"] == "documentation"     # the 1С task itself
    assert tenet.current_stage == "documentation"


# --------------------------------------------------------------------------- dashboard flow
def projects(url):
    return requests.get(url + "/api/projects").json()


def test_dry_run_sync_idempotency_and_updates(wb, backend, make_agent):
    src = wb / "work_plan_2026.xlsx"
    before = hashlib.sha256(src.read_bytes()).hexdigest()
    agent = make_agent(backend)
    first = agent.receive(src, "cli", src.name, target_month="2026-11")
    assert first.status == "Approval required (dry run)"
    assert "Verification: no task silently discarded" in first.analysis_markdown
    assert projects(backend) == []
    agent.store.approve("pytest")

    synced = agent.receive(src, "cli", src.name, target_month="2026-11")
    c = synced.report["counts"]
    assert synced.status == "Completed" and c["sync_errors"] == 0
    db = projects(backend)
    assert len(db) == c["new"]
    assert {p["record_category"] for p in db} == {"main_project", "additional_work", "backlog"}
    gac = next(p for p in db if p["project_name"] == "GAC S9 Комплект защит")
    assert [x["task_type"] for x in gac["activities"]] == ["Примерить", "КД", "1С", "Прочее"]
    assert gac["activities"][0]["assignee"] == "Орлов/Соколов" and gac["activities"][0]["source_sheet"] == "Ноябрь"
    assert gac["activities"][0]["stage"] == "measurement" and gac["activities"][2]["stage"] == "documentation"
    assert gac.get("stages") is None                                              # activities live in their table
    assert gac["status"] is None and gac["planned_stage"] == "measurement"       # not placed on the board yet
    assert gac["workload"]["planned_hours"] == 32 and gac["workload"]["by_employee"]["Орлов/Соколов"]["activities"] == 1

    again = agent.receive(src, "cli", src.name, target_month="2026-11")
    assert (again.report["counts"]["new"], again.report["counts"]["updated"]) == (0, 0)
    assert len(projects(backend)) == len(db)

    # manual progress on an activity is protected
    kd = gac["activities"][1]
    r = requests.patch(f"{backend}/api/projects/{gac['id']}/activities/{kd['id']}",
                       json={"changes": {"progress_status": "done", "manual_note": "КД сдана"}})
    assert r.status_code == 200
    v2 = agent.receive(wb / "work_plan_2026_v2.xlsx", "cli", "work_plan_2026_v2.xlsx", target_month="2026-11")
    assert v2.status == "Completed"
    rep = {(p["category"], p["project"]): p for p in v2.report["projects"]}
    assert rep[("main_project", "GAC S9 Комплект защит")]["change_type"] == "update"
    assert rep[("main_project", "Lada Azimut ТСУ")]["change_type"] == "review"   # unseen task value
    gac = requests.get(f"{backend}/api/projects/{gac['id']}").json()
    kd = gac["activities"][1]
    assert kd["actual_hours"] == 5 and kd["progress_status"] == "done" and kd["manual_note"] == "КД сдана"
    assert any(cf["field"].endswith(".progress_status") and cf["resolution"] == "kept_dashboard"
               for p in v2.report["projects"] for cf in p["conflicts"])
    hist = requests.get(f"{backend}/api/projects/{gac['id']}/history").json()
    actions = {h["action"].split(":")[0] for h in hist}
    assert actions >= {"created", "activity_added", "activity_updated", "agent_sync"}
    rq = requests.get(f"{backend}/api/review-queue?kind=plan_record").json()
    assert rq and all(item["payload"]["source_sheet"] == "Ноябрь" for item in rq)  # ambiguous records queued
    assert hashlib.sha256(src.read_bytes()).hexdigest() == before


def test_december_keeps_november_history(wb, backend, make_agent):
    agent = make_agent(backend)
    src = wb / "work_plan_2026_dec.xlsx"
    agent.receive(src, "cli", src.name, target_month="2026-11")
    agent.store.approve("pytest")
    nov = agent.receive(src, "cli", src.name, target_month="2026-11")
    n_nov = nov.report["counts"]["new"]
    dec = agent.receive(src, "cli", src.name, target_month="2026-12")
    assert dec.status == "Completed", dec.text
    rep = {(p["category"], p["project"]): p for p in dec.report["projects"]}
    assert rep[("main_project", "GAC S9 Комплект защит")]["change_type"] == "update"       # same project
    assert rep[("main_project", "Chery Tiggo 4 Защита картера")]["change_type"] == "new"
    db = projects(backend)
    assert len([p for p in db if p["project_name"] == "GAC S9 Комплект защит"]) == 1
    gac = next(p for p in db if p["project_name"] == "GAC S9 Комплект защит")
    months = [x["plan_month"] for x in gac["activities"]]
    assert months.count("2026-11") == 4 and months.count("2026-12") == 2
    assert gac["last_plan_month"] == "2026-12"
    assert gac["workload"]["by_month"]["2026-11"]["activities"] == 4 and "2026-12" in gac["workload"]["by_month"]
    assert any(p["project_name"].startswith("Honda CR-V") for p in db)       # absent in December, kept
    assert len(db) == n_nov + dec.report["counts"]["new"]
    # re-processing November afterwards must not overwrite December's project fields
    late = agent.receive(src, "cli", src.name, target_month="2026-11")
    gac2 = requests.get(f"{backend}/api/projects/{gac['id']}").json()
    assert gac2["last_plan_month"] == "2026-12" and gac2["planned_stage"] == gac["planned_stage"]
    assert late.report["counts"]["new"] == 0


def test_workload_reconciliation_has_no_double_counting(wb):
    from plan_agent.profiles.report import reconcile
    a = run(wb / "work_plan_2026.xlsx")
    acts = [(r, x) for r in a.records for x in r.activities]
    rc = reconcile(a.records, acts, a.profile.analysis["sheet_totals"]["daily_fact"])
    total = sum(x.details["actual_hours"] or 0 for _, x in acts)
    assert abs(sum(rc["fact"].values()) - total) < 1e-9
    assert abs(sum(rc["fact_person"].values()) - total) < 1e-9
    assert abs(sum(rc["plan_person"].values()) - rc["total_plan"]) < 1e-9
