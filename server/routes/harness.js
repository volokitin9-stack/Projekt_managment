"use strict";

// "Модельная электрика" - PR 2 scope: read-only main screen (project cards) + per-project detail
// drill-down. Mounted in server/index.js behind dashboardAuth.requireHarnessAccess (admin, or a
// "users" row with harness_access granted via POST /api/users/:id/harness-access - see that
// router). No write endpoints here yet: creating/editing harness_* rows by hand is a later PR.

const express = require("express");
const harness = require("../harnessModel");

const router = express.Router();

router.get("/projects", (req, res) => {
  const q = String(req.query.q || "").trim().toLowerCase();
  const status = String(req.query.status || "all");
  let projects = harness.summarizeProjects();
  if (q) {
    projects = projects.filter((p) => {
      const hay = `${p.drawing_no || ""} ${p.brand || ""} ${p.model || ""}`.toLowerCase();
      return hay.includes(q);
    });
  }
  if (status !== "all") {
    projects = projects.filter((p) => p.kd.status === status);
  }
  const totals = projects.reduce((acc, p) => {
    acc.sheets += p.counts.sheets;
    acc.connectors += p.counts.connectors;
    acc.pins += p.counts.pins;
    acc.bom_items += p.counts.bom_items;
    acc.remarks += p.kd.remarks_count;
    return acc;
  }, { sheets: 0, connectors: 0, pins: 0, bom_items: 0, remarks: 0 });
  res.json({ projects, total_projects: projects.length, totals });
});

router.get("/projects/:id", (req, res) => {
  const detail = harness.getProjectDetail(req.params.id);
  if (!detail) return res.status(404).json({ error: "Not found" });
  res.json(detail);
});

module.exports = router;
