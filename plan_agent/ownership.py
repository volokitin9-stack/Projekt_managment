"""Compute the safe set of field changes for an existing project.

Applies the configurable field ownership policy (config/ownership_policy.yaml)
and the non-negotiable protection rules:
* never overwrite a value with an empty one;
* never touch fields owned by other systems (photos, attachments, ...);
* manual dashboard edits are not silently overwritten - they are reported.
"""
from __future__ import annotations

from typing import Any

from .config import OwnershipPolicy
from .models import Conflict, FieldChange
from .normalize import norm_key

TRACKING_FIELDS = {"source_file", "source_row", "source_sheet", "source_rows", "last_plan_month"}


def _empty(v: Any) -> bool:
    return v is None or v == "" or v == [] or v == {}


def _same(a: Any, b: Any) -> bool:
    if isinstance(a, str) and isinstance(b, str):
        return a.strip() == b.strip()
    return a == b


def plan_field_changes(existing: dict, payload: dict, policy: OwnershipPolicy, writable: set[str]
                       ) -> tuple[list[FieldChange], list[Conflict], list[str]]:
    """Return (changes, conflicts, identity_problems)."""
    changes: list[FieldChange] = []
    conflicts: list[Conflict] = []
    identity: list[str] = []
    sources = existing.get("field_sources") or {}
    # Confirmed KO rule (2026-12-02): a project once confirmed handed over via the "ОК"/«Оформление
    # КД» mark is never auto-reopened just because a later file no longer carries that mark (removed,
    # replaced, or the row dropped the mark while the project stays on the sheet) - see
    # docs/KO_COMPLETION_STATUS.md. Decided up front, against the file's own payload (not the
    # already-filtered `changes` list), because work_status must be protected the same way even
    # though it is a different field processed in the same pass.
    completion_kept = existing.get("completion_confirmed") is True and payload.get("completion_confirmed") is False
    for f, new in payload.items():
        if f not in writable or _empty(new):
            continue
        old = existing.get(f)
        if f == "completion_confirmed":
            if _same(old, new):
                continue
            if completion_kept:
                # The field itself is left untouched; the conflict is reported so a person can look
                # into it (surfaced via service.py's review-queue push, same mechanism as any other
                # conflict here).
                conflicts.append(Conflict(f, old, new, "kept_confirmed",
                                          "«Оформление КД: ОК» больше не обнаружено в файле; ранее "
                                          "подтверждённое завершение проекта сохранено и не "
                                          "переоткрывается автоматически - требуется проверка"))
                continue
            changes.append(FieldChange(f, old, new))
            continue
        if f == "work_status" and completion_kept and old == "completed" and new != "completed":
            # Keep the dashboard's own "Статус работ" consistent with the kept completion above -
            # never show "сдан" (completion_confirmed) next to a work_status that just reverted to
            # "in_progress" for the very same reason.
            conflicts.append(Conflict(f, old, new, "kept_confirmed",
                                      "статус работ оставлен «завершено» вместе с сохранённым "
                                      "подтверждением «Оформление КД: ОК» (см. completion_confirmed)"))
            continue
        owner = policy.owner(f)
        if owner not in ("planning_file", "dashboard"):
            continue
        if f == "extra_attributes" and isinstance(old, dict):
            new = {**old, **new}          # keep keys the file no longer mentions
        if _same(old, new):
            continue
        if f in policy.identity_fields and not _empty(old) and norm_key(old) != norm_key(new):
            identity.append(f"{f}: dashboard '{old}' vs file '{new}'")
            conflicts.append(Conflict(f, old, new, "skipped", "identifier change requires review"))
            continue
        if owner == "dashboard":
            if _empty(old):
                changes.append(FieldChange(f, old, new))
            else:
                conflicts.append(Conflict(f, old, new, "kept_dashboard",
                                          "field is owned by the dashboard; file value not applied"))
            continue
        # planning_file owns it
        if sources.get(f) == "manual" and not _empty(old):
            if policy.on_manual_edit == "overwrite_and_report":
                changes.append(FieldChange(f, old, new))
                conflicts.append(Conflict(f, old, new, "overwritten",
                                          "value was edited manually; overwritten per ownership policy"))
            else:
                conflicts.append(Conflict(f, old, new, "kept_dashboard",
                                          "value was edited manually in the dashboard; kept (policy "
                                          "on_manual_edit=report_and_keep)"))
            continue
        changes.append(FieldChange(f, old, new))
    # Moving rows or renaming the file alone is not a project change.
    if all(c.field in TRACKING_FIELDS for c in changes):
        changes = []
    return changes, conflicts, identity
