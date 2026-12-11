"use strict";

// Rule B of the KO completion policy (see docs/KO_COMPLETION_STATUS.md): a main_project present in
// a CONFIRMED, fully-synced month N but absent from the immediately following CONFIRMED month N+1
// is considered handed over to the customer ("removed_from_next_month"), independent of Rule A
// (the "ОК" mark at "Оформление КД" - server/ko/... no, see plan_agent/workflow.py and
// plan_agent/profiles/monthly_plan.py).
//
// This module operates ENTIRELY on data already in the store (projects, their activities' own
// plan_month, and plan_imports' own confirmed-sync status) - it never re-reads Excel and never
// involves the Windows agent, so it can be re-run at any time.
//
//   preview()            - read-only; reports exactly what would change and why, and flags anything
//                          ambiguous for a person to decide instead.
//   apply(ids)           - writes completion for ONLY the project ids given, after re-validating
//                          each one exactly as preview() would (so a stale list can never apply
//                          something that no longer holds). Called explicitly by an administrator
//                          (POST /api/plan-source/completion-apply), or by autoApplyAfterSync below.
//   autoApplyAfterSync() - called once, automatically, right after server/routes/agent.js records a
//                          CONFIRMED sync of a month: applies that month's own unambiguous ("complete")
//                          candidates with NO person involved (this ticket's requirement that an
//                          obvious hand-over not wait on a review step), scoped to only the pair this
//                          exact sync just made comparable - never a blanket, retroactive sweep of
//                          every pair preview() can see. A month pair that was already comparable
//                          BEFORE this existed is historical backlog, handled separately and
//                          deliberately NOT automatically (see scripts/completionBackfillReport.js).
//   confirmManual(items) - the only way to act on a "review" candidate; always explicit, always
//                          source "manual".

const store = require("./store");
const projectsModel = require("./projectsModel");
const reviewQueue = require("./reviewQueueModel");

// Decision source recorded on completion_confirmed/etc. (field_sources) for every automatic write
// this module makes - "system_rule", literally, per the KO department's explicit instruction that
// an automatic Rule-B completion must be distinguishable from a person's own decision ("manual",
// see confirmManual() below) without inventing a second, parallel status system.
const SOURCE = "system_rule";

function nowIso() {
  return new Date().toISOString();
}

/** Months the dashboard has a CONFIRMED, fully-synced plan for. Read from `sync_runs` - the one
 *  record plan_agent itself saves (POST /api/agent/sync-runs) after every sync, the same way
 *  regardless of topology (a local file, a manual upload, or a Windows-agent remote_agent sync all
 *  go through plan_agent's own client, see plan_agent/service.py's save_sync_run()) - so this never
 *  depends on which path produced the sync. Only a clean "Completed" counts; "Completed with
 *  errors"/"Failed" do not - an unreliable month must never anchor a comparison. Exposed on its own
 *  so a person can see exactly which months currently count as "confirmed" before trusting anything
 *  else here. */
function confirmedMonths() {
  return store.read((s) => {
    const months = new Set();
    (s.sync_runs || []).forEach((r) => { if (r.mode === "sync" && r.status === "Completed" && r.plan_month) months.add(r.plan_month); });
    return Array.from(months).sort();
  });
}

function nextMonthKey(month) {
  const [y, m] = month.split("-").map(Number);
  const d = new Date(Date.UTC(y, m - 1 + 1, 1));
  return `${d.getUTCFullYear()}-${String(d.getUTCMonth() + 1).padStart(2, "0")}`;
}

/** Consecutive (calendar-adjacent) pairs of confirmed months, oldest first. A gap (a month that was
 *  never confirmed-synced) breaks the chain there - the two months either side of a gap are never
 *  compared to each other, since we would not actually know what happened in between. */
function confirmedPairs() {
  const months = confirmedMonths();
  const set = new Set(months);
  const pairs = [];
  months.forEach((m) => {
    const next = nextMonthKey(m);
    if (set.has(next)) pairs.push([m, next]);
  });
  return pairs;
}

// One pass over project_activities builds every month's id set at once, instead of re-scanning the
// whole (potentially year-spanning) activities list once per month per pair.
function idsByMonth(s) {
  const byMonth = new Map();
  s.project_activities.forEach((a) => {
    if (a.removed_from_source || !a.plan_month) return;
    let set = byMonth.get(a.plan_month);
    if (!set) { set = new Set(); byMonth.set(a.plan_month, set); }
    set.add(a.project_id);
  });
  return byMonth;
}

function identityOf(row) {
  const d = row.data || {};
  return {
    manufacturer: projectsModel.normKey(d.manufacturer),
    vehicle_model: projectsModel.normKey(d.vehicle_model),
    product_type: projectsModel.normKey(d.product_type)
  };
}

function sameIdentity(a, b) {
  return a.manufacturer === b.manufacturer && a.vehicle_model === b.vehicle_model && a.product_type === b.product_type;
}

/** A project with the same manufacturer + product (model text differs) in the later month - a
 *  plausible rename/respelling we cannot confirm automatically. */
function similarIdentity(a, b) {
  return !!a.manufacturer && !!a.product_type && a.manufacturer === b.manufacturer && a.product_type === b.product_type &&
    a.vehicle_model !== b.vehicle_model;
}

// A large share of a month's main projects disappearing at once is NOT, by itself, a reason to
// distrust the comparison (department instruction, this ticket: "в новом месяце действительно
// может завершиться большое количество проектов" - a real end-of-cycle hand-over wave is a normal
// KO event, not an anomaly). What actually makes a disappearance untrustworthy is whether the
// LATER month's own import looks complete and well-matched - so that is what gates the blanket
// "send everything to review" response now; the disappearance ratio itself only ever adds a
// visibility warning (see MASS_CHANGE_* below), it never blocks on its own.
const MASS_CHANGE_MIN_COUNT = 3;
const MASS_CHANGE_FRACTION = 0.3;

// Source-reliability gate: a month's own share of records the PARSER ITSELF could not confidently
// place (ChangeType.REVIEW - ambiguous identity, duplicate candidates, etc; see
// plan_agent/report.py:summarize()'s "review" count) is a direct, already-tracked signal of how far
// to trust that month's data - including its *absences* - independent of how many projects happen
// to be missing. A month below MIN_RELIABLE_IDENTIFIED is too small a sample either way and is
// given the benefit of the doubt. A month with no sync_runs entry at all (pre-dates this field, or
// a record this module cannot see) is likewise never treated as unreliable on that basis alone -
// only an ACTUAL measured problem ever blocks, never the absence of a measurement.
const MIN_RELIABLE_IDENTIFIED = 5;
const MAX_UNRELIABLE_REVIEW_RATIO = 0.2;

// Most recent CONFIRMED (mode:"sync", status:"Completed") sync_runs entry per plan_month - the same
// record plan_agent always saves (see confirmedMonths() above), just indexed by month instead of
// turned into a Set, so its own `counts` (identified/review/...) can be read back here.
function latestCompletedRunByMonth(s) {
  const byMonth = new Map();
  (s.sync_runs || []).forEach((r) => {
    if (r.mode !== "sync" || r.status !== "Completed" || !r.plan_month) return;
    const prev = byMonth.get(r.plan_month);
    if (!prev || String(r.finished_at || r.started_at || "") >= String(prev.finished_at || prev.started_at || "")) {
      byMonth.set(r.plan_month, r);
    }
  });
  return byMonth;
}

function monthLooksReliable(run) {
  if (!run) return true;
  const c = run.counts || {};
  const identified = Number(c.identified || 0);
  if (identified < MIN_RELIABLE_IDENTIFIED) return true;
  const review = Number(c.review || 0);
  return review / identified <= MAX_UNRELIABLE_REVIEW_RATIO;
}

// manufacturer|vehicle_model|product_type - identity key for the exact-match ("moved") lookup.
function exactKey(identity) {
  return `${identity.manufacturer}|${identity.vehicle_model}|${identity.product_type}`;
}

// manufacturer|product_type - identity key for the respelling/rename ("similar") lookup. Only
// built/looked-up when both halves are non-empty, mirroring similarIdentity()'s own guard.
function similarKey(identity) {
  return identity.manufacturer && identity.product_type ? `${identity.manufacturer}|${identity.product_type}` : null;
}

/**
 * Read-only. For every consecutive confirmed month pair, classify each main_project present in the
 * earlier month but not the later one as: "complete" (eligible - nothing else has it), "review"
 * (rename/respelling candidate, or the pair looks like a mass/incomplete change), or "moved"
 * (confidently found again under a different id/category - informational only, never an issue).
 * Projects already completion_confirmed, or whose completion_confirmed field was itself ever set
 * manually, are skipped entirely (both rules are sticky and respect a manual decision).
 *
 * Performance note: this used to (a) compute a normalized identity for EVERY project ever stored,
 * whether or not it has anything to do with the month pair being compared, and (b) re-filter the
 * entire project list and re-scan the result with .find() once per missing project, making it
 * effectively O(missing_count x total_projects) - slow once a dashboard accumulates a few thousand
 * historical records, even though only the handful of projects actually missing from the later
 * month and the handful present in it ever matter. Below, identity is computed only for those two
 * (small) sets, and each pair's "present in the later month" set is turned into O(1) lookup maps
 * once, not re-scanned per missing project. See tests/test_completion_review_performance.py for
 * measurements. preview() (below) additionally caches this against store.writeVersion() - the one
 * further saving this function cannot make on its own: a repeat call with nothing written in
 * between is free.
 */
function computePreview() {
  return store.read((s) => {
    const pairs = confirmedPairs();
    const allMonths = confirmedMonths();
    const monthIds = idsByMonth(s);
    const runsByMonth = latestCompletedRunByMonth(s);
    const result = { confirmed_months: allMonths, pairs: pairs.map(([from, to]) => ({ from, to })),
      complete: [], review: [], moved: [], warnings: [] };
    pairs.forEach(([from, to]) => {
      const idsFrom = monthIds.get(from) || new Set();
      const idsTo = monthIds.get(to) || new Set();
      const mainFrom = s.projects.filter((r) => (r.record_category || "main_project") === "main_project" && idsFrom.has(r.id));
      const missing = mainFrom.filter((r) => !idsTo.has(r.id) && !(r.data || {}).completion_confirmed &&
        (r.field_sources || {}).completion_confirmed !== "manual");
      if (!missing.length) return;
      const highRatio = missing.length >= MASS_CHANGE_MIN_COUNT && missing.length >= mainFrom.length * MASS_CHANGE_FRACTION;
      const sourceUnreliable = !monthLooksReliable(runsByMonth.get(to)) || !monthLooksReliable(runsByMonth.get(from));
      // The ratio alone never blocks (see MASS_CHANGE_* comment above) - only an actual measured
      // reliability problem on either side of the pair does. A high ratio with a clean import is
      // reported for visibility only; every missing project still goes through the normal per-item
      // moved/similar/complete classification below, same as a small, unremarkable disappearance.
      const massChange = sourceUnreliable;
      if (massChange) {
        result.warnings.push(`${from} -> ${to}: ${missing.length} из ${mainFrom.length} проектов основного раздела ` +
          `отсутствуют в более позднем месяце, и как минимум один из сравниваемых месяцев выглядит ненадёжно ` +
          "(большая доля записей потребовала проверки при разборе) - ни один не помечен автоматически, " +
          "все отправлены на проверку");
      } else if (highRatio) {
        result.warnings.push(`${from} -> ${to}: ${missing.length} из ${mainFrom.length} проектов основного раздела ` +
          "отсутствуют в более позднем месяце - похоже на массовую сдачу; оба месяца синхронизированы без " +
          "признаков неполного импорта, однозначные случаи завершены автоматически");
      }
      // Built once per pair (not once per missing project, as before): every project present in the
      // later month, indexed for O(1) exact/similar lookup instead of a per-candidate linear scan.
      // "First occurrence wins" on a duplicate key, same as the .find() this replaces.
      const exactIndex = new Map();
      const similarIndex = new Map();
      s.projects.forEach((c) => {
        if (!idsTo.has(c.id)) return;
        const ci = identityOf(c);
        const ek = exactKey(ci);
        if (!exactIndex.has(ek)) exactIndex.set(ek, Object.assign({}, c, { identity: ci }));
        const sk = similarKey(ci);
        if (sk && !similarIndex.has(sk)) similarIndex.set(sk, Object.assign({}, c, { identity: ci }));
      });
      missing.forEach((r) => {
        const ri = identityOf(r);
        const d = r.data || {};
        const item = { project_id: r.id, project_name: d.project_name || null,
          manufacturer: d.manufacturer || null, vehicle_model: d.vehicle_model || null,
          product_type: d.product_type || null, last_seen_month: from, missing_from_month: to,
          // current dashboard state, for display next to the candidate - never implies a decision
          work_status: d.work_status || null, status: d.status || null, version: r.version };
        const movedTo = exactIndex.get(exactKey(ri));
        if (movedTo) {
          result.moved.push(Object.assign({}, item, { reason_code: "moved", found_as_project_id: movedTo.id,
            found_as_category: movedTo.record_category || "main_project",
            reason: "найден в том же месяце под другим id/категорией - не сдан, а перенесён" }));
          return;
        }
        if (massChange) {
          result.review.push(Object.assign({}, item, { reason_code: "mass_change",
            reason: "часть подозрительно большого изменения - требуется проверка" }));
          return;
        }
        const sk = similarKey(ri);
        const similar = sk ? similarIndex.get(sk) : null;
        if (similar) {
          result.review.push(Object.assign({}, item, { reason_code: "similar_identity", similar_project_id: similar.id,
            similar_project_name: (similar.data || {}).project_name || null,
            reason: "похожий проект (та же марка и изделие, другая модель) найден в следующем месяце - " +
              "возможно, переименование; не сдан автоматически" }));
          return;
        }
        result.complete.push(Object.assign({}, item, { reason_code: "removed_from_next_month",
          reason: "отсутствует в подтверждённом плане следующего месяца" }));
      });
    });
    return result;
  });
}

// Cached against store.writeVersion(), which is bumped on every committed write anywhere in the
// store (see store.js) - a deliberately conservative invalidation: a sync, a manual stage change, a
// completion-apply/confirm, or indeed any other write, all invalidate it, guaranteeing this is never
// stale. The cached object is shared, never mutated by preview()'s own callers (apply/confirmManual
// only ever .filter()/.map()/.concat() it into new arrays, and the HTTP route only serializes it), so
// returning the same reference on a cache hit is safe.
let cache = { version: -1, result: null };
function preview() {
  const v = store.writeVersion();
  if (cache.result && cache.version === v) return cache.result;
  const result = computePreview();
  cache = { version: v, result };
  return result;
}

/**
 * Write completion for exactly the given project ids - each re-validated against a fresh preview()
 * right before writing, so a stale/previously-reviewed list can never apply something that no longer
 * holds (the project changed, reappeared, was already completed by Rule A in the meantime, etc.).
 * actor is who approved the preview (for history/audit only - this never prompts, confirmation
 * already happened in the UI/caller before this is called).
 */
function apply(projectIds, { actor = null } = {}) {
  const ids = new Set(projectIds || []);
  const p = preview();
  const eligible = new Map(p.complete.filter((c) => ids.has(c.project_id)).map((c) => [c.project_id, c]));
  const skipped = Array.from(ids).filter((id) => !eligible.has(id));
  const applied = [];
  eligible.forEach((c, id) => {
    const row = projectsModel.getProjectRow(id);
    if (!row) { skipped.push(id); return; }
    const r = projectsModel.safeUpdate(id, {
      completion_confirmed: true,
      completion_reason: "removed_from_next_month",
      completion_detected_at: nowIso(),
      completion_last_seen_month: c.last_seen_month,
      completion_source_version: `plan_imports confirmed ${c.missing_from_month}`
    }, { source: SOURCE, actor: actor || SOURCE, expectedVersion: row.version });
    if (r.error) { skipped.push(id); return; }
    applied.push({ project_id: id, project_name: c.project_name, last_seen_month: c.last_seen_month,
      missing_from_month: c.missing_from_month });
    reviewQueue.upsert({ kind: "completion_event", source: SOURCE,
      payload: { project_id: id, reason: "removed_from_next_month", last_seen_month: c.last_seen_month,
        missing_from_month: c.missing_from_month },
      reason: `${c.project_name || id}: отсутствует в подтверждённом плане ${c.missing_from_month}, ` +
        `последний раз был в ${c.last_seen_month} - отмечен как сданный`,
      severity: "info", dedupeKey: `completion:${id}:removed_from_next_month` });
  });
  return { applied, skipped };
}

/**
 * Called once, right after a sync-run is recorded as a CONFIRMED ("mode":"sync", "status":
 * "Completed") run for `justConfirmedMonth` (server/routes/agent.js's POST /sync-runs) - the
 * automatic half of requirement 5/2 of this ticket ("для однозначно установленных завершений
 * ручное подтверждение администратора не требуется"). Deliberately SCOPED to only the pair(s)
 * ending at the month this exact sync just confirmed (`missing_from_month === justConfirmedMonth`),
 * never to every pair preview() can currently see: a month pair that was already comparable BEFORE
 * this feature shipped (e.g. a November -> December gap synced in the past) is historical backlog,
 * not a result of "this" sync, and this ticket explicitly requires a separate, approved, one-time
 * reclassification for that (see scripts/completionBackfillReport.js) rather than having it swept
 * up silently the next time anyone happens to sync a later month. Writes nothing beyond what
 * apply() already would for the same ids by hand - still only "complete" candidates, same manual-
 * priority and idempotency guarantees, same review-queue trail, actor "system_rule" so it is never
 * mistaken for a person's own decision.
 */
function autoApplyAfterSync(justConfirmedMonth, { actor = SOURCE } = {}) {
  if (!justConfirmedMonth) return { applied: [], skipped: [] };
  const p = preview();
  const ids = p.complete.filter((c) => c.missing_from_month === justConfirmedMonth).map((c) => c.project_id);
  if (!ids.length) return { applied: [], skipped: [] };
  return apply(ids, { actor });
}

/**
 * Explicit manual confirmation of ONE OR MORE "review" (or still-"complete") candidates, by an
 * administrator who has looked at them - a separate, intentionally stricter action from apply():
 * apply() only ever touches the "complete" list; this is the only way to act on "review" at all.
 * Every item is re-validated against a FRESH preview() right before writing (the classification
 * itself must still hold - the project must not have changed, reappeared, or already been decided),
 * AND against the caller-supplied `expected_version` if given (optimistic concurrency - guards
 * against acting on a stale screen even when the classification itself still happens to match).
 * Written with source "manual": this is a human decision, so it gets the exact same protection an
 * admin's own dashboard edit would (never silently overwritten by either automatic rule again - see
 * MANUAL_EDITABLE/protectManual in server/projectsModel.js).
 */
function confirmManual(items, { actor = null } = {}) {
  const p = preview();
  const byId = new Map(p.review.concat(p.complete).map((c) => [c.project_id, c]));
  const applied = [];
  const skipped = [];
  (items || []).forEach((entry) => {
    const projectId = (entry && entry.project_id) || entry;
    const expectedVersion = entry && entry.expected_version != null ? Number(entry.expected_version) : null;
    const c = byId.get(projectId);
    if (!c) { skipped.push({ project_id: projectId, reason: "not_a_candidate" }); return; }
    const row = projectsModel.getProjectRow(projectId);
    if (!row) { skipped.push({ project_id: projectId, reason: "not_found" }); return; }
    if (expectedVersion != null && expectedVersion !== row.version) {
      skipped.push({ project_id: projectId, reason: "stale_version", current_version: row.version });
      return;
    }
    const r = projectsModel.safeUpdate(projectId, {
      completion_confirmed: true,
      completion_reason: "removed_from_next_month",
      completion_detected_at: nowIso(),
      completion_last_seen_month: c.last_seen_month,
      completion_source_version: `ручное подтверждение администратором (${c.reason})`
    }, { source: "manual", actor: actor || "admin", expectedVersion: row.version });
    if (r.error) { skipped.push({ project_id: projectId, reason: r.error }); return; }
    applied.push({ project_id: projectId, project_name: c.project_name, last_seen_month: c.last_seen_month,
      missing_from_month: c.missing_from_month, confirmed_by: actor || "admin" });
    reviewQueue.upsert({ kind: "completion_event", source: "manual",
      payload: { project_id: projectId, reason: "removed_from_next_month", manual: true, confirmed_by: actor || "admin",
        last_seen_month: c.last_seen_month, missing_from_month: c.missing_from_month },
      reason: `${c.project_name || projectId}: подтверждено вручную администратором` +
        (actor ? ` (${actor})` : "") + ` после проверки - ${c.reason}`,
      severity: "info", dedupeKey: `completion:${projectId}:manual` });
  });
  return { applied, skipped };
}

module.exports = { confirmedMonths, confirmedPairs, preview, apply, autoApplyAfterSync, confirmManual, SOURCE };
