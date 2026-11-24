"""Validate original-photo geometry and manual measurement settings."""

from collections.abc import Mapping
from math import dist, isfinite

from image_lab.validation import Invalid

MAX_UPLOAD = 14 * 1024 * 1024
MAX_PIXELS = 4_000_000
SIDES = ("left", "right")
MIN_SUPPORT = 3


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
            "span_mm": 5.0, "marks": dict.fromkeys(SIDES), "tangents": None}


def point(value, width, height):
    if not isinstance(value, list) or len(value) != 2:
        raise Invalid("Choose a point on the original photo.")
    return [integer(value[0], "X", 0, width - 1), integer(value[1], "Y", 0, height - 1)]


def position(value, width, height):
    if not isinstance(value, list) or len(value) != 2:
        raise Invalid("Choose a point on the original photo.")
    return [number(value[0], "X", 0, width - 1), number(value[1], "Y", 0, height - 1)]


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
    adopted = merged.get("tangents") or {}
    tangents = dict.fromkeys(SIDES)
    if not isinstance(adopted, Mapping):
        raise Invalid("Expected the adopted tangent records to be an object.")
    for side in SIDES:
        raw = adopted.get(side)
        if raw is not None:
            if baseline is None:
                raise Invalid("Mark the surface line before adopting a tangent suggestion.")
            tangents[side] = tangent_record(raw, width, height, f"the {side} tangent")
    return {
        "box": [left, top, right, bottom],
        "threshold": integer(merged["threshold"], "Silhouette cutoff", 1, 254),
        "baseline": baseline,
        "span_mm": number(merged["span_mm"], "Distance between marks", 0.01, 10000),
        "marks": marks,
        "tangents": tangents,
    }


def tangent_record(value, width, height, label):
    if not isinstance(value, Mapping):
        raise Invalid(f"Expected a {label} record.")
    support = value.get("support")
    if not isinstance(support, list) or not MIN_SUPPORT <= len(support) <= 400:
        raise Invalid(f"Use at least three supporting edge points for {label}.")
    edges = [point(edge, width, height) for edge in support]
    if len({tuple(edge) for edge in edges}) < MIN_SUPPORT:
        raise Invalid(f"Use at least three distinct supporting edge points for {label}.")
    return {
        "angle": number(value.get("angle"), f"The {label} angle", 0.01, 179.99),
        "anchor": position(value.get("anchor"), width, height),
        "end": position(value.get("end"), width, height),
        "support": edges,
        "uncertainty_deg": number(value.get("uncertainty_deg"), f"The {label} uncertainty", 0, 90),
    }
