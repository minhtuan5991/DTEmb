"""Deterministic, spatially cleaned thread colours; no dithering or AI service."""
from __future__ import annotations

from threading import Event

import cv2
import numpy as np

from .models import Cancelled


def _check(cancel):
    if cancel is not None and cancel.is_set():
        raise Cancelled()


def lab_colors(rgb):
    rgb = np.asarray(rgb, dtype=np.float32).reshape(1, -1, 3) / 255
    return cv2.cvtColor(rgb, cv2.COLOR_RGB2LAB).reshape(-1, 3)


def _split_group(group, lab, weights):
    values, mass = lab[group], weights[group]
    center = np.average(values, axis=0, weights=mass)
    variance = np.average((values-center)**2, axis=0, weights=mass)
    axis = int(variance.argmax())
    ordered = np.argsort(values[:, axis], kind="stable")
    cumulative = np.cumsum(mass[ordered])
    quarter = np.searchsorted(cumulative, cumulative[-1] * .25)
    three_quarter = min(len(ordered)-1, np.searchsorted(cumulative, cumulative[-1] * .75))
    centers = values[ordered[[quarter, three_quarter]]].copy()
    if np.allclose(centers[0], centers[1]):
        centers = values[ordered[[0, -1]]].copy()
    chosen = np.zeros(len(group), dtype=bool)
    for _ in range(12):
        distance = ((values[:, None, :]-centers[None, :, :])**2).sum(axis=2)
        updated = distance[:, 1] < distance[:, 0]
        if not updated.any() or updated.all():
            return None
        centers = np.array([np.average(values[~updated], axis=0, weights=mass[~updated]),
                            np.average(values[updated], axis=0, weights=mass[updated])])
        if np.array_equal(updated, chosen):
            break
        chosen = updated
    # The requested count is a ceiling. Do not spend extra thread colours on
    # nearly indistinguishable shades of the same noisy surface.
    if np.linalg.norm(centers[0]-centers[1]) < 8:
        return None
    return group[~chosen], group[chosen]


def build_palette(pixels, count, cancel=None):
    # Weighted 5-bit histogram bounds memory independently of the source size.
    bins = (pixels.astype(np.int32) >> 3)
    codes = bins[:, 0]*1024+bins[:, 1]*32+bins[:, 2]
    used, inverse, weights = np.unique(codes, return_inverse=True, return_counts=True)
    rgb = np.column_stack([np.bincount(inverse, weights=pixels[:, channel], minlength=len(used))/weights
                           for channel in range(3)])
    lab = lab_colors(rgb)
    groups = [np.arange(len(used))]
    protected = None
    # Reserve a real, significant dark population. A mouth/outline must not be
    # averaged into orange fur when another colour is added to the palette.
    dark = lab[:, 0] < 25
    if count >= 3 and dark.any() and (~dark).any() and weights[dark].sum() >= len(pixels)*.003:
        protected = np.flatnonzero(dark)
        groups = [protected, np.flatnonzero(~dark)]
    if count >= 6:
        # Keep distinct, underrepresented chromatic accents out of the broad
        # brown/grey surface cluster. These are Lab hue families, not semantic
        # face detection. Small pink, blue or green details get a fair colour
        # budget without requiring a separate vector-preparation step.
        accents = ((lab[:, 1] > 20) & (lab[:, 2] < 20), lab[:, 2] < -18, lab[:, 1] < -18)
        for accent in accents:
            remaining = groups[-1]
            selected = accent[remaining]
            fraction = weights[remaining[selected]].sum()/len(pixels)
            if .003 <= fraction <= .08 and (~selected).any() and len(groups) < count-2:
                groups[-1:] = [remaining[selected], remaining[~selected]]
    while len(groups) < count:
        _check(cancel)
        scores = []
        for group in groups:
            center = np.average(lab[group], axis=0, weights=weights[group])
            # Sublinear area weighting keeps a small but distinct accent (for
            # example a pink tongue) ahead of another broad fur shade.
            scores.append(float(np.average(((lab[group]-center)**2).sum(axis=1), weights=weights[group])
                                *np.sqrt(weights[group].sum()))
                          if group is not protected and len(group) > 1 else -1)
        split = None
        while max(scores, default=-1) > .01:
            index = int(np.argmax(scores))
            split = _split_group(groups[index], lab, weights)
            if split is not None:
                break
            scores[index] = -1
        if split is None:
            break
        groups[index:index+1] = split
    palette = np.uint8(np.clip(np.rint([np.average(rgb[group], axis=0, weights=weights[group])
                                       for group in groups]), 0, 255))
    # The same hierarchy is used at every colour count. Assign a histogram bin
    # to its group, rather than moving every pixel to an unrelated new palette.
    bin_labels = np.empty(len(used), dtype=np.int16)
    for index, group in enumerate(groups):
        bin_labels[group] = index
    protected_index = next((i for i, group in enumerate(groups) if group is protected), None)
    return palette, bin_labels[inverse], protected_index


def merge_small_regions(labels, palette, minimum, cancel=None, protected=None):
    """Reassign tiny islands to neighbours, never punch transparent holes."""
    lab = lab_colors(palette)
    merged = 0
    height, width = labels.shape
    for index in range(len(palette)):
        _check(cancel)
        count, components, stats, _ = cv2.connectedComponentsWithStats(np.uint8(labels == index), connectivity=4)
        # Keep small high-contrast dark accents, but remove single-pixel noise.
        threshold = min(minimum, max(3, (labels >= 0).sum()*.00002)) if index == protected else minimum
        small = np.flatnonzero(stats[1:, cv2.CC_STAT_AREA] < threshold)+1
        for number, component in enumerate(small):
            if number % 64 == 0:
                _check(cancel)
            x, y, w, h, _ = stats[component]
            x0, y0, x1, y1 = max(0, x-1), max(0, y-1), min(width, x+w+1), min(height, y+h+1)
            local = labels[y0:y1, x0:x1]
            mask = (components[y0:y1, x0:x1] == component) & (local == index)
            if not mask.any():
                continue
            ring = (cv2.dilate(mask.astype(np.uint8), np.ones((3, 3), np.uint8)) > 0) & ~mask
            adjacent = local[ring & (local >= 0) & (local != index)]
            if not len(adjacent):
                continue
            values, lengths = np.unique(adjacent, return_counts=True)
            difference = np.linalg.norm(lab[values]-lab[index], axis=1)
            target = values[np.argmin(difference/(1+np.sqrt(lengths)))]
            local[mask] = target
            merged += 1
    return merged


def segment_colors(array: np.ndarray, count: int, cancel: Event | None = None):
    opaque = array[:, :, 3] >= 128
    rgb = np.ascontiguousarray(array[:, :, :3])
    pixels = rgb[opaque]
    unique, inverse = np.unique(pixels, axis=0, return_inverse=True)
    labels = np.full(opaque.shape, -1, dtype=np.int16)
    if len(unique) <= count:
        labels[opaque] = inverse
        return labels, unique, {"flat": True, "merged": 0, "error": 0.0}
    _check(cancel)
    # Smooth texture within surfaces, keeping strong colour edges. Restrict to
    # the alpha interior so invisible RGB cannot create a dark halo.
    filtered = cv2.bilateralFilter(rgb, 9, 36, 5)
    interior = cv2.erode(opaque.astype(np.uint8), np.ones((5, 5), np.uint8)) > 0
    filtered[~interior] = rgb[~interior]
    palette, assignments, protected = build_palette(filtered[opaque], count, cancel)
    labels[opaque] = assignments
    for _ in range(2):
        _check(cancel)
        chosen = labels.copy()
        best = np.zeros(labels.shape, dtype=np.uint8)
        for index in range(len(palette)):
            votes = cv2.boxFilter(np.uint8(labels == index), -1, (3, 3), normalize=False,
                                  borderType=cv2.BORDER_CONSTANT)
            replace = (votes >= 5) & (votes > best) & opaque
            # A majority must not erase a one-pixel black outline. Such a line
            # belongs in the stitchability warning, not in the background.
            if protected is not None and index != protected:
                replace &= labels != protected
            chosen[replace], best[replace] = index, votes[replace]
        labels = chosen
    # Pixel-scale cleanup, independent of stitch size. Physical area filtering
    # remains explicit in Settings. Islands are merged, not erased.
    minimum = max(3, min(90, opaque.sum() * .000075))
    merged = merge_small_regions(labels, palette, minimum, cancel, protected)
    error = float(np.abs(pixels.astype(float)-palette[labels[opaque]].astype(float)).mean())
    return labels, palette, {"flat": False, "merged": merged, "error": error}
