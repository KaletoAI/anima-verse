using System;
using System.Collections.Generic;
using AnimaNative.Figures;
using Xunit;

namespace AnimaNative.Tests;

public sealed class SectionViewTests
{
    private const double Tol = 1e-12;
    private static readonly V3 WorldUp = new(0.0, 1.0, 0.0);
    private static readonly V3 DefaultFallback = new(0.0, 0.0, 1.0);

    private static void Near(V3 got, V3 want, double tol = Tol)
    {
        Assert.True(double.IsFinite(got.X) && Math.Abs(got.X - want.X) <= tol,
            $"X: got {got.X}, want {want.X}");
        Assert.True(double.IsFinite(got.Y) && Math.Abs(got.Y - want.Y) <= tol,
            $"Y: got {got.Y}, want {want.Y}");
        Assert.True(double.IsFinite(got.Z) && Math.Abs(got.Z - want.Z) <= tol,
            $"Z: got {got.Z}, want {want.Z}");
    }

    private static void AssertOrthonormalRightHanded(SectionFrame f)
    {
        Assert.InRange(Math.Abs(f.Right.Length() - 1.0), 0.0, Tol);
        Assert.InRange(Math.Abs(f.Up.Length() - 1.0), 0.0, Tol);
        Assert.InRange(Math.Abs(f.Back.Length() - 1.0), 0.0, Tol);
        Assert.InRange(Math.Abs(f.Right.Dot(f.Up)), 0.0, Tol);
        Assert.InRange(Math.Abs(f.Right.Dot(f.Back)), 0.0, Tol);
        Assert.InRange(Math.Abs(f.Up.Dot(f.Back)), 0.0, Tol);
        Near(f.Right.Cross(f.Up), f.Back);
    }

    [Fact]
    public void HorizontalSingleSegmentProducesHandDerivedFrame()
    {
        // Hand derivation:
        //   A = (0, 1, 0), B = (0.2, 1, 0), worldUp = (0, 1, 0)
        //   d = normalize((0.2, 0, 0)) = (1, 0, 0)
        //   n = normalize((1, 0, 0) x (0, 1, 0)) = (0, 0, 1)
        //   centre = (0.1, 1, 0)
        //   up = worldUp (already in the plane) = (0, 1, 0), right = up x n = (0, 1, 0) x (0, 0, 1) = (1, 0, 0), back = (0, 0, 1)
        var segs = new List<(V3 A, V3 B, double R)>
        {
            (new V3(0.0, 1.0, 0.0), new V3(0.2, 1.0, 0.0), 0.02),
        };

        SectionFrame? res = SectionView.Frame(segs, WorldUp, DefaultFallback);
        Assert.NotNull(res);
        SectionFrame f = res.Value;

        Near(f.Centre, new V3(0.1, 1.0, 0.0));
        Near(f.Right, new V3(1.0, 0.0, 0.0));
        Near(f.Up, new V3(0.0, 1.0, 0.0));
        Near(f.Back, new V3(0.0, 0.0, 1.0));
        Assert.Equal(0.30, f.HalfHeightM, 12);
        AssertOrthonormalRightHanded(f);
    }

    [Fact]
    public void VerticalAxisUsesFallbackSideAndStaysOrthonormalRightHanded()
    {
        // Hand derivation:
        //   A = (0, 1, 0), B = (0, 1.2, 0) => d = (0, 1, 0), |d x worldUp| = 0 < 0.05
        //   fallbackSide = (0, 0, 1) => n = (0, 0, 1), up = worldUp = (0, 1, 0) (the picture stays upright),
        //   right = up x n = (0, 1, 0) x (0, 0, 1) = (1, 0, 0), back = right x up = (0, 0, 1).
        var segs = new List<(V3 A, V3 B, double R)>
        {
            (new V3(0.0, 1.0, 0.0), new V3(0.0, 1.2, 0.0), 0.02),
        };

        SectionFrame? res = SectionView.Frame(segs, WorldUp, new V3(0.0, 0.0, 1.0), halfHeightM: 0.25);
        Assert.NotNull(res);
        SectionFrame f = res.Value;

        Near(f.Centre, new V3(0.0, 1.1, 0.0));
        Near(f.Right, new V3(1.0, 0.0, 0.0));
        Near(f.Up, new V3(0.0, 1.0, 0.0));
        Near(f.Back, new V3(0.0, 0.0, 1.0));
        Assert.Equal(0.25, f.HalfHeightM, 12);
        AssertOrthonormalRightHanded(f);
    }

    [Fact]
    public void NearlyVerticalAxisKeepsTheFallbackSideWithoutFlipping()
    {
        // Hand derivation:
        //   span = (-0.004, 0.2, 0) => d = (-0.02, 1, 0) / sqrt(1.0004), |d x (0,1,0)| = 0.02 / sqrt(1.0004) < 0.05 => fallback
        //   fallbackSide = (0, 0, 1), fallbackSide · d = 0 => n = (0, 0, 1)
        //   up = worldUp = (0, 1, 0), right = up x n = (1, 0, 0), back = (0, 0, 1) — the same frame as the exactly
        //   vertical axis: a small tilt across the vertical must not mirror the picture.
        var segs = new List<(V3 A, V3 B, double R)>
        {
            (new V3(0.0, 1.0, 0.0), new V3(-0.004, 1.2, 0.0), 0.02),
        };

        SectionFrame? res = SectionView.Frame(segs, WorldUp, new V3(0.0, 0.0, 1.0));
        Assert.NotNull(res);
        SectionFrame f = res.Value;

        Near(f.Centre, new V3(-0.002, 1.1, 0.0));
        Near(f.Right, new V3(1.0, 0.0, 0.0));
        Near(f.Up, new V3(0.0, 1.0, 0.0));
        Near(f.Back, new V3(0.0, 0.0, 1.0));
        AssertOrthonormalRightHanded(f);
    }

    [Fact]
    public void TiltedAxisKeepsThePictureUpright()
    {
        // Hand derivation: an axis rising at 30 degrees in the XY plane.
        //   A = (0, 1, 0), B = (0.2 cos30, 1 + 0.2 sin30, 0) = (0.17320508075688773, 1.1, 0)
        //   d = (cos30, 0.5, 0); d x worldUp = (0, 0, cos30) => n = (0, 0, 1)
        //   up = worldUp = (0, 1, 0) (not the axis' normal), right = up x n = (1, 0, 0) = the horizontal part of d,
        //   back = (0, 0, 1); centre = (0.08660254037844387, 1.05, 0).
        var segs = new List<(V3 A, V3 B, double R)>
        {
            (new V3(0.0, 1.0, 0.0), new V3(0.17320508075688773, 1.1, 0.0), 0.02),
        };

        SectionFrame? res = SectionView.Frame(segs, WorldUp, DefaultFallback);
        Assert.NotNull(res);
        SectionFrame f = res.Value;

        Near(f.Centre, new V3(0.08660254037844387, 1.05, 0.0));
        Near(f.Right, new V3(1.0, 0.0, 0.0));
        Near(f.Up, new V3(0.0, 1.0, 0.0));
        Near(f.Back, new V3(0.0, 0.0, 1.0));
        AssertOrthonormalRightHanded(f);
    }

    [Fact]
    public void VerticalAxisWithCollinearFallbackReturnsNull()
    {
        var segs = new List<(V3 A, V3 B, double R)>
        {
            (new V3(0.0, 1.0, 0.0), new V3(0.0, 1.2, 0.0), 0.02),
        };

        Assert.Null(SectionView.Frame(segs, WorldUp, new V3(0.0, 3.0, 0.0)));
        Assert.Null(SectionView.Frame(segs, WorldUp, V3.Zero));
    }

    [Fact]
    public void EmptyAndZeroOrTinyLengthChainsReturnNull()
    {
        Assert.Null(SectionView.Frame(Array.Empty<(V3 A, V3 B, double R)>(), WorldUp, DefaultFallback));

        var zero = new List<(V3 A, V3 B, double R)>
        {
            (new V3(1.0, 2.0, 3.0), new V3(1.0, 2.0, 3.0), 0.02),
        };
        Assert.Null(SectionView.Frame(zero, WorldUp, DefaultFallback));

        // Two bent segments that return within < 1e-4 m of firstSegment.A also degenerate.
        var folded = new List<(V3 A, V3 B, double R)>
        {
            (new V3(0.0, 1.0, 0.0), new V3(0.1, 1.0, 0.0), 0.02),
            (new V3(0.1, 1.0, 0.0), new V3(5e-5, 1.0, 0.0), 0.02),
        };
        Assert.Null(SectionView.Frame(folded, WorldUp, DefaultFallback));
    }

    [Fact]
    public void TwoSegmentBentChainUsesFirstAAndLastB()
    {
        // Hand derivation:
        //   seg 0: A0 = (0, 1, 0) -> B0 = (0.12, 1.08, 0.02)
        //   seg 1: A1 = (0.12, 1.08, 0.02) -> B1 = (0.3, 1.0, 0.4)
        //   span = B1 - A0 = (0.3, 0, 0.4), length = 0.5 => d = (0.6, 0, 0.8)
        //   centre = (A0 + B1) / 2 = (0.15, 1.0, 0.2)
        //   d x worldUp = (0.6, 0, 0.8) x (0, 1, 0) = (-0.8, 0, 0.6) (already unit)
        //   up = worldUp = (0, 1, 0), right = up x n = (0, 1, 0) x (-0.8, 0, 0.6) = (0.6, 0, 0.8), back = (-0.8, 0, 0.6).
        var segs = new List<(V3 A, V3 B, double R)>
        {
            (new V3(0.0, 1.0, 0.0), new V3(0.12, 1.08, 0.02), 0.025),
            (new V3(0.12, 1.08, 0.02), new V3(0.3, 1.0, 0.4), 0.020),
        };

        SectionFrame? res = SectionView.Frame(segs, WorldUp, DefaultFallback);
        Assert.NotNull(res);
        SectionFrame f = res.Value;

        Near(f.Centre, new V3(0.15, 1.0, 0.2));
        Near(f.Right, new V3(0.6, 0.0, 0.8));
        Near(f.Up, new V3(0.0, 1.0, 0.0));
        Near(f.Back, new V3(-0.8, 0.0, 0.6));
        AssertOrthonormalRightHanded(f);
    }
}
