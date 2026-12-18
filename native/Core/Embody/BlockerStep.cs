using System;
using System.Collections.Generic;
using AnimaNative.Scatter;

namespace AnimaNative.Embody;

/// <summary>
/// B6b fix round 2: the renderer-free parts of the avatar's hard-blocker step (<c>PlayerSteering.Step</c>). Hand
/// derivations: native/fixtures/README.md, section "Hard walk blockers, overlays and navmesh boxes (B6b)".
/// </summary>
public static class BlockerStep
{
    /// <summary>
    /// The step of an avatar standing INSIDE a blocker, clamped against the other blockers
    /// (<see cref="WalkBlockers.Segments"/> with <c>excludeContaining: from</c>) before any point probe: the long step is
    /// walked in equal parts of at most <paramref name="maxLead"/> (the 60 Hz lead <c>PlayerSteering.MinLead</c>), each
    /// clamped from the last one's result by <see cref="Collide.ClampStepAgainstWalls"/>. One clamp of the whole step is
    /// not enough: a step that crosses a wall head-on slides along it by zero and comes back as <paramref name="from"/>
    /// (README B7b), whereas a part that ends short of the wall is pushed out to the radius line. Every part's chord is
    /// checked by the clamp, so the chain never crosses a wall.
    /// </summary>
    public static P2 ClampInLeads(P2 from, P2 to, IReadOnlyList<WallSegment> segments, double radius, double maxLead)
    {
        if (segments.Count == 0) return to;
        double dx = to.X - from.X, dz = to.Z - from.Z, len = double.Hypot(dx, dz);
        if (!(len > 1e-12) || !(maxLead > 0)) return Collide.ClampStepAgainstWalls(from, to, segments, radius);
        int parts = Math.Max(1, (int)Math.Ceiling(len / maxLead - 1e-9));
        double ux = dx / len, uz = dz / len, part = len / parts;
        var cur = from;
        for (int i = 0; i < parts; i++)
        {
            var next = Collide.ClampStepAgainstWalls(cur, new P2(cur.X + ux * part, cur.Z + uz * part), segments, radius);
            if (next == cur) break;   // held: the later parts start from the same point and would be held too
            cur = next;
        }
        return cur;
    }

    /// <summary>
    /// The secondary clamp of a step that leaves a place against the blockers active OUTSIDE places runs only when the
    /// step leaves a place (<paramref name="fromInPlace"/>) for open ground: a target in ANY place — the same, a nested or
    /// a neighbouring footprint — is judged with that place's <c>inside_places</c> rule by the in-place clamp.
    /// </summary>
    public static bool ClampsPlaceExit(bool fromInPlace, bool targetInAnyPlace) => fromInPlace && !targetInAnyPlace;
}
