"""Generate inspection documents in physical and original photo coordinates."""

import csv
from io import StringIO

from PIL import Image, ImageDraw

from .frame import encode

MARK = {"left": "#ffbb7b", "right": "#75eed1"}


def table(report):
    buffer = StringIO()
    writer = csv.writer(buffer)
    writer.writerow(["side", "angle_deg", "contact_x", "contact_y", "edge_x", "edge_y",
                     "source", "support_count", "support_visible", "uncertainty_deg"])
    for side, angle in report["angles"].items():
        if angle is not None:
            writer.writerow([side, angle["angle"], *angle["contact"], *angle["rim"],
                             angle.get("source", "marks"), angle.get("support_count", ""),
                             angle.get("support_observed", ""), angle.get("uncertainty_deg", "")])
    writer.writerow([])
    writer.writerow(["footprint_mm", report["summary"]["footprint_mm"]])
    if report["shape"]:
        for field in ("area_pixels", "area_mm2", "height_mm", "width_mm", "aspect_ratio", "apex_offset_mm"):
            writer.writerow([field, report["shape"][field]])
        writer.writerow([])
        writer.writerow(["height_mm", "width_mm", "left_mm", "right_mm"])
        for band in report["shape"]["width_profile"]:
            writer.writerow([band[k] for k in ("height_mm", "width_mm", "left_mm", "right_mm")])
    return buffer.getvalue()


def cross(pen, point, color):
    x, y = point
    pen.line((x - 5, y, x + 5, y), fill=color, width=2)
    pen.line((x, y - 5, x, y + 5), fill=color, width=2)


def overlay(source, report):
    with Image.open(source) as image:
        photo = image.convert("RGB")
    pen = ImageDraw.Draw(photo)
    left, top, right, bottom = report["settings"]["box"]
    pen.rectangle((left, top, right - 1, bottom - 1), outline="#c1e3ff", width=2)
    if report["shape"]:
        outline = [tuple(point) for point in report["shape"]["outline"]]
        pen.line([*outline, outline[0]], fill="#88ccff", width=2)
        cross(pen, report["shape"]["apex"], "#88ccff")
    if report["settings"]["baseline"]:
        marks = [tuple(anchor) for anchor in report["settings"]["baseline"]]
        pen.line(marks, fill="#fff4af", width=2)
        for mark in marks:
            cross(pen, mark, "#fff4af")
    for side, angle in report["angles"].items():
        if angle is None:
            continue
        if angle.get("source") == "tangent":
            if angle["angle"] is None:
                continue
            color = MARK[side]
            dots = [tuple(edge) for edge in angle["support"]]
            pen.line([*dots, tuple(angle["rim"])], fill=color, width=3)
            for mark in dots:
                pen.ellipse((mark[0] - 2, mark[1] - 2, mark[0] + 2, mark[1] + 2), fill=color)
            pen.line([tuple(angle["contact"]), tuple(angle["rim"])], fill=color, width=1)
            cross(pen, angle["contact"], "#ffffff")
            x, y = angle["rim"]
            pen.text((x + 8, y - 6), f"{angle['angle']:.2f}°", fill=color,
                     stroke_width=1, stroke_fill="#13242f")
        elif angle["angle"] is not None:
            color = MARK[side]
            pen.line([tuple(angle["contact"]), tuple(angle["rim"])], fill=color, width=3)
            for mark in (angle["contact"], angle["rim"]):
                cross(pen, mark, color)
            x, y = angle["rim"]
            pen.text((x + 8, y - 6), f"{angle['angle']:.2f}°", fill=color,
                     stroke_width=1, stroke_fill="#13242f")
    return encode(photo)
