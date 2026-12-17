using System;
using System.Linq;
using System.Text.Json;
using AnimaNative.Embody;
using AnimaNative.Scatter;
using Xunit;

namespace AnimaNative.Tests;

public class WalkBlockersTests
{
    private static WalkBlockers ParseBlockers(string json)
    {
        using var doc = JsonDocument.Parse(json);
        return WalkBlockers.Parse(doc.RootElement);
    }

    /// <summary>
    /// Hand-derived rotated-box geometry matching server <c>walk_blockers.box_corners</c>:
    /// <c>yaw = 0°</c> faces <c>+z</c> and <c>yaw = +90°</c> (<c>+pi/2</c>) faces <c>+x</c>, mapping local <c>(lx, lz)</c>
    /// to world <c>(cx + lx*cos(yaw) + lz*sin(yaw), cz - lx*sin(yaw) + lz*cos(yaw))</c>.
    ///
    /// Box at (10, 5), half_w = 3, half_d = 1.2:
    /// - yaw = 0° (cos = 1, sin = 0): spans x in [7, 13], z in [3.8, 6.2].
    ///   (12.9, 5): |dx| = 2.9 &lt;= 3.0 -&gt; "prop".
    ///   (13.2, 5): |dx| = 3.2 &gt; 3.0 -&gt; "".
    ///   (13.2, 5) with radius 0.3: |dx| = 3.2 &lt;= 3.0 + 0.3 = 3.3 -&gt; "prop".
    ///   (13.4, 5) with radius 0.3: |dx| = 3.4 &gt; 3.3 -&gt; "".
    /// - yaw = 90° (cos = 0, sin = 1): world (x, z) = (10 + lz, 5 - lx), so half_d = 1.2 lies along world X
    ///   (x in [8.8, 11.2]) and half_w = 3.0 lies along world Z (z in [2.0, 8.0]).
    ///   Corners [(-3,-1.2), (3,-1.2), (3,1.2), (-3,1.2)] -&gt; [(8.8, 8.0), (8.8, 2.0), (11.2, 2.0), (11.2, 8.0)].
    ///   On X (z = 5): (11.1, 5) inside (1.1 &lt;= 1.2) -&gt; "prop"; (11.3, 5) outside (1.3 &gt; 1.2) -&gt; "".
    ///   On Z (x = 10): (10, 7.9) inside (2.9 &lt;= 3.0) -&gt; "prop"; (10, 8.1) outside (3.1 &gt; 3.0) -&gt; "".
    /// </summary>
    [Fact]
    public void RotatedBoxPointBlockedAndCornersFollowServerConvention()
    {
        var wb0 = ParseBlockers("""
            {"blockers":{"boxes":[{"id":"b0","src":"prop","x":10,"z":5,"yaw_deg":0,"half_w":3,"half_d":1.2}]}}
            """);
        Assert.Equal("prop", wb0.PointBlocked(12.9, 5, inPlace: false));
        Assert.Equal("prop", wb0.PointBlocked(12.9, 5, inPlace: true));
        Assert.Equal("", wb0.PointBlocked(13.2, 5, inPlace: false));
        Assert.Equal("prop", wb0.PointBlocked(13.2, 5, inPlace: false, radius: 0.3));
        Assert.Equal("", wb0.PointBlocked(13.4, 5, inPlace: false, radius: 0.3));

        var wb90 = ParseBlockers("""
            {"blockers":{"boxes":[{"id":"b90","src":"along","x":10,"z":5,"yaw_deg":90,"half_w":3,"half_d":1.2}]}}
            """);
        var box90 = Assert.Single(wb90.Boxes);
        var corners = WalkBlockers.Corners(box90);
        Assert.Equal(4, corners.Length);
        Assert.Equal(8.8, corners[0].X, 9); Assert.Equal(8.0, corners[0].Z, 9);
        Assert.Equal(8.8, corners[1].X, 9); Assert.Equal(2.0, corners[1].Z, 9);
        Assert.Equal(11.2, corners[2].X, 9); Assert.Equal(2.0, corners[2].Z, 9);
        Assert.Equal(11.2, corners[3].X, 9); Assert.Equal(8.0, corners[3].Z, 9);

        Assert.Equal("prop", wb90.PointBlocked(11.1, 5, inPlace: false));
        Assert.Equal("", wb90.PointBlocked(11.3, 5, inPlace: false));
        Assert.Equal("prop", wb90.PointBlocked(10, 7.9, inPlace: false));
        Assert.Equal("", wb90.PointBlocked(10, 8.1, inPlace: false));
    }

    /// <summary>
    /// Barrier rectangle (0, 30)-(14.5, 30.3): point (5, 30.15) lies inside.
    /// - inside_places = false: blocks in wilderness (inPlace: false -&gt; "barrier"), ignored in place (inPlace: true -&gt; "").
    /// - inside_places = true: blocks in both wilderness and place ("barrier").
    /// - radius = 0.3 inflates the barrier outward: (5, 30.55) is 0.25 m north/south of z = 30.3 (&lt;= 0.3 -&gt; "barrier"),
    ///   (5, 30.7) is 0.4 m away (&gt; 0.3 -&gt; "").
    /// </summary>
    [Fact]
    public void BarrierRespectsInsidePlacesAndRadius()
    {
        var outsideOnly = ParseBlockers("""
            {"blockers":{"barriers":[{"id":"tape1","kind":"tape","inside_places":false,
              "polygon":[[0,30],[14.5,30],[14.5,30.3],[0,30.3]]}]}}
            """);
        Assert.Equal("barrier", outsideOnly.PointBlocked(5, 30.15, inPlace: false));
        Assert.Equal("", outsideOnly.PointBlocked(5, 30.15, inPlace: true));
        Assert.Equal("barrier", outsideOnly.PointBlocked(5, 30.55, inPlace: false, radius: 0.3));
        Assert.Equal("", outsideOnly.PointBlocked(5, 30.7, inPlace: false, radius: 0.3));

        var everywhere = ParseBlockers("""
            {"blockers":{"barriers":[{"id":"tape2","kind":"tape","inside_places":true,
              "polygon":[[0,30],[14.5,30],[14.5,30.3],[0,30.3]]}]}}
            """);
        Assert.Equal("barrier", everywhere.PointBlocked(5, 30.15, inPlace: false));
        Assert.Equal("barrier", everywhere.PointBlocked(5, 30.15, inPlace: true));
    }

    /// <summary>
    /// Bounds square (0, 0)-(30, 30):
    /// - (-0.1, 5) is outside x = 0 -&gt; "bounds".
    /// - (0.2, 20) is inside with clearance 0.2 m: radius 0 -&gt; "", radius 0.3 (0.2 &lt; 0.3) -&gt; "bounds"
    ///   (z = 20 instead of 5 because (0.2, 5) lies inside the test box).
    /// - Without walk_bounds (null): (-0.1, 5) -&gt; "".
    /// - Priority order bounds -&gt; prop -&gt; barrier: (-1, 5) is outside bounds AND inside a box centered at (-1, 5)
    ///   (half 2 x 2, x in [-3, 1]) AND inside a barrier (-5, 0)-(5, 10) -&gt; "bounds"; (0.5, 5) is inside bounds
    ///   (clearance 0.5 &gt;= 0.3) and inside both box and barrier -&gt; "prop".
    /// </summary>
    [Fact]
    public void BoundsAndPriorityOrder()
    {
        var bounded = ParseBlockers("""
            {"blockers":{
              "boxes":[{"id":"b","src":"prop","x":-1,"z":5,"yaw_deg":0,"half_w":2,"half_d":2}],
              "barriers":[{"id":"br","kind":"tape","inside_places":true,"polygon":[[-5,0],[5,0],[5,10],[-5,10]]}],
              "walk_bounds":[[0,0],[30,0],[30,30],[0,30]]}}
            """);
        Assert.Equal("bounds", bounded.PointBlocked(-0.1, 5, inPlace: false));
        Assert.Equal("", bounded.PointBlocked(20, 5, inPlace: false));
        Assert.Equal("", bounded.PointBlocked(0.2, 20, inPlace: false));
        Assert.Equal("bounds", bounded.PointBlocked(0.2, 20, inPlace: false, radius: 0.3));

        // (-1, 5) hits bounds, box and barrier alike -> bounds wins.
        Assert.Equal("bounds", bounded.PointBlocked(-1, 5, inPlace: false));
        // (0.5, 5) is inside bounds and hits both box ([-3, 1] x [3, 7]) and barrier -> prop wins over barrier.
        Assert.Equal("prop", bounded.PointBlocked(0.5, 5, inPlace: false));

        var unbounded = ParseBlockers("""{"blockers":{"walk_bounds":null}}""");
        Assert.Null(unbounded.Bounds);
        Assert.Equal("", unbounded.PointBlocked(-0.1, 5, inPlace: false, radius: 0.3));
    }

    /// <summary>
    /// Box at (15, 16.5), half_w = 1, half_d = 1, yaw = 0 -&gt; AABB [14, 16] x [15.5, 17.5], 4 edges.
    /// - At (15, 15) with reach 1: closest point on AABB is (15, 15.5), distance 0.5 &lt;= 1 -&gt; all 4 edges of the box.
    /// - At (100, 100) with reach 1: no AABB touches -&gt; shared static empty list (no allocation).
    /// - Barrier (0, 30)-(14.5, 30.3) without inside_places at (5, 30) reach 1: returns edges outside a place,
    ///   empty when inPlace is true.
    /// </summary>
    [Fact]
    public void SegmentsReturnsBoxEdgesStaticEmptyAndRespectsInPlace()
    {
        var wb = ParseBlockers("""
            {"blockers":{"boxes":[{"id":"b","src":"prop","x":15,"z":16.5,"yaw_deg":0,"half_w":1,"half_d":1}]}}
            """);
        var segs = wb.Segments(15, 15, reach: 1, inPlace: false);
        Assert.Equal(4, segs.Count);
        Assert.Contains(new WallSegment(14, 15.5, 16, 15.5), segs);
        Assert.Contains(new WallSegment(16, 15.5, 16, 17.5), segs);
        Assert.Contains(new WallSegment(16, 17.5, 14, 17.5), segs);
        Assert.Contains(new WallSegment(14, 17.5, 14, 15.5), segs);

        var far = wb.Segments(100, 100, reach: 1, inPlace: false);
        Assert.Empty(far);
        Assert.Same(Array.Empty<WallSegment>(), far);

        var withBarrier = ParseBlockers("""
            {"blockers":{"barriers":[{"id":"br","kind":"tape","inside_places":false,
              "polygon":[[0,30],[14.5,30],[14.5,30.3],[0,30.3]]}],
              "walk_bounds":[[0,0],[100,0],[100,100],[0,100]]}}
            """);
        Assert.NotEmpty(withBarrier.Segments(5, 30, reach: 1, inPlace: false));
        Assert.Empty(withBarrier.Segments(5, 30, reach: 1, inPlace: true));
        // At (0.5, 50) with reach 1, only the west walk_bounds edge (0, 100) -> (0, 0) touches, even inside a place.
        var boundEdge = Assert.Single(withBarrier.Segments(0.5, 50, reach: 1, inPlace: true));
        Assert.Equal(new WallSegment(0, 100, 0, 0), boundEdge);

        // Multi-cell 100 x 100 m barrier: (50, 50) sits in cell (3, 3), three cells away from every edge, and still hits.
        var wideBarrier = ParseBlockers("""
            {"blockers":{"barriers":[{"id":"lake","kind":"fence","inside_places":false,
              "polygon":[[0,0],[100,0],[100,100],[0,100]]}]}}
            """);
        Assert.Equal("barrier", wideBarrier.PointBlocked(50, 50, inPlace: false));
    }

    /// <summary>
    /// Box at (15, 16.5), half 1 x 1 has bottom edge at z = 15.5. With <see cref="WalkBlockers.FigureRadiusM"/> = 0.3,
    /// the walkable boundary in front of the box is z = 15.5 - 0.3 = 15.2:
    /// - step (15, 14) -&gt; (15, 16) crosses z = 15.5 perpendicularly and is clamped to z &lt;= 15.2 + 1e-6;
    /// - step (15, 15) -&gt; (15, 15.4) enters the 0.3 m margin and pushes out to z = 15.2 (&lt;= 15.2 + 1e-6).
    /// </summary>
    [Fact]
    public void ClampAgainstWallsStopsBeforeBoxBottomEdge()
    {
        var wb = ParseBlockers("""
            {"blockers":{"boxes":[{"id":"b","src":"prop","x":15,"z":16.5,"yaw_deg":0,"half_w":1,"half_d":1}]}}
            """);
        var segs = wb.Segments(15, 15, reach: 2, inPlace: false);
        var clampedCross = Collide.ClampAgainstWalls(new P2(15, 14), new P2(15, 16), segs, WalkBlockers.FigureRadiusM);
        Assert.True(clampedCross.Z <= 15.2 + 1e-6, $"expected Z <= 15.2, got {clampedCross.Z}");

        var clampedPush = Collide.ClampAgainstWalls(new P2(15, 15), new P2(15, 15.4), segs, WalkBlockers.FigureRadiusM);
        Assert.Equal(15.2, clampedPush.Z, 6);
        Assert.True(clampedPush.Z <= 15.2 + 1e-6);
    }

    /// <summary>
    /// Parse validation and SAT box lookup:
    /// - Missing <c>blockers</c> returns <see cref="WalkBlockers.Empty"/> (and <see cref="TerrainPayload.Blockers"/> is never null).
    /// - Box with half_w = 0, box with non-numeric coordinate, and 2-point barrier/bounds polygons are skipped.
    /// - A 45°-rotated 1 x 1 box at (0, 0) forms the diamond |x| + |z| &lt;= sqrt(2) = 1.41421356...:
    ///   AABB [0.8, 1.3]^2 has nearest corner 0.8 + 0.8 = 1.6 &gt; sqrt(2) -&gt; empty;
    ///   AABB [0.6, 1.1]^2 has nearest corner 0.6 + 0.6 = 1.2 &lt;= sqrt(2) -&gt; hits once despite spanning 4 grid cells.
    /// </summary>
    [Fact]
    public void ParseSkipsInvalidShapesAndBoxesTouchingUsesExactSat()
    {
        using var emptyDoc = JsonDocument.Parse("{}");
        var empty = WalkBlockers.Parse(emptyDoc.RootElement);
        Assert.Same(WalkBlockers.Empty, empty);
        Assert.Empty(empty.Boxes);
        Assert.Empty(empty.Barriers);
        Assert.Null(empty.Bounds);
        Assert.NotNull(TerrainPayload.Parse(emptyDoc.RootElement).Blockers);

        var filtered = ParseBlockers("""
            {"blockers":{
              "boxes":[
                {"id":"zero","src":"prop","x":1,"z":1,"yaw_deg":0,"half_w":0,"half_d":1},
                {"id":"bad","src":"prop","x":"nan","z":1,"yaw_deg":0,"half_w":1,"half_d":1},
                {"id":"rot","src":"prop","x":0,"z":0,"yaw_deg":45,"half_w":1,"half_d":1}
              ],
              "barriers":[
                {"id":"short","kind":"tape","inside_places":false,"polygon":[[0,0],[5,0]]},
                {"id":"ok","kind":"tape","inside_places":true,"polygon":[[0,0],[5,0],[5,5]]}
              ],
              "walk_bounds":[[0,0],[10,0]]
            }}
            """);
        var keptBox = Assert.Single(filtered.Boxes);
        Assert.Equal("rot", keptBox.Id);
        var keptBarrier = Assert.Single(filtered.Barriers);
        Assert.Equal("ok", keptBarrier.Id);
        Assert.Null(filtered.Bounds);

        Assert.Empty(filtered.BoxesTouching(0.8, 0.8, 1.3, 1.3));
        var hit = Assert.Single(filtered.BoxesTouching(0.6, 0.6, 1.1, 1.1));
        Assert.Equal("rot", hit.Id);
    }
}
