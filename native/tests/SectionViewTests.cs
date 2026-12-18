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

    private const double Aspect = 2.0;

    [Fact]
    public void RelationFrameCutsThroughRootTipAndOpening()
    {
        // Hand derivation:
        //   root R = (0, 1, 0), tip T = (0.2, 1, 0), opening O = (0.3, 1.1, 0)
        //   axis = T - R = (0.2, 0, 0), toO = O - R = (0.3, 0.1, 0)
        //   axis x toO = (0, 0, 0.2 * 0.1) = (0, 0, 0.02); |axis||toO| sin = 0.02 >= 0.05 * 0.2 * sqrt(0.1) = 0.00316 => a plane
        //   n = (0, 0, 1), up = worldUp = (0, 1, 0) (|up| = 1 >= 0.5), right = up x n = (1, 0, 0);
        //   right · axis / |axis| = 1 > 0 (owner left) => kept
        //   centre = (T + O) / 2 = (0.25, 1.05, 0); half of O - T = (0.05, 0.05, 0)
        //   need = max(0.05, 0.05 / 2) + 0.06 = 0.11 => clamped up to 0.30
        SectionFrame? res = SectionView.RelationFrame(new V3(0, 1, 0), new V3(0.2, 1, 0), new V3(0.3, 1.1, 0), WorldUp, DefaultFallback, Aspect);
        Assert.NotNull(res);
        SectionFrame f = res.Value;
        Near(f.Centre, new V3(0.25, 1.05, 0.0));
        Near(f.Right, new V3(1.0, 0.0, 0.0));
        Near(f.Up, new V3(0.0, 1.0, 0.0));
        Near(f.Back, new V3(0.0, 0.0, 1.0));
        Assert.Equal(0.30, f.HalfHeightM, 12);
        AssertOrthonormalRightHanded(f);
    }

    [Fact]
    public void RelationFrameKeepsTheOwnerLeftAndWidensToShowTipAndOpening()
    {
        // Hand derivation: a vertical part with the opening 1.2 m to its side.
        //   R = (0, 1, 0), T = (0, 1.2, 0), O = (1.2, 1, 0); axis = (0, 0.2, 0), toO = (1.2, 0, 0)
        //   axis x toO = (0.2 * 0 - 0 * 0, 0 * 1.2 - 0 * 0, 0 * 0 - 0.2 * 1.2) = (0, 0, -0.24) => n = (0, 0, -1)
        //   up = (0, 1, 0), right = up x n = (-1, 0, 0); right · axis = 0 (an upright part, below 0.05) => the opening decides:
        //   right · toO = -1.2 < 0 => flip: n = (0, 0, 1), right = (1, 0, 0)
        //   centre = (T + O) / 2 = (0.6, 1.1, 0); half of O - T = (0.6, -0.1, 0)
        //   need = max(|-0.1|, 0.6 / 2) + 0.06 = 0.36 (inside [0.30, 0.60])
        SectionFrame? res = SectionView.RelationFrame(new V3(0, 1, 0), new V3(0, 1.2, 0), new V3(1.2, 1, 0), WorldUp, DefaultFallback, Aspect);
        Assert.NotNull(res);
        SectionFrame f = res.Value;
        Near(f.Centre, new V3(0.6, 1.1, 0.0));
        Near(f.Right, new V3(1.0, 0.0, 0.0));
        Near(f.Up, new V3(0.0, 1.0, 0.0));
        Near(f.Back, new V3(0.0, 0.0, 1.0));
        Assert.Equal(0.36, f.HalfHeightM, 12);
        AssertOrthonormalRightHanded(f);

        // The same with the opening at (3, 1, 0): half of O - T = (1.5, -0.1, 0), need = 1.5 / 2 + 0.06 = 0.81 => 0.60.
        SectionFrame far = SectionView.RelationFrame(new V3(0, 1, 0), new V3(0, 1.2, 0), new V3(3, 1, 0), WorldUp, DefaultFallback, Aspect)!.Value;
        Near(far.Centre, new V3(1.5, 1.1, 0.0));
        Assert.Equal(0.60, far.HalfHeightM, 12);
    }

    [Fact]
    public void RelationFrameFallsBackToTheAxisRuleWhenCollinearOrFlat()
    {
        // Collinear: R = (0, 1, 0), T = (0.2, 1, 0), O = (0.25, 1, 0) => axis x toO = 0.
        //   The axis rule: d = (1, 0, 0), n = d x up = (0, 0, 1), right = (1, 0, 0), up = (0, 1, 0).
        //   centre = (0.225, 1, 0); need = 0.025 / 2 + 0.06 = 0.0725 => 0.30.
        SectionFrame c = SectionView.RelationFrame(new V3(0, 1, 0), new V3(0.2, 1, 0), new V3(0.25, 1, 0), WorldUp, DefaultFallback, Aspect)!.Value;
        Near(c.Centre, new V3(0.225, 1.0, 0.0));
        Near(c.Right, new V3(1.0, 0.0, 0.0));
        Near(c.Up, new V3(0.0, 1.0, 0.0));
        Near(c.Back, new V3(0.0, 0.0, 1.0));
        Assert.Equal(0.30, c.HalfHeightM, 12);

        // Flat: all three at y = 1 => axis x toO = (0.2, 0, 0) x (0.3, 0, 0.2) = (0, -0.04, 0), n = (0, -1, 0): the world's
        //   up has no part in that plane, so it cannot be shown upright => the axis rule again (back = (0, 0, 1) through the
        //   root at z = 0); the point between tip and opening (0.25, 1, 0.1) moved onto it: centre = (0.25, 1, 0).
        SectionFrame flat = SectionView.RelationFrame(new V3(0, 1, 0), new V3(0.2, 1, 0), new V3(0.3, 1, 0.2), WorldUp, DefaultFallback, Aspect)!.Value;
        Near(flat.Centre, new V3(0.25, 1.0, 0.0));
        Near(flat.Right, new V3(1.0, 0.0, 0.0));
        Near(flat.Up, new V3(0.0, 1.0, 0.0));
        Near(flat.Back, new V3(0.0, 0.0, 1.0));
        AssertOrthonormalRightHanded(flat);

        // A degenerate part (tip on the root) has no frame.
        Assert.Null(SectionView.RelationFrame(new V3(0, 1, 0), new V3(0, 1, 0), new V3(1, 1, 0), WorldUp, DefaultFallback, Aspect));
    }

    [Fact]
    public void RelationFrameOwnerSideFollowsThePartNotTheOpening()
    {
        // The opening lies on the root's far side from the tip (a part pointing away from it):
        //   R = (0, 1, 0), T = (0.2, 1.05, 0), O = (-0.3, 1.4, 0); axis = (0.2, 0.05, 0), toO = (-0.3, 0.4, 0)
        //   axis x toO = (0, 0, 0.2 * 0.4 - 0.05 * (-0.3)) = (0, 0, 0.095) => n = (0, 0, 1), up = (0, 1, 0), right = (1, 0, 0)
        //   right · axis / |axis| = 0.2 / sqrt(0.0425) = 0.970 > 0 => kept (the opening alone would have flipped it).
        //   centre = (T + O) / 2 = (-0.05, 1.225, 0); half of O - T = (-0.25, 0.175, 0); need = max(0.175, 0.125) + 0.06 = 0.235 => 0.30
        SectionFrame f = SectionView.RelationFrame(new V3(0, 1, 0), new V3(0.2, 1.05, 0), new V3(-0.3, 1.4, 0), WorldUp, DefaultFallback, Aspect)!.Value;
        Near(f.Right, new V3(1.0, 0.0, 0.0));
        Near(f.Back, new V3(0.0, 0.0, 1.0));
        Near(f.Centre, new V3(-0.05, 1.225, 0.0));
        Assert.Equal(0.30, f.HalfHeightM, 12);
    }

    [Fact]
    public void RelationFrameTooFlatToShowUprightUsesTheAxisRule()
    {
        // R = (0, 1, 0), T = (0.2, 1, 0), O = (0.2, 1.1, 0.2): axis x toO = (0.2, 0, 0) x (0.2, 0.1, 0.2) = (0, -0.04, 0.02)
        //   |.| = sqrt(0.002) => n = (0, -2, 1) / sqrt(5); the world's up inside the plane: |up - n (n · up)| = sqrt(1 - 4/5)
        //   = 0.447 < 0.5 => the axis rule: right (1, 0, 0), up (0, 1, 0), back (0, 0, 1); the point between tip and opening
        //   (0.2, 1.05, 0.1) moved onto z = 0: centre = (0.2, 1.05, 0).
        SectionFrame f = SectionView.RelationFrame(new V3(0, 1, 0), new V3(0.2, 1, 0), new V3(0.2, 1.1, 0.2), WorldUp, DefaultFallback, Aspect)!.Value;
        Near(f.Right, new V3(1.0, 0.0, 0.0));
        Near(f.Up, new V3(0.0, 1.0, 0.0));
        Near(f.Back, new V3(0.0, 0.0, 1.0));
        Near(f.Centre, new V3(0.2, 1.05, 0.0));
    }

    [Fact]
    public void EaseGlidesCentreZoomAndOrientation()
    {
        // from: centre (0, 0, 0), half 0.3; to: centre (1, 0, 1), the same orientation, half 0.5; k = 0.5
        //   centre = (0.5, 0, 0.5); half = 0.4; orientation unchanged.
        var from = new SectionFrame(V3.Zero, new V3(1, 0, 0), new V3(0, 1, 0), new V3(0, 0, 1), 0.3);
        var to = new SectionFrame(new V3(1, 0, 1), new V3(1, 0, 0), new V3(0, 1, 0), new V3(0, 0, 1), 0.5);
        SectionFrame e = SectionView.Ease(from, to, 0.5);
        Near(e.Centre, new V3(0.5, 0.0, 0.5));
        Assert.Equal(0.4, e.HalfHeightM, 12);
        Near(e.Right, to.Right);
        Near(e.Back, to.Back);
        // A cut turned 90 degrees about the vertical: right (0, 0, -1), back (1, 0, 0). Half way = 45 degrees:
        //   right = (cos 45, 0, -sin 45), up = (0, 1, 0), back = (sin 45, 0, cos 45).
        var turned = new SectionFrame(V3.Zero, new V3(0, 0, -1), new V3(0, 1, 0), new V3(1, 0, 0), 0.3);
        SectionFrame half = SectionView.Ease(from, turned, 0.5);
        double c = Math.Sqrt(0.5);
        Near(half.Right, new V3(c, 0.0, -c), 1e-12);
        Near(half.Up, new V3(0.0, 1.0, 0.0), 1e-12);
        Near(half.Back, new V3(c, 0.0, c), 1e-12);
        Assert.Equal(to, SectionView.Ease(from, to, 1.0));
        // 1 - e^(-0.15 / 0.15) = 1 - 1/e
        Assert.Equal(1.0 - 1.0 / Math.E, SectionView.EaseShare(0.15), 12);
        Assert.Equal(0.0, SectionView.EaseShare(0.0));
    }

    [Fact]
    public void LayoutTakesTheFirstCornerNoHudPanelCovers()
    {
        // View 1600 x 900, window 420 x 320, margin 16:
        //   BR (1600 - 420 - 16, 900 - 320 - 16) = (1164, 564); TR (1164, 16); BL (16, 564); TL (16, 16).
        const double vw = 1600, vh = 900, w = 420, h = 320, m = 16;
        Assert.Equal((1164.0, 564.0), SectionViewLayout.CornerAt(SectionCorner.BottomRight, vw, vh, w, h, m));
        Assert.Equal((1164.0, 16.0), SectionViewLayout.CornerAt(SectionCorner.TopRight, vw, vh, w, h, m));
        Assert.Equal((16.0, 564.0), SectionViewLayout.CornerAt(SectionCorner.BottomLeft, vw, vh, w, h, m));
        Assert.Equal((16.0, 16.0), SectionViewLayout.CornerAt(SectionCorner.TopLeft, vw, vh, w, h, m));
        var none = Array.Empty<AnimaNative.Hud.HudRect>();
        Assert.Equal(SectionCorner.BottomRight, SectionViewLayout.FreeCorner(none, vw, vh, w, h, m, null));
        // A panel in the bottom-right (x 1200..1600, y 500..900) covers BR (1164..1584, 564..884), not TR (y 16..336).
        var people = new[] { new AnimaNative.Hud.HudRect(1200, 500, 400, 400) };
        Assert.Equal(SectionCorner.TopRight, SectionViewLayout.FreeCorner(people, vw, vh, w, h, m, null));
        // A right column (x 1100..1600) covers BR and TR => BL.
        var column = new[] { new AnimaNative.Hud.HudRect(1100, 0, 500, 900) };
        Assert.Equal(SectionCorner.BottomLeft, SectionViewLayout.FreeCorner(column, vw, vh, w, h, m, null));
        // A panel that only touches the window's right edge (x = 1584) does not cover it.
        var edge = new[] { new AnimaNative.Hud.HudRect(1584, 0, 16, 900) };
        Assert.Equal(SectionCorner.BottomRight, SectionViewLayout.FreeCorner(edge, vw, vh, w, h, m, null));
        // The current corner stays while it is free (no hop back to BR once the panel is gone).
        Assert.Equal(SectionCorner.TopRight, SectionViewLayout.FreeCorner(none, vw, vh, w, h, m, SectionCorner.TopRight));
        // Every corner covered: none (the window stays where it is).
        Assert.Null(SectionViewLayout.FreeCorner(new[] { new AnimaNative.Hud.HudRect(0, 0, 1600, 900) }, vw, vh, w, h, m, SectionCorner.TopRight));
    }

    [Fact]
    public void LayoutClampsADraggedWindowAndFindsItsTitleBar()
    {
        // (1500, -20) in a 1600 x 900 view: x <= 1600 - 420 = 1180, y >= 0.
        Assert.Equal((1180.0, 0.0), SectionViewLayout.Clamp(1500, -20, 1600, 900, 420, 320));
        Assert.Equal((300.0, 200.0), SectionViewLayout.Clamp(300, 200, 1600, 900, 420, 320));
        // Window at (1164, 564), title bar 24 px: y 564..588 (bottom edge outside), x 1164..1584.
        Assert.True(SectionViewLayout.OnTitleBar(1170, 570, 1164, 564, 420, 24));
        Assert.False(SectionViewLayout.OnTitleBar(1170, 588, 1164, 564, 420, 24));
        Assert.False(SectionViewLayout.OnTitleBar(1163, 570, 1164, 564, 420, 24));
        Assert.False(SectionViewLayout.OnTitleBar(1584, 570, 1164, 564, 420, 24));
    }
}
