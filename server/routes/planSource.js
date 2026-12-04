"use strict";

// Status and controls of the automatic plan retrieval («Импорт плана» view).
// Like the other dashboard routes, unauthenticated by design of the original
// app - put access control in front of the server before exposing it.

const express = require("express");
const monitor = require("../planSource/monitor");
const scheduler = require("../planSource/scheduler");
const { getPython } = require("../pythonResolver");
const completionRules = require("../completionRules");

// In remote_agent mode the Excel file is read and the plan_agent CLI runs entirely on the Windows
// laptop (server/agentJobs.js / server/routes/agentJobs.js) - this server never spawns Python at
// all, so whether a local interpreter happens to resolve here says nothing about whether the
// board can update. Reporting resolvePython()'s result in that mode is worse than useless: a
// Railway container normally has no Python installed, which would show as a red "Python not
// found" error for a deployment that is working exactly as intended. Report "not applicable"
// instead, without even trying to resolve one.
function pythonStatus() {
  if (monitor.isRemoteMode()) {
    return { ok: true, not_applicable: true, executable: null, source: null, error: null, warnings: [], attempted: [],
      reason: "PLAN_SOURCE_TYPE=remote_agent: план обрабатывается на ноутбуке агента, Python на этом сервере не требуется" };
  }
  const py = getPython();
  return { ok: py.ok, executable: py.executable || null, source: py.source || null, error: py.error || null,
    warnings: py.warnings || [], attempted: py.attempted || [] };
}

function fullStatus() {
  return Object.assign(monitor.status(), { schedule: scheduler.status(), python: pythonStatus() });
}

// Button state and message for the board («Обновить»).
const CHECKED = "Проверка файла выполнена";
function uiState(run, result) {
  const c = run.counts || {};
  const held = run.held_for_review || 0;
  switch (run.outcome) {
    case "busy":
      return { state: "busy", message: "Обновление уже выполняется — дождитесь завершения" };
    case "queued":
      return { state: "busy", message: "Задача поставлена в очередь для агента на компьютере — ожидаем, пока ноутбук её выполнит",
        job_id: run.job_id || null };
    case "unchanged":
      return { state: "no_changes", message: `Изменений нет (${CHECKED.toLowerCase()})` };
    case "synced":
      return { state: "updated", message: `${CHECKED}. Файл обработан: обновлено ${c.updated || 0}, без изменений ${c.unchanged || 0}` };
    case "synced_review_required":
      return { state: "review_required", message: `${CHECKED}. Файл обработан: обновлено ${c.updated || 0}; требуют проверки: ${held} (раздел «На проверке»)` };
    case "review_required":
      return { state: "review_required", message: result.status === "blocked"
        ? `${CHECKED}. Требуется проверка файла — данные не изменены (см. «Импорт плана»)`
        : `${CHECKED}. Файл обработан: есть изменения, требующие утверждения — данные не изменены (см. «Импорт плана»)` };
    case "not_configured":
      return { state: "error", message: "Источник файла плана не настроен (PLAN_SOURCE_TYPE / PLAN_SOURCE_PATH)" };
    default:
      break;
  }
  const code = run.error_code;
  if (code === "unstable") return { state: "retry", message: "Файл изменяется, повторная попытка — при следующем обновлении" };
  if (["sharing_violation", "corrupt", "permission_denied", "unavailable", "not_found", "empty"].includes(code)) {
    const detail = String(run.error || "").replace(/^Не удалось прочитать сохранённую версию Excel:\s*/, "");
    return { state: "error", message: `Не удалось прочитать сохранённую версию Excel: ${detail}` };
  }
  return { state: "error", message: `Ошибка обновления: ${run.error || result.status}` };
}

const router = express.Router();

router.get("/status", (req, res) => {
  res.json(fullStatus());
});

// POST /api/plan-source/update - the board's «Обновить» button. Checks the file now, on any day
// and at any time; the same validated pipeline and automatic-sync rules as the scheduled run.
router.post("/update", async (req, res) => {
  const { run, result } = await monitor.runRecorded({ trigger: "manual" });
  const ui = uiState(run, result);
  // Always 200: "busy" and file errors are states of the button, reported in ui.
  res.json(Object.assign({ ui, run, result }, { state: fullStatus() }));
});

router.get("/preview", (req, res) => {
  const p = monitor.preview(req.query.version || null);
  if (!p) return res.status(404).json({ error: "Нет обработанной версии файла" });
  res.json(p);
});

// POST /api/plan-source/recalculate - re-decide stage / priority / next action from the stored data.
// No file is read or re-imported; confirmed stages and stage timers are never changed.
router.post("/recalculate", async (req, res) => {
  const run = await monitor.recalculate({ trigger: "manual" });
  res.status(run.outcome === "busy" ? 409 : run.outcome === "recalculated" ? 200 : 422).json({ run, state: fullStatus() });
});

// POST /api/plan-source/check {dry_run: true?} - check the source now.
// dry_run: analyse the current file again even if it is unchanged (never writes).
router.post("/check", async (req, res) => {
  const r = await monitor.check({ trigger: "manual", force: !!(req.body && req.body.dry_run) });
  res.status(r.status === "busy" ? 409 : 200).json(Object.assign({ result: r }, { state: fullStatus() }));
});

// POST /api/plan-source/approve {confirm: true, approved_by} - mode A: approve and sync the pending version.
router.post("/approve", async (req, res) => {
  if (!req.body || req.body.confirm !== true) {
    return res.status(400).json({ error: "Требуется явное подтверждение: {\"confirm\": true}" });
  }
  const by = String(req.body.approved_by || "dashboard_user").slice(0, 80);
  const r = await monitor.approvePending(by);
  // "queued": a remote_agent deployment - approval queued a job for the Windows laptop to run the
  // actual sync and submit its result later (see monitor.enqueueRemoteApproval()); that is success
  // here too, not a 422 - the sync itself has not failed, it just hasn't happened yet.
  const code = r.status === "synced" || r.status === "queued" ? 200
    : r.status === "busy" ? 409 : r.status === "nothing_pending" ? 409 : 422;
  res.status(code).json(Object.assign({ result: r }, { state: fullStatus() }));
});

// POST /api/plan-source/auto-sync {enabled: bool, confirm: true}
router.post("/auto-sync", (req, res) => {
  if (!req.body || typeof req.body.enabled !== "boolean" || req.body.confirm !== true) {
    return res.status(400).json({ error: "Ожидается {\"enabled\": true|false, \"confirm\": true}" });
  }
  monitor.setAutoSync(req.body.enabled);
  res.json(fullStatus());
});

// ---- Rule B of the KO completion policy: "removed from the next confirmed month's plan" ----
// Read-only preview, then an explicit apply of only the ids a person picks from it - see
// server/completionRules.js's own header comment and docs/KO_COMPLETION_STATUS.md. Works entirely
// from already-synced data (no Excel re-read, no Windows agent) - safe to call at any time,
// including to retroactively pick up months synced before this existed.
router.get("/completion-review", (req, res) => {
  res.json(completionRules.preview());
});

// POST /api/plan-source/completion-apply {project_ids: [...], confirm: true}
// Writes completion only for the given ids, each re-validated against a fresh preview right before
// writing (see completionRules.apply()) - never a blind "apply everything that was eligible a
// moment ago".
router.post("/completion-apply", (req, res) => {
  const b = req.body || {};
  if (b.confirm !== true || !Array.isArray(b.project_ids) || !b.project_ids.length) {
    return res.status(400).json({ error: 'Требуется {"project_ids": ["...", ...], "confirm": true}' });
  }
  const actor = (req.body && req.body.actor) || null;
  const result = completionRules.apply(b.project_ids, { actor });
  res.json(result);
});

// POST /api/plan-source/completion-confirm {items: [{project_id, expected_version}], confirm: true}
// The ONLY way to act on a "review" candidate (completion-apply never touches it) - an explicit,
// separate, admin-only action, distinct in name and intent from the bulk completion-apply above.
// Each item is re-validated against a fresh preview AND its own expected_version right before
// writing (see completionRules.confirmManual()) - protects against a stale screen (the project
// changed, reappeared, or was already decided since the admin last looked at the review list).
router.post("/completion-confirm", (req, res) => {
  const b = req.body || {};
  if (b.confirm !== true || !Array.isArray(b.items) || !b.items.length) {
    return res.status(400).json({ error: 'Требуется {"items": [{"project_id": "...", "expected_version": n}, ...], "confirm": true}' });
  }
  const bad = b.items.find((it) => !it || typeof it.project_id !== "string" || !it.project_id);
  if (bad) return res.status(400).json({ error: 'каждый элемент "items" должен содержать "project_id"' });
  const actor = (req.body && req.body.actor) || null;
  const result = completionRules.confirmManual(b.items, { actor });
  res.json(result);
});

// Test hooks: only with PLAN_SCHEDULER_TEST_HOOKS=1 (automated tests); absent in normal operation.
if (scheduler.TEST_HOOKS) {
  router.post("/_test/clock", (req, res) => {
    scheduler.setClock(req.body && req.body.now);
    res.json({ now: scheduler.now().toISOString() });
  });
  router.post("/_test/tick", async (req, res) => {
    const t = req.body && req.body.now ? new Date(req.body.now) : scheduler.now();
    res.json(await scheduler.tick(t));
  });
}

module.exports = router;
