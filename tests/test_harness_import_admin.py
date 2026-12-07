"""Admin-triggered initial import of Model_Electric into the live store (server/routes/
harnessImportAdmin.js): preview -> confirm -> apply -> runs -> rollback, entirely over HTTP against
a running server - no CLI/shell access needed, which is the whole point of this mechanism (it is
meant to work on Railway, where there is none). Never run against real production data: every test
here uses its own throwaway ShturmanServer, same as the rest of this suite.

Ground truth (12 projects / 34 sheets / 117 connectors / 519 pins / 154 BOM items) matches
tests/test_harness_import.py's own, verified independently against scripts/harness_import/
vendor/data.py.
"""
import json

import pytest
import requests

from conftest import ShturmanServer

ADMIN_USER, ADMIN_PASS = "admin", "s3cret-admin!"


@pytest.fixture
def srv(tmp_path):
    s = ShturmanServer(tmp_path / "srv", extra_env={
        "DASHBOARD_USERNAME": ADMIN_USER, "DASHBOARD_PASSWORD": ADMIN_PASS,
        "DASHBOARD_SESSION_SECRET": "test-session-secret"
    }).start()
    yield s
    s.stop()


def admin_session(srv):
    s = requests.Session()
    r = s.post(srv.url + "/api/login", json={"username": ADMIN_USER, "password": ADMIN_PASS}, timeout=10)
    assert r.status_code == 200, r.text
    return s


def csrf_of(session, srv):
    return session.get(srv.url + "/api/whoami", timeout=10).json()["csrf_token"]


def create_manager(session, srv, full_name, username):
    r = session.post(srv.url + "/api/users", json={"full_name": full_name, "username": username},
                      headers={"X-CSRF-Token": csrf_of(session, srv)}, timeout=10)
    assert r.status_code == 201, r.text
    return r.json()


def manager_session(srv, username, password):
    s = requests.Session()
    r = s.post(srv.url + "/api/login", json={"username": username, "password": password}, timeout=10)
    assert r.status_code == 200, r.text
    return s


EXPECTED = {"projects": 12, "sheets": 34, "connectors": 117, "pins": 519, "bom_items": 154}


# ------------------------------------------------------------------ status / preview (no writes)

def test_status_reports_snapshot_and_current_empty_counts(srv):
    admin = admin_session(srv)
    r = admin.get(srv.url + "/api/harness/admin/import/status", timeout=10)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["snapshot_available"] is True
    assert body["current"] == {"projects": 0, "sheets": 0, "connectors": 0, "pins": 0, "bom_items": 0}
    for k, n in EXPECTED.items():
        assert body["expected_from_snapshot"][k] == n


def test_preview_shows_exact_expected_counts_and_writes_nothing(srv):
    admin = admin_session(srv)
    csrf = csrf_of(admin, srv)
    r = admin.post(srv.url + "/api/harness/admin/import/preview", json={},
                    headers={"X-CSRF-Token": csrf}, timeout=10)
    assert r.status_code == 200, r.text
    report = r.json()["report"]
    for k, n in EXPECTED.items():
        assert report[k] == {"created": n, "updated": 0, "unchanged": 0}, (k, report[k])
    assert report["errors"] == []

    # must be a true no-op: nothing persisted, no file attached, no review issues raised
    assert admin.get(srv.url + "/api/harness/projects", timeout=10).json()["total_projects"] == 0
    assert admin.get(srv.url + "/api/harness/admin/import/runs", timeout=10).json()["runs"] == []

    # calling preview twice in a row must give the identical result both times (deterministic,
    # no hidden state carried between calls)
    r2 = admin.post(srv.url + "/api/harness/admin/import/preview", json={},
                     headers={"X-CSRF-Token": csrf}, timeout=10)
    assert r2.json()["report"]["projects"] == report["projects"]


# ------------------------------------------------------------------ apply (confirmation required)

def test_apply_requires_explicit_confirmation(srv):
    admin = admin_session(srv)
    r = admin.post(srv.url + "/api/harness/admin/import/apply", json={},
                    headers={"X-CSRF-Token": csrf_of(admin, srv)}, timeout=10)
    assert r.status_code == 400
    assert admin.get(srv.url + "/api/harness/projects", timeout=10).json()["total_projects"] == 0


def test_apply_writes_exactly_the_expected_rows_once_with_backup_and_audit(srv):
    admin = admin_session(srv)
    r = admin.post(srv.url + "/api/harness/admin/import/apply", json={"confirm": True},
                    headers={"X-CSRF-Token": csrf_of(admin, srv)}, timeout=10)
    assert r.status_code == 200, r.text
    body = r.json()
    for k, n in EXPECTED.items():
        assert body["report"][k]["created"] == n
    assert body["import_run_id"]
    assert body["backup_file"]

    projects = admin.get(srv.url + "/api/harness/projects", timeout=10).json()
    assert projects["total_projects"] == EXPECTED["projects"]
    assert projects["totals"]["sheets"] == EXPECTED["sheets"]
    assert projects["totals"]["connectors"] == EXPECTED["connectors"]
    assert projects["totals"]["pins"] == EXPECTED["pins"]
    assert projects["totals"]["bom_items"] == EXPECTED["bom_items"]

    # the backup file genuinely exists in the server's own data dir, not just a made-up name
    assert (srv.data_dir / body["backup_file"]).exists()

    audit = admin.get(srv.url + "/api/users/audit", timeout=10).json()["entries"]
    applied = [e for e in audit if e["type"] == "harness_import_applied"]
    assert len(applied) == 1
    assert applied[0]["import_run_id"] == body["import_run_id"]


def test_reapply_is_idempotent_no_duplicate_rows(srv):
    admin = admin_session(srv)
    csrf = csrf_of(admin, srv)
    admin.post(srv.url + "/api/harness/admin/import/apply", json={"confirm": True},
               headers={"X-CSRF-Token": csrf}, timeout=10)
    first = admin.get(srv.url + "/api/harness/projects", timeout=10).json()
    first_ids = sorted(p["id"] for p in first["projects"])

    r2 = admin.post(srv.url + "/api/harness/admin/import/apply", json={"confirm": True},
                     headers={"X-CSRF-Token": csrf}, timeout=10)
    assert r2.json()["report"]["projects"] == {"created": 0, "updated": 0, "unchanged": EXPECTED["projects"]}
    second = admin.get(srv.url + "/api/harness/projects", timeout=10).json()
    assert second["total_projects"] == EXPECTED["projects"]
    assert sorted(p["id"] for p in second["projects"]) == first_ids   # same rows, not recreated

    # a no-op re-apply leaves no new rollback-able run
    runs = admin.get(srv.url + "/api/harness/admin/import/runs", timeout=10).json()["runs"]
    assert len(runs) == 1


# ------------------------------------------------------------------ runs / scoped rollback

def test_rollback_removes_exactly_what_the_run_created_and_can_only_run_once(srv):
    admin = admin_session(srv)
    csrf = csrf_of(admin, srv)
    apply_body = admin.post(srv.url + "/api/harness/admin/import/apply", json={"confirm": True},
                             headers={"X-CSRF-Token": csrf}, timeout=10).json()
    run_id = apply_body["import_run_id"]

    runs = admin.get(srv.url + "/api/harness/admin/import/runs", timeout=10).json()["runs"]
    assert len(runs) == 1 and runs[0]["run_id"] == run_id and runs[0]["rolled_back"] is False

    r = admin.post(srv.url + "/api/harness/admin/import/rollback", json={"run_id": run_id},
                    headers={"X-CSRF-Token": csrf}, timeout=10)
    assert r.status_code == 200, r.text
    removed = r.json()["removed"]
    assert removed["harness_projects"] == EXPECTED["projects"]
    assert removed["harness_sheets"] == EXPECTED["sheets"]
    assert removed["harness_connectors"] == EXPECTED["connectors"]
    assert removed["harness_pins"] == EXPECTED["pins"]
    assert removed["harness_bom_items"] == EXPECTED["bom_items"]

    assert admin.get(srv.url + "/api/harness/projects", timeout=10).json()["total_projects"] == 0

    # rolling back twice is refused, not silently re-applied
    r2 = admin.post(srv.url + "/api/harness/admin/import/rollback", json={"run_id": run_id},
                     headers={"X-CSRF-Token": csrf}, timeout=10)
    assert r2.status_code == 409

    audit = admin.get(srv.url + "/api/users/audit", timeout=10).json()["entries"]
    assert any(e["type"] == "harness_import_rolled_back" and e["import_run_id"] == run_id for e in audit)


def test_rollback_of_unknown_run_is_404(srv):
    admin = admin_session(srv)
    r = admin.post(srv.url + "/api/harness/admin/import/rollback", json={"run_id": "does-not-exist"},
                    headers={"X-CSRF-Token": csrf_of(admin, srv)}, timeout=10)
    assert r.status_code == 404


def test_re_import_after_rollback_recreates_everything_cleanly(srv):
    """A rollback must not leave the module unable to import again."""
    admin = admin_session(srv)
    csrf = csrf_of(admin, srv)
    run_id = admin.post(srv.url + "/api/harness/admin/import/apply", json={"confirm": True},
                         headers={"X-CSRF-Token": csrf}, timeout=10).json()["import_run_id"]
    admin.post(srv.url + "/api/harness/admin/import/rollback", json={"run_id": run_id},
               headers={"X-CSRF-Token": csrf}, timeout=10)

    r2 = admin.post(srv.url + "/api/harness/admin/import/apply", json={"confirm": True},
                     headers={"X-CSRF-Token": csrf}, timeout=10)
    assert r2.status_code == 200, r2.text
    for k, n in EXPECTED.items():
        assert r2.json()["report"][k]["created"] == n
    assert admin.get(srv.url + "/api/harness/projects", timeout=10).json()["total_projects"] == EXPECTED["projects"]


# ------------------------------------------------------------------ admin-only (критическое требование 10)

def test_manager_with_harness_access_cannot_reach_import_routes(srv):
    admin = admin_session(srv)
    created = create_manager(admin, srv, "Электрик", "electro_import_test")
    uid = created["user"]["id"]
    admin.post(srv.url + f"/api/users/{uid}/harness-access", json={"granted": True},
               headers={"X-CSRF-Token": csrf_of(admin, srv)}, timeout=10)
    mgr = manager_session(srv, "electro_import_test", created["generated_password"])

    assert mgr.get(srv.url + "/api/harness/admin/import/status", timeout=10).status_code == 403
    assert mgr.get(srv.url + "/api/harness/admin/import/runs", timeout=10).status_code == 403
    assert mgr.post(srv.url + "/api/harness/admin/import/preview", json={}, timeout=10).status_code == 403
    assert mgr.post(srv.url + "/api/harness/admin/import/apply", json={"confirm": True}, timeout=10).status_code == 403
    assert mgr.post(srv.url + "/api/harness/admin/import/rollback", json={"run_id": "x"}, timeout=10).status_code == 403

    # the SAME manager, with harness_access, legitimately reads the (still-empty) module
    assert mgr.get(srv.url + "/api/harness/projects", timeout=10).status_code == 200


def test_unauthenticated_request_is_refused(srv):
    anon = requests.Session()
    assert anon.get(srv.url + "/api/harness/admin/import/status", timeout=10).status_code == 401


def test_apply_without_csrf_token_is_refused(srv):
    admin = admin_session(srv)
    r = admin.post(srv.url + "/api/harness/admin/import/apply", json={"confirm": True}, timeout=10)
    assert r.status_code == 403
    assert admin.get(srv.url + "/api/harness/projects", timeout=10).json()["total_projects"] == 0


# ------------------------------------------------------------------ критическое требование 7: everything
# else in the app (board tasks, КО projects, user accounts, history) must be completely unaffected

def test_unrelated_app_data_is_untouched_by_the_whole_apply_and_rollback_cycle(srv):
    admin = admin_session(srv)
    csrf = csrf_of(admin, srv)

    task = admin.post(srv.url + "/api/tasks", json={"title": "Unrelated personal task", "quadrant": "do"},
                       headers={"X-CSRF-Token": csrf}, timeout=10)
    assert task.status_code == 201, task.text
    task_id = task.json()["id"]

    created = create_manager(admin, srv, "Инженер КО", "ko_engineer_test")
    manager_id = created["user"]["id"]

    run_id = admin.post(srv.url + "/api/harness/admin/import/apply", json={"confirm": True},
                         headers={"X-CSRF-Token": csrf}, timeout=10).json()["import_run_id"]

    tasks_after_apply = admin.get(srv.url + "/api/tasks", timeout=10).json()
    assert any(t["id"] == task_id and t["title"] == "Unrelated personal task" for t in tasks_after_apply)
    users_after_apply = admin.get(srv.url + "/api/users", timeout=10).json()
    assert any(u["id"] == manager_id for u in users_after_apply)

    admin.post(srv.url + "/api/harness/admin/import/rollback", json={"run_id": run_id},
               headers={"X-CSRF-Token": csrf}, timeout=10)

    tasks_after_rollback = admin.get(srv.url + "/api/tasks", timeout=10).json()
    assert any(t["id"] == task_id and t["title"] == "Unrelated personal task" for t in tasks_after_rollback)
    users_after_rollback = admin.get(srv.url + "/api/users", timeout=10).json()
    assert any(u["id"] == manager_id for u in users_after_rollback)
