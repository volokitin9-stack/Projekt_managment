"""«Модельная электрика» data model + importer (server/harnessModel.js, scripts/importModelElectric.js).

These tests drive the real Node importer as a subprocess against an isolated, throwaway DATA_DIR
(never the real app's data, never Railway) and then read the resulting shturman.json directly -
the same file format the rest of this app's test suite already relies on (see conftest.py's
ShturmanServer.data_file). No Node HTTP server needs to run for this: the importer and
server/harnessModel.js operate on the JSON store directly, exactly as they do in production.

Ground-truth counts below (12 drawings / 34 sheets / 117 connectors / 519 pins / 154 BOM lines /
45 catalog entries / 9 term ranges / 6 common remarks / 32 PDFs) were verified directly against
scripts/harness_import/vendor/data.py (a frozen, unmodified copy of Model_Electric's tools/data.py)
before writing these tests - see scripts/harness_import/SNAPSHOT_SOURCE.md for provenance.
"""
import json
import os
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
IMPORTER = ROOT / "scripts" / "importModelElectric.js"

EXPECTED = {
    "projects": 12, "sheets": 34, "connectors": 117, "pins": 519, "bom_items": 154,
    "catalog": 45, "common_remarks": 6, "files": 32,
}
# Known, pre-existing gaps/ambiguities in the source data itself (not introduced by the importer -
# see tools/data.py and its own COMMON_REMARKS): drawing 6's two source PDFs were never committed
# to Model_Electric, and one terminal part number is literally "не указан" ("not specified") in
# several connectors (drawings 3/5/6/9/10/11 per COMMON_REMARKS) - that is real engineering-data
# content, not an importer bug, and must surface as a review item rather than be silently dropped
# or "corrected".
EXPECTED_MISSING_PDFS = 2
EXPECTED_UNRESOLVED_PART_NUMBERS = {"не указан"}


def run_importer(data_dir, *args, env_extra=None):
    env = dict(os.environ)
    env["DATA_DIR"] = str(data_dir)
    env.pop("RAILWAY_ENVIRONMENT_NAME", None)
    env.pop("RAILWAY_PROJECT_ID", None)
    env.pop("RAILWAY_SERVICE_ID", None)
    if env_extra:
        env.update(env_extra)
    r = subprocess.run(["node", str(IMPORTER)] + list(args), cwd=ROOT, env=env,
                        capture_output=True, text=True, timeout=60)
    return r


def read_state(data_dir):
    return json.loads((Path(data_dir) / "shturman.json").read_text(encoding="utf-8"))


def test_dry_run_does_not_touch_the_real_data_file(tmp_path):
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    # A pre-existing file, as if this were a real (if tiny) install - dry-run must not modify it.
    seed = {"meta": {"format": "shturman-json", "schema_version": 1, "created_at": "2026-01-01T00:00:00Z",
                      "updated_at": "2026-01-01T00:00:00Z"}, "projects": []}
    (data_dir / "shturman.json").write_text(json.dumps(seed), encoding="utf-8")
    before = (data_dir / "shturman.json").read_text(encoding="utf-8")

    r = run_importer(data_dir, "--dry-run")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "harness_projects" not in before  # sanity: file really didn't have the collection yet

    after = (data_dir / "shturman.json").read_text(encoding="utf-8")
    assert after == before, "dry-run must not write to the real data file at all"
    # and no disposable copy or backup should be left behind in the real data dir
    assert list(data_dir.iterdir()) == [data_dir / "shturman.json"]


def test_dry_run_reports_the_exact_expected_counts(tmp_path):
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    r = run_importer(data_dir, "--dry-run")
    assert r.returncode == 0, r.stdout + r.stderr
    out = r.stdout
    # Per-line check (avoids relying on exact column spacing)
    lines = {line.split()[0]: line for line in out.splitlines() if line and line.split()[0] in EXPECTED}
    for key, n in EXPECTED.items():
        assert f"created={n}" in lines[key], f"{key}: expected created={n}, got: {lines[key]}"
        assert "updated=0" in lines[key] or key in ("catalog",), lines[key]
    assert f"term_ranges" in out
    assert "недостаточно" not in out  # no garbled output


def test_apply_creates_exactly_the_expected_rows_once(tmp_path):
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    r = run_importer(data_dir, "--apply")
    assert r.returncode == 0, r.stdout + r.stderr

    s = read_state(data_dir)
    assert len(s["harness_projects"]) == EXPECTED["projects"]
    assert len(s["harness_sheets"]) == EXPECTED["sheets"]
    assert len(s["harness_connectors"]) == EXPECTED["connectors"]
    assert len(s["harness_pins"]) == EXPECTED["pins"]
    assert len(s["harness_bom_items"]) == EXPECTED["bom_items"]
    assert len(s["harness_catalog"]) == EXPECTED["catalog"]
    assert len(s["harness_common_remarks"]) == EXPECTED["common_remarks"]
    assert len(s["harness_files"]) == EXPECTED["files"]

    # term ranges are MERGED into existing catalog rows, never their own collection
    term_range_rows = [c for c in s["harness_catalog"] if c["data"].get("term_min_mm2") is not None]
    assert len(term_range_rows) == 9

    # Every pin that has a cross-section carries the validator's findings (ported check_sheet()).
    flagged_double = [p for p in s["harness_pins"] if p["data"].get("double_crimp")]
    flagged_section = [p for p in s["harness_pins"] if p["data"].get("section_check")]
    assert len(flagged_double) == 337
    assert len(flagged_section) == 135


def test_original_part_numbers_and_values_are_preserved_verbatim(tmp_path):
    """Критическое требование 4: сохранить оригинальные каталожные номера и спецификации -
    нормализация только для поиска. Spot-checks exact strings/values against tools/data.py,
    including ones with unusual characters (spaces, parentheses) that a careless normalizer could
    mangle."""
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    run_importer(data_dir, "--apply")
    s = read_state(data_dir)

    wey_like = next(p for p in s["harness_projects"] if p["data"]["drawing_no"] == 4)
    assert wey_like["data"]["brand"] == "Lada"
    assert wey_like["data"]["model"] == "Granta SD LB SW"   # exact spacing/case preserved

    cat_by_pn = {c["data"]["part_number"]: c["data"] for c in s["harness_catalog"]}
    assert "L-KLS1-4.20-2X08-MH" in cat_by_pn   # exact dashes/case preserved, not normalized away
    assert cat_by_pn["L-KLS1-4.20-2X08-MH"]["manufacturer"] == "KLS Electronic"
    assert cat_by_pn["12048074-L"]["section_range_text"] == "0.8–1.3 (18–16 AWG)"   # en-dash kept as-is

    sheet1 = next(sh for sh in s["harness_sheets"] if sh["data"]["sheet_label"] == "1")
    conn_x1 = next(c for c in s["harness_connectors"]
                   if c["data"]["sheet_id"] == sheet1["id"] and c["data"]["ref"] == "X1")
    assert conn_x1["data"]["part_number"] == "928522-1"
    assert conn_x1["data"]["note"] == "Свободны позиции 8, 9"   # punctuation/spacing preserved


def test_reimport_is_idempotent_and_creates_no_duplicates(tmp_path):
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    r1 = run_importer(data_dir, "--apply")
    assert r1.returncode == 0, r1.stdout + r1.stderr
    s1 = read_state(data_dir)
    ids_1 = {k: sorted(r["id"] for r in s1[k]) for k in
             ("harness_projects", "harness_sheets", "harness_connectors", "harness_pins", "harness_bom_items",
              "harness_catalog", "harness_common_remarks", "harness_files")}

    r2 = run_importer(data_dir, "--apply")
    assert r2.returncode == 0, r2.stdout + r2.stderr
    assert "created=0" in r2.stdout.split("projects")[1].splitlines()[0]
    s2 = read_state(data_dir)
    ids_2 = {k: sorted(r["id"] for r in s2[k]) for k in ids_1}

    for k in ids_1:
        assert ids_1[k] == ids_2[k], f"{k}: re-import changed the set of row ids (duplicate or lost rows)"
    for k in ("harness_projects", "harness_sheets", "harness_connectors", "harness_pins", "harness_bom_items",
              "harness_catalog", "harness_common_remarks", "harness_files"):
        assert len(s2[k]) == len(s1[k]) == EXPECTED.get(k.replace("harness_", ""), len(s1[k]))


def test_manual_edit_survives_reimport(tmp_path):
    """A human decision always outranks a re-import - same guarantee projects already have."""
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    run_importer(data_dir, "--apply")

    data_file = data_dir / "shturman.json"
    s = json.loads(data_file.read_text(encoding="utf-8"))
    cat = next(c for c in s["harness_catalog"] if c["data"]["part_number"] == "928522-1")
    cat["data"]["comment"] = "ПРОВЕРЕНО ВРУЧНУЮ - реальный аналог найден"
    cat["field_sources"]["comment"] = "manual"
    data_file.write_text(json.dumps(s), encoding="utf-8")

    run_importer(data_dir, "--apply")

    s2 = json.loads(data_file.read_text(encoding="utf-8"))
    cat2 = next(c for c in s2["harness_catalog"] if c["data"]["part_number"] == "928522-1")
    assert cat2["data"]["comment"] == "ПРОВЕРЕНО ВРУЧНУЮ - реальный аналог найден"
    assert cat2["field_sources"]["comment"] == "manual"


def test_ambiguities_and_gaps_are_sent_to_review_not_silently_dropped_or_fixed(tmp_path):
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    run_importer(data_dir, "--apply")
    s = read_state(data_dir)

    issues = [r for r in s["review_queue"] if r["kind"] == "harness_import_issue"]
    missing_pdf_issues = [r for r in issues if r["payload"].get("expected_file")]
    assert len(missing_pdf_issues) == EXPECTED_MISSING_PDFS

    unresolved_issues = [r for r in issues if "part_number" in r["payload"] and "expected_file" not in r["payload"]]
    unresolved_pns = {r["payload"]["part_number"] for r in unresolved_issues}
    assert unresolved_pns == EXPECTED_UNRESOLVED_PART_NUMBERS

    # The ambiguous terminal part number itself must still be stored verbatim on the connector -
    # not fixed, not blanked, not replaced with a guess.
    not_specified_conns = [c for c in s["harness_connectors"] if c["data"]["terminal_part_number"] == "не указан"]
    assert len(not_specified_conns) == 6   # drawing 3's Y-adapters/connectors, per tools/data.py


def test_rollback_restores_the_exact_pre_import_state(tmp_path):
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    # Pre-existing, unrelated data must survive the whole round trip untouched.
    seed = {"meta": {"format": "shturman-json", "schema_version": 1, "created_at": "2026-01-01T00:00:00Z",
                      "updated_at": "2026-01-01T00:00:00Z"},
            "projects": [{"id": "pre-existing-1", "version": 1, "data": {"manufacturer": "UNRELATED"},
                          "field_sources": {}}]}
    (data_dir / "shturman.json").write_text(json.dumps(seed), encoding="utf-8")

    r = run_importer(data_dir, "--apply")
    assert r.returncode == 0, r.stdout + r.stderr
    backup_line = next(line for line in r.stdout.splitlines() if line.startswith("Pre-import backup:"))
    backup_path = backup_line.split("Pre-import backup:", 1)[1].strip()
    assert Path(backup_path).exists()

    s_after_import = read_state(data_dir)
    assert len(s_after_import["harness_projects"]) == EXPECTED["projects"]
    assert len(s_after_import["projects"]) == 1

    rb = run_importer(data_dir, "--rollback", backup_path)
    assert rb.returncode == 0, rb.stdout + rb.stderr

    s_after_rollback = read_state(data_dir)
    # The restored file is the hand-seeded one from before --apply ever ran, which (unlike a file
    # store.js itself has written) never had the harness_* keys at all - store.js fills missing
    # collections in with [] on its own next load, so "absent" and "empty array" both mean the same
    # "no harness rows" here.
    assert s_after_rollback.get("harness_projects", []) == []
    assert len(s_after_rollback["projects"]) == 1
    assert s_after_rollback["projects"][0]["id"] == "pre-existing-1"


def test_apply_refuses_to_run_when_railway_env_markers_are_present(tmp_path):
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    r = run_importer(data_dir, "--apply", env_extra={"RAILWAY_ENVIRONMENT_NAME": "production"})
    assert r.returncode != 0
    assert "Railway" in r.stderr or "Railway" in r.stdout
    s = read_state(data_dir) if (data_dir / "shturman.json").exists() else None
    assert s is None or s.get("harness_projects", []) == []


def test_apply_proceeds_on_railway_markers_with_explicit_override(tmp_path):
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    r = run_importer(data_dir, "--apply",
                      env_extra={"RAILWAY_ENVIRONMENT_NAME": "production", "HARNESS_IMPORT_ALLOW_RAILWAY": "1"})
    assert r.returncode == 0, r.stdout + r.stderr
    s = read_state(data_dir)
    assert len(s["harness_projects"]) == EXPECTED["projects"]
