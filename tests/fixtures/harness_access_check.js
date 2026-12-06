"use strict";
// Exercises the harness_access permission plumbing (server/usersModel.js, server/dashboardAuth.js)
// directly, without going through HTTP - no route mounts it yet in this PR (see
// server/dashboardAuth.js's requireHarnessAccess() comment), so there is nothing to hit over HTTP
// to test this against. Run as a subprocess by tests/test_harness_access.py; prints one line of
// JSON with what it observed.
//
// DATA_DIR must already be set by the caller, to an isolated throwaway directory.
const usersModel = require("../../server/usersModel");
const dashboardAuth = require("../../server/dashboardAuth");

function fakeRes() {
  const res = { statusCode: 200, body: null };
  res.status = (code) => { res.statusCode = code; return res; };
  res.json = (body) => { res.body = body; return res; };
  return res;
}

async function main() {
  const out = {};

  const created = await usersModel.create({ full_name: "Электрик", username: "electro1" }, "admin");
  out.default_harness_access = created.user.harness_access;   // must start false - no auto-grant

  // admin (not a "users" row) always passes, regardless of harness_access.
  let res = fakeRes();
  let nextCalled = false;
  dashboardAuth.requireHarnessAccess({ authRole: "admin", authUser: null }, res, () => { nextCalled = true; });
  out.admin_passes = nextCalled && res.statusCode === 200;

  // A manager with no grant is refused.
  res = fakeRes();
  nextCalled = false;
  dashboardAuth.requireHarnessAccess({ authRole: "ko_viewer", authUser: { uid: created.user.id } }, res, () => { nextCalled = true; });
  out.ungranted_manager_refused = !nextCalled && res.statusCode === 403;

  // Granting it takes effect on the very next check (no re-login needed - checked live, not cached
  // in a session cookie like role is).
  usersModel.setHarnessAccess(created.user.id, true, "admin");
  res = fakeRes();
  nextCalled = false;
  dashboardAuth.requireHarnessAccess({ authRole: "ko_viewer", authUser: { uid: created.user.id } }, res, () => { nextCalled = true; });
  out.granted_manager_passes = nextCalled && res.statusCode === 200;
  out.toApi_reflects_grant = usersModel.getById(created.user.id).harness_access === true;

  // Revoking it takes effect immediately too.
  usersModel.setHarnessAccess(created.user.id, false, "admin");
  res = fakeRes();
  nextCalled = false;
  dashboardAuth.requireHarnessAccess({ authRole: "ko_viewer", authUser: { uid: created.user.id } }, res, () => { nextCalled = true; });
  out.revoked_manager_refused_again = !nextCalled && res.statusCode === 403;

  // Disabling the account revokes access even if harness_access itself is still true.
  usersModel.setHarnessAccess(created.user.id, true, "admin");
  usersModel.setActive(created.user.id, false, "admin");
  res = fakeRes();
  nextCalled = false;
  dashboardAuth.requireHarnessAccess({ authRole: "ko_viewer", authUser: { uid: created.user.id } }, res, () => { nextCalled = true; });
  out.disabled_account_refused_despite_grant = !nextCalled && res.statusCode === 403;

  // The role itself is untouched by any of this (критическое требование: "без изменения
  // существующих ролей").
  out.role_unchanged = usersModel.getById(created.user.id).role === "ko_viewer";

  console.log(JSON.stringify(out));
}

main().catch((e) => { console.error(e && e.stack || e); process.exit(1); });
