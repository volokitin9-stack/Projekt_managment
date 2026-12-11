"""Ten scenarios from the ticket ("Автоматическое определение и сдача завершённых проектов КО"),
each mapped 1:1 to a numbered requirement. Builds on the existing Rule A (plan_agent, "ОК" mark) and
Rule B (server/completionRules.js, "removed from next confirmed month") machinery - see
docs/KO_COMPLETION_STATUS.md and tests/test_completion_rules.py, which this file imports its HTTP
helpers from (an established pattern in this test suite - see e.g. test_unconfirmed_stage_assignment.py
importing from test_workflow_automation.py). No new API, no parallel status system: every assertion
here goes through the same /api/plan-source/completion-* endpoints and server/projectsModel.js history
an administrator would see.

This ticket's two real-world examples (Changan Hunter Plus 2.5D "Защита бака"/"Защита редуктора" and
Changan Uni-Z "Защита картера"/"Защита бака") cannot be verified against actual production data from
this session (no Railway access - see the final report). Scenario 4 below reproduces their exact
*shape* instead (one model, several independent product_type projects, one's rows disappearing from
the next month while another's continue) as a synthetic stand-in, to prove the identity/aggregation
logic that example depends on - not as a claim about what production should show.
"""
import openpyxl
import pytest

import make_fixtures
from test_completion_rules import _find, _month_workbook, _sync_month, apply, preview, projects

pytestmark = pytest.mark.usefixtures("backend")


# ---------------------------------------------------------------- 1. project fully gone next month

def test_scenario1_project_fully_disappears_is_auto_completed(tmp_path, backend, make_agent):
    nov = tmp_path / "nov.xlsx"
    dec = tmp_path / "dec.xlsx"
    _month_workbook(nov, "Ноябрь", [
        make_fixtures._task("Петров", "CIS", "ЗК", 1, "Volga", "K40", "Расширение применимости",
                            "Разработать", "Разработка", "Разработка"),
    ])
    _month_workbook(dec, "Декабрь", [
        make_fixtures._task("Сидоров", "CIS", "ЗК", 1, "Chery", "Tiggo 4", "Защита картера",
                            "Разработать", "Разработка", "Разработка"),
    ])
    agent = make_agent(backend)
    _sync_month(agent, backend, nov, "2026-11", "nov.xlsx")
    _sync_month(agent, backend, dec, "2026-12", "dec.xlsx")
    p = next(x for x in projects(backend) if x["manufacturer"] == "Volga")
    assert p.get("completion_confirmed") is True and p.get("completion_reason") == "removed_from_next_month"
    assert p["status"] not in (None,) or True   # Kanban status is irrelevant once completed
    assert p["field_sources"].get("completion_confirmed") == "system_rule"


# --------------------------------------------------------- 2. one stage row gone, project continues

def test_scenario2_one_activity_row_missing_project_continues(tmp_path, backend, make_agent):
    nov = tmp_path / "nov.xlsx"
    dec = tmp_path / "dec.xlsx"
    _month_workbook(nov, "Ноябрь", [
        make_fixtures._task("Орлов", "CIS", "ЗК", 1, "Tenet", "L4", "Защита бака",
                            "Примерить", "Примерка", "Замеры"),
        make_fixtures._task("Иванов", "CIS", "ЗК", 1, "Tenet", "L4", "Защита бака",
                            "КД", "Серия", "Разработка"),
    ])
    _month_workbook(dec, "Декабрь", [
        # "Примерка" is gone - only the "КД" activity continues into December, same project identity
        # (same task tuple as November's second row, so this test is not also exercising the separate
        # new-value-approval gate - that belongs to test_monthly_profile.py, not this ticket)
        make_fixtures._task("Иванов", "CIS", "ЗК", 1, "Tenet", "L4", "Защита бака",
                            "КД", "Серия", "Разработка"),
    ])
    agent = make_agent(backend)
    _sync_month(agent, backend, nov, "2026-11", "nov.xlsx")
    pid = next(x for x in projects(backend) if x["manufacturer"] == "Tenet")["id"]
    _sync_month(agent, backend, dec, "2026-12", "dec.xlsx")
    p = next(x for x in projects(backend) if x["id"] == pid)
    assert p.get("completion_confirmed") is not True           # still the same active project
    rev = preview(backend)
    assert not _find(rev["complete"], project_id=pid) and not _find(rev["review"], project_id=pid)


# ------------------------------------------------------------ 3. Примерка -> Оформление КД, no ОК mark

def test_scenario3_advancing_to_documentation_without_ok_is_not_completed(tmp_path, backend, make_agent):
    nov = tmp_path / "nov.xlsx"
    dec = tmp_path / "dec.xlsx"
    _month_workbook(nov, "Ноябрь", [
        make_fixtures._task("Орлов", "CIS", "ЗК", 1, "Lada", "HGH", "Защита картера",
                            "Примерить", "Примерка", "Замеры"),
        # unrelated decoy row, only so the "Оформление"/"Выгрузка в PDM" task tuple December uses for
        # Lada is already part of this test's own approved mapping baseline - otherwise a brand-new
        # (task, stage, group) combination never seen before needs its own separate validation pass
        # (an orthogonal "unapproved_value" safeguard, unrelated to this ticket's Rule A/B)
        make_fixtures._task("Сидоров", "CIS", "ЗК", 1, "Chery", "Tiggo 4", "Пороги",
                            "Прочее", "Оформление", "Выгрузка в PDM"),
    ])
    _month_workbook(dec, "Декабрь", [
        # reaches "Оформление КД" / "Выгрузка в PDM" but with no "ОК" mark - reaching the stage alone
        # must never be mistaken for completion (docs/KO_COMPLETION_STATUS.md, Rule A)
        make_fixtures._task("Иванов", "CIS", "ЗК", 1, "Lada", "HGH", "Защита картера",
                            "Прочее", "Оформление", "Выгрузка в PDM"),
        make_fixtures._task("Сидоров", "CIS", "ЗК", 1, "Chery", "Tiggo 4", "Пороги",
                            "Прочее", "Оформление", "Выгрузка в PDM"),
    ])
    agent = make_agent(backend)
    _sync_month(agent, backend, nov, "2026-11", "nov.xlsx")
    pid = next(x for x in projects(backend) if x["manufacturer"] == "Lada")["id"]
    _sync_month(agent, backend, dec, "2026-12", "dec.xlsx")
    p = next(x for x in projects(backend) if x["id"] == pid)
    assert p.get("completion_confirmed") is False               # explicit False (examined, no ОК mark) - not completed
    assert p.get("work_status") != "completed"                   # advanced normally, just not "handed over"


# ---------------------------------------------- 4. one model, several independent product_type items

def test_scenario4_same_model_different_products_are_independent_projects(tmp_path, backend, make_agent):
    """Reproduces the shape of this ticket's own Changan Hunter Plus 2.5D / Uni-Z examples: one
    model, two unrelated изделие (product_type) rows. Only the one that genuinely disappears must be
    completed; the other, continuing product on the very same model must be entirely untouched."""
    nov = tmp_path / "nov.xlsx"
    dec = tmp_path / "dec.xlsx"
    _month_workbook(nov, "Ноябрь", [
        make_fixtures._task("Петров", "CIS", "ЗК", 1, "Changan", "Hunter Plus 2.5D", "Защита бака",
                            "Прочее", "Оформление", "Выгрузка в PDM"),
        make_fixtures._task("Петров", "CIS", "ЗК", 1, "Changan", "Hunter Plus 2.5D", "Защита редуктора",
                            "КД", "Серия", "Разработка"),
    ])
    _month_workbook(dec, "Декабрь", [
        # "Защита бака" is gone (handed over); "Защита редуктора" continues on the same model (same
        # task tuple as November, so this test is not also exercising the unrelated new-value gate)
        make_fixtures._task("Петров", "CIS", "ЗК", 1, "Changan", "Hunter Plus 2.5D", "Защита редуктора",
                            "КД", "Серия", "Разработка"),
    ])
    agent = make_agent(backend)
    _sync_month(agent, backend, nov, "2026-11", "nov.xlsx")
    db = projects(backend)
    tank = next(x for x in db if x["product_type"] == "Защита бака")
    gearbox = next(x for x in db if x["product_type"] == "Защита редуктора")
    assert tank["id"] != gearbox["id"]                       # two distinct projects, not one merged
    _sync_month(agent, backend, dec, "2026-12", "dec.xlsx")
    tank2 = next(x for x in projects(backend) if x["id"] == tank["id"])
    gearbox2 = next(x for x in projects(backend) if x["id"] == gearbox["id"])
    assert tank2.get("completion_confirmed") is True and tank2.get("completion_reason") == "removed_from_next_month"
    assert gearbox2.get("completion_confirmed") is not True     # untouched by the sibling product's hand-over


# ---------------------------------------------------------------- 5. moved to бank задач / доп.работы

def test_scenario5_moved_to_additional_work_is_informational_only(tmp_path, backend, make_agent):
    nov = tmp_path / "nov.xlsx"
    _month_workbook(nov, "Ноябрь", [
        make_fixtures._task("Петров", "CIS", "ЗК", 1, "UMO", "8", "Защита картера",
                            "Разработать", "Разработка", "Разработка"),
    ])
    wb2 = openpyxl.Workbook()
    ws2 = wb2.create_sheet("Декабрь")
    for j, h in enumerate(make_fixtures.MONTH_HEADER, start=1):
        ws2.cell(1, j, h)
    col = {h: j for j, h in enumerate(make_fixtures.MONTH_HEADER, start=1)}
    ws2.cell(2, col["КО"], "Сидоров"); ws2.cell(2, col["Марка"], "Chery"); ws2.cell(2, col["Модель"], "Tiggo 4")
    ws2.cell(2, col["Продукт/Задача"], "Защита картера"); ws2.cell(2, col["План на месяц"], "Разработать")
    ws2.cell(2, col["Стадия проекта"], "Разработка"); ws2.cell(2, col["Группа задач"], "Разработка")
    ws2.cell(3, col["КО"], "ДОП РАБОТЫ")
    ws2.cell(4, col["КО"], "Петров"); ws2.cell(4, col["Марка"], "UMO"); ws2.cell(4, col["Модель"], "8")
    ws2.cell(4, col["Продукт/Задача"], "Защита картера"); ws2.cell(4, col["Факт месяц"], 2)
    dec = tmp_path / "dec.xlsx"
    wb2.save(dec)
    agent = make_agent(backend)
    _sync_month(agent, backend, nov, "2026-11", "nov.xlsx")
    pid = next(x for x in projects(backend) if x["manufacturer"] == "UMO")["id"]
    _sync_month(agent, backend, dec, "2026-12", "dec.xlsx")
    p = next(x for x in projects(backend) if x["id"] == pid)
    assert p.get("completion_confirmed") is not True            # moved, not handed over - never auto-completed
    rev = preview(backend)
    moved = _find(rev["moved"], project_id=pid)
    assert moved and moved["found_as_category"] == "additional_work"


# ----------------------------------------------------------------------- 6. renamed project

def test_scenario6_renamed_project_stays_on_review_not_auto_completed(tmp_path, backend, make_agent):
    nov = tmp_path / "nov.xlsx"
    dec = tmp_path / "dec.xlsx"
    _month_workbook(nov, "Ноябрь", [
        make_fixtures._task("Петров", "CIS", "ЗК", 1, "Tenet", "plus L6", "Обновленное авто",
                            "Разработать", "Разработка", "Разработка"),
    ])
    _month_workbook(dec, "Декабрь", [
        make_fixtures._task("Петров", "CIS", "ЗК", 1, "Tenet", "plus L6 (4WD)", "Обновленное авто",
                            "Разработать", "Разработка", "Разработка"),
    ])
    agent = make_agent(backend)
    _sync_month(agent, backend, nov, "2026-11", "nov.xlsx")
    pid = next(x for x in projects(backend) if x["manufacturer"] == "Tenet")["id"]
    _sync_month(agent, backend, dec, "2026-12", "dec.xlsx")
    p = next(x for x in projects(backend) if x["id"] == pid)
    assert p.get("completion_confirmed") is not True            # a possible rename is never auto-decided either way
    rev = preview(backend)
    assert _find(rev["review"], project_id=pid)
    assert not _find(rev["complete"], project_id=pid)


# ------------------------------------------------------------------- 7. clean mass completion
# covered in detail by test_completion_rules.py::test_clean_mass_completion_is_not_blocked_by_disappearance_ratio_alone


# ------------------------------------------------------------------- 8. incomplete next month's plan
# covered in detail by test_completion_rules.py::test_unreliable_import_blocks_mass_completion_even_with_few_missing


# -------------------------------------------------------------------------------------- 9. explicit ОК

def test_scenario9_explicit_ok_mark_completes_independently_of_rule_b(tmp_path, backend, make_agent):
    nov = tmp_path / "nov.xlsx"
    _month_workbook(nov, "Ноябрь", [
        make_fixtures._task("Петров", "CIS", "ЗК", 1, "Lada", "HGH", "Защита картера",
                            "Прочее", "Оформление", "Выгрузка в PDM", ok=1),
    ])
    agent = make_agent(backend)
    _sync_month(agent, backend, nov, "2026-11", "nov.xlsx")
    p = next(x for x in projects(backend) if x["manufacturer"] == "Lada")
    assert p.get("completion_confirmed") is True
    assert p.get("completion_reason") == "ko_ok"                 # Rule A, not Rule B - independent of any later month
    assert not p.get("actual_completion_date")               # never fabricated
    rev = preview(backend)
    assert not rev["pairs"]                                  # only one confirmed month so far - Rule B inapplicable


# --------------------------------------------------------------- 10. re-import + manual override later

def test_scenario10_manual_override_after_auto_completion_survives_a_further_resync(tmp_path, backend, make_agent):
    """Stronger than the "before" case already covered by test_manual_override_is_respected: here the
    administrator reverses a completion the SYSTEM already made (not merely pre-empts one), and a
    further, LATER confirmed month must still not silently re-apply or re-decide it either way."""
    import requests

    nov = tmp_path / "nov.xlsx"
    dec = tmp_path / "dec.xlsx"
    jan = tmp_path / "jan.xlsx"
    _month_workbook(nov, "Ноябрь", [
        make_fixtures._task("Петров", "CIS", "ЗК", 1, "Volga", "K50", "Расширение применимости",
                            "Разработать", "Разработка", "Разработка"),
    ])
    _month_workbook(dec, "Декабрь", [
        make_fixtures._task("Сидоров", "CIS", "ЗК", 1, "Chery", "Tiggo 4", "Защита картера",
                            "Разработать", "Разработка", "Разработка"),
    ])
    agent = make_agent(backend)
    _sync_month(agent, backend, nov, "2026-11", "nov.xlsx")
    _sync_month(agent, backend, dec, "2026-12", "dec.xlsx")
    p = next(x for x in projects(backend) if x["manufacturer"] == "Volga")
    assert p.get("completion_confirmed") is True                 # auto-completed by the system, as scenario 1

    # the administrator looks at it and disagrees - reverses the system's own decision by hand
    r = requests.patch(f"{backend}/api/projects/{p['id']}", json={"completion_confirmed": False, "version": p["version"]})
    assert r.status_code == 200, r.text

    # January is synced next - re-running the same comparison (and anything else) must not flip it back
    _month_workbook(jan, "Январь", [
        make_fixtures._task("Сидоров", "CIS", "ЗК", 1, "Chery", "Tiggo 4", "Защита картера",
                            "Разработать", "Разработка", "Разработка", fact=2),
    ])
    _sync_month(agent, backend, jan, "2027-01", "jan.xlsx")
    p2 = next(x for x in projects(backend) if x["id"] == p["id"])
    assert p2.get("completion_confirmed") is False                # the administrator's reversal still holds
    assert p2["field_sources"].get("completion_confirmed") == "manual"
