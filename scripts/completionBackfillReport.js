#!/usr/bin/env node
"use strict";

// Read-only report for the FIRST, one-time reclassification of month pairs that were already
// confirmed-synced before Rule B's auto-apply-after-sync existed (server/completionRules.js,
// server/routes/agent.js's POST /sync-runs). Going forward, a NEW month's confirmed sync
// auto-applies its own unambiguous Rule-B completions by itself - this script exists only for the
// historical backlog that predates that wiring, per this ticket's explicit instruction:
// "Предусмотри предварительный отчёт для первой массовой переклассификации production, без
// немедленного изменения существующих статусов."
//
// Writes NOTHING - it is exactly completionRules.preview() (the same read model behind
// GET /api/plan-source/completion-review), formatted for a person to read end to end before
// deciding what, if anything, to apply by hand (via POST /api/plan-source/completion-apply with the
// ids they choose from the "complete" section below - never run automatically by this script).
//
// Usage: DATA_DIR=<path to the data directory to inspect> node scripts/completionBackfillReport.js
// ALWAYS point DATA_DIR at a throwaway copy or a read replica first; this script only reads, but
// running it against the live Railway volume still means trusting this exact code with production
// data access, which deserves the same separate approval as any other first-time production read.

const store = require("../server/store");
const completionRules = require("../server/completionRules");

function fmtItem(c) {
  const name = c.project_name || c.project_id;
  return `  - ${name} [${c.project_id}]\n` +
    `      ${c.manufacturer || "?"} / ${c.vehicle_model || "?"} / ${c.product_type || "?"}\n` +
    `      последний раз виден: ${c.last_seen_month}; отсутствует с: ${c.missing_from_month}\n` +
    `      причина: ${c.reason}`;
}

function main() {
  const p = completionRules.preview();
  console.log("Отчёт по правилу B («исчезновение из подтверждённого плана следующего месяца»)");
  console.log(`Источник данных: ${store.DATA_DIR}`);
  console.log(`Подтверждённые месяцы: ${p.confirmed_months.join(", ") || "(нет)"}`);
  console.log(`Сравниваемые пары месяцев: ${p.pairs.map((x) => `${x.from}->${x.to}`).join(", ") || "(нет)"}`);
  console.log("");

  if (p.warnings.length) {
    console.log(`ПРЕДУПРЕЖДЕНИЯ (${p.warnings.length}):`);
    p.warnings.forEach((w) => console.log(`  ! ${w}`));
    console.log("");
  }

  console.log(`ОДНОЗНАЧНО СДАНЫ, готовы к применению (${p.complete.length}):`);
  if (!p.complete.length) console.log("  (нет)");
  p.complete.forEach((c) => console.log(fmtItem(c)));
  console.log("");

  console.log(`ТРЕБУЮТ РУЧНОЙ ПРОВЕРКИ, не применены (${p.review.length}):`);
  if (!p.review.length) console.log("  (нет)");
  p.review.forEach((c) => console.log(fmtItem(c)));
  console.log("");

  console.log(`ПЕРЕНЕСЕНЫ (другая категория/строка, не сдача, информационно) (${p.moved.length}):`);
  if (!p.moved.length) console.log("  (нет)");
  p.moved.forEach((c) => console.log(`  - ${c.project_name || c.project_id} -> ${c.found_as_project_id} (${c.found_as_category})`));
  console.log("");

  console.log("Ничего из перечисленного выше не применено этим скриптом - это только отчёт.");
  console.log("Чтобы применить \"однозначно сданы\": POST /api/plan-source/completion-apply");
  console.log('  {"project_ids": [...], "confirm": true} - явным списком id, после отдельного согласования.');
  console.log("Чтобы решить по \"требуют ручной проверки\": POST /api/plan-source/completion-confirm");
  console.log('  {"items": [{"project_id": "...", "expected_version": N}], "confirm": true} - по одному.');
}

main();
