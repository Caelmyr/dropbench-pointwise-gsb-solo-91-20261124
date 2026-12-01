"""Validate original-photo geometry and manual measurement settings."""

from collections.abc import Mapping
from math import dist, isfinite

from image_lab.validation import Invalid

MAX_UPLOAD = 14 * 1024 * 1024
MAX_PIXELS = 4_000_000
SIDES = ("left", "right")
SCALAR_FIELDS = ("box", "threshold", "span_mm")
# A contact mark is accepted as a droplet foot only within this distance of
# the adopted surface line. Two pixels is the agreed shop-floor tolerance.
FOOT_LINE_TOLERANCE = 2.0
# How far an inward dark neighbour may sit from the contact while the contact
# itself is still treated as the outer edge of the silhouette.
EDGE_TOLERANCE = 3.0


def document(value):
    if not isinstance(value, Mapping):
        raise Invalid("Expected an object.")
    return value


def integer(value, label, low, high):
    if type(value) is not int or not low <= value <= high:
        raise Invalid(f"{label} must be a whole number from {low} to {high}.")
    return value


def number(value, label, low, high):
    if type(value) not in (int, float) or not low <= value <= high or not isfinite(value):
        raise Invalid(f"{label} must be from {low} to {high}.")
    return float(value)


def text(value, default="Drop sample"):
    return str(value or "").strip()[:120] or default


def defaults(width, height):
    return {"box": [0, 0, width, height], "threshold": 118, "baseline": None,
            "span_mm": 5.0, "marks": dict.fromkeys(SIDES)}


def point(value, width, height):
    if not isinstance(value, list) or len(value) != 2:
        raise Invalid("Choose a point on the original photo.")
    return [integer(value[0], "X", 0, width - 1), integer(value[1], "Y", 0, height - 1)]


def pair(value, width, height, label):
    if not isinstance(value, list) or len(value) != 2:
        raise Invalid(f"Choose two positions for {label}.")
    return [point(position, width, height) for position in value]


def settings(record, overrides):
    merged = {**record["settings"], **document(overrides)}
    width, height = record["width"], record["height"]
    box = merged["box"]
    if not isinstance(box, list) or len(box) != 4:
        raise Invalid("Choose a rectangular analysis region.")
    left = integer(box[0], "Left", 0, width - 1)
    top = integer(box[1], "Top", 0, height - 1)
    right = integer(box[2], "Right", left + 1, width)
    bottom = integer(box[3], "Bottom", top + 1, height)
    baseline = merged["baseline"]
    if baseline is not None:
        baseline = sorted(pair(baseline, width, height, "the surface line"))
        if baseline[1][0] - baseline[0][0] < 6:
            raise Invalid("Place the two surface marks at least six pixels apart horizontally.")
    supplied = document(merged["marks"])
    marks = dict.fromkeys(SIDES)
    for side in SIDES:
        raw = supplied.get(side)
        if raw is not None:
            if baseline is None:
                raise Invalid("Mark the surface line before measuring an angle.")
            marks[side] = pair(raw, width, height, f"the {side} angle")
            if dist(*marks[side]) < 3:
                raise Invalid("Use two distinct points at least three pixels apart for an angle.")
    return {
        "box": [left, top, right, bottom],
        "threshold": integer(merged["threshold"], "Silhouette cutoff", 1, 254),
        "baseline": baseline,
        "span_mm": number(merged["span_mm"], "Distance between marks", 0.01, 10000),
        "marks": marks,
    }


def same_marks(left, right):
    """Compare two hand-marked angle pairs; ``None`` means the side is empty."""
    if left is None or right is None:
        return left is None and right is None
    return left == right


def line_distance(position, baseline):
    """Perpendicular distance in original-photo pixels from a point to the surface line."""
    (x0, y0), (x1, y1) = baseline
    denominator = dist(*baseline)
    return abs((y1 - y0) * position[0] - (x1 - x0) * position[1] + x1 * y0 - y1 * x0) / denominator


def check_foot_geometry(marks, side, baseline):
    """Pixel-independent foot rules: stay on the surface line, rim above it.

    Returns ``None`` when the original contact point can be a foot, otherwise a
    short reason. Whether the contact really is that side's liquid edge is a
    pixel question answered separately by ``analysis.foot_edge_reason``. The
    original photo points are never moved; a failing mark is parked in the
    handover tray instead of being silently corrected or deleted.
    """
    contact, rim = marks
    distance = line_distance(contact, baseline)
    if distance > FOOT_LINE_TOLERANCE:
        return (f"{side} contact is {distance:.1f} px from the surface line; "
                f"a foot must be within {FOOT_LINE_TOLERANCE:g} px and the original point cannot be moved.")
    (x0, y0), (x1, y1) = baseline
    along_x, along_y = x1 - x0, y1 - y0
    length = dist(*baseline)
    up_x, up_y = along_y / length, -along_x / length
    delta_x, delta_y = rim[0] - contact[0], rim[1] - contact[1]
    if delta_x * up_x + delta_y * up_y <= 0:
        return f"{side} rim must sit above the surface line."
    return None
