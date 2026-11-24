"""Measure the visible silhouette and hand-marked contact angles."""

from math import atan2, degrees

import cv2
import numpy as np

from .frame import luma
from .model import SIDES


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


BRIDGE_PX = 2  # Bright specks up to this wide are bridged, not treated as silhouette edges.


def scanline_grid(mask, offset, surface, ceiling):
    """Resample the silhouette onto scanlines parallel to the surface line."""
    left, top = offset
    rows, columns = mask.shape
    corners = np.array([[left, top], [left + columns, top],
                        [left, top + rows], [left + columns, top + rows]], dtype=np.float64)
    along_corners, _ = surface.local(corners)
    first = float(np.floor(along_corners.min())) - 1
    across = np.arange(first, float(np.ceil(along_corners.max())) + 1) + 0.5
    # Integer heights stay clear of the reflection cutoff that blanks heights below 1 px.
    heights = np.arange(1.0, ceiling + 1)
    along_grid, height_grid = np.meshgrid(across, heights)
    map_x = (surface.origin[0] + along_grid * surface.along[0]
             + height_grid * surface.up[0] - left).astype(np.float32)
    map_y = (surface.origin[1] + along_grid * surface.along[1]
             + height_grid * surface.up[1] - top).astype(np.float32)
    dark = cv2.remap(mask, map_x, map_y, cv2.INTER_NEAREST,
                     borderMode=cv2.BORDER_CONSTANT, borderValue=0)
    inside = cv2.remap(np.ones_like(mask), map_x, map_y, cv2.INTER_NEAREST,
                       borderMode=cv2.BORDER_CONSTANT, borderValue=0)
    return dark, inside, across, heights


def measure_line(dark, inside):
    """Longest dark run on one scanline after bridging specks, plus crop clipping."""
    hits = np.flatnonzero(dark)
    if not hits.size:
        return None
    bridged = dark.copy()
    for low, high in zip(hits[:-1], hits[1:]):
        if 1 <= high - low - 1 <= BRIDGE_PX:
            bridged[low + 1:high] = 1
    turns = np.diff(bridged.astype(np.int8), prepend=0, append=0)
    starts = np.flatnonzero(turns == 1)
    ends = np.flatnonzero(turns == -1) - 1
    best = int(np.argmax(ends - starts))
    left, right = int(starts[best]), int(ends[best])
    clipped = (left == 0 or not inside[left - 1]
               or right == dark.size - 1 or not inside[right + 1])
    return left, right, bool(clipped)


def surface_point(surface, along, height):
    point = surface.origin + along * surface.along + height * surface.up
    return [round(float(point[0]), 1), round(float(point[1]), 1)]


def sample_bands(mask, offset, surface, ceiling):
    dark, inside, across, heights = scanline_grid(mask, offset, surface, ceiling)
    scale = surface.mm_per_px
    measured = [measure_line(dark[row], inside[row]) for row in range(len(heights))]
    widths = [None if line is None else line[1] - line[0] for line in measured]
    # A true waist spans several scanlines; a bright speck spoils only one or two.
    # Score each line by the widest of itself and its neighbours so isolated
    # speck damage cannot make a line look narrower than it really is.
    supported = []
    for row in range(len(widths)):
        neighbours = [widths[near] for near in (row - 1, row, row + 1)
                      if 0 <= near < len(widths) and widths[near] is not None]
        supported.append(max(neighbours) if neighbours else None)
    edges = np.linspace(0, ceiling + 0.01, 13)
    samples = []
    for index, low in enumerate(edges[:-1]):
        high = edges[index + 1]
        candidates = []
        for row in np.flatnonzero((heights >= low) & (heights < high)):
            if measured[row] is not None:
                left, right, clipped = measured[row]
                candidates.append((supported[row], clipped, row, left, right))
        if not candidates:
            continue
        honest = [candidate for candidate in candidates if not candidate[1]]
        _, clipped, row, left, right = min(honest or candidates, key=lambda c: c[0])
        height = float(heights[row])
        samples.append({"height_mm": round(height * scale, 3),
                        "width_mm": round((right - left) * scale, 3),
                        "left_mm": round(float(across[left]) * scale, 3),
                        "right_mm": round(float(across[right]) * scale, 3),
                        "clipped": clipped,
                        "line": [surface_point(surface, float(across[left]), height),
                                 surface_point(surface, float(across[right]), height)]})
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
    profile = sample_bands(mask, offset, surface, float(height.max()))
    honest = [band for band in profile if not band["clipped"]]
    narrowest = min(honest, key=lambda band: band["width_mm"], default=None)
    return {
        "outline": outline, "center": center.round(2).tolist(), "apex": apex.tolist(),
        "area_pixels": int(len(positions)), "area_mm2": round(len(positions) * scale ** 2, 3),
        "height_mm": round(cap_height, 3), "width_mm": round(width, 3),
        "aspect_ratio": round(cap_height / width, 3) if width else None,
        "apex_offset_mm": round((apex_along - (start + finish) / 2) * scale, 3),
        "cut_by_crop": bool(mask[0].any() or mask[-1].any() or mask[:, 0].any() or mask[:, -1].any()),
        "narrowest_mm": narrowest["width_mm"] if narrowest else None,
        "narrowest_height_mm": narrowest["height_mm"] if narrowest else None,
        "width_profile": profile,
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
                "angles": dict.fromkeys(SIDES), "summary": {"count": 0, "footprint_mm": None}}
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
