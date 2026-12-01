"""Keep source pixels immutable and archive inspection results by revision."""

from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
from threading import RLock
from uuid import uuid4

from image_lab.validation import Conflict
from werkzeug.exceptions import NotFound

from .frame import encode
from .merge import HISTORY_LIMIT, merge_settings


def stamp():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def write(path, payload):
    temporary = path.with_name(f".{path.name}.{uuid4().hex}.tmp")
    try:
        temporary.write_bytes(payload)
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def write_record(path, data):
    write(path, json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode())


def read_record(path):
    if not path.is_file():
        raise NotFound("This drop sample or saved inspection could not be found.")
    return json.loads(path.read_text())


def identifier(value):
    if not isinstance(value, str) or len(value) != 32 or any(c not in "0123456789abcdef" for c in value):
        raise NotFound("This drop sample or saved inspection could not be found.")
    return value


class Library:
    def __init__(self, root):
        self.samples = Path(root) / "samples"
        self.images = Path(root) / "images"
        self.reports = Path(root) / "reports"
        for directory in (self.samples, self.images, self.reports):
            directory.mkdir(parents=True, exist_ok=True)
        self.lock = RLock()

    def sample_path(self, sample_id):
        return self.samples / f"{identifier(sample_id)}.json"

    def sample(self, sample_id):
        record = read_record(self.sample_path(sample_id))
        # Backfill fields added for two-inspector handovers on older records.
        record.setdefault("history", [])
        record.setdefault("pending", [])
        record.setdefault("handover", None)
        return record

    def source(self, record):
        return self.images / f"{record['source']['sha256']}.png"

    def list(self):
        rows = (read_record(path) for path in self.samples.glob("*.json"))
        return sorted(rows, key=lambda row: (row["created"], row["id"]), reverse=True)

    def create(self, title, image, filename, settings, synthetic=False, prepared=None):
        encoded = encode(image)
        fingerprint = sha256(encoded).hexdigest()
        record = {
            "id": uuid4().hex, "title": title, "created": stamp(), "synthetic": synthetic,
            "width": image.width, "height": image.height, "revision": 1, "settings": settings,
            "source": {"name": filename, "sha256": fingerprint}, "reports": [],
            "history": [{"revision": 1, "settings": settings}],
            "pending": [], "handover": None,
        }
        if prepared:
            record["source"]["prepared"] = prepared
        with self.lock:
            pixels = self.source(record)
            if not pixels.exists():
                write(pixels, encoded)
            write_record(self.sample_path(record["id"]), record)
        return record

    @staticmethod
    def require_revision(record, revision):
        if type(revision) is not int:
            raise Conflict("The setup revision is missing. Reopen the sample before saving.")

    def _base_settings(self, record, revision):
        # A save is allowed when the client still holds a revision kept in the
        # sample history: it is the common ancestor for a three-way merge with
        # whatever another inspector saved in the meantime. Only revisions that
        # have aged out of history (or were never known) force a reopen.
        for entry in record.get("history", []):
            if entry["revision"] == revision:
                return entry["settings"]
        raise Conflict("This setup revision is no longer available. Reopen the sample before saving.")

    def commit(self, sample_id, revision, incoming, reconcile, report=None):
        """Merge one inspector's save into the calibration already in force.

        ``reconcile(merged, handover)`` runs pixel-dependent foot validation in
        the web layer and returns ``(settings, pending, checks)``. Pending
        manuscripts are preserved across saves so nobody has to redraw them.
        """
        with self.lock:
            record = self.sample(sample_id)
            self.require_revision(record, revision)
            base = self._base_settings(record, revision)
            merged, handover = merge_settings(base, record["settings"], incoming,
                                              record.get("pending", []))
            settings, pending, checks = reconcile(merged, handover)
            next_revision = record["revision"] + 1
            record["history"].append({"revision": next_revision, "settings": settings})
            if len(record["history"]) > HISTORY_LIMIT:
                del record["history"][:-HISTORY_LIMIT]
            record["settings"] = settings
            record["pending"] = pending
            record["handover"] = {
                "created": stamp(), "revision": next_revision,
                "adopted": handover["adopted"], "conflicts": handover["conflicts"],
                "pending_count": len(pending),
            }
            archive = None
            if report is not None:
                archive = {
                    **report, "id": uuid4().hex, "sample_id": sample_id, "created": stamp(),
                    "source_revision": next_revision, "title": record["title"],
                    "source": record["source"], "width": record["width"],
                    "height": record["height"], "synthetic": record["synthetic"],
                    "angle_checks": checks, "handover": record["handover"],
                }
                write_record(self.reports / f"{archive['id']}.json", archive)
                record["reports"].insert(0, {"id": archive["id"], "created": archive["created"],
                                             "count": archive["summary"]["count"]})
            record["revision"] = next_revision
            write_record(self.sample_path(sample_id), record)
            return record, archive

    def retain(self, sample_id, revision, result):
        # Retained for compatibility with callers that do no pixel validation.
        def reconcile(merged, _handover):
            return merged, [], dict.fromkeys(merged["marks"])

        record, archive = self.commit(sample_id, revision, result["settings"], reconcile, result)
        return record, archive

    def report(self, sample_id, report_id):
        record = self.sample(sample_id)
        report_id = identifier(report_id)
        if not any(item["id"] == report_id for item in record["reports"]):
            raise NotFound("This saved inspection could not be found.")
        return read_record(self.reports / f"{report_id}.json")
