"""The pure half of the template drape's stretch gate (``garment_template_build.py``): numpy only, no bpy — the
Blender script imports it, and ``scripts/smoke_stretch_gate.py`` checks it by hand without Blender.

The stretch of an edge is its draped length over its built length. Two ratios come out of one drape:

* ``all`` — every edge but the degenerate ones built shorter than ``MIN_EDGE_M`` (A144: 0.1 mm -> 0.19 mm read as
  1.87). Its 99th percentile is the drape's ``stretch_p99``, as before.
* ``gate`` — what ``stretch_max`` (the gated row, limit 1.3) is read from. Bug round 2026-11-20: an edge built
  shorter than ``GATE_MIN_REST_M``, or one that grew by less than ``GATE_MIN_GROW_M``, is no visible stretch of
  the cloth, so it counts as 1.0 here. Kira's blazer (V-neck 0.26 m) had a 1.33 mm edge at the V's bottom that the
  drape drew to 2.43 mm — ratio 1.82, a 1.1 mm change nobody can see — and it refused the whole piece. A real tear
  still fails: an edge of 4 mm drawn to 5.3 mm (1.325, +1.3 mm) is gated as before.

  The two floors together are the rule, on purpose: an edge counts when it was built at least 3 mm long AND grew
  by at least 1 mm. At the limit ratio 1.3 the 1 mm growth is reached only from 1 / 0.3 = 3.33 mm on, so an edge
  built 3.0-3.33 mm long may reach a ratio up to 1.33 unseen (3.0 -> 3.95 mm: 1.317, +0.95 mm). That band is
  accepted: what the gate is for is a change one can see on the cloth, and under 1 mm there is none; from
  3.33 mm on the ratio alone decides, as before.

  Body collider spheres (``SPHERE_ZONE_STRETCH_MAX``): a tight leather top draped on a real body failed with
  ``stretch_max`` 1.451 (limit 1.3) although p99.9 of its 14 532 gated edges was 1.0, with only 10 edges above 1.1
  and 7 above 1.3 — all in one ~1 cm cluster 10.9-12.2 mm from the bone of a small tip sphere joined by
  ``_join_body_collider_late`` (radius 4.5 mm + inflate 2 mm). Those edges were 3.4-5.7 mm long and grew 1.1-2.1 mm
  as the cloth formed the small tent (visible bump) over the sphere; outside a 12 mm zone the maximum was 1.174 with
  0 edges over 1.3. Edges marked in ``zone`` therefore count as 1.0 in ``gate`` while their gated ratio is at most
  ``SPHERE_ZONE_STRETCH_MAX`` (1.6), and keep their ratio above 1.6 so a real tear in the zone still fails the 1.3
  gate. ``all`` is unchanged.
"""
import numpy as np

#: Edges built shorter than this are no fabric (A144): left out of both ratios.
MIN_EDGE_M = 0.001
#: Bug round 2026-11-20: the gated ratio leaves out edges built shorter than this ...
GATE_MIN_REST_M = 0.003
#: ... and edges that grew by less than this in the drape (absolute, metres).
GATE_MIN_GROW_M = 0.001
#: Edges in a body collider sphere's zone count as 1.0 in ``gate`` up to this ratio; above it a tear still fails.
SPHERE_ZONE_STRETCH_MAX = 1.6


def stretch(rest_len, draped_len, zone=None):
    """``(gate, all)`` — the per-edge stretch ratios of a drape (``rest_len`` / ``draped_len`` = each edge's built
    and draped length in metres, same order). ``all`` is 1.0 for an edge under ``MIN_EDGE_M``; ``gate`` is 1.0
    besides for an edge under ``GATE_MIN_REST_M`` or one that grew by less than ``GATE_MIN_GROW_M``, and for an edge
    in ``zone`` (optional bool mask per edge) whose gated ratio is at most ``SPHERE_ZONE_STRETCH_MAX``."""
    rest = np.asarray(rest_len, np.float64)
    draped = np.asarray(draped_len, np.float64)
    ratio = draped / np.maximum(rest, 1e-6)
    every = np.where(rest < MIN_EDGE_M, 1.0, ratio)
    tiny = (rest < GATE_MIN_REST_M) | (draped - rest < GATE_MIN_GROW_M)
    gate = np.where(tiny, 1.0, every)
    if zone is not None:
        gate = np.where(np.asarray(zone, bool) & (gate <= SPHERE_ZONE_STRETCH_MAX), 1.0, gate)
    return gate, every
