"""Measure actual pixels of the host. Coordinates are in output pixels."""

from typing import NamedTuple

import numpy as np

from host import require, wait


BOARD = (39, 65, 91)
ALT = (206, 70, 55)
TARGET = (51, 212, 141)
EDGE = (60, 174, 251)
MENU = (251, 207, 37)
FOOT = (19, 28, 57)
PHOTO = (240, 131, 33)


class Box(NamedTuple):
    x: int
    y: int
    w: int
    h: int

    def point(self, u, v, z=1):
        return round(self.x + u * z), round(self.y + v * z)

    def corner(self):
        return self.x + self.w, self.y + self.h

    def crop(self):
        return self.x, self.y, *self.corner()

    def shift(self, x, y):
        return Box(self.x + x, self.y + y, self.w, self.h)

    def zoom(self, center, z):
        x, y = center
        return Box(round(x + (self.x - x) * z), round(y + (self.y - y) * z),
                   round(self.w * z), round(self.h * z))

    def check(self, actual, tolerance=0):
        require(actual is not None and max(abs(a - b) for a, b in zip(actual, self)) <= tolerance,
                f"expected {self}, observed {actual}")


def register(image, box):
    """Sample the interior on a fixed 320 by 200 grid, preserving fine detail."""
    def samples(size, count):
        centers = (np.arange(count) + 0.5) * (size / count)
        coord = (centers - 0.5).clip(0, size - 1)
        base = coord.astype(int)
        return base, (base + 1).clip(max=size - 1), (coord - base).astype(np.float32)

    x, u, dx = samples(box.w, 320)
    y, v, dy = samples(box.h, 200)
    rgb = np.asarray(image.crop(box.crop()))

    def row(indices):
        left = rgb[indices[:, None], x].astype(np.float32)
        return left + dx[:, None] * (rgb[indices[:, None], u] - left)

    top = row(y)
    return top + dy[:, None, None] * (row(v) - top)


def peak_ratio(values, floor=0.5):
    # Compare a step with its peers, excluding the step itself. A sharpness
    # ramp over several frames should not look like an isolated jump.
    ratios = []
    for i, value in enumerate(values):
        neighbors = np.concatenate((values[max(i - 8, 0):i], values[i + 1:i + 9]))
        ratios.append(value / max(floor, np.percentile(neighbors, 90)))
    return max(ratios)


def locate(image, color=BOARD):
    p = np.asarray(image)
    mask = (p[:, :, 0] == color[0]) & (p[:, :, 1] == color[1]) & (p[:, :, 2] == color[2])
    rows = np.flatnonzero(mask.any(axis=1))
    if not rows.size:
        return None
    cols = np.flatnonzero(mask.any(axis=0))
    x, y = int(cols[0]), int(rows[0])
    return Box(x, y, int(cols[-1]) - x + 1, int(rows[-1]) - y + 1)


def visible(host, color=BOARD):
    return wait(lambda: locate(host.screen(), color), f"no window or target with color {color}")


def stars(image, exclude=None):
    r, g, b = np.asarray(image).transpose(2, 0, 1)
    white = np.where((r == g) & (g == b), r, 0)
    white[:48, :48] = 0  # parked pointer
    if exclude:
        x, y, x1, y1 = exclude.crop()
        white[y:y1, x:x1] = 0
    peaks = white >= 145
    # Keep one point per local maximum, breaking ties towards the top left.
    for dx, dy in ((0, 1), (1, 1), (-1, 1), (1, 0)):
        peaks &= white > np.roll(white, (dy, dx), (0, 1))
        peaks &= white >= np.roll(white, (-dy, -dx), (0, 1))
    y, x = np.nonzero(peaks)
    return np.column_stack((x, y))


def zoomed_stars(before, after, center, z):
    """Find scaling peaks about the pointer without reading the sky implementation."""
    source = stars(before)
    observed = stars(after)
    field = np.zeros((before.height, before.width), dtype=bool)
    for dx in range(-1, 2):
        for dy in range(-1, 2):
            field[(observed[:, 1] + dy) % before.height, (observed[:, 0] + dx) % before.width] = True
    offset = source - center
    offset = offset[np.linalg.norm(offset, axis=1) > 100]

    def score(ratio):
        x, y = np.round(center + offset * ratio).astype(int).T
        keep = (0 <= x) & (x < before.width) & (0 <= y) & (y < before.height)
        return int(field[y[keep], x[keep]].sum())

    direction = 1 if z > 1 else -1
    scores = [(score(factor), factor)
              for factor in np.arange(1, z + direction * 0.001, direction * 0.002)]
    far = max(pair for pair in scores if 0.004 < abs(pair[1] - 1) < 0.06)
    near = max(pair for pair in scores if abs(pair[1] - 1) > 0.30)
    require(far[0] >= 60 and near[0] >= 24,
            f"weak stellar scaling at {z}x, far {far}, near {near}")
    # Sum light near isolated matched points to distinguish a real size
    # change from merely relocating constant-size dots.
    source_xy = offset + center
    projected = np.round(center + offset * near[1]).astype(int)
    width, height = before.size
    def patches(image, points):
        pixels = np.asarray(image)[:, :, 0]
        return np.array([pixels[y-4:y+5, x-4:x+5].sum() for x, y in points])

    keep = ((source_xy >= 5) & (source_xy < (width - 5, height - 5))
            & (projected >= 5) & (projected < (width - 5, height - 5))).all(axis=1)
    keep[keep] = field[projected[keep, 1], projected[keep, 0]]
    strength = np.median(patches(after, projected[keep]) / patches(before, source_xy[keep]))
    require(direction * (strength - 1) > 0.06, f"star size unchanged at {z}x")
    return round(float(far[1]), 3), round(float(near[1]), 3)


def parallax(before, after, window, moved):
    """Match peaks on the same scan line and count the supported translations."""
    def scanlines(image, box):
        x, y = stars(image, box).T
        # np.nonzero emits the points in row order.
        counts = np.bincount(y, minlength=image.height)
        return np.split(x, np.cumsum(counts[:-1]))

    extent = before.width
    support = np.zeros(2 * extent + 1, dtype=int)
    for left, right in zip(scanlines(before, window), scanlines(after, moved)):
        if left.size and right.size:
            np.add.at(support, right[:, None] - left + extent, 1)
    peaks = [int(i) - extent for i in np.flatnonzero(support >= 10)]
    shift = moved.x - window.x
    require(len(peaks) >= 3 and 0 < min(peaks) <= 0.1 * shift
            and 0.65 * shift <= max(peaks) <= shift,
            f"stellar shifts {peaks}, window shift {shift}")
    return sorted(peaks)
