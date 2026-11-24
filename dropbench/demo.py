"""Create a synthetic side-lit water drop with a sloping test coupon."""

import numpy as np
from PIL import Image, ImageDraw

from .analysis import Surface
from .model import defaults

WIDTH, HEIGHT = 960, 620
BASELINE = [[142, 448], [810, 404]]


def side_ranges(height):
    ratio = np.clip(height / 208, 0, 1)
    half = np.sqrt(1 - ratio ** 2)
    center = 336 + 15 * ratio
    bulge = 1 + 0.10 * np.sin(np.pi * ratio)
    return center - 151 * half * bulge, center + 160 * half


def practice_photo():
    surface = Surface(BASELINE, 5)
    yy, xx = np.mgrid[:HEIGHT, :WIDTH]
    along, rise = surface.local(np.stack((xx, yy), axis=-1))
    rng = np.random.default_rng(7319)
    lamp = 217 + 18 * np.exp(-((xx - 410) / 330) ** 2 - ((yy - 240) / 220) ** 2)
    lamp -= 13 * xx / WIDTH
    lamp += rng.normal(0, 1.2, lamp.shape)
    lower = rise < -3
    plate = 155 + 26 * np.exp(-abs(rise) / 120) + 10 * np.sin(along / 205) + rng.normal(0, 1.4, lamp.shape)
    lamp = np.where(lower, plate, lamp)
    left, right = side_ranges(rise)
    body = (rise >= 0) & (rise <= 208) & (along >= left) & (along <= right)
    reflection_left, reflection_right = side_ranges(-rise * 1.72)
    reflection = (rise < -6) & (rise >= -116) & (along > reflection_left + 3) & (along < reflection_right - 9)
    inside = 22 + 24 * np.exp(-((along - 440) / 120) ** 2 - ((rise - 139) / 90) ** 2)
    inside += 20 * np.exp(-((along - 245) / 59) ** 2 - ((rise - 91) / 51) ** 2)
    tone = np.where(body, inside, lamp)
    tone = np.where(reflection, 76 + 82 * (-rise / 116) + rng.normal(0, 1.6, lamp.shape), tone)
    tint = np.stack((tone - 9, tone, tone + np.where(body, 13, 8)), axis=-1)
    image = Image.fromarray(np.clip(tint, 0, 255).astype(np.uint8))
    pen = ImageDraw.Draw(image)
    for x, y in BASELINE:
        pen.line((x, y - 10, x, y + 10), fill="#e3bc80", width=2)
        pen.line((x - 10, y, x + 10, y), fill="#e3bc80", width=2)
    return image


def source_point(surface, along, rise):
    return np.rint(surface.origin + along * surface.along + rise * surface.up).astype(int).tolist()


def create(library):
    image = practice_photo()
    settings = defaults(*image.size)
    settings.update(baseline=BASELINE, box=[94, 192, 865, 565])
    surface = Surface(BASELINE, 5)
    left_contact, right_contact = side_ranges(0)
    left_rim, right_rim = side_ranges(55)
    settings["marks"] = {
        "left": [source_point(surface, left_contact, 0), source_point(surface, left_rim, 55)],
        "right": [source_point(surface, right_contact, 0), source_point(surface, right_rim, 55)],
    }
    return library.create("Synthetic • blue-backed drop", image, "synthetic-side-drop.png", settings, synthetic=True)
