#!/usr/bin/env python3
"""Mathematical watch dial displacement map generator (CLI + Tkinter GUI).

Dependencies: numpy, Pillow; Tkinter is part of most desktop Python distributions.
Height is stored as pixel brightness, never as simulated lighting.
"""
import argparse
import json
import math
from pathlib import Path

import numpy as np
from PIL import Image, ImageTk
from exclusion_zones import apply_zones, validate_zones

__version__ = '1.5.0'

PATTERNS = {
    'hobnail': 'Clous de Paris / Hobnail',
    'barleycorn': 'Barleycorn (stylized guilloché)',
    'sunburst': 'Sunburst (radial grooves)',
    'basketweave': 'Basket Weave',
    'tapisserie': 'Tapisserie (square relief)',
    'fishscales': 'Fish Scales',
    'flinque': 'Flinqué (radiating waves)',
    'wave': 'Wave (parallel sinusoidal ridges)',
    'horizontalribbing': 'Horizontal Ribbing (square edges)',
    'annularwave': 'Annular Wave (concentric ripples)',
    'graindorge': 'Grain d’Orge (interlaced grains)',
    'flamme': 'Flamme (radial flames)',
    'panier': 'Panier (curved woven ribbons)',
    'escargot': 'Escargot (spiral grooves)',
    'moire': 'Moiré (interference waves)',
    'chevron': 'Chevron / Herringbone',
    'rosette': 'Rosette (radial petals)',
    'spirograph': 'Spirograph',
    'sectorrings': 'Sector Rings (segmented annuli)',
    'radialchecker': 'Radial Checkerboard',
    'turbine': 'Turbine (concentric curved vanes)',
    'honeycomb': 'Honeycomb (hexagonal cells)',
    'perlage': 'Perlage (circular graining)',
    'diamondlattice': 'Diamond Lattice',
    'isometriccubes': 'Isometric Cubes',
    'fanscallop': 'Fan / Scallop',
    'asanoha': 'Asanoha (hemp leaf geometry)',
    'brick': 'Brick / Running Bond / Herringbone',
    'dimples': 'Dimples (golf ball texture)',
    'ingenieur': 'Ribs & Posts',
    'interlockingy': 'Interlocking Y Blocks',

}

ENUM_FIELDS = {
    'spirograph_style': ('v_cut', 'rounded'),
    'asanoha_style': ('faceted', 'rounded', 'engraved'),
    'fishscales_style': ('rounded', 'faceted', 'engraved'),
    'brick_style': ('faceted', 'engraved', 'rounded'),
    'brick_layout': ('running_bond', 'herringbone'),
}

# Repeating Cartesian patterns provide visible rows that can wrap around a dome.
DOME_PATTERNS = frozenset({
    'hobnail', 'barleycorn', 'basketweave', 'tapisserie', 'fishscales',
    'wave', 'horizontalribbing', 'graindorge', 'panier', 'moire', 'chevron',
    'honeycomb', 'perlage', 'diamondlattice', 'isometriccubes', 'fanscallop',
    'asanoha', 'brick', 'dimples', 'ingenieur', 'interlockingy',
})


def _hex_cell_coordinates(u, v):
    """Closest pointy-hex centers on a triangular lattice (pitch = X spacing).

    Returns physical-size-independent local coordinates in units of pitch.
    The mesh is regular, with cell circumradius = pitch / sqrt(3).
    """
    xx, yy = np.broadcast_arrays(u, v)
    best = np.full(xx.shape, np.inf, dtype=np.float32)
    local_x = np.zeros(xx.shape, dtype=np.float32)
    local_y = np.zeros(xx.shape, dtype=np.float32)
    row0 = np.floor(yy / (np.sqrt(3) / 2) + .5).astype(np.int32)
    for dr in (-1, 0, 1):
        row = row0 + dr
        shift = .5 * np.mod(row, 2)
        col0 = np.floor(xx - shift + .5)
        for dc in (-1, 0, 1):
            cx = col0 + dc + shift
            cy = row * (np.sqrt(3) / 2)
            dx, dy = xx - cx, yy - cy
            dist2 = dx * dx + dy * dy
            mask = dist2 < best
            best = np.where(mask, dist2, best)
            local_x = np.where(mask, dx, local_x)
            local_y = np.where(mask, dy, local_y)
    return local_x, local_y


def _segment_distance(px, py, ax, ay, bx, by):
    dx, dy = bx - ax, by - ay
    t = np.clip(((px - ax) * dx + (py - ay) * dy) / (dx * dx + dy * dy), 0, 1)
    return np.hypot(px - (ax + t * dx), py - (ay + t * dy))


def _dome_coordinates(u, v, dial_radius, strength):
    """Inverse spherical projection; coordinates and radius share units.

    Arc distance on a sphere becomes projected radius on the dial. Continue
    tangentially outside the dial circle so square exports remain continuous.
    """
    if strength == 0:
        return u, v
    radius = np.hypot(u, v) / dial_radius
    curvature = .95 * strength
    arc = np.arcsin(np.minimum(radius, 1) * curvature) / curvature
    arc += np.maximum(radius - 1, 0) / np.sqrt(1 - curvature**2)
    scale = np.divide(arc, radius, out=np.ones_like(radius), where=radius > 0)
    return u * scale, v * scale


def _dimple_height(u, v, pitch_mm, diameter_mm):
    """Round recessed bowls on staggered rows; flat land between dimples.

    A shallow spherical-cap profile is normalized from 0 at the bowl center
    to 1 at its rim. The target depth sets the vertical relief span separately.
    """
    xx, yy = _hex_cell_coordinates(u, v)
    radius = diameter_mm / (2 * pitch_mm)
    radial = np.clip(np.hypot(xx, yy) / radius, 0, 1)
    return (1 - np.sqrt(1 - .64 * radial**2)) / .4


def _ingenieur_height(u, v, pitch_mm, count, gap_mm, feature_width_mm):
    """Checkerboard of horizontal ribs and count-by-count circular posts.

    Pitch is one square's width. Both motifs share flat tops and short bevels;
    their heights describe physical relief, without baked-in illumination.
    """
    fu, fv = np.mod(u, 1.), np.mod(v, 1.)
    margin = gap_mm / (2 * pitch_mm)
    spacing = (1 - 2 * margin) / count
    # Each subcell has a feature centered halfway through it.
    dx = np.mod(fu - margin, spacing) - spacing / 2
    dy = np.mod(fv - margin, spacing) - spacing / 2
    radius = feature_width_mm / (2 * pitch_mm)
    edge = np.minimum(np.minimum(fu, 1 - fu), np.minimum(fv, 1 - fv)) - margin
    ribs = np.minimum(radius - np.abs(dy), edge)
    posts = np.minimum(radius - np.hypot(dx, dy), edge)
    rib_square = (np.floor(u).astype(np.int32) + np.floor(v).astype(np.int32)) % 2 == 0
    return np.clip(np.where(rib_square, ribs, posts) / (radius * .3), 0, 1)


def _hex_vertices():
    radius = 1 / math.sqrt(3)
    angles = np.pi / 2 + np.arange(6) * np.pi / 3
    return np.stack((radius * np.cos(angles), radius * np.sin(angles)), axis=1)


def _asanoha_height(u, v, pitch_mm, line_width_mm, style='faceted'):
    """Asanoha relief styles.

    engraved: flat surface with recessed hemp-leaf grooves.
    faceted: sculpted wedge-like facets between grooves.
    rounded: softer domed relief between grooves.
    """
    xx, yy = _hex_cell_coordinates(u, v)
    vertices = _hex_vertices()
    radius = 1 / math.sqrt(3)

    distance = np.full(xx.shape, np.inf, dtype=np.float32)
    for i in range(6):
        a = vertices[i]
        b = vertices[(i + 1) % 6]
        segments = ((0, 0, a[0], a[1]),
                    (a[0] * 0.38, a[1] * 0.38, b[0] * 0.78, b[1] * 0.78),
                    (a[0] * 0.78, a[1] * 0.78, b[0] * 0.38, b[1] * 0.38),
                    (a[0], a[1], b[0], b[1]))
        for x1, y1, x2, y2 in segments:
            distance = np.minimum(distance, _segment_distance(xx, yy, x1, y1, x2, y2))

    half_width = line_width_mm / (2 * pitch_mm)
    groove_mask = np.clip((distance - half_width * 0.45) / max(half_width * 0.95, 1e-6), 0, 1)

    if style == 'engraved':
        return groove_mask

    theta = np.mod(np.arctan2(yy, xx) - np.pi / 2, 2 * np.pi)
    wedge_angle = np.pi / 3
    local_ang = np.abs(np.mod(theta + wedge_angle / 2, wedge_angle) - wedge_angle / 2) / (wedge_angle / 2)
    r = np.sqrt(xx * xx + yy * yy)
    rnorm = np.clip(r / radius, 0, 1)

    g1 = 1 - 2 * np.abs(np.mod(xx + 0.5, 1.0) - 0.5)
    g2 = 1 - 2 * np.abs(np.mod(0.5 * xx + 0.8660254 * yy + 0.5, 1.0) - 0.5)
    g3 = 1 - 2 * np.abs(np.mod(-0.5 * xx + 0.8660254 * yy + 0.5, 1.0) - 0.5)
    support = np.clip((g1 + g2 + g3) / 3.0, 0, 1)

    if style == 'faceted':
        radial_peak = np.clip(1 - np.abs(rnorm - 0.64) / 0.34, 0, 1)
        wedge_profile = np.clip(1 - local_ang**1.15, 0, 1)
        petal = wedge_profile * radial_peak
        relief = np.clip(0.18 + 0.62 * support + 0.42 * petal, 0, 1)
    elif style == 'rounded':
        petal = np.exp(-((rnorm - 0.62) / 0.23) ** 2) * np.clip(np.cos(local_ang * np.pi / 2), 0, 1) ** 1.8
        support_round = np.sqrt(np.clip(support, 0, 1))
        relief = np.clip(0.10 + 0.52 * support_round + 0.55 * petal, 0, 1)
    else:
        raise ValueError("Asanoha style must be one of: faceted, rounded, engraved")

    h = np.clip(groove_mask * relief, 0, 1)
    peak = np.max(h)
    if peak > 1e-6:
        h = h / peak
    return h


def _cube_height(u, v, pitch_mm, cube_gap_mm, cube_step_fraction):
    """Rhombille tiling: three flat rhombi per hexagon, at real Z terraces."""
    xx, yy = _hex_cell_coordinates(u, v)
    vertices = _hex_vertices()
    # Each face occupies a 120-degree sector; its edges run from the
    # cell center to alternating vertices. These are 3 true rhombi.
    theta = np.mod(np.arctan2(yy, xx) - np.pi / 2, 2 * np.pi)
    sector = np.floor(theta / (2 * np.pi / 3)).astype(np.int32) % 3
    heights = np.array([1.0, 1.0 - cube_step_fraction, 1.0 - 2 * cube_step_fraction], dtype=np.float32)
    face = heights[sector]
    distance = np.full(xx.shape, np.inf, dtype=np.float32)
    for i in (0, 2, 4):
        vx, vy = vertices[i]
        distance = np.minimum(distance, _segment_distance(xx, yy, 0, 0, vx, vy))
    for i in range(6):
        a, b = vertices[i], vertices[(i + 1) % 6]
        distance = np.minimum(distance, _segment_distance(xx, yy, a[0], a[1], b[0], b[1]))
    half_gap = cube_gap_mm / (2 * pitch_mm)
    groove_transition = np.clip((distance - half_gap * .6) / max(half_gap * .8, 1e-6), 0, 1)
    return face * groove_transition



def _interlocking_y_height(u, v, pitch_mm, gap_mm, step_fraction):
    """Staggered concave Y blocks, each with three real height terraces.

    Pitch is the horizontal center spacing. Three chevron-shaped faces meet
    along the Y's arms; small triangular voids separate neighboring blocks.
    Pixel brightness encodes physical relief, without simulated illumination.
    """
    unit_y = 1 / (4 * np.sqrt(3))
    vertices = np.array([
        [-3/8, -1.5*unit_y], [-2/8, -2*unit_y], [0, -unit_y],
        [2/8, -2*unit_y], [3/8, -1.5*unit_y], [3/8, -.5*unit_y],
        [1/8, .5*unit_y], [1/8, 2.5*unit_y], [0, 3*unit_y],
        [-1/8, 2.5*unit_y], [-1/8, .5*unit_y], [-3/8, -.5*unit_y],
    ])
    u, v = np.broadcast_arrays(u, v)
    height = np.zeros(u.shape, dtype=np.float32)
    row_pitch = 2 * unit_y
    row0 = np.floor(v / row_pitch)
    levels = np.array([1 - 2*step_fraction, 1, 1 - step_fraction], dtype=np.float32)
    half_gap = gap_mm / (2 * pitch_mm)
    for dr in (-1, 0, 1):
        row = row0 + dr
        xx = np.mod(u - .5*np.mod(row, 2) + .5, 1) - .5
        yy = v - row*row_pitch
        inside = np.zeros(u.shape, dtype=bool)
        distance = np.full(u.shape, np.inf, dtype=np.float32)
        for i, a in enumerate(vertices):
            b = vertices[(i + 1) % len(vertices)]
            inside ^= ((a[1] > yy) != (b[1] > yy)) & (
                xx < a[0] + (b[0] - a[0]) * (yy - a[1]) / (b[1] - a[1]))
            distance = np.minimum(distance, _segment_distance(xx, yy, *a, *b))
        # Internal seams follow the three arms, dividing three bent panels.
        for i in (0, 4, 8):
            distance = np.minimum(distance, _segment_distance(xx, yy, 0, 0, *vertices[i]))
        sector = (np.floor(np.mod(np.arctan2(yy, xx) - np.pi/2, 2*np.pi)
                           / (2*np.pi/3)).astype(np.int32) % 3)
        edge = np.clip((distance - half_gap) / max(half_gap, 1e-7), 0, 1)
        height = np.maximum(height, np.where(inside, levels[sector] * edge, 0))
    return height


def _woven_height(u, v, base):
    """Alternating ribbon bodies with smooth, shared boundary heights."""
    fu, fv = np.mod(u, 1.), np.mod(v, 1.)
    def end_taper(t):
        t = np.clip(np.minimum(t, 1-t)/.15, 0, 1)
        return t*t*(3-2*t)
    vertical = np.sin(np.pi*fu)**4 * end_taper(fv)
    horizontal = end_taper(fu) * np.sin(np.pi*fv)**4
    over = (np.floor(u).astype(np.int32)+np.floor(v).astype(np.int32)) % 2 == 0
    return base + (1-base)*np.where(over, vertical, horizontal)


def _scallop_coordinates(u, v):
    """Cells bounded by consecutive staggered arcs, with no horizontal row reset."""
    row = np.floor(v).astype(np.int32)
    def local_x(r):
        return np.mod(u + .5 * (r % 2), 1.) - .5
    x = local_x(row)
    arc = lambda xx: 1 - np.sqrt(.95**2 - xx**2)
    row = row - ((v - row) < arc(x))
    x = local_x(row)
    lower = row + arc(x)
    upper = row + 1 + arc(local_x(row + 1))
    t = np.clip((v - lower) / (upper - lower), 0, 1)
    # Vertical arc distance converted to approximate normal distance.
    slope = x / np.sqrt(.95**2 - x*x)
    next_x = local_x(row + 1)
    next_slope = next_x / np.sqrt(.95**2 - next_x*next_x)
    distance = np.minimum((v-lower)/np.sqrt(1+slope*slope),
                          (upper-v)/np.sqrt(1+next_slope*next_slope))
    return x, t, distance


def _fishscales_height(u, v, style='rounded', softness=0.0):
    """Continuous staggered arc cells; all styles meet at recessed boundaries."""
    x, t, distance = _scallop_coordinates(u, v)
    width = .018 + .08 * softness
    groove = np.clip((distance - width*.55) / (width*.95), 0, 1)
    side = np.clip(1 - 2*np.abs(x), 0, 1)
    if style == 'engraved':
        return groove
    if style == 'faceted':
        body = np.minimum(side, 1 - np.abs(2*t-1))
    elif style == 'rounded':
        body = np.sin(np.pi*t) * np.cos(np.pi*x)**2
    else:
        raise ValueError('Invalid fish scales style')
    return groove * (.18 + .82 * body)


def _perlage_height(u, v, pitch_mm, ring_pitch_mm, overlap):
    """Overlapping circular graining strokes with feathered rims.

    Each later stroke replaces the preceding shallow ring texture locally.
    Cosine feathering avoids hard depth jumps at circular stroke boundaries.
    """
    radius = .5 / (1-overlap)
    row0 = np.floor(v).astype(np.int32)
    h = np.ones(np.broadcast_shapes(u.shape, v.shape), dtype=np.float32)
    for dr in (-2, -1, 0, 1, 2):
        row = row0 + dr
        col0 = np.floor(u - .5*(row % 2)).astype(np.int32)
        for dc in (-2, -1, 0, 1, 2):
            cx = col0 + dc + .5*(row % 2)
            r = np.hypot(u-cx, v-row)
            blend = np.clip((radius-r)/(radius*.18), 0, 1)
            blend = .5 - .5*np.cos(np.pi*blend)
            rings = .5 + .5*np.cos(2*np.pi*r*pitch_mm/ring_pitch_mm)
            stroke = .78 + .18*rings  # shallow circular graining, not deep bowls
            h = h*(1-blend) + stroke*blend
    return h


def _brick_height(u_mm, v_mm, width_mm, height_mm, joint_mm, bevel_mm, stagger, style,
                  layout='running_bond'):
    """Repeatable rectangular displacement geometry, no illumination.

    u_mm/v_mm are physically rotated coordinates. 50% offset means successive
    rows alternate by half a brick. Joint thickness is shared between bricks.
    """
    if layout == 'herringbone':
        # Each lattice cell contains one horizontal and one vertical brick.
        # Translations (length, length) and (-thickness, thickness) tile the
        # plane exactly, including noninteger length/thickness ratios.
        if width_mm < height_mm:
            u_mm, v_mm = v_mm, u_mm
            width_mm, height_mm = height_mm, width_mm
        diagonal = u_mm + v_mm
        course = np.floor(diagonal / (2 * width_mm))
        across = np.mod(v_mm - course * width_mm, height_mm)
        along = diagonal - 2 * course * width_mm - across
        horizontal = (along >= 0) & (along < width_mm)
        course_v = np.floor((diagonal - width_mm) / (2 * width_mm))
        across_v = np.mod(u_mm - (course_v + 1) * width_mm, height_mm)
        along_v = diagonal - (2 * course_v + 1) * width_mm - across_v
        local_x = np.where(horizontal, along, along_v)
        local_y = np.where(horizontal, across, across_v)
    elif layout == 'running_bond':
        row = np.floor(v_mm / height_mm).astype(np.int64)
        # Alternating stagger; a full cycle every two courses.
        shift = (row % 2) * stagger * width_mm
        local_x = np.mod(u_mm - shift, width_mm)
        local_y = np.mod(v_mm, height_mm)
    else:
        raise ValueError('Unknown brick layout')
    edge_x = np.minimum(local_x, width_mm - local_x)
    edge_y = np.minimum(local_y, height_mm - local_y)
    # Distance from closest edge, in real physical millimeters.
    edge = np.minimum(edge_x, edge_y)
    d = edge - joint_mm / 2
    if style == 'engraved':
        return (d >= 0).astype(np.float32)
    if style == 'faceted':
        if bevel_mm == 0:
            return (d >= 0).astype(np.float32)
        return np.clip(d / bevel_mm, 0, 1).astype(np.float32)
    if style == 'rounded':
        # Smoothly curved pillowed interior: no flat plateau except at the apex.
        rx = np.clip((edge_x - joint_mm / 2) / ((width_mm - joint_mm) / 2), 0, 1)
        ry = np.clip((edge_y - joint_mm / 2) / ((height_mm - joint_mm) / 2), 0, 1)
        return np.clip(np.sin(np.pi * rx / 2) * np.sin(np.pi * ry / 2), 0, 1).astype(np.float32)
    raise ValueError('Unknown brick style')


def _spirograph_points(fixed, rolling, offset, diameter_mm, tolerance_mm, rotation=0):
    """Closed hypotrochoid, sampled to a bounded chord error in millimeters."""
    a = fixed - rolling
    d = rolling * offset
    scale = diameter_mm / (2 * (a + d))
    frequency = a / rolling
    # |p''(t)| bounds interpolation error by M * dt**2 / 8.
    curvature_bound = scale * (a + d * frequency**2)
    step = min(.1, math.sqrt(8 * tolerance_mm / curvature_bound))
    period = 2 * math.pi * rolling / math.gcd(fixed, rolling)
    t = np.linspace(0, period, max(32, math.ceil(period / step)) + 1)
    x = scale * (a * np.cos(t) + d * np.cos(frequency * t))
    y = scale * (a * np.sin(t) - d * np.sin(frequency * t))
    angle = math.radians(rotation)
    points = np.column_stack((x * math.cos(angle) - y * math.sin(angle),
                              x * math.sin(angle) + y * math.cos(angle)))
    points[-1] = points[0]  # Exact closure, including the last groove segment.
    return points


def _spirograph_height(coord, fixed, rolling, offset, diameter_mm, width_mm, rotation,
                       style='v_cut'):
    """V-shaped or rounded recessed groove; crossings retain the same depth as single lines.

    Only pixels within each segment's bounding box need distance calculations.
    This avoids allocating a pixel-by-curve distance matrix at export resolution.
    """
    pixel_mm = float(coord[1] - coord[0])
    half_width = width_mm / 2
    points = _spirograph_points(fixed, rolling, offset, diameter_mm,
                                min(pixel_mm / 8, width_mm / 32), rotation)
    distance = np.full((len(coord), len(coord)), half_width, dtype=np.float32)
    for (ax, ay), (bx, by) in zip(points[:-1], points[1:]):
        left, right = np.searchsorted(coord, [min(ax, bx) - half_width,
                                             max(ax, bx) + half_width], side='left')
        bottom, top = np.searchsorted(coord, [min(ay, by) - half_width,
                                             max(ay, by) + half_width], side='left')
        if left == right or bottom == top:
            continue
        if ax == bx and ay == by:
            # A collapsed straight-line curve can retrace a turning point.
            local = np.hypot(coord[None, left:right] - ax, coord[bottom:top, None] - ay)
        else:
            local = _segment_distance(coord[None, left:right], coord[bottom:top, None],
                                      ax, ay, bx, by)
        view = distance[bottom:top, left:right]
        np.minimum(view, local, out=view)
    normalized = np.clip(distance / half_width, 0, 1)
    if style == 'v_cut':
        return normalized
    return 1 - np.sqrt(np.maximum(0, 1 - normalized**2))


def _radial_checker_height(radius, theta, outer_radius, inner_radius, rings,
                           sectors, growth, phase, bevel_width=0):
    """Alternating annular sectors with geometrically increasing row widths."""
    weights = growth ** np.arange(rings, dtype=np.float64)
    edges = inner_radius + (outer_radius - inner_radius) * np.r_[0, np.cumsum(weights)] / weights.sum()
    row = np.searchsorted(edges, radius, side='right') - 1
    cycle = np.mod(theta / (2 * np.pi) * sectors + phase, sectors)
    column = np.floor(cycle).astype(np.int32)
    raised = (radius >= inner_radius) & (radius < outer_radius) & ((row + column) % 2 == 0)
    if bevel_width == 0:
        return raised.astype(np.float32)
    # Physical distances to circular row edges and straight sector edges.
    safe_row = np.clip(row, 0, rings - 1)
    radial_distance = np.minimum(radius - edges[safe_row], edges[safe_row + 1] - radius)
    fraction = cycle - column
    angular_distance = radius * np.sin(np.minimum(fraction, 1 - fraction) * (2 * np.pi / sectors))
    edge_distance = np.minimum(radial_distance, angular_distance)
    return np.where(raised, np.clip(edge_distance / bevel_width, 0, 1), 0)


def _turbine_height(radius, theta, outer_radius, inner_radius, rings, segments,
                    twist, line_width, bevel_width, phase):
    """Concentric ribs joined by alternating bowed vanes; outer bands double the count.

    Distances are in mm, with flat rib tops and optional bevels. The angular
    distance accounts for the local vane slope so curved ribs keep their width.
    """
    edges = np.linspace(inner_radius, outer_radius, rings + 1)
    row = np.clip(np.searchsorted(edges, radius, side='right') - 1, 0, rings - 1)
    span = (outer_radius - inner_radius) / rings
    t = np.clip((radius - edges[row]) / span, 0, 1)
    count = segments * 2.0 ** row
    band_twist = np.where(row % 2 == 0, twist, -twist)
    bend = band_twist * np.sin(np.pi * t)
    cycle = theta / (2 * np.pi) * count - bend + phase
    angular_distance = np.abs(np.mod(cycle + .5, 1) - .5) * (2 * np.pi / count)
    slope = (2 * np.pi / count) * band_twist * np.pi * np.cos(np.pi * t) / span
    vane_distance = radius * angular_distance / np.sqrt(1 + (radius * slope)**2)
    ring_distance = np.minimum(np.abs(radius - edges[row]), np.abs(radius - edges[row + 1]))
    # Keep the inner/outer outlines inside the design's annulus.
    distance = np.minimum(vane_distance, ring_distance)
    inset = np.minimum(radius - inner_radius, outer_radius - radius)
    signed = np.minimum(line_width / 2 - distance, inset)
    if bevel_width == 0:
        return (signed >= 0).astype(np.float32)
    return np.clip(signed / bevel_width, 0, 1)


PATTERN_PITCH_DEFAULTS = {'hobnail': 1.0, 'ingenieur': 2.0, 'interlockingy': 2.0}


def default_pitch(pattern):
    return PATTERN_PITCH_DEFAULTS.get(pattern, .75)


def render(pattern='hobnail', size_mm=28.5, pixels=2048, pitch_mm=None,
           depth_mm=0.15, rotation=0.0, phase=0.0, softness=0.0,
           invert=False, circular=False, background=0.0, grooves=96,
           groove_width_mm=0.20, bevel_width_mm=0.08, top_width_mm=0.0, wave_meander_mm=0.0,
           ridge_height_fraction=1.0, grain_aspect=2.0, flame_taper=0.5,
           ribbon_curvature=0.35, rosette_harmonics=0.0, amplitude=0.35,
           secondary_pitch_mm=1.2, angle_deg=60.0, segments=12,
           line_width_mm=0.055, cube_gap_mm=0.04, cube_step_fraction=0.28, asanoha_style='faceted', fishscales_style='rounded', brick_width_mm=1.20, brick_height_mm=0.60,
           brick_joint_mm=0.10, brick_bevel_mm=0.08, brick_row_offset=0.50, brick_style='faceted',
           perlage_ring_pitch_mm=0.1, perlage_overlap=0.5, dimple_diameter_mm=0.65,
           brick_layout='running_bond', ingenieur_count=3, ingenieur_gap_mm=0.06,
           ingenieur_feature_width_mm=0.10, exclusion_zones=None,
           spirograph_fixed_teeth=30, spirograph_rolling_teeth=11,
           spirograph_pen_offset=1.55, spirograph_diameter_mm=26.0, spirograph_style='v_cut',
           dimple_dome=0.0, dome=0.0, y_block_gap_mm=0.04, y_block_step_fraction=0.22,
           radial_inner_radius_mm=2.8, checker_rings=8, checker_sectors=48,
           checker_growth=1.25, turbine_rings=3, turbine_twist=0.65,
           turbine_line_width_mm=0.45):
    """Return uint16 height map and metadata. White = high, black = low.

    depth_mm is intended Z-range metadata, not a promise of laser engraving depth.
    """
    if pattern not in PATTERNS:
        raise ValueError('Unknown pattern: ' + pattern)
    # Retain the original dimple API/CLI setting for saved designs and scripts.
    if pattern == 'dimples' and dimple_dome != 0:
        if not 0 <= dimple_dome <= 1:
            raise ValueError('Dimple 3D dome effect must be between 0 and 1')
        if dome != 0 and dome != dimple_dome:
            raise ValueError('Use matching values for dome and the legacy dimple_dome option')
        dome = dimple_dome
    if not 0 <= dome <= 1:
        raise ValueError('3D dome effect must be between 0 and 1')
    if dome and pattern not in DOME_PATTERNS:
        raise ValueError('3D dome effect is unavailable for pattern: ' + pattern)
    exclusion_zones = validate_zones(exclusion_zones)
    if pitch_mm is None:
        pitch_mm = default_pitch(pattern)
    if not 128 <= pixels <= 8192:
        raise ValueError('pixels must be between 128 and 8192')
    if size_mm <= 0 or pitch_mm <= 0 or depth_mm <= 0:
        raise ValueError('size, pitch and depth must be positive')
    if not 0 <= softness <= 1:
        raise ValueError('softness must be between 0 and 1')
    if secondary_pitch_mm <= 0 or not 0 <= amplitude <= 2 or segments < 2:
        raise ValueError('secondary pitch must be positive, amplitude 0–2, segments >= 2')
    if grooves < 4:
        raise ValueError('grooves must be >= 4')
    if pattern in ('radialchecker', 'turbine'):
        if not math.isfinite(size_mm) or not 0 < radial_inner_radius_mm < size_mm / 2:
            raise ValueError('Radial inner radius must be positive and smaller than half the area width')
        if not math.isfinite(rotation) or not math.isfinite(phase):
            raise ValueError('Radial rotation and offset must be finite')
        if pattern == 'radialchecker':
            counts = ((checker_rings, 1, 64), (checker_sectors, 4, 512))
        else:
            counts = ((turbine_rings, 1, 6), (segments, 2, 64))
        for value, lower, upper in counts:
            if not math.isfinite(value) or int(value) != value or not lower <= value <= upper:
                raise ValueError(f'Radial counts must be whole numbers from {lower} to {upper}')
        if pattern == 'radialchecker':
            if not math.isfinite(bevel_width_mm) or bevel_width_mm < 0:
                raise ValueError('Checker bevel width must be finite and nonnegative')
            if checker_sectors % 2:
                raise ValueError('Checker sectors must be even for a seamless circular repeat')
            if not 1 <= checker_growth <= 2:
                raise ValueError('Checker ring growth must be between 1 and 2')
        else:
            if not -2 <= turbine_twist <= 2:
                raise ValueError('Turbine twist must be between -2 and 2')
            band_width = (size_mm / 2 - radial_inner_radius_mm) / turbine_rings
            if not 0 < turbine_line_width_mm < band_width:
                raise ValueError('Turbine rib width must be positive and smaller than a radial band')
            if not 0 <= bevel_width_mm <= turbine_line_width_mm / 2:
                raise ValueError('Turbine bevel must fit within half the rib width')
    if pattern == 'spirograph':
        if spirograph_style not in ENUM_FIELDS['spirograph_style']:
            raise ValueError('Spirograph style must be v_cut or rounded')
        for value in (spirograph_fixed_teeth, spirograph_rolling_teeth):
            if not math.isfinite(value) or int(value) != value or not 1 <= value <= 96:
                raise ValueError('Spirograph gear counts must be whole numbers from 1 to 96')
        if not 3 <= spirograph_fixed_teeth or spirograph_rolling_teeth >= spirograph_fixed_teeth:
            raise ValueError('Spirograph fixed gear must be at least 3 and larger than rolling gear')
        if not math.isfinite(spirograph_pen_offset) or not 0 <= spirograph_pen_offset <= 2:
            raise ValueError('Spirograph pen offset must be between 0 and 2')
        if not math.isfinite(spirograph_diameter_mm) or spirograph_diameter_mm <= 0:
            raise ValueError('Spirograph diameter must be positive and finite')
        if not math.isfinite(groove_width_mm) or not 0 < groove_width_mm < spirograph_diameter_mm:
            raise ValueError('Spirograph groove width must be positive and smaller than its diameter')
        if not math.isfinite(rotation):
            raise ValueError('Spirograph rotation must be finite')
    if pattern == 'tapisserie':
        if not 0 <= groove_width_mm < pitch_mm:
            raise ValueError('Tapisserie groove width must be >= 0 and less than pitch')
        if bevel_width_mm < 0 or 2 * bevel_width_mm > pitch_mm - groove_width_mm:
            raise ValueError('Bevel width must be >= 0 and <= half the raised square width')
    if pattern == 'horizontalribbing':
        if not math.isfinite(pitch_mm) or not 0 < groove_width_mm < pitch_mm:
            raise ValueError('Horizontal ribbing groove width must be positive and smaller than pitch')
    if not 0 <= top_width_mm < pitch_mm:
        raise ValueError('top width must be >= 0 and smaller than pitch')
    if wave_meander_mm < 0 or not 0 <= ridge_height_fraction <= 1:
        raise ValueError('wave meander must be nonnegative; ridge height fraction must be 0–1')
    if grain_aspect < 1 or not 0 <= flame_taper <= 1 or not 0 <= ribbon_curvature <= 2 or not 0 <= rosette_harmonics <= 1:
        raise ValueError('grain aspect >= 1; flame taper and rosette harmonics 0–1; ribbon curvature 0–2')
    if pattern == 'asanoha' and (line_width_mm <= 0 or line_width_mm >= pitch_mm / 2):
        raise ValueError("Asanoha line width must be > 0 and < pitch / 2")
    if pattern == 'isometriccubes' and (cube_gap_mm <= 0 or cube_gap_mm >= pitch_mm / 2):
        raise ValueError("Cube gap must be > 0 and < pitch / 2")
    if not 0 < cube_step_fraction < .5:
        raise ValueError("Cube step fraction must be > 0 and < 0.5")
    if asanoha_style not in ENUM_FIELDS['asanoha_style']:
        raise ValueError('Asanoha style must be one of: ' + ', '.join(ENUM_FIELDS['asanoha_style']))
    if fishscales_style not in ENUM_FIELDS['fishscales_style']:
        raise ValueError('Fish scales style must be one of: ' + ', '.join(ENUM_FIELDS['fishscales_style']))
    if pattern == 'brick':
        if brick_width_mm <= 0 or brick_height_mm <= 0:
            raise ValueError('Brick width and height must be positive')
        if not 0 <= brick_row_offset <= 1:
            raise ValueError('Brick row offset must be between 0 and 1')
        if brick_joint_mm < 0 or brick_joint_mm >= min(brick_width_mm, brick_height_mm):
            raise ValueError('Brick joint must be nonnegative and smaller than both brick dimensions')
        if brick_bevel_mm < 0 or 2 * brick_bevel_mm > min(brick_width_mm, brick_height_mm) - brick_joint_mm:
            raise ValueError('Brick bevel must fit within the raised brick dimensions')
        if brick_style not in ENUM_FIELDS['brick_style']:
            raise ValueError('Invalid brick style')
        if brick_layout not in ENUM_FIELDS['brick_layout']:
            raise ValueError('Invalid brick layout')
    if pattern == 'dimples':
        if not math.isfinite(pitch_mm) or not 0 < dimple_diameter_mm <= pitch_mm:
            raise ValueError('Dimple diameter must be positive and no larger than the pattern pitch')
    if pattern == 'interlockingy':
        if not math.isfinite(pitch_mm) or not 0 <= y_block_gap_mm < pitch_mm / 8:
            raise ValueError('Y-block joint width must be nonnegative and smaller than pitch / 8')
        if not 0 < y_block_step_fraction < .5:
            raise ValueError('Y-block face height step must be greater than 0 and less than 0.5')
    if pattern == 'ingenieur':
        if not math.isfinite(pitch_mm) or not 0 <= ingenieur_gap_mm < pitch_mm:
            raise ValueError('Grid square gap must be nonnegative and smaller than pitch')
        if not math.isfinite(ingenieur_count) or not 1 <= ingenieur_count <= 12 or int(ingenieur_count) != ingenieur_count:
            raise ValueError('Grid feature count must be a whole number from 1 to 12')
        if not 0 < ingenieur_feature_width_mm < (pitch_mm - ingenieur_gap_mm) / ingenieur_count:
            raise ValueError('Grid rib/post width must be positive and smaller than (pitch - gap) / count')
    if perlage_ring_pitch_mm <= 0 or not 0 <= perlage_overlap <= .5:
        raise ValueError('Perlage ring pitch must be positive; overlap must be 0–0.5')
    # Pixel-center coordinates; no illumination, only geometry.
    coord = (np.arange(pixels, dtype=np.float32) + 0.5) * (size_mm / pixels) - size_mm / 2
    x = coord[None, :]
    y = coord[:, None]
    ang = math.radians(rotation)
    u = (x * math.cos(ang) + y * math.sin(ang)) / pitch_mm
    v = (-x * math.sin(ang) + y * math.cos(ang)) / pitch_mm
    pattern_x, pattern_y = x, y
    if dome:
        if pattern in ('moire', 'diamondlattice'):
            pattern_x, pattern_y = _dome_coordinates(x, y, size_mm / 2, dome)
        else:
            u, v = _dome_coordinates(u, v, size_mm / (2 * pitch_mm), dome)
    tau = 2 * math.pi
    frac = lambda a: np.mod(a, 1.0)
    tri = lambda a: 1.0 - 2.0 * np.abs(frac(a) - 0.5)
    rr = np.sqrt(x*x + y*y)
    theta = np.arctan2(y, x)

    if pattern == 'interlockingy':
        h = _interlocking_y_height(u + phase, v + phase, pitch_mm,
                                   y_block_gap_mm, y_block_step_fraction)
    elif pattern == 'ingenieur':
        h = _ingenieur_height(u + phase, v + phase, pitch_mm, ingenieur_count,
                              ingenieur_gap_mm, ingenieur_feature_width_mm)
    elif pattern == 'dimples':
        h = _dimple_height(u + phase, v + phase, pitch_mm, dimple_diameter_mm)
    elif pattern == 'brick':
        h = _brick_height(u * pitch_mm + phase * brick_width_mm,
                          v * pitch_mm, brick_width_mm, brick_height_mm,
                          brick_joint_mm, brick_bevel_mm, brick_row_offset, brick_style,
                          brick_layout)
    elif pattern == 'hobnail':
        h = 1 - 2 * np.maximum(np.abs(frac(u + phase) - .5), np.abs(frac(v + phase) - .5))
        # A true truncated pyramid: fixed top plateau width in physical mm.
        # softness retained as a backwards-compatible optional slope adjustment.
        local = np.maximum(np.abs(frac(u + phase) - .5), np.abs(frac(v + phase) - .5))
        half_top = top_width_mm / (2 * pitch_mm)
        h = np.clip((.5 - local) / (.5 - half_top), 0, 1)
        if softness:
            h = np.clip(h / max(.05, 1 - .85 * softness), 0, 1)
    elif pattern == 'tapisserie':
        # Stepped raised square blocks with bevelled boundaries.
        d = np.maximum(np.abs(frac(u + phase) - .5), np.abs(frac(v + phase) - .5))
        # Distance from the cell boundary toward the square center, in mm.
        # The recessed channel is centered on each grid line; the bevel
        # begins at the inner channel edge and rises linearly to the top.
        inward_mm = (.5 - d) * pitch_mm
        channel_half = groove_width_mm / 2.0
        if bevel_width_mm == 0:
            h = (inward_mm >= channel_half).astype(np.float32)
        else:
            h = np.clip((inward_mm - channel_half) / bevel_width_mm, 0, 1)
    elif pattern == 'sunburst':
        # Radial, periodic groove field; finer grooves toward center.
        h = .5 + .5 * np.cos(grooves * theta + tau * phase)
        h = .5 + (h - .5) * (1 - .65 * softness)
        # Single center pixel should not have an arbitrary angular value.
        h = np.where(rr < size_mm / pixels, 0.5, h)
    elif pattern == 'basketweave':
        h = _woven_height(u + phase, v + phase, .22)
    elif pattern == 'barleycorn':
        # Stylized interlaced, elongated grain-shaped lobes (not a historic toolpath).
        row = np.floor(v + phase).astype(np.int32)
        shift = .5 * (row % 2)
        fu = frac(u + shift + phase)
        fv = frac(v + phase)
        du = (fu - .5) / .48
        dv = (fv - .5) / .46
        grain = np.maximum(0, 1 - du*du - dv*dv)
        ridge = .5 + .5 * np.cos(tau * (u - .28 * np.sin(tau * v) + phase))
        h = .08 + .82 * grain + .10 * ridge
        h = np.clip(h, 0, 1)
    elif pattern == 'fishscales':
        h = _fishscales_height(u + phase, v + phase, fishscales_style, softness)
    elif pattern == 'horizontalribbing':
        # Flat raised ribs and flat-bottomed channels with vertical walls.
        # Center grooves on integer cycles; phase shifts across the ribs.
        distance_mm = np.abs(frac(v + phase + .5) - .5) * pitch_mm
        h = (distance_mm >= groove_width_mm / 2).astype(np.float32)
    elif pattern == 'wave':
        # Independent physical lateral meander and vertical ridge height.
        lateral = wave_meander_mm / pitch_mm + .45 * softness
        wave = .5 + .5 * np.cos(tau * (v + phase + lateral * np.sin(tau * u / 6)))
        h = 1 - ridge_height_fraction * (1 - wave)
    elif pattern == 'annularwave':
        # Concentric circular ridges centered on the dial, with periodic Z-height.
        # Rotation does not affect concentric geometry.
        wave = .5 + .5 * np.cos(tau * (rr / pitch_mm + phase))
        h = 1 - ridge_height_fraction * (1 - wave)
        # Radial height depends only on radius; no directional lighting.
    elif pattern == 'flinque':
        # Radially organized intersecting sinusoidal guilloché waves.
        radial = rr / pitch_mm
        wave = radial + (.22 + .35 * softness) * np.sin(12 * theta + tau * phase)
        h = .5 + .25 * np.cos(tau * wave) + .25 * np.cos(tau * (radial - .22 * np.sin(12*theta + tau*phase)))
        h = np.clip(h, 0, 1)

    elif pattern == 'graindorge':
        # Staggered curved elongated grain lobes; grain_aspect sets length/width.
        # Independent pitch along x, staggered rows along y.
        rows = np.floor(v + phase).astype(np.int32)
        a = frac(u / grain_aspect + .5 * (rows % 2) + phase) - .5
        b = frac(v + phase) - .5
        warp = a + amplitude * .25 * np.sin(tau * b)
        ellipse = (warp / .48)**2 + (b / .46)**2
        grain = np.clip(1 - ellipse, 0, 1)
        # Fine central grain vein; pure height, not optical shading.
        vein = np.exp(-((warp + .06 * np.sin(tau*b)) / .055)**2)
        h = np.clip(.90 * grain**.65 + .10 * vein * (grain > 0), 0, 1)
    elif pattern == 'flamme':
        # Curved radial flames with radius-dependent taper of angular width.
        # Flame taper controls narrowing of ridges toward the outer radius.
        radius_fraction = np.clip(rr / (size_mm / 2), 0, 1)
        swept = grooves * theta / tau + amplitude * np.sin(tau * rr / secondary_pitch_mm)
        ridge = .5 + .5 * np.cos(tau * (swept + phase))
        power = 1 + 5 * flame_taper * radius_fraction
        h = ridge ** power
        h = np.where(rr < size_mm / pixels, 0.5, h)
    elif pattern == 'panier':
        # Interlaced curved bands with independently adjustable bowing.
        ua = u + ribbon_curvature * np.sin(tau * v / 4) + phase
        va = v + ribbon_curvature * np.sin(tau * u / 4) + phase
        h = _woven_height(ua, va, .15)
    elif pattern == 'escargot':
        # Archimedean spiral: phase advances with radius and azimuth.
        h = .5 + .5 * np.cos(tau * (rr / pitch_mm - grooves * theta / tau + phase))
    elif pattern == 'moire':
        t = math.radians(angle_deg)
        wave_a = np.cos(tau * (pattern_x / pitch_mm + phase))
        wave_b = np.cos(tau * ((pattern_x*np.cos(t) + pattern_y*np.sin(t)) / secondary_pitch_mm + phase))
        h = np.clip(.5 + .25 * (wave_a + wave_b), 0, 1)
    elif pattern == 'chevron':
        # Mirrored diagonal ridges, alternating direction by row.
        row = np.floor(v + phase).astype(np.int32)
        zig = np.abs(frac(u + phase) - .5)
        h = .5 + .5 * np.cos(tau * (v + phase + amplitude * np.where(row % 2 == 0, zig, -zig)))
    elif pattern == 'spirograph':
        h = _spirograph_height(coord, int(spirograph_fixed_teeth), int(spirograph_rolling_teeth),
                               spirograph_pen_offset, spirograph_diameter_mm,
                               groove_width_mm, rotation, spirograph_style)
    elif pattern == 'rosette':
        petals = np.cos(grooves * theta + tau * phase)
        secondary = np.cos(2 * grooves * theta + tau * phase)
        modulation = (1 - rosette_harmonics) * petals + rosette_harmonics * secondary
        h = .5 + .5 * np.cos(tau * (rr / pitch_mm + amplitude * modulation))
        h = np.where(rr < size_mm / pixels, 0.5, h)
    elif pattern == 'radialchecker':
        h = _radial_checker_height(rr, theta - ang, size_mm / 2, radial_inner_radius_mm,
                                   int(checker_rings), int(checker_sectors), checker_growth, phase, bevel_width_mm)
    elif pattern == 'turbine':
        h = _turbine_height(rr, theta - ang, size_mm / 2, radial_inner_radius_mm,
                            int(turbine_rings), int(segments), turbine_twist,
                            turbine_line_width_mm, bevel_width_mm, phase)
    elif pattern == 'sectorrings':
        rings = .5 + .5 * np.cos(tau * (rr / pitch_mm + phase))
        sector = .5 + .5 * np.cos(segments * theta)
        h = np.clip(rings * (.5 + .5 * sector), 0, 1)
    elif pattern == 'honeycomb':
        # Signed distance to the six flat edges of the nearest hexagonal cell.
        xx, yy = _hex_cell_coordinates(u, v)
        edge = .5 - np.maximum.reduce([np.abs(xx),
            np.abs(.5*xx + np.sqrt(3)/2*yy),
            np.abs(-.5*xx + np.sqrt(3)/2*yy)])
        # Recessed hexagonal joints, bevel, then a flat cell interior.
        joint_half = .025
        bevel = .10 + .30*softness
        h = np.clip((edge-joint_half)/bevel, 0, 1)
    elif pattern == 'perlage':
        h = _perlage_height(u + phase, v + phase, pitch_mm,
                            perlage_ring_pitch_mm, perlage_overlap)
    elif pattern == 'diamondlattice':
        t = math.radians(angle_deg)
        a = (pattern_x*np.cos(t) + pattern_y*np.sin(t))/pitch_mm
        b = (pattern_x*np.cos(t) - pattern_y*np.sin(t))/pitch_mm
        da = np.abs(frac(a + phase)-.5)*2
        db = np.abs(frac(b + phase)-.5)*2
        h = np.clip((1-da)*(1-db), 0, 1)
    elif pattern == 'isometriccubes':
        h = _cube_height(u + phase, v + phase, pitch_mm, cube_gap_mm, cube_step_fraction)
    elif pattern == 'fanscallop':
        xx, t, distance = _scallop_coordinates(u + phase, v + phase)
        radial = np.hypot(xx, t)
        ribs = .5 + .5*np.cos(tau*radial*(1+amplitude))
        envelope = np.sin(np.pi*t)**2 * np.cos(np.pi*xx)**2
        h = np.clip(distance/.035, 0, 1) * (.15 + .85*envelope*ribs)
    elif pattern == 'asanoha':
        h = _asanoha_height(u + phase, v + phase, pitch_mm, line_width_mm, asanoha_style)

    h = np.asarray(h, dtype=np.float32)
    if invert:
        h = 1 - h
    h = apply_zones(h, x, y, exclusion_zones)
    if circular:
        h = np.where(rr <= size_mm / 2, h, np.clip(background, 0, 1))
    out = np.uint16(np.round(np.clip(h, 0, 1) * 65535))
    meta = dict(pattern=pattern, pattern_name=PATTERNS[pattern], size_mm=size_mm,
                pixels=pixels, pitch_mm=pitch_mm, depth_mm=depth_mm,
                rotation=rotation, phase=phase, softness=softness,
                invert=invert, circular=circular, background=background,
                grooves=grooves, groove_width_mm=groove_width_mm,
                bevel_width_mm=bevel_width_mm, top_width_mm=top_width_mm,
                wave_meander_mm=wave_meander_mm, ridge_height_fraction=ridge_height_fraction,
                grain_aspect=grain_aspect, flame_taper=flame_taper,
                ribbon_curvature=ribbon_curvature, rosette_harmonics=rosette_harmonics,
                amplitude=amplitude,
                secondary_pitch_mm=secondary_pitch_mm, angle_deg=angle_deg, segments=segments,
                line_width_mm=line_width_mm, cube_gap_mm=cube_gap_mm, cube_step_fraction=cube_step_fraction, asanoha_style=asanoha_style, fishscales_style=fishscales_style, brick_width_mm=brick_width_mm,
                brick_height_mm=brick_height_mm, brick_joint_mm=brick_joint_mm,
                brick_bevel_mm=brick_bevel_mm, brick_row_offset=brick_row_offset,
                brick_style=brick_style, brick_layout=brick_layout,
                perlage_ring_pitch_mm=perlage_ring_pitch_mm,
                perlage_overlap=perlage_overlap, dimple_diameter_mm=dimple_diameter_mm,
                dome=dome, dimple_dome=dome if pattern == 'dimples' else 0.0,
                y_block_gap_mm=y_block_gap_mm, y_block_step_fraction=y_block_step_fraction,
                ingenieur_count=ingenieur_count, ingenieur_gap_mm=ingenieur_gap_mm,
                ingenieur_feature_width_mm=ingenieur_feature_width_mm,
                spirograph_fixed_teeth=spirograph_fixed_teeth,
                spirograph_rolling_teeth=spirograph_rolling_teeth,
                spirograph_pen_offset=spirograph_pen_offset,
                spirograph_diameter_mm=spirograph_diameter_mm,
                spirograph_style=spirograph_style,
                exclusion_zones=exclusion_zones,
                radial_inner_radius_mm=radial_inner_radius_mm,
                checker_rings=checker_rings, checker_sectors=checker_sectors,
                checker_growth=checker_growth, turbine_rings=turbine_rings,
                turbine_twist=turbine_twist, turbine_line_width_mm=turbine_line_width_mm,
                grayscale='white=highest; black=deepest',
                pixel_pitch_mm=size_mm/pixels,
                note='Depth is design metadata; calibrate laser material removal experimentally.')
    return out, meta


def render_preview(**params):
    """Filter a denser height map so narrow grooves survive the small preview."""
    params['pixels'] = min(params.get('pixels', 2048), 1920)
    array, meta = render(**params)
    image = Image.fromarray((array / 257).astype(np.uint8))
    image.thumbnail((480, 480), Image.Resampling.LANCZOS)
    return image, meta


def save_map(array, meta, output):
    path = Path(output)
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.fromarray(np.asarray(array, dtype=np.uint16)).save(path)
    Image.fromarray((array / 257).astype(np.uint8)).save(path.with_name(path.stem + '_8bit.png'))
    path.with_suffix('.json').write_text(json.dumps(meta, indent=2), encoding='utf-8')
    return path


# Visible controls by pattern. Shared controls are always available.
COMMON_FIELDS = ('size_mm', 'pixels', 'depth_mm')
PATTERN_FIELDS = {
    'hobnail': ('pitch_mm', 'rotation', 'phase', 'top_width_mm', 'softness'),
    'tapisserie': ('pitch_mm', 'rotation', 'phase', 'groove_width_mm', 'bevel_width_mm'),
    'barleycorn': ('pitch_mm', 'rotation', 'phase'),
    'sunburst': ('grooves', 'phase', 'softness'),
    'basketweave': ('pitch_mm', 'rotation', 'phase'),
    'fishscales': ('pitch_mm', 'rotation', 'phase', 'softness', 'fishscales_style'),
    'flinque': ('pitch_mm', 'phase', 'softness'),
    'wave': ('pitch_mm', 'rotation', 'phase', 'wave_meander_mm', 'ridge_height_fraction'),
    'horizontalribbing': ('pitch_mm', 'groove_width_mm', 'rotation', 'phase'),
    'annularwave': ('pitch_mm', 'phase', 'ridge_height_fraction'),
    'graindorge': ('pitch_mm', 'rotation', 'phase', 'amplitude', 'grain_aspect'),
    'flamme': ('grooves', 'secondary_pitch_mm', 'phase', 'amplitude', 'flame_taper'),
    'panier': ('pitch_mm', 'rotation', 'phase', 'ribbon_curvature'),
    'escargot': ('pitch_mm', 'grooves', 'phase'),
    'moire': ('pitch_mm', 'secondary_pitch_mm', 'angle_deg', 'phase'),
    'chevron': ('pitch_mm', 'rotation', 'phase', 'amplitude'),
    'spirograph': ('spirograph_fixed_teeth', 'spirograph_rolling_teeth',
                   'spirograph_pen_offset', 'spirograph_diameter_mm', 'spirograph_style',
                   'groove_width_mm', 'rotation'),
    'rosette': ('pitch_mm', 'grooves', 'phase', 'amplitude', 'rosette_harmonics'),
    'sectorrings': ('pitch_mm', 'segments', 'phase'),
    'radialchecker': ('radial_inner_radius_mm', 'checker_rings', 'checker_sectors', 'checker_growth', 'bevel_width_mm', 'rotation', 'phase'),
    'turbine': ('radial_inner_radius_mm', 'turbine_rings', 'segments', 'turbine_twist', 'turbine_line_width_mm', 'bevel_width_mm', 'rotation', 'phase'),
    'honeycomb': ('pitch_mm', 'rotation', 'softness'),
    'perlage': ('pitch_mm', 'rotation', 'phase', 'perlage_ring_pitch_mm', 'perlage_overlap'),
    'diamondlattice': ('pitch_mm', 'angle_deg', 'phase'),
    'isometriccubes': ('pitch_mm', 'rotation', 'phase', 'cube_gap_mm', 'cube_step_fraction'),
    'fanscallop': ('pitch_mm', 'rotation', 'phase', 'amplitude'),
    'asanoha': ('pitch_mm', 'rotation', 'phase', 'line_width_mm', 'asanoha_style'),
    'brick': ('brick_layout', 'brick_width_mm', 'brick_height_mm', 'brick_joint_mm', 'brick_bevel_mm', 'brick_row_offset', 'brick_style', 'rotation', 'phase'),
    'dimples': ('pitch_mm', 'dimple_diameter_mm', 'rotation', 'phase'),
    'ingenieur': ('pitch_mm', 'ingenieur_count', 'ingenieur_gap_mm', 'ingenieur_feature_width_mm', 'rotation', 'phase'),
    'interlockingy': ('pitch_mm', 'y_block_gap_mm', 'y_block_step_fraction', 'rotation', 'phase'),

}
for _pattern in DOME_PATTERNS:
    PATTERN_FIELDS[_pattern] += ('dome',)

FIELD_SPECS = {
    'radial_inner_radius_mm': ('Radial center opening radius (mm)', '2.8'),
    'checker_rings': ('Checker ring count (1–64)', '8'),
    'checker_sectors': ('Checker sectors (even, 4–512)', '48'),
    'checker_growth': ('Checker outward ring growth (1–2)', '1.25'),
    'turbine_rings': ('Turbine band count (1–6)', '3'),
    'turbine_twist': ('Turbine vane bend (−2–2)', '0.65'),
    'turbine_line_width_mm': ('Turbine rib width (mm)', '0.45'),
    'spirograph_style': ('Spirograph groove profile', 'v_cut'),
    'spirograph_fixed_teeth': ('Spirograph fixed gear teeth (3–96)', '30'),
    'spirograph_rolling_teeth': ('Spirograph rolling gear teeth', '11'),
    'spirograph_pen_offset': ('Spirograph pen offset / gear radius (0–2)', '1.55'),
    'spirograph_diameter_mm': ('Spirograph diameter (mm)', '26'),
    'perlage_ring_pitch_mm': ('Perlage ring spacing (mm)', '0.1'),
    'perlage_overlap': ('Perlage overlap (0–0.5)', '0.5'),
    'size_mm': ('Area width (mm)', '28.5'),
    'pixels': ('Output pixels / side', '2048'),
    'depth_mm': ('Target depth (mm)', '0.15'),
    'pitch_mm': ('Pattern pitch (mm)', '0.75'),
    'rotation': ('Rotation (degrees)', '0'),
    'phase': ('Pattern offset (cycles)', '0'),
    'softness': ('Softness / meander (0–1)', '0'),
    'grooves': ('Radial groove count', '96'),
    'groove_width_mm': ('Groove width (mm)', '0.20'),
    'bevel_width_mm': ('Bevel width (mm)', '0.08'),
    'background': ('Outside-circle level (0–1)', '0'),
    'top_width_mm': ('Hobnail plateau width (mm)', '0'),
    'wave_meander_mm': ('Wave lateral meander (mm)', '0'),
    'ridge_height_fraction': ('Wave ridge height fraction (0–1)', '1'),
    'grain_aspect': ('Grain length / width ratio', '2'),
    'flame_taper': ('Flame outward taper (0–1)', '0.5'),
    'ribbon_curvature': ('Panier ribbon curvature (0–2)', '0.35'),
    'rosette_harmonics': ('Rosette second harmonic (0–1)', '0'),
    'amplitude': ('Pattern modulation (0–2)', '0.35'),
    'secondary_pitch_mm': ('Secondary pitch (mm)', '1.2'),
    'angle_deg': ('Crossing angle (degrees)', '60'),
    'segments': ('Sector count', '12'),
    'line_width_mm': ('Asanoha line width (mm)', '0.055'),
    'asanoha_style': ('Asanoha relief style', 'faceted'),
    'fishscales_style': ('Fish scales relief style', 'rounded'),
    'cube_gap_mm': ('Cube border groove (mm)', '0.04'),
    'cube_step_fraction': ('Cube face height step (0–0.5)', '0.28'),
    'brick_width_mm': ('Brick width (mm)', '1.20'),
    'brick_height_mm': ('Brick height (mm)', '0.60'),
    'brick_joint_mm': ('Brick joint width (mm)', '0.10'),
    'brick_bevel_mm': ('Brick bevel width (mm)', '0.08'),
    'brick_row_offset': ('Brick row offset (0–1)', '0.50'),
    'brick_style': ('Brick relief style', 'faceted'),
    'brick_layout': ('Brick layout', 'running_bond'),
    'dimple_diameter_mm': ('Dimple diameter (mm)', '0.65'),
    'dome': ('3D dome effect (0–1)', '0'),
    'ingenieur_count': ('Grid ribs / posts per row', '3'),
    'ingenieur_gap_mm': ('Grid square gap (mm)', '0.06'),
    'ingenieur_feature_width_mm': ('Grid rib / post width (mm)', '0.10'),
    'y_block_gap_mm': ('Y-block joint width (mm)', '0.04'),
    'y_block_step_fraction': ('Y-block face height step (0–0.5)', '0.22'),
}

# Only fixed, bounded adjustments get sliders. Physical dimensions retain exact
# entries because their valid limits often depend on other fields.
# Each tuple is (minimum, maximum, keyboard/drag increment).
SLIDER_FIELDS = {
    'checker_growth': (1, 2, .01),
    'turbine_twist': (-2, 2, .01),
    'dome': (0, 1, .01),
    'softness': (0, 1, .01),
    'background': (0, 1, .01),
    'ridge_height_fraction': (0, 1, .01),
    'flame_taper': (0, 1, .01),
    'ribbon_curvature': (0, 2, .01),
    'rosette_harmonics': (0, 1, .01),
    'amplitude': (0, 2, .01),
    'cube_step_fraction': (.01, .49, .01),
    'brick_row_offset': (0, 1, .01),
    'perlage_overlap': (0, .5, .01),
    'spirograph_pen_offset': (0, 2, .01),
    'y_block_step_fraction': (.01, .49, .01),
}


FIELD_TOOLTIPS = {
    'radial_inner_radius_mm': 'Set the radius of the flat, recessed center in mm. Must be positive and smaller than half the area width. Both radial designs end at half the area width, even without Circular mask.',
    'checker_rings': 'Set 1 to 64 concentric rows of alternating raised checks. The first row starts at the center opening.',
    'checker_sectors': 'Set an even count from 4 to 512 for the angular columns, including raised and recessed checks. Even counts close seamlessly around the circle.',
    'checker_growth': 'Set 1 for equally spaced rows. Values up to 2 make each outward row this many times wider than the previous row. All rows fit between the opening and the dial edge.',
    'turbine_rings': 'Set 1 to 6 concentric bands of curved vanes. Each outer band has twice as many vanes as its inner neighbor.',
    'turbine_twist': 'Set the sideways bow of each vane in angular repeats. Successive bands bow in opposite directions. Zero gives straight radial spokes; negative values reverse all bands. Rotation turns the complete design.',
    'turbine_line_width_mm': 'Set the width of raised vanes and concentric ribs in mm, smaller than a radial band. Bevel width sets each edge slope and must not exceed half this width. Invert switches raised ribs to engraved channels.',
    'y_block_gap_mm': 'Set the recessed joint width in millimeters, from 0 to less than one eighth of Pattern pitch. Joints outline the Y blocks and separate their three faces, with short bevels along the edges. Pitch is horizontal center-to-center spacing; neighboring rows are staggered.',
    'y_block_step_fraction': 'Set the height difference between the three Y-block faces, greater than 0 and less than 0.5. Faces sit at full height, one step lower, and two steps lower. Target depth sets the total vertical range; all three faces are actual relief levels.',
    'dome': 'Set 0 for the regular flat layout, or increase toward 1 to wrap the pattern around a virtual dome. Rows curve and features compress radially toward the dial edge. Try 0.8 with Circular mask enabled. Feature dimensions describe the center; target depth still sets the relief range.',
    'spirograph_style': 'Choose v_cut for straight sloping walls meeting at a sharp valley, or rounded for a curved bowl. Gray values encode intermediate heights. Increase Groove width to spread the slopes over more of the dial; Target depth sets their vertical range.',
    'spirograph_fixed_teeth': 'Enter a whole number from 3 to 96 for the fixed outer gear. Together with the rolling gear count, this sets the number and repetition of loops.',
    'spirograph_rolling_teeth': 'Enter a whole number greater than 0 and smaller than the fixed gear count. The inner gear rolls inside the fixed gear; the curve always completes a closed cycle.',
    'spirograph_pen_offset': 'Set pen distance from the rolling gear center as a multiple of its radius. Use 0 for a circle, less than 1 for rounded lobes, 1 for pointed cusps, or above 1 for crossing loops.',
    'spirograph_diameter_mm': 'Set the outer diameter of the curve centerline in millimeters. Allow another groove width for the full design to fit in the area. Larger designs are cropped to the output area.',
    'ingenieur_count': 'Enter a whole number from 1 to 12. Alternating squares contain this many horizontal ribs or this many rows and columns of circular posts.',
    'ingenieur_gap_mm': 'Enter the recessed gap between checkerboard squares in millimeters, from 0 to less than Pattern pitch. Pitch is the width of one square; the full checkerboard repeats every two squares.',
    'ingenieur_feature_width_mm': 'Enter the rib width and circular post diameter in millimeters, greater than 0 and less than (pitch minus square gap) divided by feature count. Tops are flat with short beveled edges.',
    'size_mm': 'Enter the width of the square design area in millimeters. With a circular mask, this is the circle diameter.',
    'pixels': 'Enter a whole number from 128 to 8192 for each side of the saved image. More pixels preserve finer details but take longer.',
    'depth_mm': 'Enter the intended surface depth in millimeters, greater than 0. Used for the 3D view and saved settings; actual engraving depth depends on your laser setup.',
    'pitch_mm': 'Enter the spacing between repeating pattern features in millimeters, greater than 0. Smaller values make a finer pattern.',
    'rotation': 'Enter an angle in degrees to turn the pattern. Use 0 for its original direction.',
    'phase': 'Shift where the pattern starts. Enter a number in pattern repeats; try 0.5 for a half-repeat shift.',
    'softness': 'Enter 0 to 1 to adjust the pattern shape. Higher values soften relief or add waviness, depending on the pattern.',
    'grooves': 'Enter a whole number of radial grooves or repeating features around the center, at least 4.',
    'groove_width_mm': 'Enter recessed channel width in millimeters. For Spirograph, use greater than 0 and smaller than its diameter. For lattice patterns, use smaller than pattern pitch. For Tapisserie, channels separate squares and 0 is allowed. For Horizontal Ribbing, use greater than 0; rib width equals pitch minus groove width, with vertical sides.',
    'bevel_width_mm': 'Enter each edge slope width in millimeters. Use 0 for sharp edges. Radial Checkerboard and Turbine use this width for grayscale transitions between black and white. Try 0.03–0.08 mm for subtle edges. For Tapisserie, slopes must fit within half the raised square width; for Turbine, within half the rib width. Large checker bevels can reduce the height of small checks.',
    'background': 'Set the height outside the circle: 0 is deepest (black), 1 is highest (white), and values between give intermediate heights.',
    'top_width_mm': 'Enter the flat top width of each hobnail in millimeters. Use 0 for pointed tops, or a value smaller than the pattern pitch.',
    'wave_meander_mm': 'Enter how far the waves bend sideways in millimeters. Use 0 for straight waves or a larger value for more bending.',
    'ridge_height_fraction': 'Enter 0 to 1 for the wave relief strength. Use 0 for a flat surface or 1 for the full height range.',
    'grain_aspect': 'Enter the grain length compared with its width, at least 1. For example, 2 makes grains twice as long as they are wide.',
    'flame_taper': 'Enter 0 to 1 to narrow flames toward the outside of the dial. Higher values make the outer tips narrower.',
    'ribbon_curvature': 'Enter 0 to 2 to bend the woven ribbons. Use 0 for straight ribbons or a larger value for more curve.',
    'rosette_harmonics': 'Enter 0 to 1 to blend extra petals into the rosette. Use 0 for the original petal count or 1 for twice as many.',
    'amplitude': 'Enter 0 to 2 to adjust the strength of the pattern variation, such as bending, zigzags, petals, or scallop ribs.',
    'secondary_pitch_mm': 'Enter the spacing of the second wave pattern in millimeters, greater than 0. For flames, this sets how often they bend outward.',
    'angle_deg': 'Enter an angle in degrees to change how the lines cross and shape the diamonds or overlapping waves.',
    'segments': 'Enter a whole number, at least 2, for the number of sections around the rings.',
    'line_width_mm': 'Enter the hemp-leaf groove width in millimeters, greater than 0 and less than half the pattern pitch.',
    'asanoha_style': 'Choose flat, angled faces (faceted), soft domes (rounded), or grooves cut into a flat surface (engraved).',
    'fishscales_style': 'Choose soft curved scales (rounded), angled scales (faceted), or scale outlines cut into a flat surface (engraved).',
    'cube_gap_mm': 'Enter the groove width between cubes in millimeters, greater than 0 and less than half the pattern pitch.',
    'cube_step_fraction': 'Enter a value greater than 0 and less than 0.5 for the height difference between cube faces. Larger values make the steps deeper.',
    'brick_width_mm': 'Enter one brick dimension in millimeters, greater than 0. In Running Bond this is horizontal; Herringbone alternates brick directions by 90 degrees.',
    'brick_height_mm': 'Enter the other brick dimension in millimeters, greater than 0. In Running Bond this is the row height; Herringbone alternates brick directions by 90 degrees.',
    'brick_joint_mm': 'Enter the gap between bricks in millimeters. Use 0 or more, smaller than both the brick width and height.',
    'brick_bevel_mm': 'Enter the sloped edge width of each brick in millimeters. Use 0 for sharp edges; slopes must fit within half the raised brick width and height.',
    'brick_row_offset': 'Running Bond only: enter 0 to 1 to shift alternate brick rows. Use 0 for aligned joints or 0.5 for a half-brick shift. Herringbone ignores this setting.',
    'brick_style': 'Choose bricks with sloped edges (faceted), soft tops (rounded), or joints cut into a flat surface (engraved).',
    'brick_layout': 'Choose running_bond for staggered rows, or herringbone for interlocking zigzag bricks at 90 degrees. Use Rotation to turn the whole layout.',
    'dimple_diameter_mm': 'Enter the diameter of each round recess in millimeters, greater than 0 and no larger than the pattern pitch. Set diameter equal to pitch for touching edges. Pitch sets center-to-center spacing; target depth sets the bowl depth.',
    'perlage_ring_pitch_mm': 'Enter the spacing between fine rings within each circular mark in millimeters, greater than 0.',
    'perlage_overlap': 'Enter 0 to 0.5 for how much neighboring circular marks overlap. Use 0 for touching marks or 0.5 for the most overlap.',
}


def run_gui():
    try:
        import tkinter as tk
        from tkinter import ttk, filedialog, messagebox
    except ImportError as e:
        raise SystemExit('Tkinter is unavailable. Install python3-tk or use --cli.') from e
    from concurrent.futures import Future
    import threading
    import time
    from gui_tooltips import add_tooltip
    from gui_controls import add_range_slider

    root = tk.Tk()
    root.title(f'Watch Dial Pattern Generator v{__version__}')
    root.geometry('980x760')
    root.minsize(800, 580)
    outer = ttk.Frame(root, padding=14)
    outer.pack(fill='both', expand=True)
    left = ttk.Frame(outer)
    left.pack(side='left', fill='y', padx=(0, 18))
    right = ttk.Frame(outer)
    right.pack(side='left', fill='both', expand=True)
    ttk.Label(left, text='Pattern parameters', font=('TkDefaultFont', 13, 'bold')).pack(anchor='w', pady=(0, 12))
    ttk.Label(left, text='Pattern').pack(anchor='w')
    pattern_choice = tk.StringVar()
    pattern_combo = ttk.Combobox(left, textvariable=pattern_choice, state='readonly', width=33, values=list(PATTERNS.values()))
    startup_pattern_index = 0
    pattern_combo.current(startup_pattern_index)
    pattern_combo.pack(fill='x', pady=(2, 10))
    add_tooltip(pattern_combo, 'Choose a dial pattern. The fields below change to show the settings for that pattern.')
    # Scroll the parameter column: small macOS screens can still access every control.
    scroll_holder = ttk.Frame(left)
    scroll_holder.pack(fill='x')
    field_canvas = tk.Canvas(scroll_holder, width=290, height=300, highlightthickness=0,
                             yscrollincrement=16)
    field_scroll = ttk.Scrollbar(scroll_holder, orient='vertical', command=field_canvas.yview)
    field_canvas.configure(yscrollcommand=field_scroll.set)
    field_canvas.pack(side='left', fill='both', expand=True)
    field_scroll.pack(side='left', fill='y')
    field_frame = ttk.Frame(field_canvas)
    field_canvas.create_window((0,0), window=field_frame, anchor='nw')
    values = {key: tk.StringVar(value=default) for key, (_, default) in FIELD_SPECS.items()}
    field_rows = {}
    field_inputs = {}
    field_sliders = {}
    preview_timer = None

    def cancel_preview(event=None):
        nonlocal preview_timer
        if event is not None and event.widget is not root:
            return
        if preview_timer is not None:
            root.after_cancel(preview_timer)
            preview_timer = None

    def schedule_preview():
        nonlocal preview_timer
        cancel_preview()

        def refresh():
            nonlocal preview_timer
            preview_timer = None
            preview_on_focus_out(None)

        preview_timer = root.after(180, refresh)

    # Previews render on worker threads so the window keeps responding while
    # a slow pattern computes. Only the newest request's result is shown;
    # superseded renders finish in the background and are discarded.
    preview_jobs = []            # [revision, future, started, announced]
    preview_request = None       # newest (revision, params) not yet started
    preview_revision = 0
    preview_dispatch_timer = preview_poll_timer = None
    preview_note = preview_input_error = ''
    PREVIEW_WORKERS = 2          # one stale render may finish beside the newest

    def stop_preview_work(event=None):
        nonlocal preview_dispatch_timer, preview_poll_timer
        if event is not None and event.widget is not root:
            return
        for timer in (preview_dispatch_timer, preview_poll_timer):
            if timer is not None:
                root.after_cancel(timer)
        preview_dispatch_timer = preview_poll_timer = None
        preview_jobs.clear()

    def preview_idle():
        return not (preview_jobs or preview_request or preview_dispatch_timer)

    root.preview_idle = preview_idle  # Lets GUI tests wait for background renders.
    root.bind('<Destroy>', cancel_preview, add='+')
    root.bind('<Destroy>', stop_preview_work, add='+')
    for key, (label, _) in FIELD_SPECS.items():
        row = ttk.Frame(field_frame)
        ttk.Label(row, text=label).pack(anchor='w')
        if key in ENUM_FIELDS:
            widget = ttk.Combobox(row, textvariable=values[key], state='readonly', width=31, values=list(ENUM_FIELDS[key]))
            widget.set(values[key].get())
        else:
            widget = ttk.Entry(row, textvariable=values[key], width=34)
        if key in SLIDER_FIELDS:
            widget.configure(width=9)
            widget.pack(side='right', pady=(1, 7), padx=(8, 0))
            slider = add_range_slider(row, values[key], SLIDER_FIELDS[key], schedule_preview)
            slider.pack(side='left', fill='x', expand=True, pady=(1, 7))
            add_tooltip(slider, FIELD_TOOLTIPS[key] + ' Drag or use arrow keys to adjust; type an exact value in the box.')
            field_sliders[key] = slider
        else:
            widget.pack(fill='x', pady=(1, 7))
        add_tooltip(widget, FIELD_TOOLTIPS[key])
        field_rows[key] = row
        field_inputs[key] = widget

    def size_parameter_viewport(event=None):
        # Include hidden rows so switching patterns never clips a wider field
        # or changes the width of the parameter column.
        width = max(row.winfo_reqwidth() for row in field_rows.values())
        field_canvas.configure(width=width, scrollregion=field_canvas.bbox('all'))

    field_frame.bind('<Configure>', size_parameter_viewport)

    scroll_remainder = 0.0
    windowing_system = root.tk.call('tk', 'windowingsystem')

    def scroll_parameters(event, precise=False):
        nonlocal scroll_remainder
        if precise:
            # Tk 9 packs signed 16-bit X/Y pixel deltas into a single value.
            # Only the low (vertical) half scrolls this parameter column.
            delta_y = event.delta & 0xffff
            if delta_y >= 0x8000:
                delta_y -= 0x10000
            movement = -delta_y / int(field_canvas.cget('yscrollincrement'))
        elif getattr(event, 'num', None) in (4, 5):
            movement = -3 if event.num == 4 else 3
        else:
            # Aqua reports small trackpad deltas; Windows uses 120 per notch.
            movement = -event.delta if windowing_system == 'aqua' else -event.delta / 120 * 3
        scroll_remainder += movement
        steps = math.trunc(scroll_remainder)
        scroll_remainder -= steps
        if steps:
            field_canvas.yview_scroll(steps, 'units')
        if hasattr(event.widget, 'tooltip'):
            event.widget.tooltip.hide()
        return 'break'

    # Run before entry/combobox class bindings so wheel gestures scroll the
    # panel without changing parameter values. Other GUI areas keep their bindings.
    scroll_tag = 'ParameterScroll:' + str(field_canvas)
    root.bind_class(scroll_tag, '<MouseWheel>', scroll_parameters)
    if root.tk.call('info', 'commands', 'tk::PreciseScrollDeltas'):
        root.bind_class(scroll_tag, '<TouchpadScroll>',
                        lambda event: scroll_parameters(event, precise=True))
    if windowing_system == 'x11':
        root.bind_class(scroll_tag, '<Button-4>', scroll_parameters)
        root.bind_class(scroll_tag, '<Button-5>', scroll_parameters)

    def bind_parameter_scroll(widget):
        widget.bindtags((scroll_tag, *widget.bindtags()))
        for child in widget.winfo_children():
            bind_parameter_scroll(child)

    bind_parameter_scroll(scroll_holder)
    invert = tk.BooleanVar(value=False)
    circular = tk.BooleanVar(value=False)
    add_tooltip(ttk.Checkbutton(left, text='Invert height map', variable=invert),
                'Swap high and low areas: raised features become recessed, and recessed features become raised.').pack(anchor='w')
    add_tooltip(ttk.Checkbutton(left, text='Circular mask', variable=circular),
                'Keep the pattern inside a circle. Use Outside-circle level to set the height of the surrounding area.').pack(anchor='w')
    ttk.Label(right, text='Grayscale height map preview', font=('TkDefaultFont', 13, 'bold')).pack(anchor='w')
    preview_label = ttk.Label(right, anchor='center')
    preview_label.pack(fill='both', expand=True, pady=10)
    # Shown over the previous preview while a slow render is in progress.
    preview_busy = ttk.Frame(right, padding=(18, 14), relief='solid', borderwidth=1)
    preview_busy_text = tk.StringVar(master=root)
    ttk.Label(preview_busy, textvariable=preview_busy_text,
              font=('TkDefaultFont', 11, 'bold')).pack()
    ttk.Label(preview_busy, text='You can keep changing settings.').pack(pady=(4, 0))
    preview_busy_bar = ttk.Progressbar(preview_busy, mode='indeterminate', length=220)
    preview_busy_bar.pack(fill='x', pady=(10, 0))

    def show_preview_busy(pattern_name):
        preview_busy_text.set(f'Rendering {pattern_name}…')
        if preview_busy.winfo_manager() != 'place':
            preview_busy.place(in_=preview_label, relx=.5, rely=.5, anchor='center')
            preview_busy.lift()
            preview_busy_bar.start(15)

    def hide_preview_busy():
        preview_busy_bar.stop()
        preview_busy.place_forget()

    status = tk.StringVar(value='Preview is a reduced-resolution sample.')
    ttk.Label(right, textvariable=status, wraplength=480).pack(anchor='w', pady=8)
    right._preview_image = None
    pitch_values = {}
    pitch_pattern = None
    preview_params = None
    exclusion_zones = []

    def selected_pattern():
        return list(PATTERNS)[pattern_combo.current()]

    def refresh_fields(event=None):
        nonlocal pitch_pattern
        pattern = selected_pattern()
        if pattern != pitch_pattern:
            if pitch_pattern is not None:
                pitch_values[pitch_pattern] = values['pitch_mm'].get()
            values['pitch_mm'].set(pitch_values.get(pattern, str(default_pitch(pattern))))
            pitch_pattern = pattern
        for row in field_rows.values():
            row.pack_forget()
        active = COMMON_FIELDS + PATTERN_FIELDS[selected_pattern()]
        if circular.get():
            active += ('background',)
        for key in active:
            field_rows[key].pack(fill='x')
        update_preview()

    def params():
        active = set(COMMON_FIELDS + PATTERN_FIELDS[selected_pattern()])
        if circular.get():
            active.add('background')
        kw = {}
        for k in active:
            if k in ENUM_FIELDS:
                kw[k] = values[k].get()
            elif k in ('pixels', 'grooves', 'segments', 'ingenieur_count',
                        'checker_rings', 'checker_sectors', 'turbine_rings',
                        'spirograph_fixed_teeth', 'spirograph_rolling_teeth'):
                kw[k] = int(values[k].get())
            else:
                kw[k] = float(values[k].get())
        kw.update(pattern=selected_pattern(), invert=invert.get(), circular=circular.get())
        kw['exclusion_zones'] = [dict(zone) for zone in exclusion_zones]
        return kw

    def update_preview():
        """Request a preview of the current settings without blocking the window."""
        nonlocal preview_params, preview_request, preview_revision, preview_dispatch_timer
        nonlocal preview_input_error
        cancel_preview()
        offset_state = ('disabled' if selected_pattern() == 'brick' and
                        values['brick_layout'].get() == 'herringbone' else 'normal')
        field_inputs['brick_row_offset'].configure(state=offset_state)
        field_sliders['brick_row_offset'].configure(state=offset_state)
        try:
            current_params = params()
        except Exception as e:
            # A render already in flight may still land, but keep this message.
            preview_input_error = 'Preview error: ' + str(e)
            status.set(preview_input_error)
            return
        preview_input_error = ''
        preview_revision += 1
        preview_params = current_params
        preview_request = preview_revision, current_params
        if preview_busy.winfo_manager() == 'place':
            show_preview_busy(PATTERNS[current_params['pattern']])
        # Several updates in one event (e.g. Reset) coalesce into one render.
        if preview_dispatch_timer is None:
            preview_dispatch_timer = root.after_idle(dispatch_preview)

    def dispatch_preview():
        nonlocal preview_request, preview_dispatch_timer
        preview_dispatch_timer = None
        if preview_request is None or len(preview_jobs) >= PREVIEW_WORKERS:
            return  # poll_preview starts it when a worker frees up.
        revision, request = preview_request
        preview_request = None
        future = Future()
        renderer = render_preview  # Resolve now so test patches see the call.

        def work():
            try:
                future.set_result(renderer(**request))
            except BaseException as exc:
                future.set_exception(exc)

        threading.Thread(target=work, name='dial-preview', daemon=True).start()
        preview_jobs.append([revision, future, time.monotonic(), False])
        schedule_preview_poll()

    def schedule_preview_poll():
        nonlocal preview_poll_timer
        if preview_poll_timer is None:
            preview_poll_timer = root.after(30, poll_preview)

    def poll_preview():
        nonlocal preview_poll_timer, preview_note
        preview_poll_timer = None
        for job in [job for job in preview_jobs if job[1].done()]:
            preview_jobs.remove(job)
            revision, future = job[:2]
            if revision != preview_revision:
                continue  # Superseded by a newer request; keep the screen as is.
            try:
                im, meta = future.result()
            except Exception as e:
                status.set('Preview error: ' + str(e))
            else:
                photo = ImageTk.PhotoImage(im)
                preview_label.configure(image=photo)
                right._preview_image = photo
                status.set(preview_input_error or (
                    preview_note + f"{meta['pattern_name']} | preview {im.width} px | white = high"
                    + (f" | {len(exclusion_zones)} exclusion zone(s)" if exclusion_zones else '')))
            preview_note = ''
        if preview_request is not None and preview_dispatch_timer is None:
            dispatch_preview()
        for job in preview_jobs:
            revision, _, started, announced = job
            if (revision == preview_revision and not announced and not preview_input_error
                    and time.monotonic() - started > .25):
                job[3] = True
                pattern_name = PATTERNS[preview_params['pattern']]
                status.set(f'Rendering {pattern_name} preview…')
                show_preview_busy(pattern_name)
        newest_pending = (preview_request is not None or
                          any(job[0] == preview_revision for job in preview_jobs))
        if not newest_pending:
            hide_preview_busy()
        if preview_jobs:
            schedule_preview_poll()

    def preview_on_focus_out(event):
        try:
            if params() == preview_params and not status.get().startswith('Preview error:'):
                return
        except (ValueError, TypeError):
            pass  # Let update_preview report invalid input and retain the image.
        update_preview()

    def export():
        try:
            kw = params()
            filename = filedialog.asksaveasfilename(defaultextension='.png',
                filetypes=[('PNG image', '*.png')], initialfile=kw['pattern'] + '_heightmap.png')
            if not filename:
                return
            root.config(cursor='watch')
            root.update_idletasks()
            arr, meta = render(**kw)
            save_map(arr, meta, filename)
            status.set('Saved 16-bit PNG, 8-bit PNG, and JSON: ' + filename)
            messagebox.showinfo('Export complete', 'Saved 16-bit PNG, 8-bit PNG and JSON settings.')
        except Exception as e:
            messagebox.showerror('Export failed', str(e))
        finally:
            root.config(cursor='')

    def reset_all():
        nonlocal pitch_pattern, preview_note
        exclusion_zones.clear()
        zones_button.configure(text='Exclusion zones (0)…')
        # Reset hidden fields as well as currently visible fields, then re-render.
        for key, (_, default) in FIELD_SPECS.items():
            values[key].set(default)
        invert.set(False)
        circular.set(False)
        pitch_values.clear()
        pitch_pattern = None
        pattern_combo.current(startup_pattern_index)
        field_canvas.yview_moveto(0)
        refresh_fields()
        # The reset preview arrives asynchronously; carry the note into its status.
        preview_note = 'All values reset to startup defaults. '
        status.set(preview_note + status.get())

    pattern_combo.bind('<<ComboboxSelected>>', refresh_fields)
    for key, widget in field_inputs.items():
        widget.bind('<FocusOut>', preview_on_focus_out, add='+')
        if key in ENUM_FIELDS:
            widget.bind('<<ComboboxSelected>>', lambda event: update_preview())
    circular.trace_add('write', lambda *_: refresh_fields())
    invert.trace_add('write', lambda *_: update_preview())
    def inspect_relief():
        previous_cursor = root.cget('cursor')

        def finish_launch():
            root.config(cursor=previous_cursor)
            inspect_button.state(['!disabled'])

        try:
            cursor = 'spinning' if root.tk.call('tk', 'windowingsystem') == 'aqua' else 'watch'
            root.config(cursor=cursor)
            inspect_button.state(['disabled'])
            root.update_idletasks()
            from inspection import open_inspection
            kw = params()
            arr, meta = render(**kw)
            session = open_inspection(root, arr, meta, on_ready=finish_launch)
            inspection_updates.sessions.append(session)
        except Exception as e:
            finish_launch()
            messagebox.showerror('Inspection failed', str(e))

    def edit_exclusions():
        from exclusion_zones import edit_zones

        def apply(zones):
            exclusion_zones[:] = zones
            zones_button.configure(text=f'Exclusion zones ({len(zones)})…')
            update_preview()
            inspection_updates.schedule()

        edit_zones(root, exclusion_zones, apply)

    zones_button = ttk.Button(left, text='Exclusion zones (0)…', command=edit_exclusions)
    add_tooltip(zones_button,
                'Reserve circular or rectangular flat areas for logos, date windows, and markers. Add clearance or soften the boundary.').pack(fill='x', pady=(8, 0))
    inspect_button = ttk.Button(left, text='Inspect enlarged / 3D', command=inspect_relief)
    add_tooltip(inspect_button,
                'Open a larger view to zoom in and explore the surface in 3D. It updates as you change settings.').pack(fill='x', pady=(12, 5))
    add_tooltip(ttk.Button(left, text='Reset to defaults', command=reset_all),
                'Restore the starting pattern and all original settings, including settings for other patterns.').pack(fill='x', pady=(0, 5))
    add_tooltip(ttk.Button(left, text='Export PNG + settings', command=export),
                'Choose where to save the full-size height map, an 8-bit image copy, and a settings file.').pack(fill='x')
    ttk.Label(left, text=('White = highest surface; black = deepest.\nExports contain height only.\n\n'
        'Only relevant pattern controls are shown.\nTapisserie groove and bevel widths are independent.\n'
        'Asanoha supports engraved, faceted, and rounded relief styles.\nFish Scales supports engraved, faceted, and rounded relief styles.'), wraplength=270).pack(anchor='w', pady=14)
    from inspection import InspectionUpdates
    inspection_updates = InspectionUpdates(root, params, render, status.set)
    for variable in (*values.values(), pattern_choice, invert, circular):
        variable.trace_add('write', inspection_updates.schedule)
    refresh_fields()
    root.mainloop()


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--exclusion-zones-file', metavar='JSON',
                        help='JSON file containing a list of circle / rectangle exclusion zones in mm')
    parser.add_argument('--version', action='version', version=f'%(prog)s {__version__}')
    parser.add_argument('--gui', action='store_true', help='Launch Tkinter interface (default without args)')
    parser.add_argument('--cli', action='store_true', help='Generate using command-line arguments')
    parser.add_argument('--pattern', choices=list(PATTERNS), default='hobnail')
    parser.add_argument('--size-mm', type=float, default=28.5)
    parser.add_argument('--pixels', type=int, default=2048)
    parser.add_argument('--pitch-mm', type=float, default=None,
                        help='Pattern pitch in mm (default: 1.0 for Hobnail, 2.0 for Ribs & Posts and Interlocking Y Blocks, 0.75 otherwise)')
    parser.add_argument('--depth-mm', type=float, default=.15)
    parser.add_argument('--rotation', type=float, default=0)
    parser.add_argument('--phase', type=float, default=0)
    parser.add_argument('--softness', type=float, default=0)
    parser.add_argument('--grooves', type=int, default=96)
    parser.add_argument('--invert', action='store_true')
    parser.add_argument('--circular', action='store_true')
    parser.add_argument('--background', type=float, default=0)
    parser.add_argument('--groove-width-mm', type=float, default=0.20,
                        help='Recessed channel width for Tapisserie, Horizontal Ribbing, or Spirograph')
    parser.add_argument('--bevel-width-mm', type=float, default=0.08, help='Edge grayscale ramp width for Tapisserie, Radial Checkerboard, and Turbine; 0 gives sharp edges')
    parser.add_argument('--top-width-mm', type=float, default=0)
    parser.add_argument('--wave-meander-mm', type=float, default=0)
    parser.add_argument('--ridge-height-fraction', type=float, default=1)
    parser.add_argument('--grain-aspect', type=float, default=2)
    parser.add_argument('--flame-taper', type=float, default=.5)
    parser.add_argument('--ribbon-curvature', type=float, default=.35)
    parser.add_argument('--rosette-harmonics', type=float, default=0)
    parser.add_argument('--spirograph-style', choices=ENUM_FIELDS['spirograph_style'], default='v_cut',
                        help='Groove cross-section: straight V-shaped slopes (default) or rounded bowl')
    parser.add_argument('--spirograph-fixed-teeth', type=int, default=30, help='Fixed outer gear teeth (3–96)')
    parser.add_argument('--spirograph-rolling-teeth', type=int, default=11, help='Inner gear teeth, smaller than fixed gear')
    parser.add_argument('--spirograph-pen-offset', type=float, default=1.55, help='Pen distance / inner gear radius (0–2; above 1 gives loops)')
    parser.add_argument('--spirograph-diameter-mm', type=float, default=26, help='Outer curve centerline diameter in mm')
    parser.add_argument('--amplitude', type=float, default=.35)
    parser.add_argument('--secondary-pitch-mm', type=float, default=1.2)
    parser.add_argument('--angle-deg', type=float, default=60)
    parser.add_argument('--segments', type=int, default=12)
    parser.add_argument('--line-width-mm', type=float, default=.055)
    parser.add_argument('--cube-gap-mm', type=float, default=.04)
    parser.add_argument('--cube-step-fraction', type=float, default=.28)
    parser.add_argument('--asanoha-style', choices=ENUM_FIELDS['asanoha_style'], default='faceted')
    parser.add_argument('--fishscales-style', choices=ENUM_FIELDS['fishscales_style'], default='rounded')
    parser.add_argument('--brick-width-mm', type=float, default=1.2)
    parser.add_argument('--brick-height-mm', type=float, default=.6)
    parser.add_argument('--brick-joint-mm', type=float, default=.1)
    parser.add_argument('--brick-bevel-mm', type=float, default=.08)
    parser.add_argument('--brick-row-offset', type=float, default=.5)
    parser.add_argument('--brick-style', choices=ENUM_FIELDS['brick_style'], default='faceted')
    parser.add_argument('--brick-layout', choices=ENUM_FIELDS['brick_layout'], default='running_bond',
                        help='Staggered rows or interlocking perpendicular herringbone bricks')
    parser.add_argument('--perlage-ring-pitch-mm', type=float, default=.1)
    parser.add_argument('--perlage-overlap', type=float, default=.5)
    parser.add_argument('--dimple-diameter-mm', type=float, default=.65,
                        help='Dimple diameter in mm, positive and no larger than pattern pitch')
    parser.add_argument('--dimple-dome', type=float, default=0,
                        help='Legacy alias for --dome on the dimples pattern')
    parser.add_argument('--dome', type=float, default=0,
                        help='3D dome layout strength, 0 (flat) to 1 (strong); repeating Cartesian patterns only')
    parser.add_argument('--y-block-gap-mm', type=float, default=.04,
                        help='Interlocking Y joint width, nonnegative and smaller than pitch / 8')
    parser.add_argument('--y-block-step-fraction', type=float, default=.22,
                        help='Interlocking Y face height step, greater than 0 and less than 0.5')
    parser.add_argument('--radial-inner-radius-mm', type=float, default=2.8,
                        help='Recessed center radius for Radial Checkerboard and Turbine')
    parser.add_argument('--checker-rings', type=int, default=8, help='Checker row count (1–64)')
    parser.add_argument('--checker-sectors', type=int, default=48, help='Even angular checker count (4–512)')
    parser.add_argument('--checker-growth', type=float, default=1.25, help='Outward checker row width multiplier (1–2)')
    parser.add_argument('--turbine-rings', type=int, default=3, help='Turbine bands (1–6); --segments sets innermost vane count (2–64)')
    parser.add_argument('--turbine-twist', type=float, default=.65, help='Alternating vane bend in repeats (-2–2); negative reverses all bands')
    parser.add_argument('--turbine-line-width-mm', type=float, default=.45, help='Raised turbine rib width in mm')
    parser.add_argument('--output', default='watch_dial_heightmap.png')
    parser.add_argument('--ingenieur-count', type=int, default=3,
                        help='Ribs per line square and rows/columns per post square (1–12)')
    parser.add_argument('--ingenieur-gap-mm', type=float, default=.06,
                        help='Recessed gap between grid squares; pitch is one square width')
    parser.add_argument('--ingenieur-feature-width-mm', type=float, default=.10,
                        help='Rib width and circular post diameter in mm')
    args = parser.parse_args()
    if args.gui or (not args.cli and len(__import__('sys').argv) == 1):
        run_gui()
        return
    options = vars(args)
    options.pop('gui')
    options.pop('cli')
    output = options.pop('output')
    zones_file = options.pop('exclusion_zones_file')
    if zones_file:
        try:
            options['exclusion_zones'] = validate_zones(json.loads(Path(zones_file).read_text(encoding='utf-8')))
        except (OSError, ValueError) as exc:
            parser.error('Cannot load exclusion zones: ' + str(exc))
    array, meta = render(**options)
    save_map(array, meta, output)
    print('Saved:', output, '| 8-bit copy and JSON metadata saved alongside')


if __name__ == '__main__':
    main()
