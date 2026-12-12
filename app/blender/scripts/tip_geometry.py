"""Pure tip-placement helpers of ``extension_bones.py`` (no bpy, testable outside Blender).

``marker_fits_outline`` — whether a colour-marker pair lies on the measured chest outline.
``front_offset`` — a tip offset as an exact front-view move, put back onto the skin.
"""
import math

# A colour marker farther than this share of the outline circle's radius from its centre (front plane) is no tip
# marker, nor is one lower than this share of the outline's height above its bottom. Live case (2026-12-10): markers at
# z 1.154 / 1.159 under an outline from 1.171 to 1.301 (radius 69 mm), ~79 mm from the centre — the reddish shadow in
# the crease under the chest. A real marker lies near the centre (on five marked models 15 mm medial and 8 mm below
# it), far inside both limits.
MARKER_OUTLINE_MAX_SHARE = .6
MARKER_OUTLINE_LOW_SHARE = .25

# Metres in front of the start point the offset ray starts from (an arm or hair farther in front is never hit).
FRONT_OFFSET_RAY_LEAD_M = .08


def marker_fits_outline(markers, outline):
    """``markers`` = ``[(d, z), ...]`` in side coordinates (``d`` = distance from the midline), ``outline`` =
    ``outline_locate``'s dict (``centre`` [d, z], ``circle`` [d, z, radius] — the crease circle, ``bottom``, ``top``)
    -> ``(ok, note)``; ``note`` names the first marker that fails, ``''`` when all fit. (2026-12-13: it read a
    ``radius`` key the outline never carried — every marked chest whose outline was found raised ``KeyError`` and the
    whole tip group showed "not found", Glut's base basef75704d8.)"""
    cd,cz = float(outline['centre'][0]),float(outline['centre'][1])
    radius = float(outline['circle'][2])
    bottom,top = float(outline['bottom']),float(outline['top'])
    limit = MARKER_OUTLINE_MAX_SHARE*radius
    low = bottom+MARKER_OUTLINE_LOW_SHARE*(top-bottom)
    for d,z in markers:
        distance = math.hypot(float(d)-cd,float(z)-cz)
        if distance > limit:
            return False,'colour marker %.0f mm from the outline centre > %.0f mm' % (distance*1000,limit*1000)
        if float(z) < low:
            return False,'colour marker %.0f mm below the outline\'s lower quarter' % ((low-float(z))*1000)
    return True,''


def front_offset(ray, nearest, start, side, up, out):
    """Move ``start`` exactly ``up`` metres up (+Z) and ``out`` metres away from the midline (``side`` * X) in the
    front view, then put it back on the skin: ``ray(origin, direction)`` -> hit point or None, cast toward +Y from
    ``FRONT_OFFSET_RAY_LEAD_M`` in front of ``start``; a miss takes ``nearest(point)`` -> (point, normal) of the
    moved point. Points are 3-sequences; returns ``(point, normal)`` from ``nearest`` at the hit."""
    x,y,z = float(start[0])+side*out,float(start[1]),float(start[2])+up
    hit = ray((x,y-FRONT_OFFSET_RAY_LEAD_M,z),(0.,1.,0.))
    return nearest(hit if hit is not None else (x,y,z))
