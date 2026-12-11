"""scripts/completionBackfillReport.js - the ticket's requirement 10 ("предусмотри предварительный
отчёт для первой массовой переклассификации production, без немедленного изменения существующих
статусов"). Drives the real script as a subprocess against an isolated, throwaway DATA_DIR, exactly
like tests/test_harness_import.py does for scripts/importModelElectric.js.

Simulates the exact situation the script exists for: a month pair that was already confirmed-synced
before Rule B's auto-apply-after-sync existed, so nothing was ever applied for it automatically. The
two real monthly syncs below WOULD be auto-applied immediately by the current code (see
test_completion_rules.py) - this test rolls that one write back on disk afterwards (server stopped
first, so nothing is still holding the file open) to reproduce data exactly as it would look if it
had been synced on a version of this app from before this feature shipped, then points the read-only
script at that data directory.
"""
import json
import subprocess
import sys
from pathlib import Path

import make_fixtures

from test_completion_rules import _month_workbook, _sync_month, projects

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "completionBackfillReport.js"


def _run_report(data_dir):
    env = {"DATA_DIR": str(data_dir), "PATH": __import__("os").environ.get("PATH", "")}
    r = subprocess.run(["node", str(SCRIPT)], cwd=ROOT, env=env, capture_output=True, text=True, timeout=20)
    assert r.returncode == 0, r.stderr
    return r.stdout


def test_backfill_report_lists_a_pre_existing_unapplied_candidate(tmp_path, shturman, make_agent):
    nov = tmp_path / "nov.xlsx"
    dec = tmp_path / "dec.xlsx"
    _month_workbook(nov, "Ноябрь", [
        make_fixtures._task("Петров", "CIS", "ЗК", 1, "Volga", "K40", "Расширение применимости",
                            "Разработать", "Разработка", "Разработка"),
    ])
    _month_workbook(dec, "Декабрь", [
        make_fixtures._task("Сидоров", "CIS", "ЗК", 1, "Chery", "Tiggo 4", "Защита картера",
                            "Разработать", "Разработка", "Разработка"),
    ])
    agent = make_agent(shturman.url)
    _sync_month(agent, shturman.url, nov, "2026-11", "nov.xlsx")
    _sync_month(agent, shturman.url, dec, "2026-12", "dec.xlsx")
    p = next(x for x in projects(shturman.url) if x["manufacturer"] == "Volga")
    assert p["completion_confirmed"] is True            # auto-applied by the current code, as expected

    shturman.stop()
    data = json.loads(shturman.data_file.read_text(encoding="utf-8"))
    row = next(r for r in data["projects"] if r["id"] == p["id"])
    # roll back exactly what completionRules.apply() wrote, reproducing pre-feature data
    for f in ("completion_confirmed", "completion_reason", "completion_detected_at",
              "completion_last_seen_month", "completion_source_version"):
        row["data"].pop(f, None)
        row.get("field_sources", {}).pop(f, None)
    shturman.data_file.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")

    out = _run_report(shturman.data_dir)
    assert "2026-11->2026-12" in out
    assert "Volga K40 Расширение применимости" in out
    assert "ОДНОЗНАЧНО СДАНЫ, готовы к применению (1)" in out
    assert "ТРЕБУЮТ РУЧНОЙ ПРОВЕРКИ, не применены (0)" in out
    assert "применено этим скриптом" in out            # explicit "nothing was written" disclaimer present


def test_backfill_report_runs_cleanly_with_no_confirmed_months(tmp_path):
    empty_dir = tmp_path / "empty-data"
    empty_dir.mkdir()
    out = _run_report(empty_dir)
    assert "ОДНОЗНАЧНО СДАНЫ, готовы к применению (0)" in out
