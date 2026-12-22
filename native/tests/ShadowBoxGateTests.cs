using System;
using AnimaNative.Sky;
using Xunit;

namespace AnimaNative.Tests;

/// <summary>
/// Task 26c: the browser's shadow-caster prism (<see cref="ShadowBoxGate"/>). Hand derivation at the noon offset
/// (0, 80, 25) around the origin:
///   z = (0, 80, 25)/√7025 = (0, 0.954480, 0.298275); x = normalize((0,1,0) × z) = (1, 0, 0); y = z × x = (0, 0.298275, −0.954480);
///   |offset| = √7025 = 83.815273; with the 8 m margin: half 78, z from 83.815273 − 300 − 8 = −224.184727 to
///   83.815273 − 0.5 + 8 = 91.315273.
/// </summary>
public class ShadowBoxGateTests
{
    private static readonly (double, double, double) Zero = (0, 0, 0);
    private static readonly ShadowBoxGate.Box Noon = ShadowBoxGate.Of(Zero, (0, 80, 25));

    private static bool Point((double, double, double) c) => ShadowBoxGate.Overlaps(Noon, c, Zero, Zero, Zero);

    [Fact]
    public void PrismOfTheNoonSun()
    {
        Assert.Equal(78, Noon.Half, 12);
        Assert.Equal(-224.184727, Noon.ZLo, 6);
        Assert.Equal(91.315273, Noon.ZHi, 6);
        Assert.Equal(1, Noon.Basis.X.X, 12);
        Assert.Equal(-0.954480, Noon.Basis.Y.Z, 6);
    }

    /// <summary>Along x: a point at 77.9 m is in, 78.1 m is out; a box at 80 m with a 3 m half-axis reaches 77 m: in.</summary>
    [Fact]
    public void LightPlaneXEdge()
    {
        Assert.True(Point((77.9, 0, 0)));
        Assert.False(Point((78.1, 0, 0)));
        Assert.False(Point((-78.1, 0, 0)));
        Assert.True(ShadowBoxGate.Overlaps(Noon, (80, 0, 0), (3, 0, 0), Zero, Zero));
    }

    /// <summary>On the ground towards +z: y = −0.954480·z, so 80 m → −76.358 (in) and 100 m → −95.448 (out).</summary>
    [Fact]
    public void GroundAlongTheSunsDirectionIsStretched()
    {
        Assert.True(Point((0, 0, 80)));
        Assert.False(Point((0, 0, 100)));
    }

    /// <summary>
    /// Towards the sun: a point at 95 m along z is above the near plane (95 &gt; 91.315), but a box with a 5 m half-axis
    /// up (radius on z: 0.954480·5 = 4.772) reaches 90.228: in. 230 m the other way is beyond the far plane.
    /// </summary>
    [Fact]
    public void NearAndFarAlongTheLight()
    {
        var z = Noon.Basis.Z;
        Assert.False(Point((z.X * 95, z.Y * 95, z.Z * 95)));
        Assert.True(ShadowBoxGate.Overlaps(Noon, (z.X * 95, z.Y * 95, z.Z * 95), Zero, (0, 5, 0), Zero));
        Assert.False(Point((-z.X * 230, -z.Y * 230, -z.Z * 230)));
        Assert.True(Point((-z.X * 220, -z.Y * 220, -z.Z * 220)));
    }

    /// <summary>
    /// The re-evaluation threshold: 3 m along x stays, 4.5 m moves; 4.5 m along world z is 4.295 m along y: moves;
    /// 4.5 m straight up is 1.342 m along y: stays.
    /// </summary>
    [Fact]
    public void MovedOnlyBeyondFourMetresInTheLightPlane()
    {
        Assert.False(ShadowBoxGate.Moved(Noon, (3, 0, 0)));
        Assert.True(ShadowBoxGate.Moved(Noon, (4.5, 0, 0)));
        Assert.True(ShadowBoxGate.Moved(Noon, (0, 0, 4.5)));
        Assert.False(ShadowBoxGate.Moved(Noon, (0, 4.5, 0)));
    }

    /// <summary>The margin keeps the browser's own ±70 m box inside the gate while the centre moves up to 4 m: 70 + 4 ≤ 78.</summary>
    [Fact]
    public void MarginCoversTheMoveThreshold()
        => Assert.True(ShadowSnap.HalfM + ShadowBoxGate.MoveM <= ShadowSnap.HalfM + ShadowBoxGate.MarginM);

    private static double Dot((double X, double Y, double Z) a, (double X, double Y, double Z) b) => a.X * b.X + a.Y * b.Y + a.Z * b.Z;

    /// <summary>
    /// A turn of the noon sun about the world's x axis by φ: (0, 80·cos φ − 25·sin φ, 25·cos φ + 80·sin φ). 0.39° stays, 0.41°
    /// turns, either way. The same direction at half and at double length is no turn.
    /// </summary>
    [Fact]
    public void TurnedOnlyBeyondTheAngleAndNeverByLength()
    {
        static (double, double, double) By(double deg)
        {
            var (s, c) = Math.SinCos(deg * Math.PI / 180);
            return (0, 80 * c - 25 * s, 25 * c + 80 * s);
        }
        Assert.False(ShadowBoxGate.Turned(Noon, By(0.39)));
        Assert.False(ShadowBoxGate.Turned(Noon, By(-0.39)));
        Assert.True(ShadowBoxGate.Turned(Noon, By(0.41)));
        Assert.True(ShadowBoxGate.Turned(Noon, By(-0.41)));
        Assert.False(ShadowBoxGate.Turned(Noon, (0, 40, 12.5)));
        Assert.False(ShadowBoxGate.Turned(Noon, (0, 160, 50)));
    }

    /// <summary>
    /// The margin holds everything at once: 4 m of centre move, 0.75 m of a walking caster (1.5 m/s · 0.5 s) and the turn.
    /// By hand at noon: far end 300 − 83.815 = 216.185 m, roll 70 · 80/25 = 224 m, together 440.185 · 0.4° (0.00698132) =
    /// 3.0731 m; 4 + 0.75 + 3.0731 = 7.8231 ≤ 8.
    /// Then the real box for the whole day: from every quarter of a degree of sun angle on by the largest turn that is still
    /// no pass, both ways, the eight corners of the browser's box in the axes of the last pass. The largest shift is the
    /// noon one; along the light, where the centre's move is not a matter of the turn, the ends stay within 2 m.
    /// </summary>
    [Fact]
    public void MarginCoversMoveWalkerAndTurnTogether()
    {
        const double walker = 1.5 * ShadowBoxGate.RefreshS;
        double hand = (300 - Math.Sqrt(7025) + 70 * 80 / 25.0) * ShadowBoxGate.TurnDeg * Math.PI / 180;
        Assert.Equal(3.0731, hand, 4);
        Assert.True(ShadowBoxGate.MoveM + walker + hand <= ShadowBoxGate.MarginM);

        double plane = 0, along = 0;
        for (int i = 0; i < 1440; i++)
            foreach (int way in new[] { -1, 1 })
            {
                double from = i * Math.PI / 720, lo = 0, hi = 0.05;
                var last = ShadowBoxGate.Of(Zero, StageLight.SunOffset(from), 0);
                // Where the turn has not reached the angle after 2.9° of sun (it stands still at sunrise), take that 2.9°.
                if (!ShadowBoxGate.Turned(last, StageLight.SunOffset(from + way * hi))) lo = hi;
                for (int k = 0; k < 30 && lo < hi; k++)
                {
                    double mid = (lo + hi) / 2;
                    if (ShadowBoxGate.Turned(last, StageLight.SunOffset(from + way * mid))) hi = mid;
                    else lo = mid;
                }
                var now = ShadowBoxGate.Of(Zero, StageLight.SunOffset(from + way * lo), 0);
                foreach (double u in new[] { -now.Half, now.Half })
                    foreach (double v in new[] { -now.Half, now.Half })
                        foreach (double w in new[] { now.ZLo, now.ZHi })
                        {
                            var p = (u * now.Basis.X.X + v * now.Basis.Y.X + w * now.Basis.Z.X, u * now.Basis.X.Y + v * now.Basis.Y.Y + w * now.Basis.Z.Y,
                                     u * now.Basis.X.Z + v * now.Basis.Y.Z + w * now.Basis.Z.Z);
                            plane = Math.Max(plane, Math.Max(Math.Abs(Dot(p, last.Basis.X)), Math.Abs(Dot(p, last.Basis.Y))) - last.Half);
                            double z = Dot(p, last.Basis.Z);
                            along = Math.Max(along, Math.Max(last.ZLo - z, z - last.ZHi));
                        }
            }
        Assert.InRange(plane, 3.0, hand);
        Assert.True(ShadowBoxGate.MoveM + walker + plane <= ShadowBoxGate.MarginM, $"{plane}");
        Assert.InRange(along, 0, 2);
    }
}
