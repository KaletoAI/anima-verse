using System;
using System.Collections.Generic;
using AnimaNative.Effects;
using AnimaNative.Figures;
using AnimaNative.Orders;
using AnimaNative.Overview;
using Xunit;

namespace AnimaNative.Tests;

public sealed class DropletSurfaceTests
{
    private static FinaleEffect MakeEffect(
        IReadOnlyList<double>? pulsesS = null,
        int count = 1,
        V3? axis = null,
        double speedMS = 0.1,
        double decay = 1.0,
        double spreadDeg = 0.0,
        double sizeM = 0.006,
        double stickS = 20.0,
        double runM = 0.0)
        => new(
            "droplets",
            "mixamorig:RightHand",
            axis ?? new V3(0, -1, 0),
            pulsesS ?? new[] { 0.0 },
            count,
            speedMS,
            decay,
            spreadDeg,
            sizeM,
            "#ffffff",
            0.8,
            stickS,
            runM);

    private sealed class SingleTriangleSurfaces : IDropletSurfaces
    {
        public string Figure { get; }
        public bool HasSurface { get; set; } = true;
        public bool CastEnabled { get; set; } = true;
        public bool TriangleExists { get; set; } = true;
        public V3 A { get; set; }
        public V3 B { get; set; }
        public V3 C { get; set; }
        public (V3 Center, double Radius)? FigureBounds { get; set; }
        public int CastCalls { get; private set; }

        public SingleTriangleSurfaces(string figure, V3 a, V3 b, V3 c)
        {
            Figure = figure;
            A = a;
            B = b;
            C = c;
        }

        public void Translate(V3 delta)
        {
            A += delta;
            B += delta;
            C += delta;
        }

        public bool Has(string figure) => HasSurface && string.Equals(figure, Figure, StringComparison.Ordinal);

        public (V3 Center, double Radius)? Bounds(string figure) => Has(figure) ? FigureBounds : null;

        public (double U, V3 Point, V3 Normal, SurfaceAnchor Anchor)? Cast(string figure, V3 p0, V3 p1)
        {
            CastCalls++;
            if (!CastEnabled || !Has(figure) || !TriangleExists)
                return null;
            if (DropletSurfaceMath.SegmentTriangleFront(p0, p1, A, B, C, clockwiseFront: true) is not { } hit)
                return null;
            var point = DropletSurfaceMath.AnchorPoint(A, B, C, hit.W0, hit.W1, hit.W2);
            var normal = DropletSurfaceMath.OutwardNormal(A, B, C, clockwiseFront: true);
            var anchor = new SurfaceAnchor(figure, 0, 0, 0, 1, 2, hit.W0, hit.W1, hit.W2);
            return (hit.U, point, normal, anchor);
        }

        public (V3 A, V3 B, V3 C)? Triangle(SurfaceAnchor anchor)
        {
            if (!TriangleExists || !Has(anchor.Figure) || anchor.Mesh != 0 || anchor.Surface != 0)
                return null;
            return (A, B, C);
        }
    }

    private sealed class TwoTriangleSlopeSurfaces : IDropletSurfaces
    {
        public string Figure { get; }
        public (V3 A, V3 B, V3 C) Upper { get; }
        public (V3 A, V3 B, V3 C) Lower { get; }
        public int CastCalls { get; private set; }

        public TwoTriangleSlopeSurfaces(string figure, (V3 A, V3 B, V3 C) upper, (V3 A, V3 B, V3 C) lower)
        {
            Figure = figure;
            Upper = upper;
            Lower = lower;
        }

        public bool Has(string figure) => string.Equals(figure, Figure, StringComparison.Ordinal);

        public (V3 Center, double Radius)? Bounds(string figure) => null;

        public (double U, V3 Point, V3 Normal, SurfaceAnchor Anchor)? Cast(string figure, V3 p0, V3 p1)
        {
            CastCalls++;
            if (!Has(figure))
                return null;

            (double U, V3 Point, V3 Normal, SurfaceAnchor Anchor)? best = null;
            TestTriangle(figure, p0, p1, Upper.A, Upper.B, Upper.C, 0, 1, 2, ref best);
            TestTriangle(figure, p0, p1, Lower.A, Lower.B, Lower.C, 3, 4, 5, ref best);
            return best;
        }

        private static void TestTriangle(
            string figure, V3 p0, V3 p1, V3 a, V3 b, V3 c, int i0, int i1, int i2,
            ref (double U, V3 Point, V3 Normal, SurfaceAnchor Anchor)? best)
        {
            if (DropletSurfaceMath.SegmentTriangleFront(p0, p1, a, b, c, clockwiseFront: true) is not { } hit)
                return;
            if (best is { } prev && !(hit.U < prev.U))
                return;
            V3 pt = DropletSurfaceMath.AnchorPoint(a, b, c, hit.W0, hit.W1, hit.W2);
            V3 nrm = DropletSurfaceMath.OutwardNormal(a, b, c, clockwiseFront: true);
            best = (hit.U, pt, nrm, new SurfaceAnchor(figure, 0, 0, i0, i1, i2, hit.W0, hit.W1, hit.W2));
        }

        public (V3 A, V3 B, V3 C)? Triangle(SurfaceAnchor anchor)
        {
            if (!Has(anchor.Figure) || anchor.Mesh != 0 || anchor.Surface != 0)
                return null;
            if (anchor.I0 == 0 && anchor.I1 == 1 && anchor.I2 == 2)
                return Upper;
            if (anchor.I0 == 3 && anchor.I1 == 4 && anchor.I2 == 5)
                return Lower;
            return null;
        }
    }

    [Fact]
    public void SegmentTriangleFrontRespectsWindingAndRejectsBackFace()
    {
        // Hand derivation:
        //   Triangle: a = (0, 0, 0), b = (0, 0, 1), c = (1, 0, 0).
        //   With clockwiseFront = true:
        //     Outward normal = (c - a) x (b - a) = (1, 0, 0) x (0, 0, 1)
        //                    = (0*1 - 0*0, 0*0 - 1*1, 1*0 - 0*0) = (0, -1, 0).
        //     Segment p0 = (0.25, -1, 0.25) -> p1 = (0.25, 1, 0.25) moves in +Y (against normal (0, -1, 0)):
        //       Hits plane y = 0 at U = (0 - (-1)) / (1 - (-1)) = 0.5, point = (0.25, 0, 0.25).
        //       (0.25, 0, 0.25) = a + 0.25*(b - a) + 0.25*(c - a) = 0.5*a + 0.25*b + 0.25*c
        //       => W0 = 0.5, W1 = 0.25, W2 = 0.25.
        //     Reversed segment (0.25, 1, 0.25) -> (0.25, -1, 0.25) moves in -Y (with normal (0, -1, 0), inside-out)
        //       => null.
        //   With clockwiseFront = false:
        //     Outward normal = (b - a) x (c - a) = (0, +1, 0) => exact opposite front/back results.
        var a = new V3(0, 0, 0);
        var b = new V3(0, 0, 1);
        var c = new V3(1, 0, 0);
        var pLow = new V3(0.25, -1, 0.25);
        var pHigh = new V3(0.25, 1, 0.25);

        Assert.Equal(new V3(0, -1, 0), DropletSurfaceMath.OutwardNormal(a, b, c, clockwiseFront: true));
        Assert.Equal(new V3(0, 1, 0), DropletSurfaceMath.OutwardNormal(a, b, c, clockwiseFront: false));

        var cwFront = DropletSurfaceMath.SegmentTriangleFront(pLow, pHigh, a, b, c, clockwiseFront: true);
        Assert.NotNull(cwFront);
        Assert.Equal(0.5, cwFront.Value.U, 12);
        Assert.Equal(0.5, cwFront.Value.W0, 12);
        Assert.Equal(0.25, cwFront.Value.W1, 12);
        Assert.Equal(0.25, cwFront.Value.W2, 12);
        Assert.Equal(new V3(0.25, 0, 0.25),
                     DropletSurfaceMath.AnchorPoint(a, b, c, cwFront.Value.W0, cwFront.Value.W1, cwFront.Value.W2));

        Assert.Null(DropletSurfaceMath.SegmentTriangleFront(pHigh, pLow, a, b, c, clockwiseFront: true));
        Assert.Null(DropletSurfaceMath.SegmentTriangleFront(pLow, pHigh, a, b, c, clockwiseFront: false));

        var ccwFront = DropletSurfaceMath.SegmentTriangleFront(pHigh, pLow, a, b, c, clockwiseFront: false);
        Assert.NotNull(ccwFront);
        Assert.Equal(0.5, ccwFront.Value.U, 12);
        Assert.Equal(0.5, ccwFront.Value.W0, 12);
        Assert.Equal(0.25, ccwFront.Value.W1, 12);
        Assert.Equal(0.25, ccwFront.Value.W2, 12);
    }

    [Fact]
    public void SegmentTriangleFrontReturnsNullWhenMissingOrStoppingShort()
    {
        // Hand derivation:
        //   Same triangle a = (0,0,0), b = (0,0,1), c = (1,0,0) in y = 0 with clockwiseFront = true.
        //   1) Segment at x = 2: (2, -1, 0.25) -> (2, 1, 0.25) crosses y = 0 at (2, 0, 0.25) where w2 = 2 > 1 => null.
        //   2) Segment stopping short: (0.25, -1, 0.25) -> (0.25, -0.5, 0.25) has plane crossing at u = 2 > 1 => null.
        var a = new V3(0, 0, 0);
        var b = new V3(0, 0, 1);
        var c = new V3(1, 0, 0);

        Assert.Null(DropletSurfaceMath.SegmentTriangleFront(
            new V3(2, -1, 0.25), new V3(2, 1, 0.25), a, b, c, clockwiseFront: true));
        Assert.Null(DropletSurfaceMath.SegmentTriangleFront(
            new V3(0.25, -1, 0.25), new V3(0.25, -0.5, 0.25), a, b, c, clockwiseFront: true));
    }

    [Fact]
    public void FallingDropletLandsOnSurfaceTriangleInsteadOfCapsuleSkin()
    {
        // Hand derivation:
        //   Horizontal triangle at y = 0.5 with outward normal (0, +1, 0) under clockwiseFront = true:
        //     a = (-2, 0.5, -2), b = (2, 0.5, -2), c = (0, 0.5, 2)
        //     => (c - a) x (b - a) = (2, 0, 4) x (4, 0, 0) = (0, 16, 0) => N = (0, 1, 0).
        //   Figure "B" capsule around the triangle: axis (0, 0.3, 0)-(0, 0.3, 0.001), radius 0.10 m
        //     => capsule top skin sits at y = 0.40 m (0.10 m below the surface); with no capsule broad phase,
        //     size_m = 0.006 casts directly against "B"'s surface.
        //   Droplet from emitter "A" at (0, 1.0, 0), axis (0, -1, 0), speed 0.1 m/s, spread 0, count 1:
        //     Centreline crosses y = 0.5 after falling 0.5 m (no droplet-radius offset on surface triangles):
        //     0.5 = 0.1*t + 4.905*t^2  =>  t = (-0.1 + sqrt(0.01 + 9.81)) / 9.81
        //                                   = (-0.1 + 3.133687923) / 9.81 = 0.309244437 s (≈ 0.30924 s).
        //   After 31 steps of 0.01 s (t = 0.31 s): 1 StuckDroplet with Anchor, y = 0.5 (±1e-6),
        //   ImpactFlightS ≈ 0.30924 (±1e-4).
        var surfaces = new SingleTriangleSurfaces(
            "B", new V3(-2, 0.5, -2), new V3(2, 0.5, -2), new V3(0, 0.5, 2));
        var colliders = new[]
        {
            new DropletCollider("B:body", new DropletBone("B", "Spine"),
                                new CapsuleNow(new V3(0, 0.3, 0), new V3(0, 0.3, 0.001), 0.1)),
        };
        var sceneFigures = new[] { "A", "B" };
        var fx = MakeEffect(pulsesS: new[] { 0.0 }, count: 1, axis: new V3(0, -1, 0),
                            speedMS: 0.1, spreadDeg: 0.0, sizeM: 0.006, runM: 0.0);
        var sim = new DropletSim("fin-surf-hit", fx, emitterFigure: "A");
        var emitter = Affine.Translation(0, 1.0, 0);

        sim.Step(0.0, frozen: false, emitter, colliders, fallbackRestY: 0.0, surfaces: surfaces, surfaceFigures: sceneFigures);
        for (int i = 0; i < 31; i++)
            sim.Step(0.01, frozen: false, emitter, colliders, fallbackRestY: 0.0, surfaces: surfaces, surfaceFigures: sceneFigures);

        Assert.Equal(0.31, sim.ElapsedRealS, 9);
        Assert.Empty(sim.Flying);
        var stuck = Assert.Single(sim.Stuck);
        Assert.NotNull(stuck.Anchor);
        Assert.Null(stuck.Bone);
        Assert.Equal("B", stuck.Anchor.Value.Figure);

        V3 worldPos = stuck.WorldPosition(surfaces: surfaces);
        Assert.True(Math.Abs(worldPos.Y - 0.5) <= 1e-6, $"expected y = 0.5 ± 1e-6, got {worldPos.Y}");
        Assert.Equal(0.0, worldPos.X, 9);
        Assert.Equal(0.0, worldPos.Z, 9);
        Assert.Equal(new V3(0, 1, 0), stuck.WorldNormal(surfaces: surfaces));
        Assert.True(Math.Abs(stuck.ImpactFlightS - 0.30924) <= 1e-4,
                    $"expected ImpactFlightS ≈ 0.30924 ± 1e-4, got {stuck.ImpactFlightS}");
    }

    [Fact]
    public void SurfaceMissFliesThroughCapsuleAndLandsOnRestPlane()
    {
        // Hand derivation:
        //   Same scene as test 3, but surfaces.Has("B") == true while Cast("B", ...) returns null (triangle absent).
        //   Capsule lowest point = 0.3 - 0.1 = 0.2 m => RestPlaneY = 0.2 m.
        //   Fall distance 1.0 - 0.2 = 0.8 m: 0.8 = 0.1*t + 4.905*t^2 => t = (-0.1 + sqrt(0.01 + 15.696))/9.81 ≈ 0.39379 s.
        //   Droplet passes right through the capsule [0.2, 0.4] without sticking to it and lands on RestPlaneY = 0.2
        //   with Anchor == null and Bone == null.
        var surfaces = new SingleTriangleSurfaces(
            "B", new V3(-2, 0.5, -2), new V3(2, 0.5, -2), new V3(0, 0.5, 2))
        {
            CastEnabled = false,
        };
        var colliders = new[]
        {
            new DropletCollider("B:body", new DropletBone("B", "Spine"),
                                new CapsuleNow(new V3(0, 0.3, 0), new V3(0, 0.3, 0.001), 0.1)),
        };
        var sceneFigures = new[] { "A", "B" };
        var fx = MakeEffect(pulsesS: new[] { 0.0 }, count: 1, axis: new V3(0, -1, 0),
                            speedMS: 0.1, spreadDeg: 0.0, sizeM: 0.006, runM: 0.0);
        var sim = new DropletSim("fin-surf-miss", fx, emitterFigure: "A");
        var emitter = Affine.Translation(0, 1.0, 0);

        sim.Step(0.0, frozen: false, emitter, colliders, fallbackRestY: 0.0, surfaces: surfaces, surfaceFigures: sceneFigures);
        for (int i = 0; i < 45; i++)
            sim.Step(0.01, frozen: false, emitter, colliders, fallbackRestY: 0.0, surfaces: surfaces, surfaceFigures: sceneFigures);

        Assert.True(surfaces.CastCalls > 0);
        Assert.Empty(sim.Flying);
        var stuck = Assert.Single(sim.Stuck);
        Assert.Null(stuck.Anchor);
        Assert.Null(stuck.Bone);
        Assert.Equal(0.2, stuck.WorldPosition(surfaces: surfaces).Y, 6);
    }

    [Fact]
    public void AnchoredDropletFollowsTranslatedTriangleAndVanishesWhenTriangleDisappears()
    {
        // Hand derivation:
        //   Land on the y = 0.5 horizontal triangle at p0 = (0, 0.5, 0), then translate the triangle corners by
        //   delta = (0.3, 0.2, 0): AnchorPoint(a + delta, b + delta, c + delta, w0, w1, w2) = p0 + (w0+w1+w2)*delta
        //   = (0.3, 0.7, 0) since w0 + w1 + w2 = 1.
        var surfaces = new SingleTriangleSurfaces(
            "B", new V3(-2, 0.5, -2), new V3(2, 0.5, -2), new V3(0, 0.5, 2));
        var colliders = new[]
        {
            new DropletCollider("B:body", new DropletBone("B", "Spine"),
                                new CapsuleNow(new V3(0, 0.3, 0), new V3(0, 0.3, 0.001), 0.1)),
        };
        var sceneFigures = new[] { "A", "B" };
        var fx = MakeEffect(pulsesS: new[] { 0.0 }, count: 1, axis: new V3(0, -1, 0),
                            speedMS: 0.1, spreadDeg: 0.0, sizeM: 0.006, runM: 0.0);
        var sim = new DropletSim("fin-surf-follow", fx, emitterFigure: "A");
        var emitter = Affine.Translation(0, 1.0, 0);

        sim.Step(0.0, frozen: false, emitter, colliders, fallbackRestY: 0.0, surfaces: surfaces, surfaceFigures: sceneFigures);
        for (int i = 0; i < 31; i++)
            sim.Step(0.01, frozen: false, emitter, colliders, fallbackRestY: 0.0, surfaces: surfaces, surfaceFigures: sceneFigures);

        var stuck = Assert.Single(sim.Stuck);
        V3 before = stuck.WorldPosition(surfaces: surfaces);
        var shift = new V3(0.3, 0.2, 0.0);
        surfaces.Translate(shift);

        V3 after = stuck.WorldPosition(surfaces: surfaces);
        Assert.Equal(before.X + shift.X, after.X, 9);
        Assert.Equal(before.Y + shift.Y, after.Y, 9);
        Assert.Equal(before.Z + shift.Z, after.Z, 9);

        // When the surface mesh disappears (Triangle returns null), AdvanceStuck removes the droplet.
        surfaces.TriangleExists = false;
        sim.Step(0.01, frozen: false, emitter, colliders, fallbackRestY: 0.0, surfaces: surfaces, surfaceFigures: sceneFigures);
        Assert.Empty(sim.Stuck);
    }

    [Fact]
    public void AnchoredDropletOnFortyFiveDegreeTriangleSlidesRunMOverTwoInHalfStickS()
    {
        // Hand derivation:
        //   45°-tilted plane x + y = 0:
        //     a = (-2, 2, -2), b = (2, -2, -2), c = (0, 0, 2).
        //     (c - a) x (b - a) = (2, -2, 4) x (4, -4, 0) = (16, 16, 0) => N = (1/sqrt(2), 1/sqrt(2), 0).
        //     Gravity (0, -1, 0) projected onto plane of N:
        //       g_proj = (0, -1, 0) - N * (-1/sqrt(2)) = (0.5, -0.5, 0), unit tangent T = (1/sqrt(2), -1/sqrt(2), 0).
        //   Capsule of "B" along (-1, 1, 0)-(1, -1, 0), R = 0.10 m.
        //   Emitter "A" at (0, 0.5, 0): distance to capsule axis = 0.5 / sqrt(2) = 0.35355 m > 0.10 m (outside "B"'s
        //   capsule, so the pulse is not suppressed).
        //   Droplet falls straight down (speed 0) and hits the triangle at (0, 0, 0) at t = sqrt(1 / 9.81) ≈ 0.31928 s.
        //   At StickAgeS = stick_s / 2 = 10 s (run_m = 0.12 m, stick_s = 20 s):
        //     Travel from landing point (0, 0, 0) along fall line = run_m / 2 = 0.06 m (±1e-9),
        //     dy = -(run_m / 2) * sin(45°) = -0.06 * sin(45°),
        //     dx = +(run_m / 2) * cos(45°) = +0.06 * cos(45°).
        double s45 = Math.Sin(Math.PI / 4.0);
        const double stickS = 20.0;
        const double runM = 0.12;

        var surfaces = new SingleTriangleSurfaces(
            "B", new V3(-2, 2, -2), new V3(2, -2, -2), new V3(0, 0, 2));
        var colliders = new[]
        {
            new DropletCollider("B:slope", new DropletBone("B", "Spine"),
                                new CapsuleNow(new V3(-1, 1, 0), new V3(1, -1, 0), 0.10)),
        };
        var sceneFigures = new[] { "A", "B" };
        var fx = MakeEffect(pulsesS: new[] { 0.0 }, count: 1, axis: new V3(0, -1, 0),
                            speedMS: 0.0, spreadDeg: 0.0, sizeM: 0.006, stickS: stickS, runM: runM);
        var sim = new DropletSim("fin-surf-slide", fx, emitterFigure: "A");
        var emitter = Affine.Translation(0, 0.5, 0);

        sim.Step(0.0, frozen: false, emitter, colliders, fallbackRestY: -5.0, surfaces: surfaces, surfaceFigures: sceneFigures);
        while (sim.Flying.Count > 0 && sim.ElapsedRealS < 1.0)
            sim.Step(0.0005, frozen: false, emitter, colliders, fallbackRestY: -5.0, surfaces: surfaces, surfaceFigures: sceneFigures);

        var stuck = Assert.Single(sim.Stuck);
        Assert.NotNull(stuck.Anchor);
        var anchor = stuck.Anchor.Value;
        V3 landingPos = DropletSurfaceMath.AnchorPoint(surfaces.A, surfaces.B, surfaces.C, anchor.W0, anchor.W1, anchor.W2);
        Assert.Equal(0.0, landingPos.X, 9);
        Assert.Equal(0.0, landingPos.Y, 9);
        Assert.Equal(0.0, landingPos.Z, 9);

        sim.Step(stickS * 0.5 - stuck.StickAgeS, frozen: false, emitter, colliders, fallbackRestY: -5.0,
                 surfaces: surfaces, surfaceFigures: sceneFigures);
        Assert.Equal(stickS * 0.5, stuck.StickAgeS, 9);
        V3 posHalf = stuck.WorldPosition(surfaces: surfaces);
        V3 delta = posHalf - landingPos;

        double expectedSlide = runM * 0.5;
        Assert.True(Math.Abs(delta.Length() - expectedSlide) <= 1e-9,
                    $"expected slide {expectedSlide} ± 1e-9, got {delta.Length()}");
        Assert.Equal(expectedSlide * Math.Cos(Math.PI / 4.0), delta.X, 9);
        Assert.Equal(-expectedSlide * s45, delta.Y, 9);
        Assert.Equal(0.0, delta.Z, 9);
    }

    [Fact]
    public void HasFalsePreservesLegacyCapsuleHitAndBoneAttachment()
    {
        // Hand derivation (same geometry as DropletSimTests.HorizontalDropletHitsVerticalCapsuleAtExpectedTimeAndRidesBone):
        //   Emitter at (0, 1.0, 0), horizontal launch axis (1, 0, 0) at 2.0 m/s, r_d = 0.006 m.
        //   Vertical capsule of "Partner" at x = 0.5 m, r_c = 0.094 m, surfaces.Has("Partner") == false:
        //   Hits capsule skin at t = (0.5 - 0.094 - 0.006) / 2 = 0.200 s with Bone = Partner/Spine and Anchor = null.
        const double rC = 0.094;
        const double rD = 0.006;
        double expectedT = (0.5 - rC - rD) / 2.0;

        var surfaces = new SingleTriangleSurfaces("Partner", V3.Zero, V3.Zero, V3.Zero) { HasSurface = false };
        var fx = MakeEffect(pulsesS: new[] { 0.0 }, count: 1, axis: new V3(1, 0, 0),
                            speedMS: 2.0, spreadDeg: 0.0, sizeM: rD, runM: 0.0);
        var sim = new DropletSim("fin-surf-has-false", fx, emitterFigure: "A");
        var emitter = Affine.Translation(0, 1.0, 0);
        var targetBone = new DropletBone("Partner", "Spine");
        var colliders = new[]
        {
            new DropletCollider("Partner:torso", targetBone, new CapsuleNow(new V3(0.5, 0, 0), new V3(0.5, 2, 0), rC)),
        };
        var sceneFigures = new[] { "A", "Partner" };

        Affine bonePose = Affine.Translation(0.5, 0, 0);
        Affine? Lookup(DropletBone b) => b == targetBone ? bonePose : null;

        sim.Step(0.0, frozen: false, emitter, colliders, Lookup, surfaces: surfaces, surfaceFigures: sceneFigures);
        for (int i = 0; i < 30 && sim.Flying.Count > 0; i++)
            sim.Step(0.01, frozen: false, emitter, colliders, Lookup, surfaces: surfaces, surfaceFigures: sceneFigures);

        Assert.Equal(0, surfaces.CastCalls);
        Assert.Empty(sim.Flying);
        var stuck = Assert.Single(sim.Stuck);
        Assert.Null(stuck.Anchor);
        Assert.Equal(targetBone, stuck.Bone);
        Assert.Equal(expectedT, stuck.ImpactFlightS, 6);

        V3 hitWorld = stuck.WorldPosition(Lookup, surfaces);
        Assert.Equal(0.5 - rC, hitWorld.X, 6);
        Assert.Equal(1.0 - 0.5 * DropletSim.Gravity * expectedT * expectedT, hitWorld.Y, 6);
        Assert.Equal(new V3(-1, 0, 0), stuck.WorldNormal(Lookup, surfaces));

        bonePose = Affine.Translation(0.5 + 1.2, 0.3, -0.4);
        V3 movedWorld = stuck.WorldPosition(Lookup, surfaces);
        Assert.Equal(hitWorld.X + 1.2, movedWorld.X, 6);
        Assert.Equal(hitWorld.Y + 0.3, movedWorld.Y, 6);
        Assert.Equal(hitWorld.Z - 0.4, movedWorld.Z, 6);
    }

    [Fact]
    public void BoneGroupingRestSpherePosedSphereAndPointSegmentDistanceMatchHandDerivation()
    {
        // Hand derivation (4 vertices, 2 triangles, 2 binds, slots = 2):
        //   v0 = (0, 0, 0): slots (bind 0: 0.8, bind 1: 0.2) => max weight slot 0 => dominant bind 0.
        //   v1 = (3, 0, 0): slots (bind 1: 0.3, bind 0: 0.7) => max weight slot 1 => dominant bind 0.
        //   v2 = (0, 3, 0): slots (bind 0: 0.4, bind 1: 0.6) => max weight slot 1 => dominant bind 1.
        //   v3 = (0, 3, 3): slots (bind 1: 0.9, bind 0: 0.1) => max weight slot 0 => dominant bind 1.
        //   Triangle 0 = (0, 1, 2): first index v0 -> group bind 0, triangles [0], unique vertices [0, 1, 2]:
        //     RestCenter = ((0+3+0)/3, (0+0+3)/3, 0) = (1, 1, 0);
        //     distances: |v0-c| = sqrt(1+1) = sqrt(2), |v1-c| = sqrt(4+1) = sqrt(5), |v2-c| = sqrt(1+4) = sqrt(5)
        //     => RestRadius = sqrt(5).
        //   Triangle 1 = (2, 1, 3): first index v2 -> group bind 1, triangles [1], unique vertices [1, 2, 3]:
        //     RestCenter = ((3+0+0)/3, (0+3+3)/3, (0+0+3)/3) = (1, 2, 1);
        //     distances: |v1-c| = sqrt(4+4+1) = 3, |v2-c| = sqrt(1+1+1) = sqrt(3), |v3-c| = sqrt(1+1+4) = sqrt(6)
        //     => RestRadius = 3.0.
        //   PosedSphere of group 1 under M = diag(2, 1, 1) + origin (10, -1, 5):
        //     Center = (2*1 + 10, 1*2 - 1, 1*1 + 5) = (12, 1, 6), maxColLen = 2,
        //     Radius = 3.0 * 2.0 * 1.25 + 0.03 = 7.53.
        //   PointSegmentDistance to segment (0, 0, 0)->(2, 0, 0):
        //     p = (1, 4, 0) projects to interior (1, 0, 0) => dist = 4.0;
        //     p = (-3, 4, 0) clamps to endpoint (0, 0, 0) => dist = sqrt(9 + 16) = 5.0.
        float[] rest =
        {
            0f, 0f, 0f,
            3f, 0f, 0f,
            0f, 3f, 0f,
            0f, 3f, 3f,
        };
        int[] bones =
        {
            0, 1,
            1, 0,
            0, 1,
            1, 0,
        };
        float[] weights =
        {
            0.8f, 0.2f,
            0.3f, 0.7f,
            0.4f, 0.6f,
            0.9f, 0.1f,
        };
        int[] indices =
        {
            0, 1, 2,
            2, 1, 3,
        };

        Assert.Equal(0, DropletSurfaceMath.DominantBind(bones, weights, 2, 0));
        Assert.Equal(0, DropletSurfaceMath.DominantBind(bones, weights, 2, 1));
        Assert.Equal(1, DropletSurfaceMath.DominantBind(bones, weights, 2, 2));
        Assert.Equal(1, DropletSurfaceMath.DominantBind(bones, weights, 2, 3));

        var groups = DropletSurfaceMath.BuildBoneGroups(rest, bones, weights, 2, indices);
        Assert.Equal(2, groups.Length);

        var g0 = groups[0];
        Assert.Equal(0, g0.Bind);
        Assert.Equal(new[] { 0 }, g0.Triangles);
        Assert.Equal(new[] { 0, 1, 2 }, g0.Vertices);
        Assert.Equal(new V3(1, 1, 0), g0.RestCenter);
        Assert.Equal(Math.Sqrt(5.0), g0.RestRadius, 12);

        var g1 = groups[1];
        Assert.Equal(1, g1.Bind);
        Assert.Equal(new[] { 1 }, g1.Triangles);
        Assert.Equal(new[] { 1, 2, 3 }, g1.Vertices);
        Assert.Equal(new V3(1, 2, 1), g1.RestCenter);
        Assert.Equal(3.0, g1.RestRadius, 12);

        var m = new Affine(2, 0, 0, 0, 1, 0, 0, 0, 1, 10, -1, 5);
        var posed = DropletSurfaceMath.PosedSphere(g1.RestCenter, g1.RestRadius, m);
        Assert.Equal(new V3(12, 1, 6), posed.Center);
        Assert.Equal(7.53, posed.Radius, 12);

        Assert.Equal(4.0, DropletSurfaceMath.PointSegmentDistance(new V3(1, 4, 0), new V3(0, 0, 0), new V3(2, 0, 0)), 12);
        Assert.Equal(5.0, DropletSurfaceMath.PointSegmentDistance(new V3(-3, 4, 0), new V3(0, 0, 0), new V3(2, 0, 0)), 12);
    }

    [Fact]
    public void SlidingDropletReanchorsAcrossTwoCoplanarFortyFiveDegreeTrianglesWithoutLosingDistance()
    {
        // Hand derivation:
        //   45° plane x + y = 0 with u = 1/sqrt(2), fall-line unit vector T = (u, -u, 0), lateral Z = (0, 0, 1),
        //   outward unit normal N = Z x T = (u, u, 0); plane point P(s, z) = T*s + Z*z.
        //   Two coplanar clockwise-front triangles sharing the horizontal seam at s = 0.002 m (2 mm down the slope):
        //     Upper T0 (indices 0,1,2): A0 = P(-0.05, 0), B0 = P(0.002, -0.05), C0 = P(0.002, +0.05)
        //       => (C0-A0) x (B0-A0) = (0.052*T + 0.05*Z) x (0.052*T - 0.05*Z) = +0.0052*(Z x T) = +0.0052*N.
        //       Origin P(0, 0) = (1/26)*A0 + (25/52)*B0 + (25/52)*C0 lies inside T0, 2 mm above the seam.
        //     Lower T1 (indices 3,4,5): A1 = P(0.002, +0.05), B1 = P(0.002, -0.05), C1 = P(0.10, 0)
        //       => (C1-A1) x (B1-A1) = (0.098*T - 0.05*Z) x (-0.10*Z) = +0.0098*(Z x T) = +0.0098*N.
        //       Covers s in [0.002, 0.10] along z = 0.
        //   Droplet from "A" at (0, 0.2, 0) falls vertically onto (0, 0, 0) on T0. With stick_s = 4.0 s, run_m = 0.04 m
        //   (slide speed 10 mm/s) stepped in 0.04 s (0.4 mm) increments to stick_s / 2 = 2.0 s:
        //     Every 3.2 mm (>= ReanchorSlideM = 3 mm) Cast(P + N*0.01, P - N*0.02) hits P on T1 and resets Slide = 0.
        //     At StickAgeS = 2.0 s: anchor has crossed onto T1 (I0 == 3), ReanchorsTotal >= 1, remaining Slide < 3 mm,
        //     and world displacement from landing point is (run_m / 2) * T = 0.02 * T (±1e-6).
        double u = Math.Sqrt(0.5);
        V3 tDir = new(u, -u, 0);
        V3 zDir = new(0, 0, 1);
        V3 PlanePoint(double s, double z) => tDir * s + zDir * z;

        var upper = (PlanePoint(-0.05, 0.0), PlanePoint(0.002, -0.05), PlanePoint(0.002, 0.05));
        var lower = (PlanePoint(0.002, 0.05), PlanePoint(0.002, -0.05), PlanePoint(0.10, 0.0));
        var surfaces = new TwoTriangleSlopeSurfaces("B", upper, lower);
        var sceneFigures = new[] { "A", "B" };

        const double stickS = 4.0;
        const double runM = 0.04;
        var fx = MakeEffect(pulsesS: new[] { 0.0 }, count: 1, axis: new V3(0, -1, 0),
                            speedMS: 0.0, spreadDeg: 0.0, sizeM: 0.006, stickS: stickS, runM: runM);
        var sim = new DropletSim("fin-surf-reanchor", fx, emitterFigure: "A");
        var emitter = Affine.Translation(0, 0.2, 0);

        sim.Step(0.0, frozen: false, emitter, colliders: null, fallbackRestY: -5.0,
                 surfaces: surfaces, surfaceFigures: sceneFigures);
        while (sim.Flying.Count > 0 && sim.ElapsedRealS < 1.0)
            sim.Step(0.0005, frozen: false, emitter, colliders: null, fallbackRestY: -5.0,
                     surfaces: surfaces, surfaceFigures: sceneFigures);

        var stuck = Assert.Single(sim.Stuck);
        Assert.NotNull(stuck.Anchor);
        var initialAnchor = stuck.Anchor.Value;
        Assert.Equal(0, initialAnchor.I0);
        V3 landingPos = DropletSurfaceMath.AnchorPoint(
            upper.Item1, upper.Item2, upper.Item3, initialAnchor.W0, initialAnchor.W1, initialAnchor.W2);
        Assert.True(landingPos.Length() <= 1e-9, $"expected landing at origin, got {landingPos}");

        const double targetAge = stickS * 0.5;
        while (stuck.StickAgeS < targetAge - 1e-12)
        {
            double dt = Math.Min(0.04, targetAge - stuck.StickAgeS);
            sim.Step(dt, frozen: false, emitter, colliders: null, fallbackRestY: -5.0,
                     surfaces: surfaces, surfaceFigures: sceneFigures);
        }

        Assert.Equal(targetAge, stuck.StickAgeS, 9);
        Assert.NotNull(stuck.Anchor);
        Assert.NotEqual(initialAnchor, stuck.Anchor.Value);
        Assert.Equal(3, stuck.Anchor.Value.I0);
        Assert.True(sim.ReanchorsTotal >= 1, $"expected at least one re-anchor, got {sim.ReanchorsTotal}");

        double currentSlide = Math.Sqrt(stuck.Slide1 * stuck.Slide1 + stuck.Slide2 * stuck.Slide2);
        Assert.True(currentSlide < DropletSim.ReanchorSlideM,
                    $"expected slide < {DropletSim.ReanchorSlideM}, got {currentSlide}");

        V3 expectedDelta = tDir * (runM * 0.5);
        V3 actualDelta = stuck.WorldPosition(surfaces: surfaces) - landingPos;
        Assert.True((actualDelta - expectedDelta).Length() <= 1e-6,
                    $"expected delta {expectedDelta} ± 1e-6, got {actualDelta} (err={(actualDelta - expectedDelta).Length()})");
    }

    [Fact]
    public void MortonCodeAndBoneGroupSpatialOrderingMatchHandDerivation()
    {
        // Hand derivation (30-bit 3D Morton code):
        //   Bit layout: each normalised coordinate in [0, 1] is clamped and quantised to 10 bits (0..1023 = 0x3FF);
        //   bit b in [0..9] of X sits at bit 3b, Y at 3b + 1, Z at 3b + 2 => [z9 y9 x9 ... z0 y0 x0].
        //   - (0, 0, 0) -> qx = qy = qz = 0 -> 0.
        //   - (1, 1, 1) -> qx = qy = qz = 0x3FF -> all 30 bits 0..29 set = (1 << 30) - 1 = 0x3FFFFFFF.
        //   - (1, 0, 0) -> qx = 0x3FF, qy = qz = 0 -> bits 0, 3, 6, 9, 12, 15, 18, 21, 24, 27 set
        //                = sum_{b=0..9} 8^b = 0x09249249.
        //   - (0, 1, 0) -> bits 1, 4, 7, ..., 28 set = 0x09249249 << 1 = 0x12492492.
        //   - (0, 0, 1) -> bits 2, 5, 8, ..., 29 set = 0x09249249 << 2 = 0x24924924.
        //   Spatial ordering + deterministic tie-breaker in BuildBoneGroups (1 bind, 3 triangles):
        //     v0=(0,0,0), v1=(1,0,0), v2=(0,1,0), v3=(9,9,9), v4=(10,9,9), v5=(9,10,9) => rest box [0..10, 0..10, 0..9].
        //     t0=(3,4,5) has centroid (28/3, 28/3, 9) (near max corner); t1=(0,1,2) and t2=(0,2,1) share identical
        //     centroid (1/3, 1/3, 0) (near min corner, tied Morton code) => sorted order must be [1, 2, 0].
        Assert.Equal(32, BoneTriangleGroup.ChunkTriangles);
        Assert.Equal(0, DropletSurfaceMath.MortonCode(0.0, 0.0, 0.0));
        Assert.Equal(0x3FFFFFFF, DropletSurfaceMath.MortonCode(1.0, 1.0, 1.0));
        Assert.Equal(0x09249249, DropletSurfaceMath.MortonCode(1.0, 0.0, 0.0));
        Assert.Equal(0x12492492, DropletSurfaceMath.MortonCode(0.0, 1.0, 0.0));
        Assert.Equal(0x24924924, DropletSurfaceMath.MortonCode(0.0, 0.0, 1.0));
        Assert.Equal(0, DropletSurfaceMath.MortonCode(-0.25, -1.0, 0.0));
        Assert.Equal(0x3FFFFFFF, DropletSurfaceMath.MortonCode(1.5, 2.0, 1.1));

        float[] rest =
        {
            0f, 0f, 0f,
            1f, 0f, 0f,
            0f, 1f, 0f,
            9f, 9f, 9f,
            10f, 9f, 9f,
            9f, 10f, 9f,
        };
        int[] bones = { 0, 0, 0, 0, 0, 0 };
        float[] weights = { 1f, 1f, 1f, 1f, 1f, 1f };
        int[] indices =
        {
            3, 4, 5,
            0, 1, 2,
            0, 2, 1,
        };

        var groups = DropletSurfaceMath.BuildBoneGroups(rest, bones, weights, 1, indices);
        var group = Assert.Single(groups);
        Assert.Equal(new[] { 1, 2, 0 }, group.Triangles);
    }

    [Fact]
    public void FigureBoundsSphereSkipsCastWhenFarAndCastsWhenSegmentReachesSphere()
    {
        // Hand derivation:
        //   Figure "B" bounds sphere: Center = (0, 0.5, 0), Radius = 1.5 m; horizontal triangle at y = 0.5 m.
        //   1) Far droplet at x = 10 m falling from y = 1.0 m over 5 * 0.05 s = 0.25 s stays at x = 10 m,
        //      so distance to Center >= 10.0 m > 1.5 m => 0 Cast calls.
        //   2) Near droplet at x = 0 m falling from y = 1.0 m sits 0.5 m <= 1.5 m from Center => Cast runs and
        //      lands on the y = 0.5 m surface triangle.
        var surfaces = new SingleTriangleSurfaces(
            "B", new V3(-1, 0.5, -1), new V3(1, 0.5, -1), new V3(0, 0.5, 1))
        {
            FigureBounds = (new V3(0, 0.5, 0), 1.5),
        };
        var sceneFigures = new[] { "A", "B" };
        var fx = MakeEffect(pulsesS: new[] { 0.0 }, count: 1, axis: new V3(0, -1, 0),
                            speedMS: 0.1, spreadDeg: 0.0, sizeM: 0.006, runM: 0.0);

        var simFar = new DropletSim("fin-bounds-far", fx, emitterFigure: "A");
        var farEmitter = Affine.Translation(10.0, 1.0, 0.0);
        simFar.Step(0.0, frozen: false, farEmitter, colliders: null, fallbackRestY: 0.0,
                    surfaces: surfaces, surfaceFigures: sceneFigures);
        for (int i = 0; i < 5; i++)
            simFar.Step(0.05, frozen: false, farEmitter, colliders: null, fallbackRestY: 0.0,
                        surfaces: surfaces, surfaceFigures: sceneFigures);
        Assert.Equal(0, surfaces.CastCalls);

        var simNear = new DropletSim("fin-bounds-near", fx, emitterFigure: "A");
        var nearEmitter = Affine.Translation(0.0, 1.0, 0.0);
        simNear.Step(0.0, frozen: false, nearEmitter, colliders: null, fallbackRestY: 0.0,
                     surfaces: surfaces, surfaceFigures: sceneFigures);
        for (int i = 0; i < 31; i++)
            simNear.Step(0.01, frozen: false, nearEmitter, colliders: null, fallbackRestY: 0.0,
                         surfaces: surfaces, surfaceFigures: sceneFigures);

        Assert.True(surfaces.CastCalls > 0);
        var stuck = Assert.Single(simNear.Stuck);
        Assert.NotNull(stuck.Anchor);
        Assert.Equal(0.5, stuck.WorldPosition(surfaces: surfaces).Y, 6);
    }
}
