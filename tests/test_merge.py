"""Field-level three-way merge rules independent of pixels and Flask."""

import sys
import unittest
from copy import deepcopy
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from dropbench.merge import merge_settings  # noqa: E402
from dropbench.model import defaults  # noqa: E402


def base_settings():
    settings = defaults(900, 600)
    settings["baseline"] = [[100, 400], [800, 400]]
    settings["marks"] = {
        "left": [[200, 400], [210, 350]],
        "right": [[700, 400], [690, 350]],
    }
    return settings


class MergeSettingsTest(unittest.TestCase):
    def setUp(self):
        self.base = base_settings()

    def test_disjoint_mark_and_baseline_edits_both_survive(self):
        stored = deepcopy(self.base)
        stored["baseline"] = [[100, 401], [800, 401]]
        stored["marks"] = {"left": None, "right": None}  # auto-clear on surface edit

        incoming = deepcopy(self.base)
        incoming["marks"]["left"] = [[201, 400], [211, 350]]

        merged, handover = merge_settings(self.base, stored, incoming)
        self.assertEqual(merged["baseline"], stored["baseline"])
        self.assertEqual(merged["marks"]["left"], incoming["marks"]["left"])
        # The baseline revision's automatic clearing never deletes B's right.
        self.assertEqual(merged["marks"]["right"], self.base["marks"]["right"])
        self.assertEqual(handover["conflicts"], [])

    def test_genuine_hand_clear_is_honoured(self):
        stored = deepcopy(self.base)  # untouched
        incoming = deepcopy(self.base)
        incoming["marks"]["left"] = None  # hand clear, baseline unchanged

        merged, _ = merge_settings(self.base, stored, incoming)
        self.assertIsNone(merged["marks"]["left"])
        self.assertIsNotNone(merged["marks"]["right"])

    def test_mark_conflict_is_parked_not_silently_chosen(self):
        stored = deepcopy(self.base)
        stored["marks"]["left"] = [[205, 400], [215, 350]]
        incoming = deepcopy(self.base)
        incoming["marks"]["left"] = [[210, 400], [220, 350]]

        merged, handover = merge_settings(self.base, stored, incoming)
        self.assertIn("left_mark", handover["conflicts"])
        conflict = next(item for item in handover["pending"] if item.get("kind") == "mark_conflict")
        self.assertEqual(conflict["side"], "left")
        self.assertEqual(conflict["incoming"], incoming["marks"]["left"])
        self.assertEqual(conflict["stored"], stored["marks"]["left"])
        # A provisional value is present; pixel validation later makes the call.
        self.assertEqual(merged["marks"]["left"], stored["marks"]["left"])

    def test_baseline_conflict_keeps_stored_and_parks_incoming(self):
        line_a = [[100, 410], [800, 410]]
        line_b = [[100, 390], [800, 390]]
        stored = deepcopy(self.base)
        stored["baseline"] = line_a
        incoming = deepcopy(self.base)
        incoming["baseline"] = line_b

        merged, handover = merge_settings(self.base, stored, incoming)
        self.assertEqual(merged["baseline"], line_a)
        self.assertIn("surface", handover["conflicts"])
        draft = next(item for item in handover["pending"] if item.get("kind") == "baseline")
        self.assertEqual(draft["baseline"], line_b)

    def test_scalar_last_write_wins_with_audit_entry(self):
        stored = deepcopy(self.base)
        stored["threshold"] = 80
        incoming = deepcopy(self.base)
        incoming["threshold"] = 120

        merged, handover = merge_settings(self.base, stored, incoming)
        self.assertEqual(merged["threshold"], 120)
        self.assertIn("threshold", handover["conflicts"])
        self.assertTrue(any(item.get("field") == "threshold" for item in handover["pending"]))

    def test_carried_pending_is_passed_through(self):
        carried = [{"kind": "mark", "side": "right", "marks": [[1, 2], [3, 4]],
                    "reason": "kept from earlier handover"}]
        merged, handover = merge_settings(self.base, deepcopy(self.base),
                                          deepcopy(self.base), carried)
        self.assertEqual(handover["pending"], carried)
        self.assertIsNot(handover["pending"], carried)

    def test_incoming_baseline_when_stored_kept_old_one(self):
        stored = deepcopy(self.base)
        new_line = [[100, 398], [800, 398]]
        incoming = deepcopy(self.base)
        incoming["baseline"] = new_line
        merged, handover = merge_settings(self.base, stored, incoming)
        self.assertEqual(merged["baseline"], new_line)
        self.assertNotIn("surface", handover["conflicts"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
