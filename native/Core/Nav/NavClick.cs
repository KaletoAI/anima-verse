using System;
using AnimaNative.Overview;
using AnimaNative.Scatter;

namespace AnimaNative.Nav;

/// <summary>
/// The avatar's ground click (plan 2026-11-25-client-ausfuehrung-e2, Task 6): where a view ray meets a floor plane or
/// the ground. The ray direction need not be normalised — the hit point does not depend on its length.
/// Hand derivations: tests/NavClickTests.cs.
/// </summary>
public static class NavClick
{
    /// <summary>
    /// The ray <c>origin + t·dir</c> cut with the plane <c>y = planeY</c>: <c>t = (planeY − origin.Y) / dir.Y</c>.
    /// <c>null</c> when the ray does not point down (<c>dir.Y ≥ −1e-6</c>) or the plane lies behind it (<c>t ≤ 0</c>).
    /// </summary>
    public static P2? FloorHit(Vec3 origin, Vec3 dir, double planeY)
    {
        if (!(dir.Y < -1e-6))
            return null;
        double t = (planeY - origin.Y) / dir.Y;
        if (!(t > 0))
            return null;
        return new P2(origin.X + t * dir.X, origin.Z + t * dir.Z);
    }

    /// <summary>
    /// Where the ray meets the ground <c>y = groundAt(x, z)</c>: the march of <see cref="OverviewControl.HitTerrain"/>
    /// (terrain look stage 2 — a click on a mountain flank, even above eye level, lands under the cursor). When the
    /// march finds no crossing (the eye under the ground, or nothing within its reach) the two cuts of review N-W5
    /// answer: first the plane <c>y = firstY</c> (h1), then the plane at the ground height under h1; <c>null</c> when
    /// either cut is <c>null</c>.
    /// </summary>
    public static P2? GroundHit(Vec3 origin, Vec3 dir, double firstY, Func<double, double, double> groundAt)
    {
        if (OverviewControl.HitTerrain(origin, dir, groundAt) is { } hit)
            return new P2(hit.X, hit.Z);
        if (FloorHit(origin, dir, firstY) is not { } h1)
            return null;
        return FloorHit(origin, dir, groundAt(h1.X, h1.Z));
    }
}
