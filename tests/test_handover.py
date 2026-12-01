"""End-to-end checks for two-inspector setup handovers."""

import sys
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from image_lab import create_app  # noqa: E402
from dropbench.demo import BASELINE  # noqa: E402
from dropbench.model import SIDES, defaults  # noqa: E402
from dropbench.store import Library  # noqa: E402
from dropbench.web import install  # noqa: E402


def build_app(data_dir):
    app = create_app(Path(data_dir) / "preparation")
    install(app, Path(data_dir) / "drop-photos")
    return app


class HandoverTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.app = build_app(self.temp.name)
        self.client = self.app.test_client()
        created = self.client.post("/drop/demo").get_json()
        self.sample_id = created["id"]
        self.record = self.client.get(f"/drop/samples/{self.sample_id}").get_json()
        self.base_revision = self.record["revision"]
        self.base_settings = deepcopy(self.record["settings"])

    def tearDown(self):
        self.temp.cleanup()

    def put_settings(self, settings, revision):
        response = self.client.put(f"/drop/samples/{self.sample_id}/settings",
                                   json={"settings": settings, "revision": revision})
        return response

    def test_parallel_baseline_and_angle_revisions_merge(self):
        # Inspector A: re-marks the surface line with a small correction that
        # keeps the original foot points inside the two-pixel tolerance.
        a_settings = deepcopy(self.base_settings)
        moved = [[BASELINE[0][0], BASELINE[0][1] + 1], [BASELINE[1][0], BASELINE[1][1] + 1]]
        a_settings["baseline"] = moved
        a_settings["marks"] = {"left": None, "right": None}
        saved_a = self.put_settings(a_settings, self.base_revision)
        self.assertEqual(saved_a.status_code, 200)
        record_a = saved_a.get_json()

        # Inspector B still holds the original revision and re-marks both angles
        # on the unchanged original photo.
        b_settings = deepcopy(self.base_settings)
        left = deepcopy(b_settings["marks"]["left"])
        right = deepcopy(b_settings["marks"]["right"])
        left[1][0] += 4
        right[1][0] -= 4
        b_settings["marks"] = {"left": left, "right": right}
        saved_b = self.put_settings(b_settings, self.base_revision)
        self.assertEqual(saved_b.status_code, 200, saved_b.data)
        record_b = saved_b.get_json()

        # Both revisions survive: the new surface plus B's hand angles.
        self.assertEqual(record_b["settings"]["baseline"], moved)
        self.assertEqual(record_b["settings"]["marks"]["left"], left)
        self.assertEqual(record_b["settings"]["marks"]["right"], right)
        self.assertIn("handover", record_b)
        self.assertTrue(record_b["handover"]["adopted"])
        self.assertEqual(record_b["revision"], record_a["revision"] + 1)

    def test_auto_cleared_marks_are_not_hand_deletions(self):
        # A changes only the threshold; B changes the surface (auto-clearing).
        a_settings = deepcopy(self.base_settings)
        a_settings["threshold"] = 99
        record_a = self.put_settings(a_settings, self.base_revision).get_json()

        b_settings = deepcopy(self.base_settings)
        b_settings["baseline"] = [BASELINE[0], [BASELINE[1][0], BASELINE[1][1] + 5]]
        b_settings["marks"] = {"left": None, "right": None}
        record_b = self.put_settings(b_settings, self.base_revision).get_json()

        # A's threshold is kept; the surviving demo angle must not be deleted by
        # B's automatic mark clearing.
        self.assertEqual(record_b["settings"]["threshold"], 99)
        self.assertEqual(record_b["settings"]["marks"]["left"],
                         self.base_settings["marks"]["left"])

    def test_genuine_clear_is_honoured(self):
        # A clears the left angle by hand while keeping the same surface.
        a_settings = deepcopy(self.base_settings)
        a_settings["marks"]["left"] = None
        record_a = self.put_settings(a_settings, self.base_revision).get_json()
        self.assertIsNone(record_a["settings"]["marks"]["left"])
        self.assertIsNotNone(record_a["settings"]["marks"]["right"])

        # B independently changes the threshold from the same base.
        b_settings = deepcopy(self.base_settings)
        b_settings["threshold"] = 77
        record_b = self.put_settings(b_settings, self.base_revision).get_json()
        self.assertIsNone(record_b["settings"]["marks"]["left"])
        self.assertEqual(record_b["settings"]["threshold"], 77)

    def test_contact_off_surface_goes_to_pending_and_angle_is_unsupported(self):
        settings = deepcopy(self.base_settings)
        bad = deepcopy(settings["marks"]["left"])
        bad[0][1] += 12  # move the contact well away from the surface
        settings["marks"]["left"] = bad
        record = self.put_settings(settings, self.base_revision).get_json()

        self.assertIsNone(record["settings"]["marks"]["left"])
        pending = [item for item in record["pending"] if item.get("side") == "left"]
        self.assertTrue(pending)
        self.assertEqual(pending[0]["marks"], bad)
        self.assertIn("surface line", pending[0]["reason"])

        # The parked manuscript is absent from the live calibration, so the
        # preview reports the side as unsupported and leaves the width empty.
        preview = self.client.post(f"/drop/samples/{self.sample_id}/inspect",
                                   json={"settings": record["settings"]}).get_json()
        self.assertIsNone(preview["angles"]["left"])
        self.assertIsNone(preview["angle_checks"]["left"])
        self.assertIsNone(preview["summary"]["footprint_mm"])
        self.assertEqual(preview["summary"]["count"], 1)

    def test_contact_under_droplet_middle_is_not_a_foot(self):
        # A contact placed on the dark base under the droplet centre has
        # silhouette columns extending outward past it, so it is rejected.
        settings = deepcopy(self.base_settings)
        surface = self.base_settings["baseline"]
        middle_x = (surface[0][0] + surface[1][0]) // 2
        middle_y = (surface[0][1] + surface[1][1]) // 2
        rim = [middle_x, middle_y - 30]
        settings["marks"]["left"] = [[middle_x, middle_y], rim]
        record = self.put_settings(settings, self.base_revision).get_json()
        self.assertIsNone(record["settings"]["marks"]["left"])
        pending = [item for item in record["pending"] if item.get("side") == "left"]
        self.assertTrue(pending)
        self.assertIn("middle", pending[0]["reason"])

    def test_conflicting_baselines_keep_losing_draft(self):
        a_settings = deepcopy(self.base_settings)
        a_line = [[BASELINE[0][0], BASELINE[0][1] + 8], [BASELINE[1][0], BASELINE[1][1] + 8]]
        a_settings["baseline"] = a_line
        record_a = self.put_settings(a_settings, self.base_revision).get_json()

        b_settings = deepcopy(self.base_settings)
        b_line = [[BASELINE[0][0], BASELINE[0][1] - 8], [BASELINE[1][0], BASELINE[1][1] - 8]]
        b_settings["baseline"] = b_line
        record_b = self.put_settings(b_settings, self.base_revision).get_json()

        # The already-saved calibration remains in force ...
        self.assertEqual(record_b["settings"]["baseline"], a_line)
        # ... and the losing manuscript is retained, never erased.
        drafts = [item for item in record_b["pending"] if item.get("kind") == "baseline"]
        self.assertEqual(drafts[0]["baseline"], b_line)
        self.assertIn("surface", record_b["handover"]["conflicts"])

    def test_report_archives_only_supported_angles_and_footprint(self):
        settings = deepcopy(self.base_settings)
        bad = deepcopy(settings["marks"]["left"])
        bad[0][1] += 12
        settings["marks"]["left"] = bad
        response = self.client.post(f"/drop/samples/{self.sample_id}/reports",
                                    json={"settings": settings, "revision": self.base_revision})
        self.assertEqual(response.status_code, 201, response.data)
        payload = response.get_json()
        report = payload["report"]
        self.assertIsNone(report["angles"]["left"])
        self.assertIsNotNone(report["angles"]["right"])
        self.assertIsNone(report["summary"]["footprint_mm"])
        self.assertEqual(report["summary"]["count"], 1)
        self.assertIn("handover", report)

        reopened = self.client.get(
            f"/drop/samples/{self.sample_id}/reports/{report['id']}").get_json()
        self.assertIsNone(reopened["angles"]["left"])
        self.assertIsNone(reopened["summary"]["footprint_mm"])

    def test_two_valid_sides_keep_footprint(self):
        response = self.client.post(f"/drop/samples/{self.sample_id}/reports",
                                    json={"settings": self.base_settings,
                                          "revision": self.base_revision})
        report = response.get_json()["report"]
        self.assertIsNotNone(report["angles"]["left"]["angle"])
        self.assertIsNotNone(report["angles"]["right"]["angle"])
        self.assertIsNotNone(report["summary"]["footprint_mm"])

    def test_stale_revision_is_rejected_not_silently_overwritten(self):
        first = self.put_settings(deepcopy(self.base_settings), self.base_revision)
        self.assertEqual(first.status_code, 200)
        # A revision the sample has never known cannot be merged: the client
        # must reopen instead of silently overwriting the newer calibration.
        stale = self.put_settings(deepcopy(self.base_settings), self.base_revision + 99)
        self.assertEqual(stale.status_code, 409)
        self.assertEqual(stale.get_json()["type"], "revision_conflict")

        # A revision still inside the history (the common ancestor) merges fine.
        parallel = self.put_settings(deepcopy(self.base_settings), self.base_revision)
        self.assertEqual(parallel.status_code, 200)

    def test_new_sample_starts_with_history_and_clean_tray(self):
        library = Library(Path(self.temp.name) / "drop-photos")
        record = library.sample(self.sample_id)
        self.assertEqual(len(record["history"]), 1)
        self.assertEqual(record["pending"], [])
        self.assertIsNone(record["handover"])

    def test_mark_conflict_valid_foot_stands_loser_kept(self):
        # A saves a left mark re-drawn from the common ancestor.
        a_settings = deepcopy(self.base_settings)
        a_alt = deepcopy(self.base_settings["marks"]["left"])
        a_alt[1][0] += 6
        a_settings["marks"]["left"] = a_alt
        record_a = self.put_settings(a_settings, self.base_revision)
        self.assertEqual(record_a.status_code, 200)

        # B saves a different left mark from the same ancestor, also on the
        # surface but with its contact lifted well away from the surface line.
        b_settings = deepcopy(self.base_settings)
        bad = deepcopy(self.base_settings["marks"]["left"])
        bad[0][1] += 12
        b_settings["marks"]["left"] = bad
        record_b = self.put_settings(b_settings, self.base_revision).get_json()

        # The valid manuscript is the live angle; the loser is parked whole.
        self.assertEqual(record_b["settings"]["marks"]["left"], a_alt)
        parked = [item for item in record_b["pending"]
                  if item.get("kind") == "mark" and item.get("side") == "left"]
        self.assertEqual(parked[0]["marks"], bad)

    def test_reworked_pending_mark_can_come_back(self):
        # Park a bad mark first.
        settings = deepcopy(self.base_settings)
        bad = deepcopy(settings["marks"]["left"])
        bad[0][1] += 12
        settings["marks"]["left"] = bad
        parked = self.put_settings(settings, self.base_revision).get_json()
        self.assertTrue(any(item.get("side") == "left" for item in parked["pending"]))

        # Re-mark the left side correctly from the live calibration.
        fixed = deepcopy(parked["settings"])
        fixed["marks"]["left"] = deepcopy(self.base_settings["marks"]["left"])
        fixed["marks"]["left"][1][0] += 2
        response = self.put_settings(fixed, parked["revision"])
        record = response.get_json()
        self.assertIsNotNone(record["settings"]["marks"]["left"])
        self.assertFalse(any(item.get("side") == "left" and item.get("kind") == "mark"
                            for item in record["pending"]))
        preview = self.client.post(f"/drop/samples/{self.sample_id}/inspect",
                                   json={"settings": record["settings"]}).get_json()
        self.assertIsNone(preview["angle_checks"]["left"])

    def test_other_side_pending_survives_when_one_side_is_reworked(self):
        settings = deepcopy(self.base_settings)
        for side, dy in (("left", 12), ("right", -12)):
            bad = deepcopy(settings["marks"][side])
            bad[0][1] += dy
            settings["marks"][side] = bad
        parked = self.put_settings(settings, self.base_revision).get_json()
        parked_sides = {item["side"] for item in parked["pending"] if item.get("kind") == "mark"}
        self.assertEqual(parked_sides, {"left", "right"})

        fixed = deepcopy(parked["settings"])
        fixed["marks"]["left"] = deepcopy(self.base_settings["marks"]["left"])
        record = self.put_settings(fixed, parked["revision"]).get_json()
        waiting = [item for item in record["pending"] if item.get("kind") == "mark"]
        self.assertEqual([item["side"] for item in waiting], ["right"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
