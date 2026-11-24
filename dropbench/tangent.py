"""Suggest a near-contact tangent from the visible edge on each side of a drop."""

from collections import namedtuple
from math import atan2, degrees, hypot

import cv2
import numpy as np

from .model import SIDES

BAND_HEIGHT = 1.0
MAX_BAND_GAP = 2
MAX_ALONG_STEP = 4.0
MAX_START_BAND = 6
MAX_SPAN_PX = 14.0
MAX_EXTRAPOLATION_PX = 10.0
MIN_SUPPORT = 3
MIN_SPAN_PX = 3.0
MIN_DENSITY = 0.6
MAX_UNCERTAINTY_DEG = 15.0
TARGET_UNCERTAINTY_DEG = 5.0
MAX_RMS_PX = 1.0
MAX_RESIDUAL_PX = 2.0
PIXEL_SIGMA_PX = 0.5
STEEP_ANGLE_DEG = 60.0
LONELY_STEEP_SUPPORT = 6
LONELY_STEEP_SPAN_PX = 8.0
LOOSE_CONTEXT_DEG = 20.0
STEEP_CONTEXT_DEG = 15.0
CONTEXT_SPAN_PX = 16.0
CONTEXT_MIN_SPAN_PX = 7.0
CONTEXT_SUPPORT = 5
LOCAL_RADIUS = 2
MIN_LOCAL_PIXELS = 8
CONTACT_BAND_PX = 14.0

TracePoint = namedtuple("TracePoint", "height along x y band")


def suggest(mask, offset, surface, size):
    """Return ({side: record or None}, {side: note}) for the current silhouette."""
    if mask is None:
        return dict.fromkeys(SIDES), {side: "No visible silhouette at this cutoff." for side in SIDES}
    traces, cut = _traces(mask, offset, surface)
    records, notes = {}, {}
    for side in SIDES:
        if cut[side]:
            records[side] = None
            notes[side] = "This side's edge touches the photo or region edge."
            continue
        record, note = _suggestion(traces[side], side, surface, size)
        records[side] = record
        notes[side] = note
    return records, notes


def _traces(mask, offset, surface):
    y_pixels, x_pixels = np.nonzero(mask)
    if y_pixels.size < MIN_SUPPORT:
        return dict.fromkeys(SIDES, []), dict.fromkeys(SIDES, False)
    left, top = offset
    x = x_pixels.astype(np.float64) + left
    y = y_pixels.astype(np.float64) + top
    dx = x - surface.origin[0]
    dy = y - surface.origin[1]
    along = dx * surface.along[0] + dy * surface.along[1]
    height = dx * surface.up[0] + dy * surface.up[1]
    rows, columns = mask.shape
    cut_sides = {"left": bool(np.any((x_pixels == 0) & (height > CONTACT_BAND_PX))),
                 "right": bool(np.any((x_pixels == columns - 1) & (height > CONTACT_BAND_PX)))}
    if np.any((y_pixels == rows - 1) & (height > CONTACT_BAND_PX)):
        cut_sides = dict.fromkeys(SIDES, True)
    low, high = np.percentile(along, [0.5, 99.5])
    middle = (low + high) / 2
    bands = np.floor((height - BAND_HEIGHT / 2) / BAND_HEIGHT + 1e-9).astype(np.int64)
    integral = cv2.integral(mask.astype(np.uint8))
    traces = {}
    for side in SIDES:
        chosen = np.nonzero((along < middle) if side == "left" else (along > middle))[0]
        traces[side] = _side_trace(chosen, bands, along, height, x, y, x_pixels, y_pixels,
                                   integral, (columns, rows), side)
    return traces, cut_sides


def _side_trace(chosen, bands, along, height, x, y, x_pixels, y_pixels, integral, shape, side):
    columns, rows = shape
    if chosen.size < MIN_SUPPORT:
        return []
    order = chosen[np.argsort(bands[chosen], kind="stable")]
    ordered_bands = bands[order]
    starts = np.flatnonzero(np.r_[True, ordered_bands[1:] != ordered_bands[:-1]])
    collect = np.minimum if side == "left" else np.maximum
    extreme = collect.reduceat(along[order], starts)
    counts = np.diff(np.r_[starts, order.size])
    group = np.repeat(np.arange(starts.size), counts)
    distance = np.abs(along[order] - extreme[group])
    centre = (ordered_bands + 1) * BAND_HEIGHT
    rank = np.lexsort((np.abs(height[order] - centre), distance, group))
    ranked = order[rank]
    ranked_group = group[rank]
    first = np.r_[True, ranked_group[1:] != ranked_group[:-1]]
    picks = ranked[first]

    col = x_pixels[picks]
    row = y_pixels[picks]
    x0 = np.clip(col - LOCAL_RADIUS, 0, columns)
    x1 = np.clip(col + LOCAL_RADIUS + 1, 0, columns)
    y0 = np.clip(row - LOCAL_RADIUS, 0, rows)
    y1 = np.clip(row + LOCAL_RADIUS + 1, 0, rows)
    local = integral[y1, x1] - integral[y0, x1] - integral[y1, x0] + integral[y0, x0]
    interior = (col > 0) & (col < columns - 1) & (row > 0) & (row < rows - 1)
    keep = (local >= MIN_LOCAL_PIXELS) & interior
    return [TracePoint(float(height[point]), float(along[point]), int(x[point]), int(y[point]),
                       int(bands[point]))
            for point in picks[keep]]


def _runs(points):
    run = [points[0]]
    for point in points[1:]:
        if (point.band - run[-1].band > MAX_BAND_GAP
                or abs(point.along - run[-1].along) > MAX_ALONG_STEP):
            yield run
            run = [point]
        else:
            run.append(point)
    yield run


def _suggestion(points, side, surface, size):
    if len(points) < MIN_SUPPORT:
        return None, "No visible edge points near this contact."
    fits = []
    for run in _runs(points):
        if run[0].band > MAX_START_BAND:
            break
        fit = _run_fit(run, side)
        if fit is not None:
            fits.append(fit)
    if not fits:
        return None, "No edge segment near the contact has enough supporting points."
    fits.sort(key=lambda fit: (fit["start_height"], -fit["count"], fit["uncertainty"]))
    for fit in fits:
        record = _record(fit, side, surface, size)
        if record is not None:
            return record, None
    return None, "The fitted contact falls outside the source photo."


def _run_fit(run, side):
    """Fit the lowest short stretch of this run that passes the quality gates."""
    for start in range(len(run)):
        if run[start].band - run[0].band > MAX_START_BAND:
            break
        best = None
        for end in range(start + MIN_SUPPORT - 1, len(run)):
            segment = run[start:end + 1]
            if segment[-1].height - segment[0].height > MAX_SPAN_PX:
                break
            if not _dense(segment):
                continue
            fit = _fit(segment, side)
            if fit is None or not _acceptable(run, fit, side):
                continue
            if fit["uncertainty"] <= TARGET_UNCERTAINTY_DEG:
                return fit
            if best is None or _stronger(fit, best):
                best = fit
        if best is not None:
            return best
    return None


def _stronger(fit, best):
    if fit["count"] != best["count"]:
        return fit["count"] > best["count"]
    return fit["uncertainty"] < best["uncertainty"]


def _dense(segment):
    width = segment[-1].height - segment[0].height
    return width <= 0 or (len(segment) - 1) / width >= MIN_DENSITY


def _acceptable(run, fit, side):
    if fit["count"] < MIN_SUPPORT or fit["span"] < MIN_SPAN_PX:
        return False
    if fit["start_height"] > run[0].height + MAX_START_BAND * BAND_HEIGHT:
        return False
    if fit["density"] < MIN_DENSITY:
        return False
    if fit["rms"] > MAX_RMS_PX or fit["peak"] > MAX_RESIDUAL_PX:
        return False
    if fit["uncertainty"] > MAX_UNCERTAINTY_DEG:
        return False
    if fit["extrapolation"] > MAX_EXTRAPOLATION_PX:
        return False
    context = _context(run, fit, side)
    if _steep(fit):
        if fit["count"] < LONELY_STEEP_SUPPORT or fit["span"] < LONELY_STEEP_SPAN_PX:
            return False
        return _agrees(context, fit, STEEP_CONTEXT_DEG)
    return _agrees(context, fit, LOOSE_CONTEXT_DEG)


def _steep(fit):
    return min(fit["angle"], 180.0 - fit["angle"]) < STEEP_ANGLE_DEG


def _agrees(context, fit, tolerance):
    return context is None or abs(context["angle"] - fit["angle"]) <= tolerance


def _context(run, fit, side):
    segment = []
    for point in run:
        if point.height - run[0].height > CONTEXT_SPAN_PX:
            break
        segment.append(point)
    if len(segment) <= fit["count"] or segment[-1].height - segment[0].height < CONTEXT_MIN_SPAN_PX:
        return None
    context = _fit(segment, side)
    if context is None or context["count"] < CONTEXT_SUPPORT or context["span"] < CONTEXT_MIN_SPAN_PX:
        return None
    return context


def _fit(segment, side):
    if len(segment) < MIN_SUPPORT:
        return None
    height = np.array([point.height for point in segment], np.float64)
    along = np.array([point.along for point in segment], np.float64)
    slope, intercept = _theil(height, along)
    keep = np.ones(len(segment), bool)
    for _ in range(4):
        residual = along - (intercept + slope * height)
        core = residual[keep]
        spread = 1.4826 * float(np.median(np.abs(core - np.median(core))))
        limit = min(MAX_RESIDUAL_PX, max(0.75, 3.0 * spread))
        updated = np.abs(residual) <= limit
        if updated.sum() < MIN_SUPPORT:
            return None
        if np.array_equal(updated, keep):
            break
        keep = updated
        refit = _least(height[keep], along[keep])
        if refit is None:
            return None
        slope, intercept = refit
    refit = _least(height[keep], along[keep])
    if refit is None:
        return None
    slope, intercept = refit
    residual = along - (intercept + slope * height)
    count = int(keep.sum())
    if count < MIN_SUPPORT:
        return None
    kept_height = height[keep]
    span = float(kept_height.max() - kept_height.min())
    kept_bands = np.array([point.band for point in segment])[keep]
    sigma = max(float(np.sqrt(np.mean(residual[keep] ** 2))), PIXEL_SIGMA_PX)
    spread = float(np.sum((kept_height - kept_height.mean()) ** 2))
    slope_error = sigma / np.sqrt(spread) if spread > 0 else float("inf")
    lowest = min((point for point, used in zip(segment, keep) if used),
                 key=lambda point: point.height)
    return {
        "slope": float(slope), "intercept": float(intercept), "keep": keep, "count": count,
        "start_height": float(kept_height.min()), "span": span,
        "density": count / (int(kept_bands.max() - kept_bands.min()) + 1),
        "rms": float(np.sqrt(np.mean(residual[keep] ** 2))),
        "peak": float(np.max(np.abs(residual[keep]))),
        "angle": degrees(atan2(1.0, (1.0 if side != "right" else -1.0) * slope)),
        "uncertainty": degrees(slope_error / (1.0 + slope * slope)),
        "extrapolation": hypot(lowest.along - intercept, lowest.height),
        "segment": segment,
    }


def _theil(height, along):
    slopes = [(along[j] - along[i]) / (height[j] - height[i])
              for i in range(len(height)) for j in range(i + 1, len(height))
              if height[j] > height[i]]
    slope = float(np.median(slopes))
    return slope, float(np.median(along - slope * height))


def _least(height, along):
    spread = float(np.sum((height - height.mean()) ** 2))
    if spread <= 0:
        return None
    slope = float(np.sum((height - height.mean()) * (along - along.mean())) / spread)
    return slope, float(along.mean() - slope * height.mean())


def _record(fit, side, surface, size):
    support = [point for point, used in zip(fit["segment"], fit["keep"]) if used]
    anchor_along = fit["intercept"]
    anchor = surface.origin + anchor_along * surface.along
    top = support[-1]
    top_along = anchor_along + fit["slope"] * top.height
    end = surface.origin + top_along * surface.along + top.height * surface.up
    if not _inside(anchor, size) or not _inside(end, size):
        return None
    return {
        "angle": round(float(fit["angle"]), 2),
        "anchor": [round(float(anchor[0]), 2), round(float(anchor[1]), 2)],
        "end": [round(float(end[0]), 2), round(float(end[1]), 2)],
        "support": [[point.x, point.y] for point in support],
        "uncertainty_deg": round(float(fit["uncertainty"]), 2),
        "span_px": round(float(fit["span"]), 2),
        "start_height_px": round(float(fit["start_height"]), 2),
        "extrapolation_px": round(float(fit["extrapolation"]), 2),
    }

def _inside(position, size):
    return 0 <= position[0] < size[0] and 0 <= position[1] < size[1]


def measure(mask, offset, surface, size, adopted):
    """Return suggestions, per-side notes and the adopted angles, each kept separate."""
    suggestions, notes = suggest(mask, offset, surface, size)
    angles = dict.fromkeys(SIDES)
    for side in SIDES:
        chosen = adopted.get(side)
        if chosen is None:
            continue
        observed = _observed_support(mask, offset, chosen["support"])
        current = suggestions[side]
        usable = observed >= MIN_SUPPORT
        angles[side] = {
            "angle": chosen["angle"] if usable else None,
            "contact": chosen["anchor"],
            "rim": chosen["end"],
            "support": chosen["support"],
            "support_count": len(chosen["support"]),
            "support_observed": observed,
            "uncertainty_deg": chosen["uncertainty_deg"],
            "support_now": current["support"] if current is not None else [],
            "withheld": None if usable else _withheld_note(current, observed),
            "source": "tangent",
        }
    return suggestions, notes, angles


def _withheld_note(current, observed):
    if current is None:
        return "No reliable tangent remains on this side at the current cutoff."
    return "Too few of this side's supporting points remain visible at the current cutoff."


def _observed_support(mask, offset, support):
    if mask is None:
        return 0
    left, top = offset
    rows, columns = mask.shape
    seen = 0
    for x, y in support:
        column, row = int(x) - left, int(y) - top
        if 0 <= column < columns and 0 <= row < rows and mask[row, column]:
            seen += 1
    return seen
