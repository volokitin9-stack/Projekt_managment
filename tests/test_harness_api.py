"""«Модельная электрика» PR 2: the read-only HTTP surface (server/routes/harness.js) and the
harness_access grant/revoke route (server/routes/users.js) that makes it reachable from the UI.

Unlike tests/test_harness_import.py (which drives the importer as a subprocess against a bare
data dir), these tests run the real Node/Express server and exercise it over HTTP exactly as the
browser does - the harness module's own data is pre-loaded by running the importer once against
the server's data dir *before* starting it (store.js only creates an empty file if none exists).
"""
import json
import os
import subprocess
from pathlib import Path

import pytest
import requests

from conftest import ShturmanServer

ROOT = Path(__file__).resolve().parent.parent
IMPORTER = ROOT / "scripts" / "importModelElectric.js"
ADMIN_USER, ADMIN_PASS = "admin", "s3cret-admin!"


def run_importer(data_dir, *args):
    env = dict(os.environ)
    env["DATA_DIR"] = str(data_dir)
    env.pop("RAILWAY_ENVIRONMENT_NAME", None)
    env.pop("RAILWAY_PROJECT_ID", None)
    env.pop("RAILWAY_SERVICE_ID", None)
    r = subprocess.run(["node", str(IMPORTER)] + list(args), cwd=ROOT, env=env,
                        capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stdout + r.stderr
    return r


@pytest.fixture
def srv_with_harness_data(tmp_path):
    base = tmp_path / "srv"
    data_dir = base / "data"
    data_dir.mkdir(parents=True)
    run_importer(data_dir, "--apply")
    # The importer attaches PDFs under <DATA_DIR>/uploads (scripts/importModelElectric.js sets
    # UPLOADS_DIR itself when the caller doesn't - see its own comment), not ShturmanServer's
    # default (a sibling "uploads" dir next to "data") - point the server at the same uploads
    # folder the import just wrote to, or every /uploads/... link 404s.
    s = ShturmanServer(base, extra_env={
        "DASHBOARD_USERNAME": ADMIN_USER, "DASHBOARD_PASSWORD": ADMIN_PASS,
        "DASHBOARD_SESSION_SECRET": "test-session-secret",
        "UPLOADS_DIR": str(data_dir / "uploads")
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


# ------------------------------------------------------------------ main screen: project list

def test_admin_sees_all_twelve_projects_with_aggregate_counts(srv_with_harness_data):
    admin = admin_session(srv_with_harness_data)
    r = admin.get(srv_with_harness_data.url + "/api/harness/projects", timeout=10)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["total_projects"] == 12
    assert len(body["projects"]) == 12
    # ground truth from tests/test_harness_import.py: 34 sheets / 117 connectors / 519 pins / 154 BOM
    assert body["totals"]["sheets"] == 34
    assert body["totals"]["connectors"] == 117
    assert body["totals"]["pins"] == 519
    assert body["totals"]["bom_items"] == 154
    for p in body["projects"]:
        assert set(p["counts"].keys()) == {"sheets", "connectors", "pins", "bom_items", "files"}
        assert p["kd"]["status"] in ("ok", "warn", "err")
        assert 0 <= p["kd"]["completeness"] <= 100
        assert p["kd"]["remarks_count"] == p["kd"]["err_count"] + p["kd"]["warn_count"]
    # every project's counts add up to the grand totals
    assert sum(p["counts"]["sheets"] for p in body["projects"]) == 34
    assert sum(p["counts"]["connectors"] for p in body["projects"]) == 117
    assert sum(p["counts"]["pins"] for p in body["projects"]) == 519
    assert sum(p["counts"]["bom_items"] for p in body["projects"]) == 154


def test_search_filters_by_drawing_no_brand_or_model(srv_with_harness_data):
    admin = admin_session(srv_with_harness_data)
    r = admin.get(srv_with_harness_data.url + "/api/harness/projects", params={"q": "vesta"}, timeout=10)
    body = r.json()
    assert body["total_projects"] == 1
    assert "Vesta" in body["projects"][0]["model"]

    r = admin.get(srv_with_harness_data.url + "/api/harness/projects", params={"q": "lada"}, timeout=10)
    assert r.json()["total_projects"] >= 2   # several Lada models in the snapshot

    r = admin.get(srv_with_harness_data.url + "/api/harness/projects", params={"q": "no-such-model-xyz"}, timeout=10)
    assert r.json()["total_projects"] == 0


def test_status_filter_buckets_cover_every_project_exactly_once(srv_with_harness_data):
    admin = admin_session(srv_with_harness_data)
    all_projects = admin.get(srv_with_harness_data.url + "/api/harness/projects", timeout=10).json()["projects"]
    buckets = {}
    for status in ("ok", "warn", "err"):
        r = admin.get(srv_with_harness_data.url + "/api/harness/projects", params={"status": status}, timeout=10)
        got = r.json()["projects"]
        assert all(p["kd"]["status"] == status for p in got)
        buckets[status] = {p["id"] for p in got}
    # every project appears in exactly one bucket, and the buckets partition the full list
    assert buckets["ok"] | buckets["warn"] | buckets["err"] == {p["id"] for p in all_projects}
    assert not (buckets["ok"] & buckets["warn"]) and not (buckets["warn"] & buckets["err"])


# ------------------------------------------------------------------ detail drill-down

def test_project_detail_returns_nested_sheets_connectors_pins_bom_and_files(srv_with_harness_data):
    admin = admin_session(srv_with_harness_data)
    projects = admin.get(srv_with_harness_data.url + "/api/harness/projects", timeout=10).json()["projects"]
    target = next(p for p in projects if p["counts"]["files"] > 0)
    r = admin.get(srv_with_harness_data.url + f"/api/harness/projects/{target['id']}", timeout=10)
    assert r.status_code == 200, r.text
    detail = r.json()
    assert detail["project"]["id"] == target["id"]
    assert len(detail["sheets"]) == target["counts"]["sheets"]
    total_connectors = sum(len(sh["connectors"]) for sh in detail["sheets"])
    total_pins = sum(len(c["pins"]) for sh in detail["sheets"] for c in sh["connectors"])
    total_bom = sum(len(sh["bom_items"]) for sh in detail["sheets"])
    assert total_connectors == target["counts"]["connectors"]
    assert total_pins == target["counts"]["pins"]
    assert total_bom == target["counts"]["bom_items"]
    # a sheet with an attached PDF links it via source_pdf_file_id -> harness_files.id (not the
    # other way around - attachFile() always runs before the sheet row exists, so a file's own
    # sheet_id is null by design); getProjectDetail() must resolve that indirection, not read a
    # (non-existent) files[].sheet_id match.
    sheet_with_file = next((sh for sh in detail["sheets"] if sh.get("source_pdf_file_id")), None)
    assert sheet_with_file is not None, "expected at least one sheet with an attached source PDF"
    assert len(sheet_with_file["files"]) == 1
    assert sheet_with_file["files"][0]["id"] == sheet_with_file["source_pdf_file_id"]
    assert sheet_with_file["files"][0]["url"].startswith("/uploads/")
    pdf = requests.get(srv_with_harness_data.url + sheet_with_file["files"][0]["url"],
                        cookies=admin.cookies, timeout=10)
    assert pdf.status_code == 200
    assert pdf.headers["content-type"] == "application/pdf"


def test_project_detail_404_for_unknown_id(srv_with_harness_data):
    admin = admin_session(srv_with_harness_data)
    r = admin.get(srv_with_harness_data.url + "/api/harness/projects/does-not-exist", timeout=10)
    assert r.status_code == 404


def test_drawing_6_shows_its_known_missing_pdf_issues_in_detail(srv_with_harness_data):
    # Ground truth (tests/test_harness_import.py): drawing 6's two source PDFs were never
    # committed to Model_Electric - that must surface as review issues on its own project detail,
    # not be silently dropped.
    admin = admin_session(srv_with_harness_data)
    projects = admin.get(srv_with_harness_data.url + "/api/harness/projects", timeout=10).json()["projects"]
    drawing_6 = next(p for p in projects if p["drawing_no"] == 6)
    detail = admin.get(srv_with_harness_data.url + f"/api/harness/projects/{drawing_6['id']}", timeout=10).json()
    codes = {i["code"] for i in detail["issues"]}
    assert "source_pdf_missing" in codes
    assert drawing_6["kd"]["status"] == "err"   # a missing source PDF is a critical gap, not a warning


# ------------------------------------------------------------------ access control (harness_access)

def test_manager_without_harness_access_is_refused(srv_with_harness_data):
    admin = admin_session(srv_with_harness_data)
    created = create_manager(admin, srv_with_harness_data, "Электрик Тест", "electro1")
    assert created["user"]["harness_access"] is False   # никогда не выдаётся автоматически
    mgr = manager_session(srv_with_harness_data, "electro1", created["generated_password"])

    who = mgr.get(srv_with_harness_data.url + "/api/whoami", timeout=10).json()
    assert who["harness_access"] is False

    r = mgr.get(srv_with_harness_data.url + "/api/harness/projects", timeout=10)
    assert r.status_code == 403
    r = mgr.get(srv_with_harness_data.url + "/api/harness/projects/anything", timeout=10)
    assert r.status_code == 403


def test_granting_and_revoking_harness_access_takes_effect_without_relogin(srv_with_harness_data):
    admin = admin_session(srv_with_harness_data)
    created = create_manager(admin, srv_with_harness_data, "Электрик Тест", "electro2")
    uid = created["user"]["id"]
    mgr = manager_session(srv_with_harness_data, "electro2", created["generated_password"])
    assert mgr.get(srv_with_harness_data.url + "/api/harness/projects", timeout=10).status_code == 403

    r = admin.post(srv_with_harness_data.url + f"/api/users/{uid}/harness-access", json={"granted": True},
                    headers={"X-CSRF-Token": csrf_of(admin, srv_with_harness_data)}, timeout=10)
    assert r.status_code == 200 and r.json()["harness_access"] is True

    # same manager cookie, no re-login - the grant must be live immediately
    who = mgr.get(srv_with_harness_data.url + "/api/whoami", timeout=10).json()
    assert who["harness_access"] is True
    r = mgr.get(srv_with_harness_data.url + "/api/harness/projects", timeout=10)
    assert r.status_code == 200 and r.json()["total_projects"] == 12

    r = admin.post(srv_with_harness_data.url + f"/api/users/{uid}/harness-access", json={"granted": False},
                    headers={"X-CSRF-Token": csrf_of(admin, srv_with_harness_data)}, timeout=10)
    assert r.status_code == 200 and r.json()["harness_access"] is False
    assert mgr.get(srv_with_harness_data.url + "/api/whoami", timeout=10).json()["harness_access"] is False
    assert mgr.get(srv_with_harness_data.url + "/api/harness/projects", timeout=10).status_code == 403

    # the manager's role itself must stay completely untouched by any of this
    assert mgr.get(srv_with_harness_data.url + "/api/whoami", timeout=10).json()["role"] == "ko_viewer"


def test_admin_identity_always_has_harness_access_without_a_users_row(srv_with_harness_data):
    admin = admin_session(srv_with_harness_data)
    who = admin.get(srv_with_harness_data.url + "/api/whoami", timeout=10).json()
    assert who["role"] == "admin" and who["harness_access"] is True


def test_disabling_the_account_revokes_access_even_if_harness_access_itself_stays_true(srv_with_harness_data):
    admin = admin_session(srv_with_harness_data)
    created = create_manager(admin, srv_with_harness_data, "Электрик Тест", "electro3")
    uid = created["user"]["id"]
    mgr = manager_session(srv_with_harness_data, "electro3", created["generated_password"])
    admin.post(srv_with_harness_data.url + f"/api/users/{uid}/harness-access", json={"granted": True},
               headers={"X-CSRF-Token": csrf_of(admin, srv_with_harness_data)}, timeout=10)
    assert mgr.get(srv_with_harness_data.url + "/api/harness/projects", timeout=10).status_code == 200

    admin.post(srv_with_harness_data.url + f"/api/users/{uid}/disable",
               headers={"X-CSRF-Token": csrf_of(admin, srv_with_harness_data)}, timeout=10)
    assert mgr.get(srv_with_harness_data.url + "/api/harness/projects", timeout=10).status_code in (401, 403)


def test_harness_access_grant_requires_csrf_token(srv_with_harness_data):
    admin = admin_session(srv_with_harness_data)
    created = create_manager(admin, srv_with_harness_data, "Электрик Тест", "electro4")
    r = admin.post(srv_with_harness_data.url + f"/api/users/{created['user']['id']}/harness-access",
                    json={"granted": True}, timeout=10)   # no X-CSRF-Token header
    assert r.status_code == 403
