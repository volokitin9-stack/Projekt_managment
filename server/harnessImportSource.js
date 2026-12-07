"use strict";

// Where the frozen Model_Electric snapshot actually lives on disk (scripts/harness_import/ - see
// docs/HARNESS_DATA_MODEL.md and that directory's own SNAPSHOT_SOURCE.md for provenance). Shared by
// the admin-triggered import route (server/routes/harnessImportAdmin.js) so it never needs to know
// scripts/'s layout itself - only harnessModel.js's runImportIn()'s abstract
// `loadPdf(folder, filename) => Buffer|null` contract.

const fs = require("fs");
const path = require("path");

const REPO_ROOT = path.join(__dirname, "..");
const SNAPSHOT_PATH = path.join(REPO_ROOT, "scripts", "harness_import", "snapshot.json");
const VENDOR_PDFS_DIR = path.join(REPO_ROOT, "scripts", "harness_import", "vendor", "pdfs");

function snapshotAvailable() {
  return fs.existsSync(SNAPSHOT_PATH);
}

function loadSnapshot() {
  if (!snapshotAvailable()) return null;
  return JSON.parse(fs.readFileSync(SNAPSHOT_PATH, "utf-8"));
}

function loadPdf(folder, filename) {
  const p = path.join(VENDOR_PDFS_DIR, folder, filename);
  return fs.existsSync(p) ? fs.readFileSync(p) : null;
}

module.exports = { SNAPSHOT_PATH, VENDOR_PDFS_DIR, snapshotAvailable, loadSnapshot, loadPdf };
