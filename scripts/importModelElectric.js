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
const SNAPSHOT_PATH = path.join(__dirname, "harness_import", "snapshot.json");
const VENDOR_PDFS_DIR = path.join(__dirname, "harness_import", "vendor", "pdfs");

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

function emptyCounts() {
  return { created: 0, updated: 0, unchanged: 0 };
}
function tally(counts, result) {
  if (result.created) counts.created += 1;
  else if (result.changed) counts.updated += 1;
  else counts.unchanged += 1;
}

/** The real import. Called once against whatever DATA_DIR is currently set (the real one for
 *  --apply, a throwaway copy of it for --dry-run) - see module header. */
function runImport(harness, snapshot, actor) {
  const report = {
    projects: emptyCounts(), sheets: emptyCounts(), connectors: emptyCounts(), pins: emptyCounts(),
    bom_items: emptyCounts(), catalog: emptyCounts(), term_ranges: emptyCounts(), common_remarks: emptyCounts(),
    files: emptyCounts(), files_missing_from_vendor: [], double_crimp_pins: 0, section_problem_pins: 0, errors: []
  };
  const opts = { source: "import", actor };

  snapshot.drawings.forEach((d) => {
    let projectId;
    try {
      const pr = harness.upsertProject({ drawing_no: d.drawing_no, brand: d.brand, model: d.model,
        status: "active", notes: "" }, opts);
      tally(report.projects, pr);
      projectId = pr.row.id;
    } catch (e) {
      report.errors.push(`project ${d.drawing_no} (${d.brand} ${d.model}): ${e.message}`);
      return;
    }

    d.sheets.forEach((sh) => {
      let sheetId;
      try {
        // Source PDF, if the vendored snapshot actually has it (see SNAPSHOT_SOURCE.md - drawing 6
        // is a known, pre-existing gap in Model_Electric itself: the source repo never committed
        // its PDFs). Linked to the sheet in the SAME upsert call as everything else known about it,
        // never a separate partial call - see upsertSheet()'s own comment on why that matters.
        let fileId = null;
        const pdfName = (d.source_pdfs || {})[sh.sheet_label];
        if (pdfName) {
          const pdfPath = path.join(VENDOR_PDFS_DIR, d.folder, pdfName);
          if (fs.existsSync(pdfPath)) {
            const buffer = fs.readFileSync(pdfPath);
            const fr = harness.attachFile(projectId, { buffer, originalname: pdfName,
              mimetype: "application/pdf", size: buffer.length }, { sheetId: null, source: "import", actor });
            tally(report.files, { created: fr.created, changed: false });
            fileId = fr.row.id;
          } else {
            report.files_missing_from_vendor.push(`${d.folder}/${pdfName} (лист ${sh.sheet_label})`);
            harness.recordReviewIssue("source_pdf_missing", { drawing_no: d.drawing_no, sheet_label: sh.sheet_label,
              expected_file: pdfName },
              `Лист ${sh.sheet_label} (${d.brand} ${d.model}): исходный PDF «${pdfName}» объявлен в данных, ` +
              "но отсутствует в зафиксированном снапшоте - его нет и в самом репозитории Model_Electric " +
              "на момент снятия снапшота.");
          }
        }
        const sr = harness.upsertSheet(projectId, { sheet_label: sh.sheet_label, description: sh.description,
          remarks: sh.remarks || [], source_pdf_file_id: fileId }, opts);
        tally(report.sheets, sr);
        sheetId = sr.row.id;
      } catch (e) {
        report.errors.push(`sheet ${d.drawing_no}/${sh.sheet_label}: ${e.message}`);
        return;
      }

      const connectorIdByRef = new Map();
      sh.connectors.forEach((c) => {
        try {
          const cr = harness.upsertConnector(sheetId, { ref: c.ref, bom_position: c.bom_position,
            part_number: c.part_number, kind: c.kind, cavities: c.cavities,
            terminal_part_number: c.terminal_part_number, terminal_qty: c.terminal_qty, note: c.note }, opts);
          tally(report.connectors, cr);
          // A sheet can repeat the same `ref` across different BOM positions (e.g. two identical
          // connector slots) - any one of them is a fine match target for pins, which only ever
          // key off (ref, cavity, wire) within a sheet, same as the source data itself does.
          if (!connectorIdByRef.has(c.ref)) connectorIdByRef.set(c.ref, cr.row.id);
        } catch (e) {
          report.errors.push(`connector ${d.drawing_no}/${sh.sheet_label}/${c.ref}: ${e.message}`);
        }
      });

      sh.pins.forEach((p) => {
        const connectorId = connectorIdByRef.get(p.ref);
        if (!connectorId) {
          report.errors.push(`pin ${d.drawing_no}/${sh.sheet_label}: ref "${p.ref}" has no matching connector`);
          harness.recordReviewIssue("pin_without_connector", { drawing_no: d.drawing_no, sheet_label: sh.sheet_label,
            ref: p.ref, wire_number: p.wire_number },
            `Лист ${sh.sheet_label} (${d.brand} ${d.model}): провод №${p.wire_number} ссылается на разъём ` +
            `«${p.ref}», которого нет среди разъёмов этого листа.`);
          return;
        }
        try {
          const pr = harness.upsertPin(connectorId, { cavity: p.cavity, wire_number: p.wire_number,
            color: p.color, mm2: p.mm2, destination_text: p.destination_text, note: p.note }, opts);
          tally(report.pins, pr);
        } catch (e) {
          report.errors.push(`pin ${d.drawing_no}/${sh.sheet_label}/${p.ref}:${p.cavity}: ${e.message}`);
        }
      });

      sh.bom_items.forEach((b) => {
        try {
          const br = harness.upsertBomItem(sheetId, { position: b.position, description: b.description,
            part_number: b.part_number, quantity: b.quantity, unit: b.unit }, opts);
          tally(report.bom_items, br);
        } catch (e) {
          report.errors.push(`bom ${d.drawing_no}/${sh.sheet_label}/${b.position}: ${e.message}`);
        }
      });

      // Cross-section validation (double-crimp / over-under range) needs harness_catalog's term
      // ranges, which are not imported until the pass below - so it only runs once, after the
      // catalog is fully loaded (see "full pass" below), not per sheet here.
    });
  });

  snapshot.catalog.forEach((c) => {
    try {
      const cr = harness.upsertCatalogEntry({ part_number: c.part_number, manufacturer: c.manufacturer,
        series: c.series, description: c.description, section_range_text: c.section_range_text,
        status_code: c.status_code, comment: c.comment, source_url: c.source_url }, opts);
      tally(report.catalog, cr);
    } catch (e) {
      report.errors.push(`catalog ${c.part_number}: ${e.message}`);
    }
  });

  snapshot.term_ranges.forEach((t) => {
    try {
      const tr = harness.mergeTermRange(t.part_number, t.min_mm2, t.max_mm2, opts);
      tally(report.term_ranges, tr);
    } catch (e) {
      report.errors.push(`term_range ${t.part_number}: ${e.message}`);
    }
  });

  snapshot.common_remarks.forEach((r) => {
    try {
      const rr = harness.upsertCommonRemark({ title: r.title, applies_to_text: r.applies_to_text,
        applies_to_project_ids: [], description: r.description, recommendation: r.recommendation }, opts);
      tally(report.common_remarks, rr);
    } catch (e) {
      report.errors.push(`common_remark "${r.title}": ${e.message}`);
    }
  });

  // Cross-section validation, now that the full catalog (incl. term ranges) is loaded. Cheap:
  // this whole dataset is a few hundred rows. Every pin belongs to exactly one sheet (via its
  // connector), so summing validateSheet()'s per-sheet counts gives the dataset-wide totals.
  report.double_crimp_pins = 0;
  report.section_problem_pins = 0;
  snapshot.drawings.forEach((d) => {
    d.sheets.forEach((sh) => {
      const project = harness.listProjects().find((p) => p.drawing_no === d.drawing_no);
      if (!project) return;
      const sheet = harness.listSheetsByProject(project.id).find((s) => s.sheet_label === sh.sheet_label);
      if (!sheet) return;
      const vr = harness.validateSheet(sheet.id);
      report.double_crimp_pins += vr.double_crimp_pins;
      report.section_problem_pins += vr.section_problem_pins;
    });
  });

  // Flag any BOM/connector/terminal part number that never resolved to a catalog entry after the
  // full catalog import - критическое требование: "любые неоднозначные совпадения отправлять на
  // проверку", including an outright miss, not just a collision.
  const catalogKeys = new Set(harness.listCatalog().map((c) => harness.normalizePartNumber(c.part_number)));
  const unresolved = new Set();
  snapshot.drawings.forEach((d) => d.sheets.forEach((sh) => {
    sh.connectors.forEach((c) => {
      [c.part_number, c.terminal_part_number].forEach((pn) => {
        if (pn && !catalogKeys.has(harness.normalizePartNumber(pn))) unresolved.add(pn);
      });
    });
    sh.bom_items.forEach((b) => { if (b.part_number && !catalogKeys.has(harness.normalizePartNumber(b.part_number))) unresolved.add(b.part_number); });
  }));
  unresolved.forEach((pn) => {
    harness.recordReviewIssue("part_number_not_in_catalog", { part_number: pn },
      `Каталожный номер «${pn}» встречается в разъёмах/BOM, но отсутствует в каталоге - требует проверки.`);
  });
  report.unresolved_part_numbers = Array.from(unresolved);

  return report;
}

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

  const report = runImport(harness, snapshot, args.actor);
  printReport(report, args.mode, backupPath);

  if (tempDir) fs.rmSync(tempDir, { recursive: true, force: true });

  if (report.errors.length) process.exit(1);
}

main();
