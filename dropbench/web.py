"""Connect droplet side photographs, interactive analysis and inspection archives."""

from copy import deepcopy
from io import BytesIO
from pathlib import Path

from flask import Blueprint, Response, jsonify, render_template, request, send_file

from image_lab.validation import Invalid

from . import analysis, demo, frame, model, output
from .model import SIDES
from .store import Library


def install(app, root):
    library = Library(root)
    desk = Blueprint("drop", __name__, url_prefix="/drop")

    def body():
        return model.document(request.get_json(silent=True))

    def inspect(record, data):
        return analysis.measure(frame.pixels(library, record), model.settings(record, data.get("settings", {})))

    def make_reconcile(record):
        """Build the pixel-aware validation step run inside the library lock."""
        rgb = frame.pixels(library, record)

        def reconcile(merged, handover):
            # handover["pending"] already contains the sample's carried tray
            # (see merge.merge_settings) plus any conflicts from this merge.
            tray = handover["pending"]
            produced = []
            if merged["baseline"] is None:
                return merged, tray, dict.fromkeys(SIDES)
            surface = analysis.Surface(merged["baseline"], merged["span_mm"])
            checks, _ = analysis.angle_checks(rgb, merged, surface)

            # Resolve side conflicts produced by the three-way merge: the
            # manuscript that is a valid foot for the adopted surface stands;
            # the other joins the pending tray with its original points intact.
            resolved_conflicts = set()
            for entry in tray:
                if entry.get("kind") != "mark_conflict":
                    continue
                side = entry["side"]
                options = (("stored", entry["stored"]), ("incoming", entry["incoming"]))
                valid = []
                for label, marks in options:
                    if marks is None:
                        continue
                    reason = model.check_foot_geometry(marks, side, merged["baseline"])
                    if reason is None:
                        reason = analysis.foot_edge_reason(rgb, merged, surface, marks, side)
                    if reason is None:
                        valid.append((label, marks))
                if valid:
                    chosen_label, chosen = valid[0]
                    merged["marks"][side] = deepcopy(chosen)
                    checks[side] = None
                    loser_label = "incoming" if chosen_label == "stored" else "stored"
                    loser = dict(options)[loser_label]
                    if loser is not None:
                        produced.append({
                            "kind": "mark", "side": side, "marks": deepcopy(loser),
                            "reason": f"Both inspectors changed the {side} angle. The {chosen_label} "
                                      f"manuscript is a valid foot and is in force; this {loser_label} "
                                      "manuscript is kept for its author to review or re-mark.",
                        })
                    handover["adopted"].append(f"{side} angle: the {chosen_label} manuscript is a valid foot")
                    resolved_conflicts.add(side)
                else:
                    # Neither manuscript can be a foot on the adopted surface.
                    # No provisional value may stand; both stay in the tray
                    # (the mark_conflict entry itself) for their authors.
                    merged["marks"][side] = None
                    checks[side] = "Neither marked manuscript is a valid foot for the adopted surface line."
                # If neither manuscript is a valid foot the conflict entry stays
                # in the tray verbatim below.

            # Validate every surviving hand mark against the adopted surface.
            # Failing marks leave the settings and wait in the tray; the
            # original photo points are never moved or silently deleted. Sides
            # with a mark conflict are handled by their own loop above.
            for side in SIDES:
                if any(entry.get("kind") == "mark_conflict" and entry["side"] == side
                       for entry in tray):
                    continue
                marks = merged["marks"][side]
                if marks is None:
                    continue
                reason = checks[side]
                if reason is None:
                    continue
                produced.append({
                    "kind": "mark", "side": side, "marks": deepcopy(marks),
                    "reason": reason,
                })
                merged["marks"][side] = None
                checks[side] = reason
                handover["adopted"].append(f"{side} angle parked for rework: {reason}")

            # Drop conflict placeholders resolved above; keep baseline/field
            # conflicts and unresolved mark conflicts.
            tray[:] = [
                entry for entry in tray
                if not (entry.get("kind") == "mark_conflict" and entry["side"] in resolved_conflicts)
            ]
            # A side whose manuscript now stands on the adopted surface has been
            # reworked: retire its older parked mark manuscripts. Sides with no
            # live mark (including ones still waiting in the tray) keep every
            # parked manuscript; fresh failures are appended separately.
            reworked = {side for side in SIDES
                        if checks[side] is None and merged["marks"][side] is not None}
            tray[:] = [
                entry for entry in tray
                if not (entry.get("kind") == "mark" and entry.get("side") in reworked)
            ]
            return merged, tray + produced, checks

        return reconcile

    @app.get("/")
    def home():
        return render_template("dropbench.html")

    @desk.get("/health")
    def health():
        return jsonify(status="ready", service="dropbench")

    @desk.get("/samples")
    def samples():
        return jsonify(library.list())

    @desk.post("/demo")
    def practice():
        return jsonify(demo.create(library)), 201

    @desk.post("/samples")
    def upload():
        picture = request.files.get("photo")
        if not picture or not picture.filename:
            raise Invalid("Choose a droplet side photo in PNG or JPEG format.")
        filename = model.text(Path(picture.filename).name)
        image = frame.decode(picture.stream.read(model.MAX_UPLOAD + 1))
        title = model.text(request.form.get("title"), Path(filename).stem)
        return jsonify(library.create(title, image, filename, model.defaults(*image.size))), 201

    @desk.post("/prepared")
    def prepared_sample():
        chosen = body()
        project = model.text(chosen.get("project"))
        result_id = model.text(chosen.get("result"))
        preparation = app.extensions["results"]
        meta = preparation.metadata(project, result_id)
        if meta["stale"]:
            raise Invalid("Run preparation again before sending this result to DropBench.")
        path = preparation.image_path(project, "image", result_id)
        image = frame.decode(path.read_bytes())
        record = library.create(model.text(meta.get("name"), "Prepared drop"), image, "prepared-drop.png",
                                model.defaults(*image.size), prepared={"project": project, "result": result_id})
        return jsonify(record), 201

    @desk.get("/samples/<sample_id>")
    def sample(sample_id):
        return jsonify(library.sample(sample_id))

    @desk.get("/samples/<sample_id>/source.png")
    def source(sample_id):
        saved = request.args.get("report")
        record = library.report(sample_id, saved) if saved else library.sample(sample_id)
        return send_file(library.source(record), mimetype="image/png",
                         as_attachment="download" in request.args, download_name="drop-source.png", max_age=0)

    @desk.post("/samples/<sample_id>/inspect")
    def preview(sample_id):
        return jsonify(inspect(library.sample(sample_id), body()))

    @desk.put("/samples/<sample_id>/settings")
    def revise(sample_id):
        data = body()
        record = library.sample(sample_id)
        incoming = model.settings(record, data.get("settings", {}))
        record, _ = library.commit(sample_id, data.get("revision"), incoming, make_reconcile(record))
        return jsonify(record)

    @desk.post("/samples/<sample_id>/point")
    def probe(sample_id):
        data = body()
        saved = data.get("report")
        record = library.report(sample_id, saved) if saved else library.sample(sample_id)
        settings = record["settings"] if saved else model.settings(record, data.get("settings", {}))
        point = model.point(data.get("point"), record["width"], record["height"])
        return jsonify(analysis.probe(frame.pixels(library, record), settings, point))

    @desk.post("/samples/<sample_id>/reports")
    def retain(sample_id):
        data = body()
        record = library.sample(sample_id)
        incoming = model.settings(record, data.get("settings", {}))
        result = analysis.measure(frame.pixels(library, record), incoming)

        def archive_reconcile(merged, handover):
            # Reuse the pixel-aware reconcile, then recompute the archived
            # measurement so the snapshot only carries supported angles while
            # the detailed rejection reasons stay on angle_checks.
            base_reconcile = make_reconcile(record)

            def preserving(merged_settings, merge_handover):
                settings, pending, checks = base_reconcile(merged_settings, merge_handover)
                measured = analysis.measure(frame.pixels(library, record), settings)
                result["settings"] = settings
                result.update(measured)
                result["angle_checks"] = checks
                return settings, pending, checks

            return preserving(merged, handover)

        sample_record, archive = library.commit(
            sample_id, data.get("revision"), incoming, archive_reconcile, result)
        return jsonify(sample=sample_record, report=archive), 201

    @desk.get("/samples/<sample_id>/reports/<report_id>")
    def report(sample_id, report_id):
        return jsonify(library.report(sample_id, report_id))

    @desk.get("/samples/<sample_id>/reports/<report_id>/angles.csv")
    def csv(sample_id, report_id):
        archive = library.report(sample_id, report_id)
        return Response(output.table(archive), mimetype="text/csv",
                        headers={"Content-Disposition": f"attachment; filename=angles-{report_id[:8]}.csv"})

    @desk.get("/samples/<sample_id>/reports/<report_id>/overlay.png")
    def marked(sample_id, report_id):
        archive = library.report(sample_id, report_id)
        pixels = output.overlay(library.source(archive), archive)
        return send_file(BytesIO(pixels), mimetype="image/png", as_attachment=True,
                         download_name=f"drop-{report_id[:8]}-marked.png", max_age=0)

    app.register_blueprint(desk)
