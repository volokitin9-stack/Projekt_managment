"""The harness_access permission (server/usersModel.js, server/dashboardAuth.js's
requireHarnessAccess) - критическое требование 1: «Модельная электрика» доступна администратору и
пользователям с отдельным правом harness_access, "без изменения существующих ролей" in this PR.

No route mounts requireHarnessAccess yet (the harness module's own API lands in a later PR), so
there is nothing to exercise this against over HTTP. This drives the functions directly, as a Node
subprocess (tests/fixtures/harness_access_check.js), against an isolated throwaway DATA_DIR.
"""
import json
import os
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FIXTURE = ROOT / "tests" / "fixtures" / "harness_access_check.js"


def test_harness_access_permission_is_independent_of_role(tmp_path):
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    env = dict(os.environ)
    env["DATA_DIR"] = str(data_dir)
    r = subprocess.run(["node", str(FIXTURE)], cwd=ROOT, env=env, capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stdout + r.stderr
    out = json.loads(r.stdout.strip().splitlines()[-1])

    assert out["default_harness_access"] is False, "a newly created manager must not get harness access automatically"
    assert out["admin_passes"] is True
    assert out["ungranted_manager_refused"] is True
    assert out["granted_manager_passes"] is True
    assert out["toApi_reflects_grant"] is True
    assert out["revoked_manager_refused_again"] is True, "revoking must take effect on the very next check"
    assert out["disabled_account_refused_despite_grant"] is True
    assert out["role_unchanged"] is True, "role must stay ko_viewer - harness_access is a separate grant, not a new role"
