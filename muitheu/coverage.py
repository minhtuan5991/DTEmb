"""A single pixel-edge network shared by all colour regions."""
from __future__ import annotations

from threading import Event

import numpy as np
from shapely import coverage_is_valid, linestrings
from shapely.ops import polygonize, unary_union

from .models import Cancelled, DigitizeError


def simplify_shared_edges(polygons, tolerance, protected=()):
    """RDP simplification of shared arcs, with colour junctions held fixed.

    Each arc is simplified once for both adjacent regions. Re-polygonizing the
    one network avoids the overlapping or open seams of independent contours.
    Callers validate displacement, area and topology before accepting the set.
    """
    from collections import defaultdict
    from shapely import get_rings, STRtree
    from shapely.geometry import LineString, Polygon
    owners = defaultdict(list)
    for index, polygon in enumerate(polygons):
        for ring in get_rings(polygon):
            coords = list(ring.coords)
            for a, b in zip(coords, coords[1:]):
                if a != b: owners[tuple(sorted((a,b)))].append(index)
    groups = defaultdict(list); degree = defaultdict(set)
    for (a,b), indices in owners.items():
        groups[tuple(sorted(set(indices)))].append((a,b))
        degree[a].add(b); degree[b].add(a)
    junctions = {point for point, neighbors in degree.items() if len(neighbors) != 2}
    arcs = []
    protected = set(protected)
    for indices, edges in groups.items():
        if protected.intersection(indices):
            arcs.extend(LineString(edge) for edge in edges)
            continue
        neighbors = defaultdict(set)
        for a,b in edges: neighbors[a].add(b); neighbors[b].add(a)
        pending = {tuple(sorted(edge)) for edge in edges}
        def walk(a,b):
            coords = [a,b]; pending.discard(tuple(sorted((a,b))))
            while b not in junctions and len(neighbors[b]) == 2:
                c = next(iter(neighbors[b]-{a}))
                key = tuple(sorted((b,c)))
                if key not in pending: break
                pending.remove(key); coords.append(c); a,b = b,c
            if coords[0] == coords[-1] and len(coords) >= 4:
                arcs.append(Polygon(coords).simplify(tolerance,preserve_topology=True).exterior)
            else:
                arcs.append(LineString(coords).simplify(tolerance,preserve_topology=True))
        for a in neighbors:
            if a in junctions or len(neighbors[a]) != 2:
                for b in neighbors[a]:
                    if tuple(sorted((a,b))) in pending: walk(a,b)
        while pending: walk(*next(iter(pending)))
    tree = STRtree(polygons)
    parts = [[] for _ in polygons]
    for face in polygonize(unary_union(arcs)):
        point = face.representative_point()
        candidates = tree.query(point, predicate="within")
        if len(candidates) == 1:
            parts[int(candidates[0])].append(face)
        else:
            # A tiny face may have moved across its old edge. Require majority
            # ownership; transparent holes must stay unassigned.
            candidates = tree.query(face)
            overlap = [(face.intersection(polygons[int(i)]).area,int(i)) for i in candidates]
            if overlap:
                area, index = max(overlap)
                if area > face.area*.5: parts[index].append(face)
    return [unary_union(group) for group in parts]


def boundary_deviation(a, b):
    """Discrete Hausdorff distance using a segment tree, not quadratic scans."""
    from shapely import get_coordinates, get_rings, STRtree, points
    def one_way(source, target):
        segments = np.concatenate([np.stack([coords[:-1],coords[1:]],axis=1)
                                   for ring in get_rings(target)
                                   if len(coords:=get_coordinates(ring)) > 1])
        tree = STRtree(linestrings(segments))
        _, distances = tree.query_nearest(points(get_coordinates(source)),
                                          return_distance=True,all_matches=False)
        return float(np.max(distances))
    return max(one_way(a,b),one_way(b,a))


def coverage_polygons(labels: np.ndarray, cancel: Event | None = None):
    def check():
        if cancel is not None and cancel.is_set():
            raise Cancelled()

    height, width = labels.shape
    padded = np.pad(labels, 1, constant_values=-1)
    horizontal = padded[:-1, 1:-1] != padded[1:, 1:-1]
    vertical = (padded[1:-1, :-1] != padded[1:-1, 1:]).T
    segments = []
    for is_horizontal, boundaries in ((True, horizontal), (False, vertical)):
        for line, row in enumerate(boundaries):
            if line % 64 == 0:
                check()
            edges = np.flatnonzero(np.diff(np.r_[False, row, False].astype(np.int8))).reshape(-1, 2)
            for start, end in edges:
                segments.append(((int(start), line), (int(end), line)) if is_horizontal
                                else ((line, int(start)), (line, int(end))))
            if len(segments) > 250_000:
                raise DigitizeError("Ảnh còn quá nhiều đường biên. Hãy giảm số màu hoặc dùng bước mảng màu tùy chọn.")
    check()
    network = unary_union(linestrings(np.asarray(segments, dtype=float)))
    polygons, indices = [], []
    for number, polygon in enumerate(polygonize(network)):
        if number % 128 == 0:
            check()
        point = polygon.representative_point()
        index = int(labels[min(height-1, max(0, int(point.y))), min(width-1, max(0, int(point.x)))])
        if index >= 0:
            polygons.append(polygon)
            indices.append(index)
    if not polygons or len(polygons) > 5000:
        raise DigitizeError("Ảnh có hơn 5.000 vùng rời. Hãy giảm số màu hoặc gộp mảng màu trước.")
    if not coverage_is_valid(polygons):
        raise DigitizeError("Không dựng được các mảng màu có biên chung hợp lệ.")
    return polygons, indices
