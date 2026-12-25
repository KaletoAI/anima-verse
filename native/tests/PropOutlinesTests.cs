using System;
using System.Collections.Generic;
using System.Linq;
using System.Threading.Tasks;
using AnimaNative.Nav;
using AnimaNative.Overview;
using AnimaNative.Scatter;
using AnimaNative.Scene;
using Xunit;

namespace AnimaNative.Tests;

/// <summary>
/// <see cref="PropOutlines"/>: one outline per model, in the model's own frame, then only placed. Derived by hand (band
/// storey floor + 0.25 … + 1.8, cell 0.05):
/// <code>
///   chair = a box 0.8 × 0.45 × 0.375 in model units, placed at scale 2 → 1.6 × 0.9 × 0.75 m on the floor. Its outline is its
///     own rectangle (area 1.44, y floor + 0.25 … floor + 0.75), so a chair at (x, z) turned by d has the corners
///     (x, z) + turn_d(±0.8, ±0.45).
///   20 chairs with 20 yaws and positions, one of them beyond x −1784 → 1 computation.
///   the same chair lifted by 0.3 → its band part starts 0.05 below its own bottom, y floor + 0.3 … + 1.05: another band, a
///     second computation; lowered by 0.0004 → below the 1 mm tolerance, no computation; its shared bottom 0.25 − 0.0004 is held at the band's 0.25.
///   the L sofa of PropFootprintTests at 30° → its own outline placed covers the same ground as the outline measured from its
///     world triangles, to one raster cell.
/// </code>
/// </summary>
public class PropOutlinesTests
{
    private const double Climb = 0.25, Agent = 1.8;

    private static P2 Turn(P2 q, double deg)
    {
        double a = deg * Math.PI / 180, c = Math.Cos(a), s = Math.Sin(a);
        return new P2(c * q.X - s * q.Z, s * q.X + c * q.Z);
    }

    /// <summary>The ring extruded from 0 to h, every side split into <paramref name="split"/> strips (to make a mesh of many triangles).</summary>
    private static MeshFaces Prism(P2[] ring, double h, int split = 1)
    {
        var xyz = new List<float>();
        var idx = new List<int>();
        int V(double x, double y, double z) { xyz.AddRange(new[] { (float)x, (float)y, (float)z }); return xyz.Count / 3 - 1; }
        for (int i = 0; i < ring.Length; i++)
            for (int k = 0; k < split; k++)
            {
                P2 a = ring[i], b = ring[(i + 1) % ring.Length];
                double y0 = h * k / split, y1 = h * (k + 1) / split;
                int p = V(a.X, y0, a.Z), q = V(b.X, y0, b.Z), r = V(b.X, y1, b.Z), s = V(a.X, y1, a.Z);
                idx.AddRange(new[] { p, q, r, p, r, s });
            }
        foreach (var y in new[] { 0, h })
        {
            var cap = ring.Select(p => V(p.X, y, p.Z)).ToArray();
            for (int i = 1; i + 1 < cap.Length; i++) idx.AddRange(new[] { cap[0], cap[i], cap[i + 1] });
        }
        return new MeshFaces(xyz.ToArray(), idx.ToArray());
    }

    private static P2[] Rect(double hx, double hz) => new[] { new P2(-hx, -hz), new P2(hx, -hz), new P2(hx, hz), new P2(-hx, hz) };

    private static FacePart[] Part(MeshFaces faces, double scale)
        => new[] { new FacePart(faces, new Mat3(scale, 0, 0, 0, scale, 0, 0, 0, scale), default) };

    /// <summary>The model's world triangles, for the outline measured directly.</summary>
    private static List<Vec3> World(MeshFaces f, double scale, double deg, Vec3 at)
    {
        var tris = new List<Vec3>();
        foreach (int i in f.Indices)
        {
            var q = Turn(new P2(f.Xyz[3 * i] * scale, f.Xyz[3 * i + 2] * scale), deg);
            tris.Add(new Vec3(at.X + q.X, at.Y + f.Xyz[3 * i + 1] * scale, at.Z + q.Z));
        }
        return tris;
    }

    /// <summary>The placement's outline: asked for in the model's frame, the band seen from the model's origin, then placed.</summary>
    private static PropFootprint.Result? Place(PropOutlines outlines, IReadOnlyList<FacePart> parts, double deg, Vec3 at, double floor)
    {
        double low = floor + Climb, high = floor + Agent;
        var own = outlines.Of(parts, low - at.Y, high - at.Y);
        Assert.True(own.Ready);
        return own.Value is { } r ? PropFootprint.Placed(r, Turn(new P2(1, 0), deg), at, low, high) : null;
    }

    private static bool Covered(PropFootprint.Result r, P2 p, double grow) => r.Outlines.Any(o =>
    {
        for (int i = 0; i < o.Length; i++)
        {
            P2 a = o[i], b = o[(i + 1) % o.Length];
            double len = Math.Sqrt((b.X - a.X) * (b.X - a.X) + (b.Z - a.Z) * (b.Z - a.Z));
            if (((b.X - a.X) * (p.Z - a.Z) - (b.Z - a.Z) * (p.X - a.X)) / len < -grow) return false;
        }
        return true;
    });

    [Fact]
    public void TwentyEqualChairsAreComputedOnce()
    {
        var outlines = new PropOutlines();
        var chair = Prism(Rect(0.4, 0.225), 0.375);
        for (int i = 0; i < 20; i++)
        {
            double deg = i * 18, floor = 3 + i;
            var at = new Vec3(i == 7 ? -1784.3 : 1.7 * i, floor, 2 - 0.9 * i);
            // Each placement brings its own numbers, off by float noise, as the scene's transforms do.
            var got = Place(outlines, Part(chair, 2 + 1e-7 * i), deg, at, floor);
            Assert.NotNull(got);
            var ring = Assert.Single(got!.Outlines);
            foreach (var corner in Rect(0.8, 0.45).Select(q => Turn(q, deg)))
                Assert.Contains(ring, q => Math.Abs(q.X - at.X - corner.X) < 1e-5 && Math.Abs(q.Z - at.Z - corner.Z) < 1e-5);
            Assert.Equal(floor + 0.25, got.BottomY, 9);
            Assert.Equal(floor + 0.75, got.TopY, 5);
            Assert.Equal(1.44, got.Area, 5);
        }
        Assert.Equal(1, outlines.Computations);
    }

    [Theory]
    [InlineData(0)]
    [InlineData(30)]
    [InlineData(-75)]
    public void PlacedOutlineCoversWhatTheWorldTrianglesCover(double deg)
    {
        var l = new[] { new P2(-1.3, -1), new P2(1.3, -1), new P2(1.3, -0.1), new P2(-0.4, -0.1), new P2(-0.4, 1), new P2(-1.3, 1) };
        var sofa = Prism(l, 0.85);
        var at = new Vec3(12.3, 4, -7.1);
        var got = Place(new PropOutlines(), Part(sofa, 1), deg, at, 4)!;
        var direct = PropFootprint.Of(World(sofa, 1, deg, at), Turn(new P2(1, 0), deg), 4 + Climb, 4 + Agent)!;
        Assert.Equal(direct.BottomY, got.BottomY, 6);
        Assert.Equal(direct.TopY, got.TopY, 6);
        for (double x = -1.5; x <= 1.5; x += 0.03)
            for (double z = -1.2; z <= 1.2; z += 0.03)
            {
                var q = Turn(new P2(x, z), deg);
                var p = new P2(at.X + q.X, at.Z + q.Z);
                if (Covered(direct, p, 0)) Assert.True(Covered(got, p, PropFootprint.CellM), $"({x:0.##}, {z:0.##}) lost");
                if (Covered(got, p, 0)) Assert.True(Covered(direct, p, PropFootprint.CellM), $"({x:0.##}, {z:0.##}) added");
            }
        // the free inner corner stays free
        var c = Turn(new P2(0.45, 0.45), deg);
        Assert.False(Covered(got, new P2(at.X + c.X, at.Z + c.Z), 0));
    }

    [Fact]
    public void AnotherBandOrScaleIsAnotherOutlineAndAMillimetreIsNot()
    {
        var outlines = new PropOutlines();
        var chair = Prism(Rect(0.4, 0.225), 0.375);
        Place(outlines, Part(chair, 2), 0, new Vec3(0, 0, 0), 0);
        var near = Place(outlines, Part(chair, 2), 0, new Vec3(0, -0.0004, 0), 0)!;
        Assert.Equal(1, outlines.Computations);
        Assert.Equal(0.25, near.BottomY, 9);   // never below the placement's own band
        var lifted = Place(outlines, Part(chair, 2), 0, new Vec3(0, 0.3, 0), 0)!;
        Assert.Equal(2, outlines.Computations);
        Assert.Equal(0.3, lifted.BottomY, 9);
        Assert.Equal(1.05, lifted.TopY, 9);
        var small = Place(outlines, Part(chair, 1), 0, new Vec3(0, 0, 0), 0)!;
        Assert.Equal(3, outlines.Computations);
        Assert.Equal(0.36, small.Area, 6);
        // a second model of the same shape is another model
        Place(outlines, Part(Prism(Rect(0.4, 0.225), 0.375), 2), 0, new Vec3(0, 0, 0), 0);
        Assert.Equal(4, outlines.Computations);
    }

    [Fact]
    public void ARugHasNoOutlineAndIsAskedOnce()
    {
        var outlines = new PropOutlines();
        var rug = Prism(Rect(1, 0.75), 0.02);
        Assert.Null(Place(outlines, Part(rug, 1), 0, new Vec3(0, 0, 0), 0));
        Assert.Null(Place(outlines, Part(rug, 1), 90, new Vec3(5, 0, 0), 0));
        Assert.Equal(1, outlines.Computations);
    }

    [Fact]
    public void AMeshHangingTwiceAtOnePlaceCountsOnce()
    {
        // the underwater ghost is a hidden copy of its mesh at the same place
        var outlines = new PropOutlines();
        var chair = Prism(Rect(0.4, 0.225), 0.375);
        var one = Part(chair, 2);
        Place(outlines, one, 0, new Vec3(0, 0, 0), 0);
        Place(outlines, new[] { one[0], one[0] }, 0, new Vec3(3, 0, 0), 0);
        Assert.Equal(1, outlines.Computations);
    }

    [Fact]
    public async Task ALargeModelIsHandedToTheWorkerOnceAndPendingUntilItIsDone()
    {
        var jobs = new List<Task<PropFootprint.Result?>>();
        var outlines = new PropOutlines(work => { var t = new Task<PropFootprint.Result?>(work); jobs.Add(t); return t; });
        var chair = Prism(Rect(0.4, 0.225), 0.375, split: 40);   // 4 sides · 40 · 2 + 4 = 324 triangles
        Assert.Equal(324, chair.Triangles);
        var first = outlines.Of(Part(chair, 2), 0.25, 1.8);
        var second = outlines.Of(Part(chair, 2), 0.25, 1.8);
        Assert.Same(first, second);
        Assert.False(first.Ready);
        Assert.Null(first.Value);
        Assert.Single(jobs).Start();
        await first.Done;
        Assert.True(first.Ready);
        Assert.Equal(1.44, first.Value!.Area, 5);
    }

    [Fact]
    public void TheOldestOfSixtyFourOutlinesGoesAndItsHolderKeepsIt()
    {
        // Bands 0.01 apart (ten times the tolerance) are outlines of their own. 64 fit; the 65th sends the first away, so asking
        // for the first again computes a 66th, which sends the second away — the third is still known.
        var outlines = new PropOutlines();
        var chair = Part(Prism(Rect(0.4, 0.225), 0.375), 2);
        PropOutlines.Outline At(int i) => outlines.Of(chair, 0.01 * i, 1.8);
        var first = At(0);
        for (int i = 1; i < 64; i++) At(i);
        Assert.Same(first, At(0));
        Assert.Equal(64, outlines.Computations);
        At(64);
        Assert.Equal(65, outlines.Computations);
        Assert.Equal(1.44, first.Value!.Area, 5);
        Assert.NotSame(first, At(0));
        Assert.Equal(66, outlines.Computations);
        At(2);
        Assert.Equal(66, outlines.Computations);
        At(1);
        Assert.Equal(67, outlines.Computations);
    }

    [Fact]
    public async Task AFailedWorkerLeavesNoOutlineAndIsNotAskedAgain()
    {
        // Ready ends the wait of the navigation (it bakes without this piece); trying again would fail the same way each time.
        var outlines = new PropOutlines(_ => Task.FromException<PropFootprint.Result?>(new InvalidOperationException("raster")));
        var chair = Part(Prism(Rect(0.4, 0.225), 0.375, split: 40), 2);
        var outline = outlines.Of(chair, 0.25, 1.8);
        Assert.True(outline.Ready);
        Assert.Null(outline.Value);
        await Assert.ThrowsAsync<InvalidOperationException>(() => outline.Done);
        Assert.Same(outline, outlines.Of(chair, 0.25, 1.8));
        Assert.Equal(1, outlines.Computations);
        // Another model is not touched by it: a small one is computed at once.
        Assert.Equal(1.44, outlines.Of(Part(Prism(Rect(0.4, 0.225), 0.375), 2), 0.25, 1.8).Value!.Area, 5);
    }
}
