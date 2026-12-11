"""«Этап не подтверждён»: a new project that reaches the board through the Excel sync
(plan_agent) without any usable stage evidence gets workflow.stage_decision.type == "none" -
decide_stage() deliberately never fabricates a guess (plan_agent/automation.py's own docstring:
"never fabricate: unknown stays None"). server/workflowModel.js already raises the right review
item for this (workflow_stage_undetermined) and the existing POST /api/projects/:id/stage already
lets a person set ANY stage, with full attribution/history and priority over a later sync
(server/projectsModel.js moveStage() -> workflowModel.onConfirmedTransition()). The reported bug is
a pure frontend gap: the "Этап не подтверждён" strip only ever rendered a "Подтвердить" button when
the agent HAD proposed a stage (p.planned_stage) - a project with none (exactly the six reported:
no activity rows yet for the current plan month) had no control to act on at all.

These tests exercise the existing backend contract end-to-end (no new routes, no parallel status
system - критическое требование 10) for exactly the scenario the new dropdown/bulk-assign UI relies
on: assigning an arbitrary stage to a project that never had a suggestion, in bulk, with correct
attribution/history, and with the result protected from a later conflicting sync.
"""
import requests

from conftest import ShturmanServer
from test_workflow_automation import KEY, get, mk, queue, send, wf
from test_user_accounts import create_manager, csrf_of, manager_session

ADMIN_USER, ADMIN_PASS = "admin", "s3cret-admin!"


# ------------------------------------------------------------------ 1. new project without a stage

def test_project_with_no_stage_evidence_has_no_suggestion_and_no_stage(backend):
    """The exact shape of the six reported projects: a brand-new row with nothing to infer from."""
    p = mk(backend, "U1", wf(None, kind="none"))
    assert p["status"] is None
    assert p["planned_stage"] is None
    assert p["stage_decision"]["type"] == "none"
    items = [i for i in queue(backend) if i["payload"].get("project_id") == p["id"]]
    assert [i["kind"] for i in items] == ["workflow_stage_undetermined"]


def test_manual_assignment_without_any_prior_suggestion_works_for_every_stage(backend):
    """The new dropdown must be able to set ANY of the five stages, not just a recommended one -
    критическое требование 4 (all five options usable) - since there IS no recommendation here."""
    for i, stage in enumerate(["scanning", "development", "prototype", "measurement", "documentation"]):
        p = mk(backend, f"U2-{i}", wf(None, kind="none"))
        r = requests.post(f"{backend}/api/projects/{p['id']}/stage",
                           json={"stage": stage, "version": p["version"]}, timeout=10)
        assert r.status_code == 200, r.text
        after = get(backend, p["id"])
        assert after["status"] == stage
        assert after["stage_source"] == "manual"
        assert after["stage_entered_at"]                      # a confirmed transition always has one
        # the review item this project's "no evidence" decision raised is resolved by confirming
        assert not [it for it in queue(backend) if it["payload"].get("project_id") == p["id"]]


# ------------------------------------------------------------------ 2. project WITH a proposed stage
# (already working before this fix - kept here as a dedicated regression anchor for this ticket)

def test_project_with_a_proposed_stage_still_shows_it_and_confirms_normally(backend):
    p = mk(backend, "U3", wf("measurement", kind="proposed", rule="planned_sequence_earliest"))
    assert p["planned_stage"] == "measurement"
    items = [i for i in queue(backend) if i["payload"].get("project_id") == p["id"]]
    assert items and items[0]["kind"] == "workflow_ambiguous_stage"
    assert items[0]["payload"]["recommended_stage"] == "measurement"
    r = requests.post(f"{backend}/api/projects/{p['id']}/stage",
                       json={"stage": "measurement", "version": p["version"]}, timeout=10)
    assert r.status_code == 200, r.text
    assert get(backend, p["id"])["status"] == "measurement"


# ------------------------------------------------------------------ 5. bulk assignment

def test_bulk_assignment_to_several_unsuggested_projects_is_independent_per_project(backend):
    """The bulk control just calls the same endpoint once per selected project (the same pattern the
    existing "Подтвердить предложенные" bulk action already uses) - no new API, critical requirement
    10. Each project's own history/version must stay independent of the others."""
    created = [mk(backend, f"U4-{i}") for i in range(3)]
    for p in created:
        assert p["status"] is None
    chosen = {created[0]["id"]: "scanning", created[1]["id"]: "development", created[2]["id"]: "measurement"}
    for p in created:
        r = requests.post(f"{backend}/api/projects/{p['id']}/stage",
                           json={"stage": chosen[p["id"]], "version": p["version"]}, timeout=10)
        assert r.status_code == 200, r.text
    for p in created:
        after = get(backend, p["id"])
        assert after["status"] == chosen[p["id"]]
        assert after["stage_source"] == "manual"
        transitions = [h for h in after["history"] if h["action"] == "stage_transition"]
        assert len(transitions) == 1 and transitions[0]["new_value"] == chosen[p["id"]]


# ------------------------------------------------------------------ 8. author, date, history

def test_manual_assignment_records_actor_and_timestamp(tmp_path):
    """requirement 8: who confirmed it, and when - via a real admin session, not the agent key, so
    the recorded actor is the logged-in administrator's own username, not a generic fallback."""
    srv = ShturmanServer(tmp_path / "srv", extra_env={
        "DASHBOARD_USERNAME": ADMIN_USER, "DASHBOARD_PASSWORD": ADMIN_PASS,
        "DASHBOARD_SESSION_SECRET": "test-session-secret"
    }).start()
    try:
        p = mk(srv.url, "U5", wf(None, kind="none"))
        admin = requests.Session()
        r = admin.post(f"{srv.url}/api/login", json={"username": ADMIN_USER, "password": ADMIN_PASS}, timeout=10)
        assert r.status_code == 200, r.text
        before = admin.get(f"{srv.url}/api/whoami", timeout=10).json()
        r = admin.post(f"{srv.url}/api/projects/{p['id']}/stage",
                        json={"stage": "scanning", "version": p["version"]},
                        headers={"X-CSRF-Token": before["csrf_token"]}, timeout=10)
        assert r.status_code == 200, r.text
        after = admin.get(f"{srv.url}/api/projects/{p['id']}", timeout=10).json()
        assert after["status"] == "scanning" and after["stage_source"] == "manual"
        assert after["stage_entered_at"]                      # the date, confirmed (not fabricated)
        transitions = [h for h in after["history"] if h["action"] == "stage_transition"]
        assert transitions and transitions[0]["actor"] == ADMIN_USER and transitions[0]["source"] == "manual"
        assert transitions[0]["new_value"] == "scanning"
    finally:
        srv.stop()


# ------------------------------------------------------------------ 4+9. manual decision outranks a later sync

def test_manual_stage_survives_a_later_conflicting_sync_for_a_project_that_started_with_no_suggestion(backend):
    """The exact regression this ticket must prevent: an administrator picks a stage for one of the
    six "undetermined" projects, Excel is re-synced next month, and the sync must NOT silently
    change what the person already decided - critical requirement 9."""
    p = mk(backend, "U6", wf(None, kind="none"))
    requests.post(f"{backend}/api/projects/{p['id']}/stage",
                  json={"stage": "development", "version": p["version"]}, timeout=10)
    confirmed = get(backend, p["id"])
    assert confirmed["status"] == "development" and confirmed["stage_source"] == "manual"
    entered_at = confirmed["stage_entered_at"]

    # the next Excel sync now has real evidence and proposes a DIFFERENT stage
    after_sync = send(backend, p["id"], wf("measurement"))
    assert after_sync["status"] == "development"                 # unchanged - manual decision wins
    assert after_sync["stage_source"] == "manual"
    assert after_sync["stage_entered_at"] == entered_at           # not reset either
    conflict = [i for i in queue(backend, "all") if i["payload"].get("project_id") == p["id"]]
    assert any(i["kind"] == "workflow_manual_stage_conflict" for i in conflict)

    # re-running the identical sync again must not pile up duplicate conflict items
    send(backend, p["id"], wf("measurement"), run="r3")
    conflict2 = [i for i in queue(backend, "all") if i["payload"].get("project_id") == p["id"]
                 and i["kind"] == "workflow_manual_stage_conflict"]
    assert len(conflict2) == 1


# ------------------------------------------------------------------ permissions

def test_manager_without_admin_role_cannot_assign_a_stage(tmp_path):
    srv = ShturmanServer(tmp_path / "srv", extra_env={
        "DASHBOARD_USERNAME": ADMIN_USER, "DASHBOARD_PASSWORD": ADMIN_PASS,
        "DASHBOARD_SESSION_SECRET": "test-session-secret"
    }).start()
    try:
        p = mk(srv.url, "U7", wf(None, kind="none"))
        admin = requests.Session()
        admin.post(f"{srv.url}/api/login", json={"username": ADMIN_USER, "password": ADMIN_PASS}, timeout=10)
        created = create_manager(admin, srv, "Инженер КО", "ko_engineer_stage_test")
        mgr, login_resp = manager_session(srv, "ko_engineer_stage_test", created["generated_password"])
        assert login_resp.status_code == 200, login_resp.text

        r = mgr.post(f"{srv.url}/api/projects/{p['id']}/stage",
                      json={"stage": "scanning", "version": p["version"]}, timeout=10)
        assert r.status_code == 403
        assert admin.get(f"{srv.url}/api/projects/{p['id']}", timeout=10).json()["status"] is None

        csrf = csrf_of(admin, srv)
        r = admin.post(f"{srv.url}/api/projects/{p['id']}/stage",
                        json={"stage": "scanning", "version": p["version"]},
                        headers={"X-CSRF-Token": csrf}, timeout=10)
        assert r.status_code == 200, r.text
        assert admin.get(f"{srv.url}/api/projects/{p['id']}", timeout=10).json()["status"] == "scanning"
    finally:
        srv.stop()
