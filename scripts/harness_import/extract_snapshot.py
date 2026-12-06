"""Converts the vendored Model_Electric data (vendor/data.py) into a plain, language-neutral
snapshot.json that scripts/importModelElectric.js reads - so the importer never has to embed a
Python interpreter or understand data.py's helper functions (conn()/pin()/main16()/...), and the
frozen snapshot is reviewable as a diff like any other committed file.

Run from the repository root:
    python3 scripts/harness_import/extract_snapshot.py

Re-run this whenever vendor/data.py is refreshed from a newer Model_Electric commit (see
SNAPSHOT_SOURCE.md) - it always regenerates snapshot.json from scratch, so it is itself idempotent.
Nothing here talks to a network or to the application's own database; it only reads vendor/data.py
and writes snapshot.json next to it.
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "vendor"))
import data  # noqa: E402  (vendor/data.py - see SNAPSHOT_SOURCE.md)

SOURCE_COMMIT = "2cfa016a410932404b8ba6354bd41b58bedbb4ad"


def connector_to_dict(c):
    return {
        "ref": c["ref"], "bom_position": c["pos"], "part_number": c["pn"], "kind": c["kind"],
        "cavities": c["cavities"], "terminal_part_number": c["term"], "terminal_qty": c["term_qty"],
        "note": c.get("note", "") or "",
    }


def pin_to_dict(p):
    return {
        "ref": p["ref"], "cavity": p["cav"], "wire_number": p["wire"], "color": p["color"],
        "mm2": (p["mm2"] if p["mm2"] != "" else None), "destination_text": p["to"],
        "note": p.get("note", "") or "",
    }


def bom_to_dict(b):
    position, description, part_number, quantity, unit = b
    return {
        "position": position, "description": description,
        "part_number": (None if part_number == "—" else part_number),
        "quantity": quantity, "unit": unit,
    }


def sheet_to_dict(sh):
    return {
        "sheet_label": sh["sheet"], "description": sh["desc"],
        "connectors": [connector_to_dict(c) for c in sh["connectors"]],
        "pins": [pin_to_dict(p) for p in sh["pins"]],
        "bom_items": [bom_to_dict(b) for b in sh["bom"]],
        "remarks": list(sh.get("remarks", [])),
    }


def drawing_to_dict(d):
    return {
        "drawing_no": d["no"], "brand": d["brand"], "model": d["model"], "folder": d["folder"],
        "source_pdfs": dict(d.get("sources", {})),
        "sheets": [sheet_to_dict(sh) for sh in d["sheets"]],
    }


def catalog_to_list():
    out = []
    for pn, (manufacturer, series, description, section_range_text, status_code, comment, source_url) in data.CATALOG.items():
        out.append({
            "part_number": pn, "manufacturer": manufacturer, "series": series, "description": description,
            "section_range_text": section_range_text, "status_code": status_code, "comment": comment,
            "source_url": source_url,
        })
    return out


def term_ranges_to_list():
    return [{"part_number": pn, "min_mm2": lo, "max_mm2": hi} for pn, (lo, hi) in data.TERM_RANGE.items()]


def common_remarks_to_list():
    out = []
    for title, applies_to_text, description, recommendation in data.COMMON_REMARKS:
        out.append({"title": title, "applies_to_text": applies_to_text, "description": description,
                     "recommendation": recommendation})
    return out


def build_snapshot():
    return {
        "source_commit": SOURCE_COMMIT,
        "source_repo": "https://github.com/volokitin9-stack/Model_Electric",
        "status_labels": dict(data.STATUS),
        "drawings": [drawing_to_dict(d) for d in data.DRAWINGS],
        "catalog": catalog_to_list(),
        "term_ranges": term_ranges_to_list(),
        "common_remarks": common_remarks_to_list(),
        "pending": list(data.PENDING),
    }


def main():
    snapshot = build_snapshot()
    out_path = os.path.join(HERE, "snapshot.json")
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(snapshot, f, ensure_ascii=False, indent=2, sort_keys=False)
        f.write("\n")
    n_sheets = sum(len(d["sheets"]) for d in snapshot["drawings"])
    n_conn = sum(len(sh["connectors"]) for d in snapshot["drawings"] for sh in d["sheets"])
    n_pins = sum(len(sh["pins"]) for d in snapshot["drawings"] for sh in d["sheets"])
    n_bom = sum(len(sh["bom_items"]) for d in snapshot["drawings"] for sh in d["sheets"])
    print(f"Wrote {out_path}")
    print(f"  drawings: {len(snapshot['drawings'])}, sheets: {n_sheets}, connectors: {n_conn}, "
          f"pins: {n_pins}, bom_items: {n_bom}, catalog: {len(snapshot['catalog'])}, "
          f"term_ranges: {len(snapshot['term_ranges'])}, common_remarks: {len(snapshot['common_remarks'])}")


if __name__ == "__main__":
    main()
