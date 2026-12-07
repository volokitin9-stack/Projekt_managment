#!/usr/bin/env node
"use strict";

// One-time (re-runnable, idempotent) import of the frozen Model_Electric snapshot
// (scripts/harness_import/snapshot.json + .../vendor/pdfs/) into this app's own harness_*
// collections (server/harnessModel.js). See docs/HARNESS_DATA_MODEL.md for the full data model
// and import contract.
//
// Usage (DATA_DIR selects which store this operates on - ALWAYS point it at a throwaway/test
// directory first, never at Railway's production volume without separate, explicit approval):
//
//   DATA_DIR=./tmp-import-check node scripts/importModelElectric.js --dry-run
//   DATA_DIR=./tmp-import-check node scripts/importModelElectric.js --apply
//   DATA_DIR=./tmp-import-check node scripts/importModelElectric.js --rollback <path-to-.bak>
//
// --dry-run runs the real import logic (not a separate "simulate" code path - literally the same
// upsert calls --apply makes) against a throwaway COPY of the current data file, then reports what
// it would have done and discards the copy. This is deliberate: a preview that is not the real
// code path can drift from what --apply actually does; copying the data instead of the code means
// it never can.
//
// --apply backs up the current data file first (named shturman.pre-harness-import-<ts>.json.bak,
// right next to it) and prints that path - pass it to --rollback to restore the exact pre-import
// state. Re-running --apply after the snapshot or vendor/pdfs changes is always safe: every entity
// is upserted by a stable key (drawing_no, sheet_label, connector ref+BOM position, pin
// cavity+wire, normalized part number, ...), never re-inserted - and a field a person has since
// edited by hand (source "manual") is never overwritten by the re-import, exactly like a
// re-synced Excel plan never overwrites a manually-edited project field elsewhere in this app.

const fs = require("fs");
const os = require("os");
const path = require("path");

const REPO_ROOT = path.join(__dirname, "..");
const importSource = require(path.join(REPO_ROOT, "server", "harnessImportSource"));
const { SNAPSHOT_PATH, loadPdf } = importSource;

function parseArgs(argv) {
  const out = { mode: null, rollbackFile: null, actor: "import-script" };
  argv.forEach((a) => {
    if (a === "--dry-run") out.mode = "dry-run";
    else if (a === "--apply") out.mode = "apply";
    else if (a === "--rollback") out.mode = "rollback";
    else if (a.startsWith("--actor=")) out.actor = a.slice("--actor=".length);
    else if (out.mode === "rollback" && !out.rollbackFile) out.rollbackFile = a;
  });
  return out;
}

function printUsage() {
  console.log("Usage: node scripts/importModelElectric.js --dry-run | --apply | --rollback <backup-file> [--actor=name]");
}

// Refuses --apply if this process looks like it is running on Railway (its platform sets these
// env vars on every deployment) unless explicitly overridden - "критическое требование: не
// выполнять импорт в рабочую базу Railway" deserves more than a comment telling a human not to.
function guardAgainstRailway(mode) {
  if (mode !== "apply") return;
  const marker = process.env.RAILWAY_ENVIRONMENT_NAME || process.env.RAILWAY_PROJECT_ID || process.env.RAILWAY_SERVICE_ID;
  if (marker && !process.env.HARNESS_IMPORT_ALLOW_RAILWAY) {
    console.error(`Refusing --apply: this process looks like it is running on Railway (${marker}).`);
    console.error("Set HARNESS_IMPORT_ALLOW_RAILWAY=1 only if this is genuinely intended and approved.");
    process.exit(2);
  }
}

function backupDataFile(dataDir) {
  const target = path.join(dataDir, "shturman.json");
  if (!fs.existsSync(target)) return null;
  const backup = path.join(dataDir, `shturman.pre-harness-import-${Date.now()}.json.bak`);
  fs.copyFileSync(target, backup);
  return backup;
}

function makeDisposableCopy(dataDir) {
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), "harness-dry-run-"));
  const src = path.join(dataDir, "shturman.json");
  if (fs.existsSync(src)) fs.copyFileSync(src, path.join(tmp, "shturman.json"));
  return tmp;
}

function doRollback(dataDir, backupFile) {
  if (!backupFile) { console.error("Usage: --rollback <path-to-.bak-file>"); process.exit(2); }
  const resolvedBackup = path.resolve(backupFile);
  if (!fs.existsSync(resolvedBackup)) { console.error(`Backup not found: ${resolvedBackup}`); process.exit(2); }
  const target = path.join(dataDir, "shturman.json");
  if (fs.existsSync(target)) {
    const safety = path.join(dataDir, `shturman.before-rollback-${Date.now()}.json.bak`);
    fs.copyFileSync(target, safety);
    console.log(`Current file saved as ${safety} before rollback (in case the rollback itself needs undoing).`);
  }
  fs.copyFileSync(resolvedBackup, target);
  console.log(`Restored ${target} from ${resolvedBackup}.`);
}

// The actual transform (walk the snapshot, upsert every entity, validate, flag ambiguities) lives
// in server/harnessModel.js's runImportIn() - shared with the admin-triggered "Импорт данных" UI
// (server/routes/harnessImportAdmin.js) so there is exactly one implementation of "what the import
// does", never two that could drift apart. This script's own job is only: pick which DATA_DIR to
// point the (per-mode, freshly required below) harness module at, load the snapshot/PDFs from disk
// (server/harnessImportSource.js, also shared with that route), and run ONE transaction against it
// - harness.applyImport() wraps runImportIn() in store.tx(), so both --dry-run (against the
// disposable copy made below) and --apply (against the real data) share that single call.

function printReport(report, mode, backupPath) {
  console.log(`\n=== Model_Electric import report (${mode}) ===`);
  ["projects", "sheets", "connectors", "pins", "bom_items", "catalog", "term_ranges", "common_remarks", "files"]
    .forEach((k) => {
      const c = report[k];
      console.log(`${k.padEnd(14)} created=${c.created}  updated=${c.updated}  unchanged=${c.unchanged}`);
    });
  console.log(`провода с двойным обжимом (double_crimp): ${report.double_crimp_pins}`);
  console.log(`провода вне допустимого сечения контакта (section_check): ${report.section_problem_pins}`);
  console.log(`part numbers never found in catalog (sent to review): ${report.unresolved_part_numbers.length}`);
  if (report.unresolved_part_numbers.length) console.log("  " + report.unresolved_part_numbers.join(", "));
  console.log(`source PDFs missing from the vendored snapshot (sent to review): ${report.files_missing_from_vendor.length}`);
  if (report.files_missing_from_vendor.length) report.files_missing_from_vendor.forEach((f) => console.log("  " + f));
  if (report.errors.length) {
    console.log(`\nERRORS (${report.errors.length}):`);
    report.errors.forEach((e) => console.log("  " + e));
  }
  if (backupPath) console.log(`\nPre-import backup: ${backupPath}\n(to undo: node scripts/importModelElectric.js --rollback "${backupPath}")`);
  console.log("");
}

function main() {
  const args = parseArgs(process.argv.slice(2));
  if (!args.mode) { printUsage(); process.exit(2); }

  const realDataDir = path.resolve(process.env.DATA_DIR || "./data");

  if (args.mode === "rollback") {
    doRollback(realDataDir, args.rollbackFile);
    return;
  }

  guardAgainstRailway(args.mode);

  if (!fs.existsSync(SNAPSHOT_PATH)) {
    console.error(`Snapshot not found: ${SNAPSHOT_PATH} - run "python3 scripts/harness_import/extract_snapshot.py" first.`);
    process.exit(2);
  }
  const snapshot = JSON.parse(fs.readFileSync(SNAPSHOT_PATH, "utf-8"));

  let workingDataDir = realDataDir;
  let backupPath = null;
  let tempDir = null;
  if (args.mode === "dry-run") {
    tempDir = makeDisposableCopy(realDataDir);
    workingDataDir = tempDir;
  } else {
    fs.mkdirSync(realDataDir, { recursive: true });
    backupPath = backupDataFile(realDataDir);
  }

  process.env.DATA_DIR = workingDataDir;
  process.env.UPLOADS_DIR = process.env.UPLOADS_DIR || path.join(workingDataDir, "uploads");
  const harness = require(path.join(REPO_ROOT, "server", "harnessModel"));

  // dryRun is always false here, for BOTH modes: --dry-run's safety comes entirely from running
  // against the disposable copy set up above (workingDataDir), never from a flag - unlike the
  // admin UI's live preview (server/routes/harnessImportAdmin.js), which has no such disposable
  // copy to fall back on and so needs applyImport()'s dry-run-aware sibling, previewImport().
  const { report } = harness.applyImport(snapshot, { actor: args.actor, loadPdf });
  printReport(report, args.mode, backupPath);

  if (tempDir) fs.rmSync(tempDir, { recursive: true, force: true });

  if (report.errors.length) process.exit(1);
}

main();
