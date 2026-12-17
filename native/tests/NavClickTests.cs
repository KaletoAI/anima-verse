using AnimaNative.Nav;
using AnimaNative.Overview;
using AnimaNative.Scatter;
using Xunit;

namespace AnimaNative.Tests;

/// <summary>
/// The ground click of plan E2 Task 6 (<see cref="NavClick"/>), every value derived by hand:
///
///   ray o = (98, 10, 5), d = (0, −10, −6) (not normalised; the hit does not depend on the length of d);
///   FloorHit(planeY 0): t = (0 − 10) / −10 = 1   → (98 + 0, 5 − 6·1)   = (98, −1);
///   FloorHit(planeY 3): t = (3 − 10) / −10 = 0.7 → (98, 5 − 6·0.7)     = (98, 0.8);
///   d = (0, 0, −1): dir.Y = 0 ≥ −1e-6 → null; o = (98, −1, 5) below the plane y 0 with d down: t = (0 + 1) / −10 &lt; 0 → null;
///   GroundHit on the slope groundAt(x, z) = −0.5·z (terrain look stage 2: the TRUE intersection, no longer one
///   correction step): y(t) = 10 − 10t, z(t) = 5 − 6t, ground −0.5·z = −2.5 + 3t → 10 − 10t = −2.5 + 3t → t = 12.5/13
///   → z = 5 − 75/13 = −10/13 → (98, −0.769230769…); on flat ground (groundAt ≡ 0) GroundHit = FloorHit(0) = (98, −1);
///   a flank ABOVE eye level: o = (0, 10, 0), d = (0, 0.5, −1), groundAt = −2·z: 10 + 0.5s = 2s → s = 20/3
///   → (0, −20/3) — the plane cuts cannot answer (d.Y > 0); an eye UNDER the ground (groundAt ≡ 20) falls back to
///   the two cuts: FloorHit(0) = (98, −1), then the plane 20 above the eye → null.
/// </summary>
public class NavClickTests
{
    private static readonly Vec3 O = new(98, 10, 5), D = new(0, -10, -6);

    private static void AssertHit(P2? got, double x, double z)
    {
        Assert.NotNull(got);
        Assert.Equal(x, got!.Value.X, 9);
        Assert.Equal(z, got.Value.Z, 9);
    }

    [Fact]
    public void FloorHitAtGroundLevel() => AssertHit(NavClick.FloorHit(O, D, 0), 98, -1);

    [Fact]
    public void FloorHitAtTheLoft() => AssertHit(NavClick.FloorHit(O, D, 3), 98, 0.8);

    [Fact]
    public void FloorHitScaleFree() => AssertHit(NavClick.FloorHit(O, new Vec3(0, -5, -3), 3), 98, 0.8);

    [Fact]
    public void HorizontalRayMisses() => Assert.Null(NavClick.FloorHit(O, new Vec3(0, 0, -1), 0));

    [Fact]
    public void PlaneBehindTheRayMisses() => Assert.Null(NavClick.FloorHit(new Vec3(98, -1, 5), D, 0));

    [Fact]
    public void GroundHitOnASlope() => AssertHit(NavClick.GroundHit(O, D, 0, (_, z) => -0.5 * z), 98, -10.0 / 13.0);

    [Fact]
    public void GroundHitOnAFlankAboveEyeLevel()
        => AssertHit(NavClick.GroundHit(new Vec3(0, 10, 0), new Vec3(0, 0.5, -1), 10, (_, z) => -2 * z), 0, -20.0 / 3.0);

    [Fact]
    public void GroundHitWithTheEyeUnderTheGroundFallsBackToTheCuts()
        => Assert.Null(NavClick.GroundHit(O, D, 0, (_, _) => 20));

    [Fact]
    public void GroundHitOnFlatGroundIsTheFloorHit() => AssertHit(NavClick.GroundHit(O, D, 0, (_, _) => 0), 98, -1);

    [Fact]
    public void GroundHitMissesWhenTheFirstCutMisses() => Assert.Null(NavClick.GroundHit(O, new Vec3(0, 0, -1), 0, (_, _) => 0));
}
