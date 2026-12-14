"""A covered extension part pressed flat against the body under cloth (``drape_collider.flatten``) — pure numpy, no
bpy, so the smoke reads the same function the drape runs (``scripts/smoke_part_press.py``).

Drape world space: z up, the figure faces -y. The part's attach patch is its vertices within ``ATTACH_BAND_M`` of its
rearmost depth (the largest y). Pressed, every vertex keeps ``flatten`` of its forward reach in front of that depth
and lies no lower than the patch's lowest vertex: under trousers the part rests against the body above its root
instead of hanging between the legs, where the seat bridge closes the fork (Dario, 2026-12-14)."""
import numpy as np

#: Depth (m) behind which a part vertex counts to the attach patch.
ATTACH_BAND_M = 0.01


def press_flat(points, flatten):
    """``points`` (N, 3) pressed by ``flatten`` (0 < flatten <= 1); ``flatten`` >= 1 or no points: a copy unchanged."""
    p = np.array(points, dtype=float).reshape(-1, 3)
    if len(p) == 0 or float(flatten) >= 1.0:
        return p
    back = float(p[:, 1].max())
    floor = float(p[p[:, 1] > back - ATTACH_BAND_M, 2].min())
    p[:, 1] = back + (p[:, 1] - back) * float(flatten)
    p[:, 2] = np.maximum(p[:, 2], floor)
    return p
