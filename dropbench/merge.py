"""Three-way merge of two hand revisions made from the same saved setup.

Two inspectors can open the same sample simultaneously: one re-marks the
surface (baseline) while the other re-marks left/right angles on top of the
unchanged original photo. A plain last-write-wins save would make the second
saver start over. This module merges both revisions field by field against
their common ancestor instead.

Key conventions:

* The surface line is one logical tool: the already-saved calibration wins on
  conflict, and the losing draft is kept whole in the handover tray so its
  author never has to redraw it from memory.
* When an inspector changes the surface line, the page clears the angle marks
  automatically. That automatic clearing is *not* a hand deletion: mark edits
  from a revision whose baseline changed are ignored, while a genuine clear
  saved against an unchanged baseline is honoured.
* Original photo points are never moved. Marks that cannot be feet for the
  adopted surface are parked in the pending tray with a reason, not deleted.
"""

from copy import deepcopy

from .model import SCALAR_FIELDS, SIDES, same_marks

HISTORY_LIMIT = 20
_UNCHANGED = object()


def mark_changes(base, revision, baseline_changed):
    """Return the side-level mark edits one revision made on its own.

    A side counts as edited only when the revision actually differs from the
    common ancestor. Revisions that re-marked the surface carry no mark edits,
    because the client cleared those marks automatically rather than by hand.
    """
    if baseline_changed:
        return {}
    changes = {}
    for side in SIDES:
        current = revision["marks"][side]
        if not same_marks(base["marks"][side], current):
            changes[side] = deepcopy(current)
    return changes


def merge_settings(base, stored, incoming, carried_pending=None):
    """Merge ``incoming`` over ``stored``, both derived from ``base``.

    ``carried_pending`` is the sample's existing handover tray. Manuscripts in
    the tray are not part of either live settings document, so they are passed
    through untouched here and re-validated by the web layer against the
    calibration that comes out of the merge.

    Returns a tuple ``(merged, handover)`` where ``handover`` describes what
    was adopted, what conflicts occurred and which original manuscripts still
    need their authors' attention.
    """
    merged = deepcopy(stored)
    handover = {"adopted": [], "conflicts": [], "pending": deepcopy(list(carried_pending or []))}

    baseline_changed = base["baseline"] != incoming["baseline"]
    stored_baseline_changed = base["baseline"] != stored["baseline"]

    # --- surface line: one calibration survives, the loser is retained -------
    if incoming["baseline"] != stored["baseline"]:
        if incoming["baseline"] == base["baseline"]:
            # Only the already-saved revision touched the surface.
            handover["adopted"].append("surface line from the earlier saved revision")
        elif stored["baseline"] == base["baseline"]:
            # Only the incoming revision touched the surface: adopt it.
            merged["baseline"] = deepcopy(incoming["baseline"])
            handover["adopted"].append("surface line from this saved revision")
        else:
            # Both re-marked the surface differently. The stored calibration is
            # the one already in force; keep the incoming draft for its author.
            handover["conflicts"].append("surface")
            handover["pending"].append({
                "kind": "baseline", "reason": "Both inspectors re-marked the surface line. "
                "The earlier saved surface stays in force; this alternative is kept for review.",
                "baseline": deepcopy(incoming["baseline"]),
                "span_mm": incoming["span_mm"],
            })
            handover["adopted"].append("surface line from the earlier saved revision")

    # --- scalar setup fields: last writer wins, with an audit trail ---------
    for field in SCALAR_FIELDS:
        if incoming[field] == base[field] or incoming[field] == stored[field]:
            if stored[field] != base[field]:
                handover["adopted"].append(f"{field} from the earlier saved revision")
            continue
        if stored[field] == base[field]:
            merged[field] = deepcopy(incoming[field])
            handover["adopted"].append(f"{field} from this saved revision")
        else:
            merged[field] = deepcopy(incoming[field])
            handover["conflicts"].append(field)
            handover["adopted"].append(f"{field} from this saved revision (last write wins)")
            handover["pending"].append({
                "kind": "field", "field": field,
                "reason": f"Both revisions changed {field}; the value in this save is in force "
                          "and the earlier value is recorded here.",
                "earlier": deepcopy(stored[field]), "saved": deepcopy(incoming[field]),
            })

    # --- angle marks: per-side edits, auto-cleared sides are not deletions ---
    # Always start from the common ancestor's marks. A revision that re-marked
    # the surface arrives with its marks auto-cleared by the page, which is not
    # a hand deletion, so its emptiness must never wipe an untouched side.
    merged["marks"] = {side: deepcopy(base["marks"][side]) for side in SIDES}
    incoming_changes = mark_changes(base, incoming, baseline_changed)
    stored_changes = mark_changes(base, stored, stored_baseline_changed)
    for side in SIDES:
        incoming_edit = incoming_changes.get(side, _UNCHANGED)
        stored_edit = stored_changes.get(side, _UNCHANGED)
        if incoming_edit is _UNCHANGED:
            if stored_edit is not _UNCHANGED:
                merged["marks"][side] = deepcopy(stored_edit)
                handover["adopted"].append(f"{side} angle from the earlier saved revision")
            continue
        if stored_edit is _UNCHANGED or stored_edit == incoming_edit:
            merged["marks"][side] = deepcopy(incoming_edit)
            handover["adopted"].append(f"{side} angle from this saved revision")
            continue
        # Both inspectors re-marked the same side differently. Foot validation
        # in the web layer later decides which can stand for this surface; the
        # loser is parked there. Record the conflict either way.
        handover["conflicts"].append(f"{side}_mark")
        handover["pending"].append({
            "kind": "mark_conflict", "side": side,
            "reason": f"Both inspectors re-marked the {side} angle. The manuscripts are kept "
                      "separately; the one that is a valid foot for the adopted surface is used "
                      "and the other waits here for its author.",
            "stored": deepcopy(stored_edit), "incoming": deepcopy(incoming_edit),
        })
        merged["marks"][side] = deepcopy(stored_edit)

    # If the adopted surface was removed entirely, no hand mark can stand.
    if merged["baseline"] is None:
        for side in SIDES:
            if merged["marks"][side] is not None:
                handover["pending"].append({
                    "kind": "mark", "side": side, "marks": deepcopy(merged["marks"][side]),
                    "reason": "The adopted surface line was removed; the angle manuscript is "
                              "kept until a surface is marked again.",
                })
                merged["marks"][side] = None

    return merged, handover
