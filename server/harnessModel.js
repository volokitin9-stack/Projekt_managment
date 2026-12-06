"use strict";

// «Модельная электрика»: wiring-harness projects (one per vehicle model), their drawing sheets,
// connectors, pins/wires and BOM lines, plus a cross-project parts catalog, suppliers/prices and
// cross-cutting remarks. See docs/HARNESS_DATA_MODEL.md for the full shape and
// scripts/harness_import/ for where this data comes from (a one-time, frozen snapshot of
// https://github.com/volokitin9-stack/Model_Electric - never a live dependency on it).
//
// Every row follows the same shape as the rest of this app (projectsModel.js): {id, version, data,
// field_sources, created_at, updated_at}. A field's field_sources entry records who last wrote it
// ("import" | "manual" | "computed"); a manual edit always outranks a later re-import of the same
// field (protectManual below), exactly like projects already work - a human decision is never
// silently overwritten by data that was already stale when the human looked at it.

const { v4: uuidv4 } = require("uuid");
const store = require("./store");
const reviewQueue = require("./reviewQueueModel");
const storage = require("./storage");

function nowIso() {
  return new Date().toISOString();
}

function clone(v) {
  return v === undefined ? undefined : JSON.parse(JSON.stringify(v));
}

// Matching-only normalization for catalog part numbers (критическое требование: "нормализацию
// использовать только для поиска и сопоставления, не исправлять исходные данные"). Deliberately NOT
// projectsModel.normKey()'s Cyrillic/Latin-homoglyph folding - that is for free-text identity
// (manufacturer/model names), and would be actively dangerous here: a part number's exact
// characters are what make it a different part. This only ignores case and incidental whitespace.
function normalizePartNumber(pn) {
  if (pn === null || pn === undefined) return "";
  return String(pn).trim().replace(/\s+/g, " ").toUpperCase();
}

// Fields a person can edit by hand after import; everything else on a row is import/computed-only.
// (Not yet reachable from any route in this PR - no harness API/UI exists yet - but the protection
// itself is part of the data model, exercised by tests, so later PRs inherit it for free.)
const MANUAL_EDITABLE = {
  harness_projects: ["brand", "model", "status", "notes"],
  harness_sheets: ["description", "remarks"],
  harness_connectors: ["kind", "note", "part_number", "terminal_part_number", "terminal_qty", "cavities"],
  harness_pins: ["color", "mm2", "destination_text", "note"],
  harness_bom_items: ["description", "part_number", "quantity", "unit"],
  harness_catalog: ["manufacturer", "series", "description", "section_range_text", "status_code", "comment",
    "source_url", "term_min_mm2", "term_max_mm2"],
  harness_suppliers: ["name", "website", "contact", "notes"],
  harness_catalog_offers: ["supplier_part_number", "price", "currency", "price_date", "moq", "lead_time_days",
    "url", "notes"]
};

function pushHistory(s, entityType, entityId, action, source, actor, previousValue, newValue) {
  s.harness_history.push({
    id: uuidv4(), entity_type: entityType, entity_id: entityId, action,
    source: source || null, actor: actor || null,
    previous_value: previousValue === undefined ? null : clone(previousValue),
    new_value: newValue === undefined ? null : clone(newValue),
    at: nowIso()
  });
}

/**
 * Generic upsert used by every entity-specific function below: finds an existing row in
 * `collection` via `matchFn`, and either creates it (first time) or merges in only the fields that
 * actually changed (skipping any field a person has manually edited since, unless this call is
 * itself the manual edit - source === "manual"). Returns {row, created, changed}.
 */
function upsertRow(s, collection, matchFn, incoming, { source = "import", actor = null } = {}) {
  const coll = s[collection];
  const existing = coll.find(matchFn);
  const ts = nowIso();
  if (!existing) {
    const data = clone(incoming);
    const fieldSources = {};
    Object.keys(data).forEach((k) => { fieldSources[k] = source; });
    const row = { id: uuidv4(), version: 1, data, field_sources: fieldSources, created_at: ts, updated_at: ts };
    coll.push(row);
    pushHistory(s, collection, row.id, "created", source, actor, null, data);
    return { row, created: true, changed: true };
  }
  const changes = [];
  Object.keys(incoming).forEach((k) => {
    const next = incoming[k];
    if (next === undefined) return;
    const prev = existing.data[k] === undefined ? null : existing.data[k];
    if (JSON.stringify(prev) === JSON.stringify(next)) return;
    if (source !== "manual" && existing.field_sources[k] === "manual") return;   // human edit wins
    changes.push([k, prev, next]);
    existing.data[k] = clone(next);
    existing.field_sources[k] = source;
  });
  if (changes.length) {
    existing.version += 1;
    existing.updated_at = ts;
    changes.forEach(([k, prev, next]) => pushHistory(s, collection, existing.id, `updated:${k}`, source, actor, prev, next));
  }
  return { row: existing, created: false, changed: changes.length > 0 };
}

function toApi(row) {
  return Object.assign({ id: row.id, version: row.version, created_at: row.created_at, updated_at: row.updated_at },
    clone(row.data));
}

// ---------------------------------------------------------------- projects / sheets / connectors / pins / bom

function upsertProject({ drawing_no = null, brand, model, status = "active", notes = "" }, opts = {}) {
  return store.tx((s) => upsertRow(s, "harness_projects",
    (r) => drawing_no != null && r.data.drawing_no === drawing_no,
    { drawing_no, brand, model, status, notes }, opts));
}

function createManualProject({ brand, model, status = "active", notes = "" }, { actor = null } = {}) {
  return store.tx((s) => upsertRow(s, "harness_projects", () => null,
    { drawing_no: null, brand, model, status, notes }, { source: "manual", actor }));
}

// Optional fields below default to `undefined`, not "" / [] / null: upsertRow() skips any field
// whose incoming value is `undefined` (see its own comment), so a caller that omits a field - e.g.
// a future partial update from an API route - leaves it exactly as it was, rather than blanking it
// out. The importer itself always supplies every field it knows about explicitly either way.
function upsertSheet(projectId, { sheet_label, description, remarks, source_pdf_file_id }, opts = {}) {
  return store.tx((s) => upsertRow(s, "harness_sheets",
    (r) => r.data.project_id === projectId && r.data.sheet_label === sheet_label,
    { project_id: projectId, sheet_label, description, remarks, source_pdf_file_id }, opts));
}

function upsertConnector(sheetId, { ref, bom_position, part_number, kind, cavities,
  terminal_part_number, terminal_qty, note }, opts = {}) {
  return store.tx((s) => upsertRow(s, "harness_connectors",
    (r) => r.data.sheet_id === sheetId && r.data.ref === ref && r.data.bom_position === bom_position,
    { sheet_id: sheetId, ref, bom_position, part_number, kind, cavities, terminal_part_number, terminal_qty, note },
    opts));
}

/** double_crimp/section_check are deliberately not accepted here - they are always derived by
 *  validateSheet() below, never by the caller, and a freshly-created pin simply has neither key
 *  until the importer calls validateSheet() for its sheet right after. */
// destination_text is part of the matching key, not just a field: the source data genuinely lists
// the same (connector, cavity, wire) more than once when one wire branches to two destinations
// (confirmed against Model_Electric's own data - every such repeat differs ONLY in
// destination_text, nothing else). Matching on (cavity, wire) alone would silently collapse a
// two-destination wire down to whichever destination was listed last - exactly the kind of quiet
// data loss критическое требование 4 ("не исправлять исходные данные") forbids.
function upsertPin(connectorId, { cavity, wire_number, color, mm2, destination_text, note }, opts = {}) {
  return store.tx((s) => upsertRow(s, "harness_pins",
    (r) => r.data.connector_id === connectorId && r.data.cavity === cavity && r.data.wire_number === wire_number &&
      r.data.destination_text === destination_text,
    { connector_id: connectorId, cavity, wire_number, color, mm2, destination_text, note },
    opts));
}

function upsertBomItem(sheetId, { position, description, part_number, quantity, unit }, opts = {}) {
  const key = part_number || description;
  return store.tx((s) => upsertRow(s, "harness_bom_items",
    (r) => r.data.sheet_id === sheetId && r.data.position === position && (r.data.part_number || r.data.description) === key,
    { sheet_id: sheetId, position, description, part_number, quantity, unit }, opts));
}

// ---------------------------------------------------------------- catalog / term ranges / suppliers / remarks

/** part_number is the ORIGINAL string exactly as the source wrote it - never altered. Matching
 *  against an existing row uses normalizePartNumber() only, so "928522-1" and " 928522-1 " match
 *  the same catalog entry without either ever being rewritten. */
function upsertCatalogEntry({ part_number, manufacturer, series, description,
  section_range_text, status_code, comment, source_url, term_min_mm2,
  term_max_mm2 }, opts = {}) {
  const key = normalizePartNumber(part_number);
  return store.tx((s) => upsertRow(s, "harness_catalog",
    (r) => normalizePartNumber(r.data.part_number) === key,
    { part_number, manufacturer, series, description, section_range_text, status_code, comment, source_url,
      term_min_mm2, term_max_mm2 },
    opts));
}

/** Merges a TERM_RANGE (min/max crimped cross-section, mm²) into the catalog entry for that
 *  terminal part number. If no catalog entry exists for it, a minimal stub is created AND an
 *  ambiguity is raised for review (критическое требование: "любые неоднозначные совпадения
 *  отправлять на проверку") rather than silently inventing a full catalog row. */
function mergeTermRange(partNumber, minMm2, maxMm2, opts = {}) {
  const key = normalizePartNumber(partNumber);
  return store.tx((s) => {
    const existing = s.harness_catalog.find((r) => normalizePartNumber(r.data.part_number) === key);
    if (!existing) {
      const r = upsertRow(s, "harness_catalog", () => null,
        { part_number: partNumber, manufacturer: null, series: null, description: null,
          section_range_text: null, status_code: "CHK", comment: "", source_url: "",
          term_min_mm2: minMm2, term_max_mm2: maxMm2 }, opts);
      recordReviewIssueIn(s, "term_range_without_catalog_entry",
        { part_number: partNumber, catalog_id: r.row.id },
        `Диапазон сечений для «${partNumber}» задан, но в каталоге такой номер отсутствовал - создана ` +
        "минимальная запись-заглушка, требует проверки.");
      return r;
    }
    return upsertRow(s, "harness_catalog", (r) => r.id === existing.id,
      { part_number: existing.data.part_number, term_min_mm2: minMm2, term_max_mm2: maxMm2 }, opts);
  });
}

/** Stores a source drawing PDF (or any future file) the same way project photos/attachments
 *  already are (server/storage.js, UPLOADS_DIR/<project-scoped folder>, servable from the
 *  existing static /uploads mount - no new serving code needed). file: {buffer, originalname,
 *  mimetype, size}. Idempotent per (project_id, original_filename): re-importing the same PDF
 *  again does not write a second copy to disk or a duplicate row. */
function attachFile(projectId, file, { sheetId = null, source = "import", actor = null } = {}) {
  return store.tx((s) => {
    const existing = s.harness_files.find((r) => r.data.project_id === projectId &&
      r.data.original_filename === (file.originalname || null));
    if (existing) return { row: existing, created: false };
    const { storageKey } = storage.saveProjectFile(projectId, file);
    const ts = nowIso();
    const data = { project_id: projectId, sheet_id: sheetId, original_filename: file.originalname || null,
      mime_type: file.mimetype, size: file.size, storage_key: storageKey };
    const fieldSources = {};
    Object.keys(data).forEach((k) => { fieldSources[k] = source; });
    const row = { id: uuidv4(), version: 1, data, field_sources: fieldSources, created_at: ts, updated_at: ts };
    s.harness_files.push(row);
    pushHistory(s, "harness_files", row.id, "created", source, actor, null, data);
    return { row, created: true };
  });
}

function upsertSupplier({ name, website, contact, notes }, opts = {}) {
  return store.tx((s) => upsertRow(s, "harness_suppliers", (r) => r.data.name === name,
    { name, website, contact, notes }, opts));
}

function upsertCatalogOffer(catalogId, supplierId, { supplier_part_number, price, currency,
  price_date, moq, lead_time_days, url, notes }, opts = {}) {
  return store.tx((s) => upsertRow(s, "harness_catalog_offers",
    (r) => r.data.catalog_id === catalogId && r.data.supplier_id === supplierId,
    { catalog_id: catalogId, supplier_id: supplierId, supplier_part_number, price, currency, price_date, moq,
      lead_time_days, url, notes },
    opts));
}

function upsertCommonRemark({ title, applies_to_text, applies_to_project_ids, description,
  recommendation }, opts = {}) {
  return store.tx((s) => upsertRow(s, "harness_common_remarks", (r) => r.data.title === title,
    { title, applies_to_text, applies_to_project_ids, description, recommendation }, opts));
}

function recordReviewIssueIn(s, issueCode, payload, reason) {
  // Writes into the SAME transaction (we are already inside store.tx() here) via
  // reviewQueueModel's own internal upsertIn(), so the row shape/dedup logic never drifts from
  // every other reviewQueue.upsert() caller in the app (completionRules.js, etc.).
  reviewQueue.upsertIn(s, { kind: "harness_import_issue", source: "harness_import", payload, reason,
    severity: "review", dedupeKey: `harness:${issueCode}:${JSON.stringify(payload)}` });
}

function recordReviewIssue(issueCode, payload, reason) {
  reviewQueue.upsert({ kind: "harness_import_issue", source: "harness_import", payload, reason,
    severity: "review", dedupeKey: `harness:${issueCode}:${JSON.stringify(payload)}` });
}

// ---------------------------------------------------------------- cross-section validation
// Ported as-is from Model_Electric's tools/build_specs.py (check_sheet/pin_flags) - a plain,
// deterministic check with nothing AI about it, useful from day one. Groups a sheet's pins by the
// physical crimp they share (same connector+cavity, except an unrecorded cavity ("—") on a
// multi-cavity connector groups each wire separately - mirrors the source exactly), sums their
// cross-sections, and compares against the terminal's allowed range from harness_catalog.
function sectionGroupKey(connector, pin) {
  if (pin.cavity === "—" && !(connector.cavities === 1 && connector.terminal_part_number)) {
    return `${connector.id}|—|${pin.wire_number}`;
  }
  return `${connector.id}|${pin.cavity}`;
}

function validateSheet(sheetId, opts = {}) {
  return store.tx((s) => {
    const connectors = s.harness_connectors.filter((r) => r.data.sheet_id === sheetId);
    const connectorById = new Map(connectors.map((c) => [c.id, c.data]));
    const pins = s.harness_pins.filter((r) => connectors.some((c) => c.id === r.data.connector_id));
    const groups = new Map();
    pins.forEach((p) => {
      if (p.data.mm2 === null || p.data.mm2 === undefined) return;
      const c = connectorById.get(p.data.connector_id);
      const key = sectionGroupKey(c, p.data);
      if (!groups.has(key)) groups.set(key, []);
      groups.get(key).push(p);
    });
    let changed = 0;
    groups.forEach((rows) => {
      const total = Math.round(rows.reduce((sum, r) => sum + r.data.mm2, 0) * 100) / 100;
      const doubleCrimp = rows.length > 1;
      const c = connectorById.get(rows[0].data.connector_id);
      let sectionCheck = "";
      if (c.terminal_part_number) {
        const key = normalizePartNumber(c.terminal_part_number);
        const cat = s.harness_catalog.find((r) => normalizePartNumber(r.data.part_number) === key);
        if (cat && cat.data.term_min_mm2 != null && cat.data.term_max_mm2 != null) {
          if (total > cat.data.term_max_mm2) sectionCheck = `${total} мм² > ${cat.data.term_max_mm2} мм² (макс. ${c.terminal_part_number})`;
          else if (total < cat.data.term_min_mm2) sectionCheck = `${total} мм² < ${cat.data.term_min_mm2} мм² (мин. ${c.terminal_part_number})`;
        }
      }
      rows.forEach((r) => {
        if (r.data.double_crimp !== doubleCrimp || r.data.section_check !== sectionCheck) {
          r.data.double_crimp = doubleCrimp;
          r.data.section_check = sectionCheck;
          r.field_sources.double_crimp = "computed";
          r.field_sources.section_check = "computed";
          r.updated_at = nowIso();
          changed += 1;
        }
      });
    });
    const allPins = s.harness_pins.filter((r) => connectors.some((c) => c.id === r.data.connector_id));
    return { groups: groups.size, pins_updated: changed,
      double_crimp_pins: allPins.filter((r) => r.data.double_crimp).length,
      section_problem_pins: allPins.filter((r) => r.data.section_check).length };
  });
}

// ---------------------------------------------------------------- reads

function getProjectRow(id) {
  return store.read((s) => s.harness_projects.find((r) => r.id === id) || null);
}
function listProjects() {
  return store.read((s) => s.harness_projects.map(toApi));
}
function listSheetsByProject(projectId) {
  return store.read((s) => s.harness_sheets.filter((r) => r.data.project_id === projectId).map(toApi));
}
function listConnectorsBySheet(sheetId) {
  return store.read((s) => s.harness_connectors.filter((r) => r.data.sheet_id === sheetId).map(toApi));
}
function listPinsByConnector(connectorId) {
  return store.read((s) => s.harness_pins.filter((r) => r.data.connector_id === connectorId).map(toApi));
}
function listBomItemsBySheet(sheetId) {
  return store.read((s) => s.harness_bom_items.filter((r) => r.data.sheet_id === sheetId).map(toApi));
}
function getCatalogEntry(partNumber) {
  const key = normalizePartNumber(partNumber);
  return store.read((s) => {
    const r = s.harness_catalog.find((row) => normalizePartNumber(row.data.part_number) === key);
    return r ? toApi(r) : null;
  });
}
function listCatalog() {
  return store.read((s) => s.harness_catalog.map(toApi));
}
function listCommonRemarks() {
  return store.read((s) => s.harness_common_remarks.map(toApi));
}

// ---------------------------------------------------------------- PR 2 read models (UI)
// The harness import (scripts/importModelElectric.js) records drawing-level ambiguities/gaps via
// recordReviewIssueIn() with payload.drawing_no set (source_pdf_missing, pin_without_connector) -
// see that script. The issue *code* itself isn't a separate stored field (reviewQueueModel's row
// shape is generic, shared with every other caller in this app), only encoded as the first segment
// of dedupe_key ("harness:<code>:..."), so it's recovered from there rather than by widening that
// shared model for this one caller.
const ISSUE_CODE_RE = /^harness:([a-z0-9_]+):/;
function issueCodeOf(reviewRow) {
  const m = ISSUE_CODE_RE.exec(reviewRow.dedupe_key || "");
  return m ? m[1] : "other";
}
// Issue codes that mean the imported data itself is incomplete/inconsistent (a missing source PDF,
// a pin pointing at a connector that was never recorded) vs. ones that just need a human glance at
// a catalog entry (an unmatched part number, a term-range stub) - used to colour a project's status
// the same way a cross-section violation does (validateSheet() below), never to hide either kind.
const CRITICAL_ISSUE_CODES = new Set(["source_pdf_missing", "pin_without_connector"]);

/** One row per harness_projects entry, with aggregate counts and a traffic-light "kd" (КД =
 *  конструкторская документация) status for the card-grid main screen (PR 2). Everything here is
 *  derived read-only from already-stored data (pins' computed double_crimp/section_check,
 *  review_queue's harness_import_issue items matching this project's drawing_no) - nothing new is
 *  written. completeness is a simple, deliberately rough UI indicator (not a certified metric). */
function summarizeProjects() {
  return store.read((s) => {
    const issuesByDrawing = new Map();
    s.review_queue.filter((r) => !r.resolved && r.kind === "harness_import_issue").forEach((r) => {
      const dn = r.payload && r.payload.drawing_no;
      if (!dn) return;   // catalog-wide issues (e.g. part_number_not_in_catalog) aren't one project's
      if (!issuesByDrawing.has(dn)) issuesByDrawing.set(dn, []);
      issuesByDrawing.get(dn).push(issueCodeOf(r));
    });
    const sheetsByProject = new Map();
    s.harness_sheets.forEach((sh) => {
      if (!sheetsByProject.has(sh.data.project_id)) sheetsByProject.set(sh.data.project_id, []);
      sheetsByProject.get(sh.data.project_id).push(sh);
    });
    const connectorsBySheet = new Map();
    s.harness_connectors.forEach((c) => {
      if (!connectorsBySheet.has(c.data.sheet_id)) connectorsBySheet.set(c.data.sheet_id, []);
      connectorsBySheet.get(c.data.sheet_id).push(c);
    });
    const pinsByConnector = new Map();
    s.harness_pins.forEach((p) => {
      if (!pinsByConnector.has(p.data.connector_id)) pinsByConnector.set(p.data.connector_id, []);
      pinsByConnector.get(p.data.connector_id).push(p);
    });
    const bomBySheet = new Map();
    s.harness_bom_items.forEach((b) => {
      if (!bomBySheet.has(b.data.sheet_id)) bomBySheet.set(b.data.sheet_id, []);
      bomBySheet.get(b.data.sheet_id).push(b);
    });
    const filesByProject = new Map();
    s.harness_files.forEach((f) => {
      if (!filesByProject.has(f.data.project_id)) filesByProject.set(f.data.project_id, []);
      filesByProject.get(f.data.project_id).push(f);
    });

    return s.harness_projects.map((proj) => {
      const sheets = sheetsByProject.get(proj.id) || [];
      let connectors = 0, pins = 0, bomItems = 0, doubleCrimp = 0, sectionProblem = 0;
      sheets.forEach((sh) => {
        const conns = connectorsBySheet.get(sh.id) || [];
        connectors += conns.length;
        conns.forEach((c) => {
          (pinsByConnector.get(c.id) || []).forEach((p) => {
            pins += 1;
            if (p.data.double_crimp) doubleCrimp += 1;
            if (p.data.section_check) sectionProblem += 1;
          });
        });
        bomItems += (bomBySheet.get(sh.id) || []).length;
      });
      const codes = issuesByDrawing.get(proj.data.drawing_no) || [];
      const errFromIssues = codes.filter((c) => CRITICAL_ISSUE_CODES.has(c)).length;
      const warnFromIssues = codes.length - errFromIssues;
      const errCount = sectionProblem + errFromIssues;
      const warnCount = doubleCrimp + warnFromIssues;
      const status = errCount > 0 ? "err" : (warnCount > 0 ? "warn" : "ok");
      const remarksCount = errCount + warnCount;
      const completeness = status === "ok" ? 100 : Math.max(15, 100 - remarksCount * 12);
      return Object.assign(toApi(proj), {
        counts: { sheets: sheets.length, connectors, pins, bom_items: bomItems,
          files: (filesByProject.get(proj.id) || []).length },
        kd: { status, remarks_count: remarksCount, err_count: errCount, warn_count: warnCount, completeness }
      });
    });
  });
}

/** Full nested detail for one project (sheets -> connectors -> pins, BOM items, attached drawing
 *  files, and the import-time review-queue issues for its drawing_no) - the "Открыть" drill-down on
 *  the PR 2 main screen. Returns null if the project doesn't exist. */
function getProjectDetail(projectId) {
  return store.read((s) => {
    const proj = s.harness_projects.find((r) => r.id === projectId);
    if (!proj) return null;
    const files = s.harness_files.filter((r) => r.data.project_id === projectId).map((f) =>
      Object.assign(toApi(f), { url: storage.urlForStorageKey(f.data.storage_key) }));
    const filesById = new Map(files.map((f) => [f.id, f]));
    const linkedFileIds = new Set();
    const sheets = s.harness_sheets.filter((r) => r.data.project_id === projectId).map((sh) => {
      const connectors = s.harness_connectors.filter((c) => c.data.sheet_id === sh.id).map((c) =>
        Object.assign(toApi(c), { pins: s.harness_pins.filter((p) => p.data.connector_id === c.id).map(toApi) }));
      const bomItems = s.harness_bom_items.filter((b) => b.data.sheet_id === sh.id).map(toApi);
      // A sheet's source PDF is linked the other way round (harness_sheets.source_pdf_file_id ->
      // harness_files.id), never harness_files.sheet_id -> harness_sheets.id: attachFile() runs
      // before the sheet row exists (scripts/importModelElectric.js), so sheet_id on the file row
      // is always null by design - see that script's own comment on the ordering.
      const sheetFile = sh.data.source_pdf_file_id ? filesById.get(sh.data.source_pdf_file_id) : null;
      if (sheetFile) linkedFileIds.add(sheetFile.id);
      return Object.assign(toApi(sh), { connectors, bom_items: bomItems,
        files: sheetFile ? [sheetFile] : [] });
    });
    const issues = s.review_queue.filter((r) => !r.resolved && r.kind === "harness_import_issue" &&
      r.payload && r.payload.drawing_no === proj.data.drawing_no).map((r) => ({
      id: r.id, code: issueCodeOf(r), reason: r.reason || null, payload: clone(r.payload)
    }));
    return { project: toApi(proj), sheets, files_without_sheet: files.filter((f) => !linkedFileIds.has(f.id)), issues };
  });
}

/** One row per (part_number, project) across the given set of sheets - the building block for the
 *  PR 3 "сводный BOM" (merge several projects, total need per catalog number). Kept here, not in
 *  a route, since no API exists yet in this PR; PR 3 wires this up behind an endpoint. */
function aggregateBom(sheetIds) {
  return store.read((s) => {
    const items = s.harness_bom_items.filter((r) => sheetIds.includes(r.data.sheet_id));
    const byKey = new Map();
    items.forEach((r) => {
      const key = normalizePartNumber(r.data.part_number) || `desc:${r.data.description}`;
      if (!byKey.has(key)) {
        byKey.set(key, { part_number: r.data.part_number, description: r.data.description, unit: r.data.unit,
          quantity: 0, sheet_ids: [] });
      }
      const agg = byKey.get(key);
      agg.quantity += Number(r.data.quantity) || 0;
      agg.sheet_ids.push(r.data.sheet_id);
    });
    return Array.from(byKey.values());
  });
}

module.exports = {
  normalizePartNumber,
  upsertProject, createManualProject, upsertSheet, upsertConnector, upsertPin, upsertBomItem,
  upsertCatalogEntry, mergeTermRange, upsertSupplier, upsertCatalogOffer, upsertCommonRemark,
  attachFile, recordReviewIssue, validateSheet,
  getProjectRow, listProjects, listSheetsByProject, listConnectorsBySheet, listPinsByConnector,
  listBomItemsBySheet, getCatalogEntry, listCatalog, listCommonRemarks, aggregateBom,
  summarizeProjects, getProjectDetail,
  MANUAL_EDITABLE
};
