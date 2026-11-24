"""Measure the visible silhouette and hand-marked contact angles."""

from math import atan2, degrees

import cv2
import numpy as np

from .frame import luma
from .model import SIDES
from . import tangent


class Surface:
    def __init__(self, baseline, span_mm):
        anchors = np.asarray(baseline, dtype=np.float64)
        self.origin = anchors[0]
        axes = anchors[1] - anchors[0]
        length = np.linalg.norm(axes)
        self.along = axes / length
        self.up = np.array((self.along[1], -self.along[0]))
        self.mm_per_px = span_mm / length

    def local(self, positions):
        delta = np.asarray(positions) - self.origin
        return delta @ self.along, delta @ self.up

    def grid_height(self, x, y):
        return (x - self.origin[0]) * self.up[0] + (y - self.origin[1]) * self.up[1]


def silhouette(rgb, settings, surface):
    left, top, right, bottom = settings["box"]
    relative_y, relative_x = np.ogrid[:bottom - top, :right - left]
    height = surface.grid_height(relative_x + left, relative_y + top)
    dark = luma(rgb[top:bottom, left:right]) < settings["threshold"]
    visible = np.ascontiguousarray(dark & (height > 0.5), dtype=np.uint8)
    count, labels, stats, _ = cv2.connectedComponentsWithStats(visible, connectivity=8)
    reflected = int(np.count_nonzero(dark & (height < -0.5)))
    if count == 1:
        return None, reflected
    dominant = 1 + int(np.argmax(stats[1:, cv2.CC_STAT_AREA]))
    if stats[dominant, cv2.CC_STAT_AREA] < 12:
        return None, reflected
    mask = (labels == dominant).astype(np.uint8)
    return mask, reflected


def sample_bands(along, height, scale):
    ceiling = float(height.max())
    edges = np.linspace(0, ceiling + 0.01, 13)
    assigned = np.searchsorted(edges[1:], height, side="right")
    samples = []
    for index, low in enumerate(edges[:-1]):
        measured = along[assigned == index]
        if measured.size:
            spread = float(np.ptp(measured))
            samples.append({"height_mm": round((low + edges[index + 1]) * scale / 2, 3),
                            "width_mm": round(spread * scale, 3),
                            "left_mm": round(float(measured.min()) * scale, 3),
                            "right_mm": round(float(measured.max()) * scale, 3)})
    return samples


def shape_record(mask, offset, surface):
    left, top = offset
    rows, columns = np.nonzero(mask)
    positions = np.column_stack((columns + left, rows + top))
    along, height = surface.local(positions)
    boundaries, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
    perimeter = max(boundaries, key=cv2.contourArea)
    outline = (perimeter[:, 0, :] + offset).tolist()
    scale = surface.mm_per_px
    center = positions.mean(axis=0)
    apex = positions[int(np.argmax(height))]
    width = float(np.ptp(along)) * scale
    cap_height = float(height.max()) * scale
    start, finish = float(along.min()), float(along.max())
    apex_along, _ = surface.local(apex)
    return {
        "outline": outline, "center": center.round(2).tolist(), "apex": apex.tolist(),
        "area_pixels": int(len(positions)), "area_mm2": round(len(positions) * scale ** 2, 3),
        "height_mm": round(cap_height, 3), "width_mm": round(width, 3),
        "aspect_ratio": round(cap_height / width, 3) if width else None,
        "apex_offset_mm": round((apex_along - (start + finish) / 2) * scale, 3),
        "cut_by_crop": bool(mask[0].any() or mask[-1].any() or mask[:, 0].any() or mask[:, -1].any()),
        "width_profile": sample_bands(along, height, scale),
    }


def manual_angle(marks, side, surface):
    if marks is None:
        return None
    contact, rim = marks
    delta = np.subtract(rim, contact)
    inward = float(delta @ surface.along) * (1 if side == "left" else -1)
    rise = float(delta @ surface.up)
    return {"contact": contact, "rim": rim, "angle": round(degrees(atan2(rise, inward)), 2)
            if rise > 0 else None}


def measure(rgb, settings):
    response = {"settings": settings, "surface": None, "shape": None,
                "angles": dict.fromkeys(SIDES), "suggestions": dict.fromkeys(SIDES),
                "suggestion_notes": dict.fromkeys(SIDES),
                "summary": {"count": 0, "footprint_mm": None}}
    if not settings["baseline"]:
        return response
    surface = Surface(settings["baseline"], settings["span_mm"])
    mask, reflected = silhouette(rgb, settings, surface)
    response["surface"] = {"mm_per_px": round(surface.mm_per_px, 8),
                           "tilt_degrees": round(degrees(atan2(surface.along[1], surface.along[0])), 2),
                           "dark_below_pixels": reflected}
    if mask is not None:
        response["shape"] = shape_record(mask, settings["box"][:2], surface)
    angles = {side: manual_angle(settings["marks"][side], side, surface) for side in SIDES}
    suggestions, notes, measured = tangent.measure(mask, settings["box"][:2], surface,
                                                   (rgb.shape[1], rgb.shape[0]),
                                                   settings.get("tangents") or {})
    response["suggestions"] = suggestions
    response["suggestion_notes"] = notes
    for side in SIDES:
        if measured[side] is not None:
            angles[side] = measured[side]
    response["angles"] = angles
    contacts = [row["contact"] for row in angles.values() if row is not None and row["angle"] is not None]
    response["summary"]["count"] = len(contacts)
    if len(contacts) == 2:
        along, _ = surface.local(contacts)
        if along[1] > along[0]:
            response["summary"]["footprint_mm"] = round((along[1] - along[0]) * surface.mm_per_px, 3)
    return response


def probe_measurement(position, settings, surface):
    hits = []
    for side in SIDES:
        tangent_row = (settings.get("tangents") or {}).get(side)
        if tangent_row is not None:
            hits.extend(probe_tangent(position, side, tangent_row))
        marks = settings["marks"][side]
        if marks is None:
            continue
        score = manual_angle(marks, side, surface)
        for role, marker in zip(("contact", "rim"), marks):
            distance = float(np.linalg.norm(np.subtract(marker, position)))
            if distance <= 6:
                hits.append((distance, 1, {"side": side, "role": role, "pixel": marker,
                                           "seen": True, "angle": score["angle"],
                                           "support": None, "uncertainty_deg": None,
                                           "extrapolated": False, "source": "marks"}))
    return min(hits, key=lambda hit: (hit[0], hit[1]))[2] if hits else None


def probe_tangent(position, side, tangent_row):
    support = tangent_row["support"]
    detail = {"side": side, "angle": tangent_row["angle"], "support": support,
              "uncertainty_deg": tangent_row["uncertainty_deg"]}
    nearest = min(support, key=lambda edge: float(np.linalg.norm(np.subtract(edge, position))))
    hits = [(float(np.linalg.norm(np.subtract(nearest, position))), 0,
             {**detail, "role": "edge", "pixel": nearest, "seen": True,
              "extrapolated": False, "source": "tangent"})]
    for role, marker in (("contact", tangent_row["anchor"]), ("rim", tangent_row["end"])):
        distance = float(np.linalg.norm(np.subtract(marker, position)))
        hits.append((distance, 2, {**detail, "role": role, "pixel": marker, "seen": False,
                                   "extrapolated": True, "source": "tangent"}))
    return [hit for hit in hits if hit[0] <= 6]


def probe(rgb, settings, position):
    x, y = position
    response = {"point": position, "rgb": rgb[y, x].tolist(),
                "brightness": round(float(luma(rgb[y, x])), 2), "height_mm": None, "measurement": None}
    if settings["baseline"]:
        surface = Surface(settings["baseline"], settings["span_mm"])
        _, height = surface.local(position)
        response["height_mm"] = round(float(height) * surface.mm_per_px, 3)
        response["measurement"] = probe_measurement(position, settings, surface)
    return response
