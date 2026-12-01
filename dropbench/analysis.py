"""Measure the visible silhouette and hand-marked contact angles."""

from math import atan2, degrees

import cv2
import numpy as np

from .frame import luma
from .model import EDGE_TOLERANCE, SIDES, check_foot_geometry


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


def silhouette_mask(rgb, settings, surface):
    """Binary mask of dark pixels above the surface, before component selection."""
    left, top, right, bottom = settings["box"]
    relative_y, relative_x = np.ogrid[:bottom - top, :right - left]
    height = surface.grid_height(relative_x + left, relative_y + top)
    dark = luma(rgb[top:bottom, left:right]) < settings["threshold"]
    return np.ascontiguousarray(dark & (height > 0.5), dtype=np.uint8), (left, top)


def silhouette(rgb, settings, surface):
    visible, (left, top) = silhouette_mask(rgb, settings, surface)
    right, bottom = settings["box"][2], settings["box"][3]
    relative_y, relative_x = np.ogrid[:bottom - top, :right - left]
    height = surface.grid_height(relative_x + left, relative_y + top)
    dark = luma(rgb[top:bottom, left:right]) < settings["threshold"]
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


def foot_edge_reason(rgb, settings, surface, marks, side):
    """Confirm the contact is the outer liquid edge of its own side.

    A dark band sitting under the middle of the droplet (e.g. the black edge of
    a thickened base or its reflection) is not a foot: the dominant silhouette
    still extends outward past such a contact, so it is rejected.
    """
    contact, _ = marks
    visible, (left, top) = silhouette_mask(rgb, settings, surface)
    height, width = visible.shape
    x, y = contact
    if not (left <= x < left + width and top <= y < top + height):
        return f"{side} contact is outside the analysis region; widen the region before saving."
    radius = max(2, int(round(EDGE_TOLERANCE)))
    x0, x1 = max(left, x - radius), min(left + width, x + radius + 1)
    y0, y1 = max(top, y - radius), min(top + height, y + radius + 1)
    if not visible[y0 - top:y1 - top, x0 - left:x1 - left].any():
        return f"{side} contact does not touch the dark silhouette above the surface, so it is not a liquid edge."
    count, labels, stats, _ = cv2.connectedComponentsWithStats(visible, connectivity=8)
    if count == 1:
        return f"{side} contact does not touch a connected droplet silhouette above the surface."
    dominant = 1 + int(np.argmax(stats[1:, cv2.CC_STAT_AREA]))
    body = (labels == dominant).astype(np.uint8)
    if not body[y0 - top:y1 - top, x0 - left:x1 - left].any():
        return (f"{side} contact only meets a detached dark patch, not the droplet edge; "
                "the dark band under the droplet middle is not a foot.")
    # Look outward from the contact along the surface. A genuine side foot is
    # the silhouette's outermost point there: beyond it (in a thin band that
    # still hugs the surface) no droplet pixels exist. A contact buried under
    # the middle of the droplet has body pixels extending outward past it.
    outward = -surface.along if side == "left" else surface.along
    band_lo, band_hi = EDGE_TOLERANCE, EDGE_TOLERANCE * 3
    offset_x, offset_y = np.meshgrid(np.arange(left, left + width) - contact[0],
                                     np.arange(top, top + height) - contact[1])
    reach = offset_x * outward[0] + offset_y * outward[1]
    sideways = np.abs(offset_x * surface.along[1] - offset_y * surface.along[0])
    outside = (reach >= band_lo) & (reach <= band_hi) & (sideways <= EDGE_TOLERANCE)
    if bool(np.any(body & outside.astype(np.uint8))):
        return (f"{side} contact has droplet body further outward along the surface; "
                "a point under the middle of the droplet is not a foot.")
    return None


def angle_checks(rgb, settings, surface):
    """Validate every hand-marked side against the adopted surface line.

    Returns ``(checks, supported)``: a reason per failing side and the sides
    that can support an archived angle. Original points are never moved; failed
    marks stay in the settings record but are excluded from reported angles.
    """
    checks = dict.fromkeys(SIDES)
    supported = []
    for side in SIDES:
        marks = settings["marks"][side]
        if marks is None:
            continue
        reason = check_foot_geometry(marks, side, settings["baseline"])
        if reason is None and rgb is not None:
            reason = foot_edge_reason(rgb, settings, surface, marks, side)
        checks[side] = reason
        if reason is None:
            supported.append(side)
    return checks, supported


def measure(rgb, settings):
    response = {"settings": settings, "surface": None, "shape": None,
                "angles": dict.fromkeys(SIDES), "angle_checks": dict.fromkeys(SIDES),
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
    checks, supported = angle_checks(rgb, settings, surface)
    response["angle_checks"] = checks
    angles = {side: manual_angle(settings["marks"][side], side, surface) for side in SIDES}
    for side, reason in checks.items():
        # Keep the hand reading available for rework, but never report it as a
        # supported angle of the adopted calibration.
        if reason is not None:
            angles[side] = None
    response["angles"] = angles
    contacts = [manual_angle(settings["marks"][side], side, surface)["contact"] for side in supported]
    response["summary"]["count"] = len(contacts)
    if len(contacts) == 2:
        along, _ = surface.local(contacts)
        if along[1] > along[0]:
            response["summary"]["footprint_mm"] = round((along[1] - along[0]) * surface.mm_per_px, 3)
    return response


def probe_measurement(position, settings, surface):
    hits = []
    for side in SIDES:
        marks = settings["marks"][side]
        if marks is None:
            continue
        score = manual_angle(marks, side, surface)
        for role, marker in zip(("contact", "rim"), marks):
            distance = float(np.linalg.norm(np.subtract(marker, position)))
            if distance <= 6:
                hits.append((distance, {"side": side, "role": role, "pixel": marker, "angle": score["angle"]}))
    return min(hits, key=lambda hit: hit[0])[1] if hits else None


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
