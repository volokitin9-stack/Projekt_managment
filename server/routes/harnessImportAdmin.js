"use strict";

// "Импорт данных Model_Electric" - admin-only, dry-run -> review -> confirm mechanism to run the
// already-built harness importer (scripts/importModelElectric.js's underlying engine,
// server/harnessModel.js's runImportIn()) against the LIVE store from inside the running app, so
// an administrator can perform the first (or any later) import straight from the Railway
// deployment without shell/CLI access to its data volume. Mounted in server/index.js behind
// dashboardAuth.requireAdminRole (never just requireHarnessAccess - this mutates production data,
// so only the administrator identity may trigger it, same bar as "Пользователи").
//
// Why this can't just shell out to scripts/importModelElectric.js: that script requires
// server/store.js fresh, in its OWN process, pointed at whatever DATA_DIR it's given - which is
// exactly how its --dry-run disposable-copy trick and --apply both work from the CLI. The already-
// running server process has ALREADY required store.js once, for its own DATA_DIR, and holds that
// data directory's lock (server/storeLock.js, "single writer") for as long as it runs - a spawned
// subprocess pointed at the SAME directory would immediately fail to acquire that same lock, and
// releasing it from the live server first (so a subprocess could use it) would open a real window
// for the live server's own concurrent requests to read/write the file out from under the
// subprocess. So this route runs the import IN-PROCESS instead, against the exact same store
// singleton every other route already uses - see harnessModel.js's own "import run" section for
// how a *live* preview (no disposable copy available) still guarantees zero persisted changes and
// zero real file writes.

const fs = require("fs");
const path = require("path");
const express = require("express");
const dashboardAuth = require("../dashboardAuth");
const harness = require("../harnessModel");
const importSource = require("../harnessImportSource");
const store = require("../store");
const usersModel = require("../usersModel");

const router = express.Router();

function actorOf(req) {
  return (req.authUser && req.authUser.username) || "admin";
}

function expectedCountsSummary() {
  const snapshot = importSource.loadSnapshot();
  if (!snapshot) return null;
  let sheets = 0, connectors = 0, pins = 0, bomItems = 0;
  snapshot.drawings.forEach((d) => {
    d.sheets.forEach((sh) => {
      sheets += 1;
      connectors += sh.connectors.length;
      pins += sh.pins.length;
      bomItems += sh.bom_items.length;
    });
  });
  return { projects: snapshot.drawings.length, sheets, connectors, pins, bom_items: bomItems,
    catalog: snapshot.catalog.length };
}

function currentCountsSummary() {
  const projects = harness.summarizeProjects();
  return projects.reduce((acc, p) => {
    acc.projects += 1;
    acc.sheets += p.counts.sheets;
    acc.connectors += p.counts.connectors;
    acc.pins += p.counts.pins;
    acc.bom_items += p.counts.bom_items;
    return acc;
  }, { projects: 0, sheets: 0, connectors: 0, pins: 0, bom_items: 0 });
}

// At-a-glance state for the admin UI before it even runs a preview: is there a snapshot to import,
// and how does what's already in the live store compare to what the snapshot would produce.
router.get("/status", (req, res) => {
  res.json({
    snapshot_available: importSource.snapshotAvailable(),
    snapshot_path: importSource.SNAPSHOT_PATH,
    current: currentCountsSummary(),
    expected_from_snapshot: expectedCountsSummary()
  });
});

// Dry-run: zero persisted changes, zero real file writes (harnessModel.previewImport() runs the
// real transform against the live state and always rolls it back - see its own comment).
router.post("/preview", dashboardAuth.requireCsrfToken, (req, res) => {
  const snapshot = importSource.loadSnapshot();
  if (!snapshot) return res.status(409).json({ error: "snapshot_not_found", path: importSource.SNAPSHOT_PATH });
  try {
    const report = harness.previewImport(snapshot, { actor: actorOf(req), loadPdf: importSource.loadPdf });
    res.json({ report });
  } catch (e) {
    res.status(500).json({ error: `preview_failed: ${e.message}` });
  }
});

// Apply: requires an explicit confirm flag (the UI's own "подтверждение" step - критическое
// требование 2), takes a full-file backup first (a last-resort MANUAL recovery path - the
// in-app "Откатить" button below uses the safer, scoped rollbackImportRun() instead, see its own
// comment on why), then runs the real import as one atomic transaction.
router.post("/apply", dashboardAuth.requireCsrfToken, (req, res) => {
  if (!(req.body || {}).confirm) {
    return res.status(400).json({ error: "confirm_required: pass { \"confirm\": true } to apply" });
  }
  const snapshot = importSource.loadSnapshot();
  if (!snapshot) return res.status(409).json({ error: "snapshot_not_found", path: importSource.SNAPSHOT_PATH });

  let backupFile = null;
  try {
    if (fs.existsSync(store.FILE)) {
      backupFile = path.join(store.DATA_DIR, `shturman.pre-harness-import-${Date.now()}.json.bak`);
      fs.copyFileSync(store.FILE, backupFile);
    }
  } catch (e) {
    return res.status(500).json({ error: `backup_failed: ${e.message}` });
  }

  try {
    const actor = actorOf(req);
    const { report, import_run_id } = harness.applyImport(snapshot, { actor, loadPdf: importSource.loadPdf });
    usersModel.recordAudit({
      type: "harness_import_applied", actor, import_run_id,
      detail: {
        projects: report.projects, sheets: report.sheets, connectors: report.connectors,
        pins: report.pins, bom_items: report.bom_items, errors: report.errors.length,
        backup_file: backupFile ? path.basename(backupFile) : null
      }
    });
    res.json({ report, import_run_id, backup_file: backupFile ? path.basename(backupFile) : null });
  } catch (e) {
    res.status(500).json({ error: `apply_failed: ${e.message}` });
  }
});

router.get("/runs", (req, res) => {
  res.json({ runs: harness.listImportRuns() });
});

// Scoped rollback (harnessModel.rollbackImportRun()'s own comment explains why this - not a
// whole-file restore - is what the UI's "Откатить" button does).
router.post("/rollback", dashboardAuth.requireCsrfToken, (req, res) => {
  const runId = (req.body || {}).run_id;
  if (!runId) return res.status(400).json({ error: "run_id_required" });
  const actor = actorOf(req);
  const result = harness.rollbackImportRun(runId, actor);
  if (result.error === "not_found") return res.status(404).json({ error: "Not found" });
  if (result.error === "already_rolled_back") return res.status(409).json({ error: "already_rolled_back" });
  if (result.error === "newer_run_exists") {
    return res.status(409).json({ error: "newer_run_exists: a later import run has not been rolled back yet" });
  }
  usersModel.recordAudit({ type: "harness_import_rolled_back", actor, import_run_id: runId, detail: result });
  res.json(result);
});

module.exports = router;
