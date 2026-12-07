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

// run_id (optional) tags every history entry written by one admin-triggered import run (see
// "import run / rollback" section below) so that specific run - and only that run - can later be
// undone via rollbackImportRun(), without touching anything else: a manual edit, an earlier import
// run, or unrelated data from any other part of the app. null for every non-import caller (manual
// edits, future API writes), exactly as before this existed.
function pushHistory(s, entityType, entityId, action, source, actor, previousValue, newValue, runId) {
  s.harness_history.push({
    id: uuidv4(), entity_type: entityType, entity_id: entityId, action,
    source: source || null, actor: actor || null,
    previous_value: previousValue === undefined ? null : clone(previousValue),
    new_value: newValue === undefined ? null : clone(newValue),
    run_id: runId || null,
    at: nowIso()
  });
}

/**
 * Generic upsert used by every entity-specific function below: finds an existing row in
 * `collection` via `matchFn`, and either creates it (first time) or merges in only the fields that
 * actually changed (skipping any field a person has manually edited since, unless this call is
 * itself the manual edit - source === "manual"). Returns {row, created, changed}.
 */
function upsertRow(s, collection, matchFn, incoming, { source = "import", actor = null, runId = null } = {}) {
  const coll = s[collection];
  const existing = coll.find(matchFn);
  const ts = nowIso();
  if (!existing) {
    const data = clone(incoming);
    const fieldSources = {};
    Object.keys(data).forEach((k) => { fieldSources[k] = source; });
    const row = { id: uuidv4(), version: 1, data, field_sources: fieldSources, created_at: ts, updated_at: ts };
    coll.push(row);
    pushHistory(s, collection, row.id, "created", source, actor, null, data, runId);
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
    changes.forEach(([k, prev, next]) => pushHistory(s, collection, existing.id, `updated:${k}`, source, actor, prev, next, runId));
  }
  return { row: existing, created: false, changed: changes.length > 0 };
}

function toApi(row) {
  return Object.assign({ id: row.id, version: row.version, created_at: row.created_at, updated_at: row.updated_at },
    clone(row.data));
}

// ---------------------------------------------------------------- projects / sheets / connectors / pins / bom

// Every "...In(s, ...)" function below is the state-mutating core of its "..." counterpart - no
// store.tx(), no persist(), just a synchronous mutation of the `s` object it's given. This is what
// lets runImportIn() (the "import run" section further down) compose an entire import into ONE
// caller-controlled transaction (either the live store.tx() for a real apply, or a disposable
// in-memory clone for a preview) instead of one independent store.tx() per row. Each public
// "..." function keeps its existing signature/behavior exactly, now as a one-line store.tx()
// wrapper over its "...In" twin - every existing caller (the CLI importer, tests) is unaffected.
function upsertProjectIn(s, { drawing_no = null, brand, model, status = "active", notes = "" }, opts = {}) {
  return upsertRow(s, "harness_projects",
    (r) => drawing_no != null && r.data.drawing_no === drawing_no,
    { drawing_no, brand, model, status, notes }, opts);
}
function upsertProject(data, opts = {}) {
  return store.tx((s) => upsertProjectIn(s, data, opts));
}

function createManualProject({ brand, model, status = "active", notes = "" }, { actor = null } = {}) {
  return store.tx((s) => upsertRow(s, "harness_projects", () => null,
    { drawing_no: null, brand, model, status, notes }, { source: "manual", actor }));
}

// Optional fields below default to `undefined`, not "" / [] / null: upsertRow() skips any field
// whose incoming value is `undefined` (see its own comment), so a caller that omits a field - e.g.
// a future partial update from an API route - leaves it exactly as it was, rather than blanking it
// out. The importer itself always supplies every field it knows about explicitly either way.
function upsertSheetIn(s, projectId, { sheet_label, description, remarks, source_pdf_file_id }, opts = {}) {
  return upsertRow(s, "harness_sheets",
    (r) => r.data.project_id === projectId && r.data.sheet_label === sheet_label,
    { project_id: projectId, sheet_label, description, remarks, source_pdf_file_id }, opts);
}
function upsertSheet(projectId, data, opts = {}) {
  return store.tx((s) => upsertSheetIn(s, projectId, data, opts));
}

function upsertConnectorIn(s, sheetId, { ref, bom_position, part_number, kind, cavities,
  terminal_part_number, terminal_qty, note }, opts = {}) {
  return upsertRow(s, "harness_connectors",
    (r) => r.data.sheet_id === sheetId && r.data.ref === ref && r.data.bom_position === bom_position,
    { sheet_id: sheetId, ref, bom_position, part_number, kind, cavities, terminal_part_number, terminal_qty, note },
    opts);
}
function upsertConnector(sheetId, data, opts = {}) {
  return store.tx((s) => upsertConnectorIn(s, sheetId, data, opts));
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
function upsertPinIn(s, connectorId, { cavity, wire_number, color, mm2, destination_text, note }, opts = {}) {
  return upsertRow(s, "harness_pins",
    (r) => r.data.connector_id === connectorId && r.data.cavity === cavity && r.data.wire_number === wire_number &&
      r.data.destination_text === destination_text,
    { connector_id: connectorId, cavity, wire_number, color, mm2, destination_text, note },
    opts);
}
function upsertPin(connectorId, data, opts = {}) {
  return store.tx((s) => upsertPinIn(s, connectorId, data, opts));
}

function upsertBomItemIn(s, sheetId, { position, description, part_number, quantity, unit }, opts = {}) {
  const key = part_number || description;
  return upsertRow(s, "harness_bom_items",
    (r) => r.data.sheet_id === sheetId && r.data.position === position && (r.data.part_number || r.data.description) === key,
    { sheet_id: sheetId, position, description, part_number, quantity, unit }, opts);
}
function upsertBomItem(sheetId, data, opts = {}) {
  return store.tx((s) => upsertBomItemIn(s, sheetId, data, opts));
}

// ---------------------------------------------------------------- catalog / term ranges / suppliers / remarks

/** part_number is the ORIGINAL string exactly as the source wrote it - never altered. Matching
 *  against an existing row uses normalizePartNumber() only, so "928522-1" and " 928522-1 " match
 *  the same catalog entry without either ever being rewritten. */
function upsertCatalogEntryIn(s, { part_number, manufacturer, series, description,
  section_range_text, status_code, comment, source_url, term_min_mm2,
  term_max_mm2 }, opts = {}) {
  const key = normalizePartNumber(part_number);
  return upsertRow(s, "harness_catalog",
    (r) => normalizePartNumber(r.data.part_number) === key,
    { part_number, manufacturer, series, description, section_range_text, status_code, comment, source_url,
      term_min_mm2, term_max_mm2 },
    opts);
}
function upsertCatalogEntry(data, opts = {}) {
  return store.tx((s) => upsertCatalogEntryIn(s, data, opts));
}

/** Merges a TERM_RANGE (min/max crimped cross-section, mm²) into the catalog entry for that
 *  terminal part number. If no catalog entry exists for it, a minimal stub is created AND an
 *  ambiguity is raised for review (критическое требование: "любые неоднозначные совпадения
 *  отправлять на проверку") rather than silently inventing a full catalog row. */
function mergeTermRangeIn(s, partNumber, minMm2, maxMm2, opts = {}) {
  const key = normalizePartNumber(partNumber);
  const existing = s.harness_catalog.find((r) => normalizePartNumber(r.data.part_number) === key);
  if (!existing) {
    const r = upsertRow(s, "harness_catalog", () => null,
      { part_number: partNumber, manufacturer: null, series: null, description: null,
        section_range_text: null, status_code: "CHK", comment: "", source_url: "",
        term_min_mm2: minMm2, term_max_mm2: maxMm2 }, opts);
    recordReviewIssueIn(s, "term_range_without_catalog_entry",
      { part_number: partNumber, catalog_id: r.row.id },
      `Диапазон сечений для «${partNumber}» задан, но в каталоге такой номер отсутствовал - создана ` +
      "минимальная запись-заглушка, требует проверки.", opts.runId);
    return r;
  }
  return upsertRow(s, "harness_catalog", (r) => r.id === existing.id,
    { part_number: existing.data.part_number, term_min_mm2: minMm2, term_max_mm2: maxMm2 }, opts);
}
function mergeTermRange(partNumber, minMm2, maxMm2, opts = {}) {
  return store.tx((s) => mergeTermRangeIn(s, partNumber, minMm2, maxMm2, opts));
}

/** Stores a source drawing PDF (or any future file) the same way project photos/attachments
 *  already are (server/storage.js, UPLOADS_DIR/<project-scoped folder>, servable from the
 *  existing static /uploads mount - no new serving code needed). file: {buffer, originalname,
 *  mimetype, size}. Idempotent per (project_id, original_filename): re-importing the same PDF
 *  again does not write a second copy to disk or a duplicate row. */
// dryRun (default false): used only by runImportIn()'s live preview (see "import run" section
// below), where the enclosing store.tx() will itself be rolled back - but store.tx() only ever
// protects the JSON state, never an arbitrary side effect run inside it, so a real disk write here
// would NOT be undone by that rollback. dryRun skips storage.saveProjectFile() entirely and pushes
// a placeholder row (storage_key: null) good enough for the sheet-linking and report tallying a
// preview needs; it is discarded along with everything else once the enclosing transaction aborts.
function attachFileIn(s, projectId, file, { sheetId = null, source = "import", actor = null, runId = null,
  dryRun = false } = {}) {
  const existing = s.harness_files.find((r) => r.data.project_id === projectId &&
    r.data.original_filename === (file.originalname || null));
  if (existing) return { row: existing, created: false };
  const storageKey = dryRun ? null : storage.saveProjectFile(projectId, file).storageKey;
  const ts = nowIso();
  const data = { project_id: projectId, sheet_id: sheetId, original_filename: file.originalname || null,
    mime_type: file.mimetype, size: file.size, storage_key: storageKey };
  const fieldSources = {};
  Object.keys(data).forEach((k) => { fieldSources[k] = source; });
  const row = { id: uuidv4(), version: 1, data, field_sources: fieldSources, created_at: ts, updated_at: ts };
  s.harness_files.push(row);
  pushHistory(s, "harness_files", row.id, "created", source, actor, null, data, runId);
  return { row, created: true };
}
function attachFile(projectId, file, opts = {}) {
  return store.tx((s) => attachFileIn(s, projectId, file, opts));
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

function upsertCommonRemarkIn(s, { title, applies_to_text, applies_to_project_ids, description,
  recommendation }, opts = {}) {
  return upsertRow(s, "harness_common_remarks", (r) => r.data.title === title,
    { title, applies_to_text, applies_to_project_ids, description, recommendation }, opts);
}
function upsertCommonRemark(data, opts = {}) {
  return store.tx((s) => upsertCommonRemarkIn(s, data, opts));
}

// runId (optional, 5th arg) tags WHICH import run most recently raised/reaffirmed this issue, for
// rollbackImportRun() to resolve it when that run is undone - critically, it is stamped onto the
// STORED payload only, never folded into dedupeKey: the key must stay a function of the stable
// fields alone, or every re-import would mint a fresh dedupeKey (new run id each time) and pile up
// duplicate review-queue rows for the same underlying gap - exactly what критическое требование
// ("не создавать дубликаты", "сохрани идемпотентность") forbids.
function recordReviewIssueIn(s, issueCode, payload, reason, runId) {
  const dedupeKey = `harness:${issueCode}:${JSON.stringify(payload)}`;
  // Ownership for rollback purposes is whichever run FIRST raised this issue, never reassigned to
  // a later run that merely reaffirms it on an otherwise-no-op re-import (that later run may well
  // leave zero harness_history entries of its own, since nothing else changed, and so would never
  // itself be rollback-able - reassigning ownership to it would then make the issue unreachable
  // from the run that actually can be rolled back).
  const existing = s.review_queue.find((r) => r.dedupe_key === dedupeKey);
  const effectiveRunId = (existing && existing.payload && existing.payload._import_run_id) || runId || null;
  const storedPayload = effectiveRunId ? Object.assign({}, payload, { _import_run_id: effectiveRunId }) : payload;
  // Writes into the SAME transaction (we are already inside store.tx() here) via
  // reviewQueueModel's own internal upsertIn(), so the row shape/dedup logic never drifts from
  // every other reviewQueue.upsert() caller in the app (completionRules.js, etc.).
  reviewQueue.upsertIn(s, { kind: "harness_import_issue", source: "harness_import", payload: storedPayload, reason,
    severity: "review", dedupeKey });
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

function validateSheetIn(s, sheetId) {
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
}
function validateSheet(sheetId) {
  return store.tx((s) => validateSheetIn(s, sheetId));
}

// ---------------------------------------------------------------- import run (admin-triggered
// initial import + any later re-import)
//
// Composes the *In() functions above into ONE caller-controlled transaction per run - used by both
// the CLI importer (scripts/importModelElectric.js, which keeps its own disposable-file-copy trick
// for --dry-run against a throwaway DATA_DIR) and the admin "Импорт данных" UI
// (server/routes/harnessImportAdmin.js), which runs IN-PROCESS against the already-loaded live
// store singleton on Railway - there is no second store instance to point a disposable copy at
// inside a long-running server. A live preview instead runs the exact same mutation as apply
// against the real state and then aborts the enclosing store.tx() via a thrown sentinel, which
// store.tx() already restores from its own pre-tx snapshot on any thrown error - see
// previewImport() below. dryRun additionally skips attachFileIn()'s real disk write, since
// store.tx()'s rollback only ever protects the JSON state, never an arbitrary side effect run
// inside it.
//
// run_id ties every row a run creates or changes back to that one run via harness_history
// (pushHistory's runId parameter), so rollbackImportRun() can undo exactly that run and nothing
// else - never a whole-file restore, which could also discard unrelated work done elsewhere in the
// app since the backup was taken (критическое требование 7: "не изменяй существующие проекты
// конструкторского отдела, задачи, историю").

function emptyCounts() {
  return { created: 0, updated: 0, unchanged: 0 };
}
function tallyInto(counts, result) {
  if (result.created) counts.created += 1;
  else if (result.changed) counts.updated += 1;
  else counts.unchanged += 1;
}

/**
 * The whole Model_Electric import, as one state mutation (no store.tx()/persist() of its own - the
 * caller controls that). `snapshot` is the parsed scripts/harness_import/snapshot.json;
 * `loadPdf(folder, filename) => Buffer|null` abstracts over where the vendored PDFs actually live,
 * so this function never needs to know scripts/'s own directory layout. Returns the same report
 * shape scripts/importModelElectric.js has always produced (ground truth: 12/34/117/519/154 rows
 * for projects/sheets/connectors/pins/bom_items - see tests/test_harness_import.py).
 */
function runImportIn(s, snapshot, { actor = null, dryRun = false, loadPdf = null, runId = null } = {}) {
  const report = {
    projects: emptyCounts(), sheets: emptyCounts(), connectors: emptyCounts(), pins: emptyCounts(),
    bom_items: emptyCounts(), catalog: emptyCounts(), term_ranges: emptyCounts(), common_remarks: emptyCounts(),
    files: emptyCounts(), files_missing_from_vendor: [], double_crimp_pins: 0, section_problem_pins: 0, errors: []
  };
  const opts = { source: "import", actor, runId };

  snapshot.drawings.forEach((d) => {
    let projectId;
    try {
      const pr = upsertProjectIn(s, { drawing_no: d.drawing_no, brand: d.brand, model: d.model,
        status: "active", notes: "" }, opts);
      tallyInto(report.projects, pr);
      projectId = pr.row.id;
    } catch (e) {
      report.errors.push(`project ${d.drawing_no} (${d.brand} ${d.model}): ${e.message}`);
      return;
    }

    d.sheets.forEach((sh) => {
      let sheetId;
      try {
        // Source PDF, if the caller's loadPdf() actually has it (see SNAPSHOT_SOURCE.md - drawing 6
        // is a known, pre-existing gap in Model_Electric itself: the source repo never committed its
        // PDFs). Linked to the sheet in the SAME upsert call as everything else known about it,
        // never a separate partial call - see upsertSheetIn()'s own comment on why that matters.
        let fileId = null;
        const pdfName = (d.source_pdfs || {})[sh.sheet_label];
        if (pdfName) {
          const buffer = loadPdf ? loadPdf(d.folder, pdfName) : null;
          if (buffer) {
            const fr = attachFileIn(s, projectId, { buffer, originalname: pdfName,
              mimetype: "application/pdf", size: buffer.length }, Object.assign({}, opts, { sheetId: null, dryRun }));
            tallyInto(report.files, { created: fr.created, changed: false });
            fileId = fr.row.id;
          } else {
            report.files_missing_from_vendor.push(`${d.folder}/${pdfName} (лист ${sh.sheet_label})`);
            recordReviewIssueIn(s, "source_pdf_missing", { drawing_no: d.drawing_no, sheet_label: sh.sheet_label,
              expected_file: pdfName },
              `Лист ${sh.sheet_label} (${d.brand} ${d.model}): исходный PDF «${pdfName}» объявлен в данных, ` +
              "но отсутствует в зафиксированном снапшоте - его нет и в самом репозитории Model_Electric " +
              "на момент снятия снапшота.", runId);
          }
        }
        const sr = upsertSheetIn(s, projectId, { sheet_label: sh.sheet_label, description: sh.description,
          remarks: sh.remarks || [], source_pdf_file_id: fileId }, opts);
        tallyInto(report.sheets, sr);
        sheetId = sr.row.id;
      } catch (e) {
        report.errors.push(`sheet ${d.drawing_no}/${sh.sheet_label}: ${e.message}`);
        return;
      }

      const connectorIdByRef = new Map();
      sh.connectors.forEach((c) => {
        try {
          const cr = upsertConnectorIn(s, sheetId, { ref: c.ref, bom_position: c.bom_position,
            part_number: c.part_number, kind: c.kind, cavities: c.cavities,
            terminal_part_number: c.terminal_part_number, terminal_qty: c.terminal_qty, note: c.note }, opts);
          tallyInto(report.connectors, cr);
          // A sheet can repeat the same `ref` across different BOM positions (e.g. two identical
          // connector slots) - any one of them is a fine match target for pins, which only ever key
          // off (ref, cavity, wire) within a sheet, same as the source data itself does.
          if (!connectorIdByRef.has(c.ref)) connectorIdByRef.set(c.ref, cr.row.id);
        } catch (e) {
          report.errors.push(`connector ${d.drawing_no}/${sh.sheet_label}/${c.ref}: ${e.message}`);
        }
      });

      sh.pins.forEach((p) => {
        const connectorId = connectorIdByRef.get(p.ref);
        if (!connectorId) {
          report.errors.push(`pin ${d.drawing_no}/${sh.sheet_label}: ref "${p.ref}" has no matching connector`);
          recordReviewIssueIn(s, "pin_without_connector", { drawing_no: d.drawing_no, sheet_label: sh.sheet_label,
            ref: p.ref, wire_number: p.wire_number },
            `Лист ${sh.sheet_label} (${d.brand} ${d.model}): провод №${p.wire_number} ссылается на разъём ` +
            `«${p.ref}», которого нет среди разъёмов этого листа.`, runId);
          return;
        }
        try {
          const pr = upsertPinIn(s, connectorId, { cavity: p.cavity, wire_number: p.wire_number,
            color: p.color, mm2: p.mm2, destination_text: p.destination_text, note: p.note }, opts);
          tallyInto(report.pins, pr);
        } catch (e) {
          report.errors.push(`pin ${d.drawing_no}/${sh.sheet_label}/${p.ref}:${p.cavity}: ${e.message}`);
        }
      });

      sh.bom_items.forEach((b) => {
        try {
          const br = upsertBomItemIn(s, sheetId, { position: b.position, description: b.description,
            part_number: b.part_number, quantity: b.quantity, unit: b.unit }, opts);
          tallyInto(report.bom_items, br);
        } catch (e) {
          report.errors.push(`bom ${d.drawing_no}/${sh.sheet_label}/${b.position}: ${e.message}`);
        }
      });

      // Cross-section validation needs harness_catalog's term ranges, which are not imported until
      // the pass below - so it only runs once, after the catalog is fully loaded, not per sheet here.
    });
  });

  snapshot.catalog.forEach((c) => {
    try {
      const cr = upsertCatalogEntryIn(s, { part_number: c.part_number, manufacturer: c.manufacturer,
        series: c.series, description: c.description, section_range_text: c.section_range_text,
        status_code: c.status_code, comment: c.comment, source_url: c.source_url }, opts);
      tallyInto(report.catalog, cr);
    } catch (e) {
      report.errors.push(`catalog ${c.part_number}: ${e.message}`);
    }
  });

  snapshot.term_ranges.forEach((t) => {
    try {
      const tr = mergeTermRangeIn(s, t.part_number, t.min_mm2, t.max_mm2, opts);
      tallyInto(report.term_ranges, tr);
    } catch (e) {
      report.errors.push(`term_range ${t.part_number}: ${e.message}`);
    }
  });

  snapshot.common_remarks.forEach((r) => {
    try {
      const rr = upsertCommonRemarkIn(s, { title: r.title, applies_to_text: r.applies_to_text,
        applies_to_project_ids: [], description: r.description, recommendation: r.recommendation }, opts);
      tallyInto(report.common_remarks, rr);
    } catch (e) {
      report.errors.push(`common_remark "${r.title}": ${e.message}`);
    }
  });

  // Cross-section validation, now that the full catalog (incl. term ranges) is loaded. Cheap: this
  // whole dataset is a few hundred rows. Every pin belongs to exactly one sheet (via its
  // connector), so summing validateSheetIn()'s per-sheet counts gives the dataset-wide totals.
  report.double_crimp_pins = 0;
  report.section_problem_pins = 0;
  snapshot.drawings.forEach((d) => {
    d.sheets.forEach((sh) => {
      const project = s.harness_projects.find((p) => p.data.drawing_no === d.drawing_no);
      if (!project) return;
      const sheet = s.harness_sheets.find((r) => r.data.project_id === project.id && r.data.sheet_label === sh.sheet_label);
      if (!sheet) return;
      const vr = validateSheetIn(s, sheet.id);
      report.double_crimp_pins += vr.double_crimp_pins;
      report.section_problem_pins += vr.section_problem_pins;
    });
  });

  // Flag any BOM/connector/terminal part number that never resolved to a catalog entry after the
  // full catalog import - критическое требование: "любые неоднозначные совпадения отправлять на
  // проверку", including an outright miss, not just a collision.
  const catalogKeys = new Set(s.harness_catalog.map((c) => normalizePartNumber(c.data.part_number)));
  const unresolved = new Set();
  snapshot.drawings.forEach((d) => d.sheets.forEach((sh) => {
    sh.connectors.forEach((c) => {
      [c.part_number, c.terminal_part_number].forEach((pn) => {
        if (pn && !catalogKeys.has(normalizePartNumber(pn))) unresolved.add(pn);
      });
    });
    sh.bom_items.forEach((b) => { if (b.part_number && !catalogKeys.has(normalizePartNumber(b.part_number))) unresolved.add(b.part_number); });
  }));
  unresolved.forEach((pn) => {
    recordReviewIssueIn(s, "part_number_not_in_catalog", { part_number: pn },
      `Каталожный номер «${pn}» встречается в разъёмах/BOM, но отсутствует в каталоге - требует проверки.`, runId);
  });
  report.unresolved_part_numbers = Array.from(unresolved);

  return report;
}

const PREVIEW_ABORT = Symbol("harness-import-preview-abort");

/** Runs the whole import against the LIVE store inside a transaction that is always rolled back -
 *  never persisted, never writes a file to disk (dryRun: true threads through to attachFileIn()).
 *  This is the admin "Импорт данных" UI's first step (dry-run/preview); see runImportIn()'s own
 *  comment for why a live preview can't reuse the CLI's disposable-file-copy trick. */
function previewImport(snapshot, { actor = null, loadPdf = null } = {}) {
  let report;
  try {
    store.tx((s) => {
      report = runImportIn(s, snapshot, { actor, dryRun: true, loadPdf });
      const abort = new Error("harness import preview (not a real failure - always aborted)");
      abort[PREVIEW_ABORT] = true;
      throw abort;
    });
  } catch (e) {
    if (e[PREVIEW_ABORT] !== true) throw e;   // a genuine bug in the transaction must still surface
  }
  return report;
}

/** Runs the whole import for real, as ONE atomic transaction (store.tx() persists exactly once on
 *  success, and rolls back completely if anything throws - критическое требование "сохрани
 *  идемпотентность"). Returns {report, import_run_id}; the run id is what rollbackImportRun()
 *  needs to undo exactly this run later. */
function applyImport(snapshot, { actor = null, loadPdf = null } = {}) {
  const runId = uuidv4();
  const report = store.tx((s) => runImportIn(s, snapshot, { actor, dryRun: false, loadPdf, runId }));
  return { report, import_run_id: runId };
}

/** One row per import run that actually changed something (a no-op re-import, where nothing
 *  changed, leaves no harness_history entries and so is invisible here - there is nothing to roll
 *  back). Newest first. */
function listImportRuns() {
  return store.read((s) => {
    const byRun = new Map();
    s.harness_history.forEach((h) => {
      if (!h.run_id) return;
      if (!byRun.has(h.run_id)) {
        byRun.set(h.run_id, { run_id: h.run_id, actor: h.actor, at: h.at, created: 0, updated: 0, rolled_back: false });
      }
      const run = byRun.get(h.run_id);
      if (h.at < run.at) run.at = h.at;   // the run's own start time, not its last write
      if (h.entity_type === "import_run" && h.action === "rolled_back") { run.rolled_back = true; return; }
      if (h.action === "created") run.created += 1;
      else if (h.action.startsWith("updated:")) run.updated += 1;
    });
    return Array.from(byRun.values()).sort((a, b) => b.at.localeCompare(a.at));
  });
}

/** Undoes exactly one import run: deletes every row it created and restores every field it changed
 *  to its own recorded previous_value - never anything from a different run, never anything a
 *  person has since edited by hand (field_sources "manual" always wins, even during a rollback),
 *  and never anything outside the harness_* collections. Only the single most recent,
 *  not-yet-rolled-back run may be undone this way, so this can never partially unwind an older run
 *  while a newer run's changes remain on top of it.
 *
 *  This is the safe, scoped undo meant for normal, day-to-day use from the admin UI. A full-file
 *  backup is taken separately before every apply (server/routes/harnessImportAdmin.js) as a
 *  last-resort MANUAL recovery path for a catastrophic scenario - restoring it wholesale can also
 *  discard unrelated work done elsewhere in the app since the backup was taken, which is exactly
 *  why it is not what this function, or the in-app "Откатить" button, does. */
function rollbackImportRun(runId, actor) {
  return store.tx((s) => {
    const entries = s.harness_history.filter((h) => h.run_id === runId);
    if (!entries.length) return { error: "not_found" };
    if (entries.some((h) => h.entity_type === "import_run" && h.action === "rolled_back")) {
      return { error: "already_rolled_back" };
    }
    const runStart = entries.reduce((min, h) => (h.at < min ? h.at : min), entries[0].at);
    const newerActiveRun = s.harness_history.some((h) =>
      h.run_id && h.run_id !== runId && h.at > runStart &&
      !s.harness_history.some((x) => x.run_id === h.run_id && x.entity_type === "import_run" && x.action === "rolled_back"));
    if (newerActiveRun) return { error: "newer_run_exists" };

    const createdKeys = new Set();
    entries.forEach((h) => { if (h.action === "created") createdKeys.add(`${h.entity_type}:${h.entity_id}`); });

    const reverted = {};
    entries.forEach((h) => {
      if (!h.action.startsWith("updated:")) return;
      if (createdKeys.has(`${h.entity_type}:${h.entity_id}`)) return;   // being deleted anyway
      const field = h.action.slice("updated:".length);
      const coll = s[h.entity_type];
      const row = coll && coll.find((r) => r.id === h.entity_id);
      if (!row || row.field_sources[field] === "manual") return;   // a later human edit always wins
      row.data[field] = clone(h.previous_value);
      row.field_sources[field] = "import";
      row.updated_at = nowIso();
      reverted[h.entity_type] = (reverted[h.entity_type] || 0) + 1;
    });

    const removed = {};
    createdKeys.forEach((key) => {
      const sep = key.indexOf(":");
      const entityType = key.slice(0, sep);
      const id = key.slice(sep + 1);
      const coll = s[entityType];
      if (!coll) return;
      const idx = coll.findIndex((r) => r.id === id);
      if (idx === -1) return;
      if (entityType === "harness_files" && coll[idx].data.storage_key) {
        storage.deleteStoredFile(coll[idx].data.storage_key);   // best-effort; an orphan here is harmless
      }
      coll.splice(idx, 1);
      removed[entityType] = (removed[entityType] || 0) + 1;
    });

    // Review issues this run raised are no longer meaningful once its data is gone - resolve them
    // rather than leaving a stale "needs review" item with nothing left to review.
    const dedupeKeys = s.review_queue.filter((r) => r.payload && r.payload._import_run_id === runId)
      .map((r) => r.dedupe_key).filter(Boolean);
    const resolvedIssues = dedupeKeys.length ? reviewQueue.resolveKeysIn(s, dedupeKeys, "import_rolled_back") : 0;

    pushHistory(s, "import_run", runId, "rolled_back", "import", actor, null, { removed, reverted }, runId);
    return { removed, reverted, resolved_issues: resolvedIssues };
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
  // state-taking ("...In") cores + the import-run engine built on them (admin-triggered initial
  // import / re-import - server/routes/harnessImportAdmin.js, scripts/importModelElectric.js)
  upsertProjectIn, upsertSheetIn, upsertConnectorIn, upsertPinIn, upsertBomItemIn,
  upsertCatalogEntryIn, mergeTermRangeIn, upsertCommonRemarkIn, attachFileIn, validateSheetIn,
  recordReviewIssueIn, runImportIn, previewImport, applyImport, listImportRuns, rollbackImportRun,
  MANUAL_EDITABLE
};
