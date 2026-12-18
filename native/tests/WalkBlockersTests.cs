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

    /// <summary>
    /// Exact simulation of B2b corner rounding (with single-precision float32 position round-trips matching Godot Vector3):
    /// box <c>b-front</c> at (18, -10), half_w = 1.5, half_d = 1.0 -&gt; [16.5, 19.5] × [-11, -9], click walk from (17.2, -8.3)
    /// to (20.2, -9.8) at 60 Hz (step = 0.025 m, lead = 0.15 m, MoveEpsM = 0.05 m). Every frame — including rounding the
    /// southeast corner (19.5, -9.0) — must stay &gt;= 0.3 - 1e-4 m off the box (no secant-chord dip to ~0.295 m) and reach
    /// within GoalArriveM (0.2 m) of (20.2, -9.8).
    /// </summary>
    [Fact]
    public void ClampStepAgainstWallsPreservesCornerClearanceAlongWholeChord()
    {
        var wb = ParseBlockers("""
            {"blockers":{"boxes":[{"id":"b-front","src":"prop","x":18,"z":-10,"yaw_deg":0,"half_w":1.5,"half_d":1}]}}
            """);
        static double BoxDist(double px, double pz)
            => double.Hypot(Math.Max(0, Math.Abs(px - 18.0) - 1.5), Math.Max(0, Math.Abs(pz - (-10.0)) - 1.0));

        float px = 17.2f, pz = -8.3f;
        var goal = new P2(20.2, -9.8);
        bool arrived = false;
        for (int frame = 0; frame < 240; frame++)
        {
            var from = new P2(px, pz);
            if (ClickMove.ReachedGoal(from, goal)) { arrived = true; break; }
            var dir = ClickMove.GoalDir(from, goal)!.Value;
            double lead = Math.Min(0.15, dir.Dist);
            var target = new P2(from.X + dir.X * lead, from.Z + dir.Z * lead);
            target = Walk.SlideBlocked(from, target, (x, z) => wb.PointBlocked(x, z, inPlace: false).Length > 0);
            var segs = wb.Segments(from.X, from.Z, WalkBlockers.FigureRadiusM + lead, inPlace: false, excludeContaining: from);
            if (segs.Count > 0)
                target = Collide.ClampStepAgainstWalls(from, target, segs, WalkBlockers.FigureRadiusM);
            if (wb.PointBlocked(target.X, target.Z, inPlace: false).Length > 0 && !wb.Escapes(from, false, target.X, target.Z, false))
                target = from;

            double distToTarget = double.Hypot(target.X - from.X, target.Z - from.Z);
            if (distToTarget > 0.05)
            {
                double step = Math.Min(distToTarget, 0.025);
                px = (float)(from.X + (target.X - from.X) * step / distToTarget);
                pz = (float)(from.Z + (target.Z - from.Z) * step / distToTarget);
            }
            double d = BoxDist(px, pz);
            Assert.True(d >= WalkBlockers.FigureRadiusM - 1e-4, $"frame {frame}: clearance {d:R} < 0.2999 at ({px:R}, {pz:R})");
        }
        Assert.True(arrived, $"did not arrive within 240 frames; ended at ({px}, {pz})");
    }

    /// <summary>
    /// Hand-derived penetration depth, escape rule and selective segment exclusion on a 30°-rotated box:
    /// Box <c>rot30</c> at (10, 20), yaw_deg = 30° (cos = sqrt(3)/2, sin = 1/2), half_w = 2.0, half_d = 1.0;
    /// local (lx, lz) maps to world (10 + lx*cos + lz*sin, 20 - lx*sin + lz*cos).
    /// - At local (1.4, 0.3): distances to ±half_w are 2.0 - 1.4 = 0.6, to ±half_d are 1.0 - 0.3 = 0.7 -&gt; BlockerDepth = 0.6.
    /// - Outward along local +x to (1.6, 0.3) -&gt; BlockerDepth = 0.4 &lt; 0.6 -&gt; Escapes == true.
    /// - Inward along local -x to (1.2, 0.3) -&gt; BlockerDepth = min(0.8, 0.7) = 0.7 &gt; 0.6 -&gt; Escapes == false.
    /// - Outside at local (2.1, 0.3) -&gt; PointBlocked == "", BlockerDepth = 0 -&gt; Escapes == true.
    /// - With a second box <c>guard</c> at (13.5, 20), half 0.5 × 0.5: <c>Segments(..., excludeContaining: from)</c> omits the
    ///   4 edges of <c>rot30</c> containing <c>from</c> and keeps the 4 edges of <c>guard</c>; stepping from <c>from</c> into
    ///   <c>guard</c> (13.5, 20) enters a fresh blocker and is refused (<c>Escapes == false</c>).
    /// </summary>
    [Fact]
    public void Rotated30BoxBlockerDepthEscapesAndSelectiveSegmentExclusion()
    {
        var wb = ParseBlockers("""
            {"blockers":{"boxes":[
              {"id":"rot30","src":"prop","x":10,"z":20,"yaw_deg":30,"half_w":2.0,"half_d":1.0},
              {"id":"guard","src":"prop","x":13.5,"z":20,"yaw_deg":0,"half_w":0.5,"half_d":0.5}
            ]}}
            """);
        double cos = Math.Sqrt(3.0) / 2.0, sin = 0.5;
        P2 WorldOf(double lx, double lz) => new(10.0 + lx * cos + lz * sin, 20.0 - lx * sin + lz * cos);

        var from = WorldOf(1.4, 0.3);
        var outward = WorldOf(1.6, 0.3);
        var deeper = WorldOf(1.2, 0.3);
        var outside = WorldOf(2.1, 0.3);

        Assert.Equal(0.6, wb.BlockerDepth(from.X, from.Z, inPlace: false), 9);
        Assert.Equal(0.4, wb.BlockerDepth(outward.X, outward.Z, inPlace: false), 9);
        Assert.Equal(0.7, wb.BlockerDepth(deeper.X, deeper.Z, inPlace: false), 9);
        Assert.Equal(0.0, wb.BlockerDepth(outside.X, outside.Z, inPlace: false), 9);

        Assert.True(wb.Escapes(from, false, outward.X, outward.Z, false));
        Assert.False(wb.Escapes(from, false, deeper.X, deeper.Z, false));
        Assert.True(wb.Escapes(from, false, outside.X, outside.Z, false));
        Assert.False(wb.Escapes(outside, false, outside.X + 0.1, outside.Z, false));
        Assert.False(wb.Escapes(from, false, 13.5, 20.0, false));

        var allSegs = wb.Segments(from.X, from.Z, reach: 3.0, inPlace: false);
        Assert.Equal(8, allSegs.Count);
        var selective = wb.Segments(from.X, from.Z, reach: 3.0, inPlace: false, excludeContaining: from);
        Assert.Equal(4, selective.Count);
        Assert.Contains(new WallSegment(13.0, 19.5, 14.0, 19.5), selective);
    }

    /// <summary>
    /// README B7b through the real clamp (fix round 2): <c>b-front</c> [16.5, 19.5] × [-11, -9] holds the avatar at
    /// (18, -10.98); <c>b-guard</c> [16.5, 19.5] × [-12.05, -11.35] is the only other blocker; the dt = 0.25 s sprint lead
    /// 0.875 m aims at (18, -11.855), inside <c>b-guard</c>.
    /// - <c>Segments(excludeContaining: from)</c> keeps the 4 edges of <c>b-guard</c> only.
    /// - ONE <see cref="Collide.ClampStepAgainstWalls"/> of the whole step returns <c>from</c>: the step crosses the south face
    ///   z = -11.35 head-on, the slide along it is 0, and <c>from</c> is 0.37 ≥ 0.3 off the face.
    /// - <see cref="BlockerStep.ClampInLeads"/> with 0.15 m leads: ceil(0.875 / 0.15) = 6 parts of 0.145833; part 1 ends at
    ///   -11.125833, 0.224167 &lt; 0.3 off the face and is pushed out to -11.35 + 0.3 = -11.05; parts 2–6 are held there.
    ///   Result (18, -11.05): outside both boxes (PointBlocked == "").
    /// </summary>
    [Fact]
    public void ClampInLeadsReachesTheGuardLineWhereOneClampHolds()
    {
        var wb = ParseBlockers("""
            {"blockers":{"boxes":[
              {"id":"b-front","src":"prop","x":18,"z":-10,"yaw_deg":0,"half_w":1.5,"half_d":1},
              {"id":"b-guard","src":"prop","x":18,"z":-11.7,"yaw_deg":0,"half_w":1.5,"half_d":0.35}
            ]}}
            """);
        var from = new P2(18, -10.98);
        var to = new P2(18, -10.98 - 0.875);
        var others = wb.Segments(from.X, from.Z, WalkBlockers.FigureRadiusM + 0.875, inPlace: false, excludeContaining: from);
        Assert.Equal(4, others.Count);
        Assert.Contains(new WallSegment(19.5, -11.35, 16.5, -11.35), others);

        Assert.Equal(from, Collide.ClampStepAgainstWalls(from, to, others, WalkBlockers.FigureRadiusM));

        var stepped = BlockerStep.ClampInLeads(from, to, others, WalkBlockers.FigureRadiusM, 0.15);
        Assert.Equal(18, stepped.X, 9);
        Assert.Equal(-11.05, stepped.Z, 6);
        Assert.Equal("", wb.PointBlocked(stepped.X, stepped.Z, inPlace: false));
        Assert.True(wb.Escapes(from, false, stepped.X, stepped.Z, false));
    }

    /// <summary>
    /// The place-exit clamp against the outside-only blockers (fix round 2): only a step from a place to a target in NO
    /// place; a target in the same, a nested or a neighbouring footprint (targetInAnyPlace) keeps the in-place rule, and a
    /// step that starts outside every place never needs it (the main clamp is already the outside one).
    /// </summary>
    [Fact]
    public void PlaceExitClampOnlyForTargetsInNoPlace()
    {
        Assert.True(BlockerStep.ClampsPlaceExit(fromInPlace: true, targetInAnyPlace: false));
        Assert.False(BlockerStep.ClampsPlaceExit(fromInPlace: true, targetInAnyPlace: true));
        Assert.False(BlockerStep.ClampsPlaceExit(fromInPlace: false, targetInAnyPlace: false));
        Assert.False(BlockerStep.ClampsPlaceExit(fromInPlace: false, targetInAnyPlace: true));
    }

    /// <summary>
    /// Path-piece probe of the click walk (fix round 2), on the embody fixture's shapes: <c>tape-inside</c> [18, 23] × [1, 3]
    /// (inside_places true), <c>tape-outside</c> [18, 23] × [-3, -1] (inside_places false), box <c>b-front</c>
    /// [16.5, 19.5] × [-11, -9], walk_bounds [-15, 47] × [-15, 15].
    /// - (21.5, 0) → (21.5, 3.6) crosses tape-inside at z = 1 and 3: true in and out of a place.
    /// - (21.5, -0.5) → (21.5, -3.5) crosses tape-outside: true outside a place only.
    /// - (24, 0) → (24, 3.6) passes east of both tapes (x = 24 &gt; 23): false.
    /// - (46, 0) → (47.5, 0) leaves walk_bounds at x = 47: true; touching an edge end-on ((21.5, 0) → (21.5, 1)) counts.
    /// - From (18, -10) inside b-front, (18, -10) → (18, -8) crosses b-front's own edge only: false when b-front contains
    ///   the start (left out), true without the exclusion.
    /// </summary>
    [Fact]
    public void SegmentCrossesRespectsInsidePlacesBoundsAndStartExclusion()
    {
        var wb = ParseBlockers("""
            {"blockers":{
              "boxes":[{"id":"b-front","src":"prop","x":18,"z":-10,"yaw_deg":0,"half_w":1.5,"half_d":1}],
              "barriers":[
                {"id":"tape-inside","kind":"tape","inside_places":true,"polygon":[[18,1],[23,1],[23,3],[18,3]]},
                {"id":"tape-outside","kind":"tape","inside_places":false,"polygon":[[18,-3],[23,-3],[23,-1],[18,-1]]}
              ],
              "walk_bounds":[[-15,-15],[47,-15],[47,15],[-15,15]]}}
            """);
        Assert.True(wb.SegmentCrosses(new P2(21.5, 0), new P2(21.5, 3.6), inPlace: true));
        Assert.True(wb.SegmentCrosses(new P2(21.5, 0), new P2(21.5, 3.6), inPlace: false));
        Assert.True(wb.SegmentCrosses(new P2(21.5, -0.5), new P2(21.5, -3.5), inPlace: false));
        Assert.False(wb.SegmentCrosses(new P2(21.5, -0.5), new P2(21.5, -3.5), inPlace: true));
        Assert.False(wb.SegmentCrosses(new P2(24, 0), new P2(24, 3.6), inPlace: true));
        Assert.True(wb.SegmentCrosses(new P2(46, 0), new P2(47.5, 0), inPlace: true));
        Assert.True(wb.SegmentCrosses(new P2(21.5, 0), new P2(21.5, 1), inPlace: true));

        var inside = new P2(18, -10);
        Assert.True(wb.SegmentCrosses(inside, new P2(18, -8), inPlace: false));
        Assert.False(wb.SegmentCrosses(inside, new P2(18, -8), inPlace: false, excludeContaining: inside, excludeInPlace: false));
    }

    /// <summary>
    /// The reused per-barrier exclusion memo of <see cref="WalkBlockers.Segments"/> is per call: a call excluding the
    /// barrier that contains (20, 2) drops its 4 edges (reach 4 m: the farthest edge x = 23 is 3 m off), the next call with an exclusion point outside it ((20, 5)) keeps
    /// them again, and a third call excluding (20, 2) drops them again.
    /// </summary>
    [Fact]
    public void SegmentsExclusionMemoIsPerCall()
    {
        var wb = ParseBlockers("""
            {"blockers":{"barriers":[{"id":"tape-inside","kind":"tape","inside_places":true,"polygon":[[18,1],[23,1],[23,3],[18,3]]}]}}
            """);
        Assert.Empty(wb.Segments(20, 2, reach: 4, inPlace: true, excludeContaining: new P2(20, 2)));
        Assert.Equal(4, wb.Segments(20, 2, reach: 4, inPlace: true, excludeContaining: new P2(20, 5)).Count);
        Assert.Empty(wb.Segments(20, 2, reach: 4, inPlace: true, excludeContaining: new P2(20, 2)));
    }
}
