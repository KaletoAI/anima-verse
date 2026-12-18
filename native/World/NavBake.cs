using System;
using System.Collections.Generic;
using System.Linq;
using System.Threading.Tasks;
using AnimaNative.Nav;
using AnimaNative.Scatter;
using AnimaNative.Scene;
using Godot;

namespace AnimaNative.World;

/// <summary>
/// Bakes the storey meshes of one location's navigation source (plan 2026-11-25-client-ausfuehrung-e2, decision 1)
/// with Godot's 2D baker on the storey outlines; the result is turned into a 3D mesh and lifted to the storey height
/// (or the terrain outside the room hulls, decision 7). The polygon bake won the measurement against the voxel (Recast)
/// bake (decision 9, docs/superpowers/measurements/2026-11-25-client-ausfuehrung-e2-navmesh.md). Hand derivations:
/// native/fixtures/README.md, section "Nav world"; checks: <c>--check nav</c>, <c>--check navcompare</c>.
/// </summary>
public static class NavBake
{
    /// <summary>
    /// One mesh per storey, parallel to <c>src.Storeys</c>. <paramref name="groundAt"/> (world x, z → world y) is the
    /// terrain under a follow-ground storey; null keeps every vertex on the storey's floor height.
    /// Await it on the main thread: the bake callbacks arrive there, inside the navigation server's sync.
    /// </summary>
    public static async Task<NavigationMesh[]> BakeStoreysAsync(NavSourceData src, NavBakeParams p, Func<double, double, double>? groundAt)
        => await Task.WhenAll(src.Storeys.Select(s => BakeAsync(s, p, groundAt)));

    /// <summary>
    /// The same bake as <see cref="BakeStoreysAsync"/>, synchronous on the calling thread (<c>--check navcompare</c>):
    /// <paramref name="bakeMs"/> is the time spent inside Godot's synchronous bake calls only — not the source
    /// preparation, not a server sync (review W7: the async callback arrives with the frame).
    /// </summary>
    public static NavigationMesh[] BakeStoreys(NavSourceData src, NavBakeParams p, Func<double, double, double>? groundAt, out double bakeMs)
    {
        var watch = new System.Diagnostics.Stopwatch();
        var meshes = new NavigationMesh[src.Storeys.Count];
        for (int i = 0; i < meshes.Length; i++)
        {
            var s = src.Storeys[i];
            var origin = OriginOf(s);
            var (poly, data) = Input(s, p, origin);
            watch.Start();
            NavigationServer2D.BakeFromSourceGeometryData(poly, data);
            watch.Stop();
            meshes[i] = Checked(s, Lift(poly.GetNavigationMesh(), p, (x, z) => HeightAt(s, groundAt, x, z), origin));
        }
        bakeMs = watch.Elapsed.TotalMilliseconds;
        return meshes;
    }

    /// <summary>
    /// The threshold hourglass as its own mesh: its three convex parts (neck and the two funnels) as polygons of one
    /// <see cref="NavigationPolygon"/> over shared corners (a corner within 1e-6 m of an earlier one is that one, so the
    /// parts are connected inside the region), turned into 3D the same way as a storey (so its winding matches the storey
    /// meshes it is welded to), at <c>t.Y</c>.
    /// </summary>
    public static NavigationMesh ThresholdMesh(NavThreshold t, NavBakeParams p)
    {
        var poly = new NavigationPolygon { CellSize = (float)p.CellSize };
        var verts = new List<P2>();
        int Index(P2 q)
        {
            for (int i = 0; i < verts.Count; i++)
                if (Math.Abs(verts[i].X - q.X) <= 1e-6 && Math.Abs(verts[i].Z - q.Z) <= 1e-6) return i;
            verts.Add(q);
            return verts.Count - 1;
        }
        var polygons = t.Parts.Select(part => part.Select(Index).ToArray()).ToList();
        poly.SetVertices(verts.Select(q => new Vector2((float)q.X, (float)q.Z)).ToArray());
        foreach (var indices in polygons) poly.AddPolygon(indices);
        return Lift(poly.GetNavigationMesh(), p, (_, _) => t.Y);
    }

    /// <summary>
    /// A storey bake whose callback has not arrived after this long fails with a <see cref="TimeoutException"/>: the
    /// caller logs it and frees the slot's job, instead of waiting for ever with the location left without a mesh
    /// (final review E2, M-1).
    /// </summary>
    public static readonly TimeSpan BakeTimeout = TimeSpan.FromSeconds(30);

    private static async Task<NavigationMesh> BakeAsync(NavStoreySource s, NavBakeParams p, Func<double, double, double>? groundAt)
    {
        var origin = OriginOf(s);
        var (poly, data) = Input(s, p, origin);
        var done = new TaskCompletionSource<bool>(TaskCreationOptions.RunContinuationsAsynchronously);
        NavigationServer2D.BakeFromSourceGeometryDataAsync(poly, data, Callable.From(() => done.TrySetResult(true)));
        if (await Task.WhenAny(done.Task, Task.Delay(BakeTimeout)) != done.Task)
            throw new TimeoutException($"storey level {s.Level}: no bake callback within {BakeTimeout.TotalSeconds:0} s");
        return Checked(s, Lift(poly.GetNavigationMesh(), p, (x, z) => HeightAt(s, groundAt, x, z), origin));
    }

    /// <summary>
    /// Where a storey is baked: the centre of its floors' bounding box, rounded to whole metres (a whole number of
    /// 0.05 m cells, so the baker's cell grid stays where it was). Godot's 2D baker works in float32: at world
    /// coordinates of a few thousand metres its resolution is about 0.1 mm, and nearly coincident edges (a planter
    /// at the plot's edge, user report 2026-12-19, the pawnshop at x ≈ −1784) collapse into geometry its convex
    /// partition refuses — no polygon at all. Around the origin the same source bakes at every yaw.
    /// </summary>
    internal static P2 OriginOf(NavStoreySource s)
    {
        double minX = double.PositiveInfinity, minZ = double.PositiveInfinity;
        double maxX = double.NegativeInfinity, maxZ = double.NegativeInfinity;
        foreach (var floor in s.Floors)
            foreach (var q in floor.Outline)
            {
                if (!double.IsFinite(q.X) || !double.IsFinite(q.Z)) continue;
                minX = Math.Min(minX, q.X); maxX = Math.Max(maxX, q.X);
                minZ = Math.Min(minZ, q.Z); maxZ = Math.Max(maxZ, q.Z);
            }
        return minX <= maxX && minZ <= maxZ
            ? new P2(Math.Round((minX + maxX) / 2), Math.Round((minZ + maxZ) / 2))
            : new P2(0, 0);
    }

    /// <summary>
    /// A storey with floors whose bake came back without a single polygon is a FAILED bake (the baker refused the
    /// source geometry), not an empty storey: it throws, so the caller logs it and the location gets no navigation —
    /// the avatar walks with the wall collision instead of being held on the only regions left, the door thresholds
    /// (user report 2026-12-19: trapped ±0.285 m around the pawnshop's front door).
    /// </summary>
    private static NavigationMesh Checked(NavStoreySource s, NavigationMesh mesh)
        => s.Floors.Count > 0 && mesh.GetPolygonCount() == 0
            ? throw new InvalidOperationException($"storey level {s.Level}: the bake produced no walkable polygon")
            : mesh;

    /// <summary>The storey outlines as 2D source geometry around <paramref name="origin"/> and the empty polygon the 2D baker fills.</summary>
    private static (NavigationPolygon, NavigationMeshSourceGeometryData2D) Input(NavStoreySource s, NavBakeParams p, P2 origin)
    {
        var data = new NavigationMeshSourceGeometryData2D();
        foreach (var floor in s.Floors)
        {
            data.AddTraversableOutline(Flat(floor.Outline, origin));
            foreach (var hole in floor.Holes) data.AddObstructionOutline(Flat(hole, origin));
        }
        foreach (var ob in s.Obstacles.Where(o => Blocks(s, o, p)))
            data.AddObstructionOutline(Flat(ob.Outline, origin));
        return (new NavigationPolygon { AgentRadius = (float)p.AgentRadius, CellSize = (float)p.CellSize }, data);
    }

    /// <summary>An obstacle counts when its height band reaches into the walking space above the storey floor.</summary>
    private static bool Blocks(NavStoreySource s, NavObstacle o, NavBakeParams p)
        => o.TopY > s.FloorY + p.AgentMaxClimb && o.BottomY < s.FloorY + p.AgentHeight;

    /// <summary>Decision 7: inside a room hull (or without terrain) the storey floor, outside it the terrain.</summary>
    private static double HeightAt(NavStoreySource s, Func<double, double, double>? groundAt, double x, double z)
    {
        if (!s.FollowGround || groundAt is null) return s.FloorY;
        foreach (var hull in s.Hulls)
            if (SceneView.PointInPolygon(x, z, hull)) return s.FloorY;
        return groundAt(x, z);
    }

    /// <summary>
    /// The 2D bake result (vertices (x, 0, z)) as a fresh mesh with every vertex lifted to <paramref name="yAt"/> and the
    /// map's cell size / height, so the region matches its map. A bake made around <paramref name="origin"/> moves back
    /// to world metres here (the sum in double, one rounding to float).
    /// </summary>
    private static NavigationMesh Lift(NavigationMesh flat, NavBakeParams p, Func<double, double, double> yAt, P2 origin = default)
    {
        var verts = flat.GetVertices();
        for (int i = 0; i < verts.Length; i++)
        {
            double x = verts[i].X + origin.X, z = verts[i].Z + origin.Z;
            verts[i] = new Vector3((float)x, (float)yAt(x, z), (float)z);
        }
        var mesh = new NavigationMesh
        {
            CellSize = (float)p.CellSize,
            CellHeight = (float)p.CellHeight,
            AgentRadius = (float)p.AgentRadius,
            AgentHeight = (float)p.AgentHeight,
            AgentMaxClimb = (float)p.AgentMaxClimb,
            AgentMaxSlope = (float)p.AgentMaxSlopeDeg,
        };
        mesh.SetVertices(verts);
        for (int i = 0; i < flat.GetPolygonCount(); i++) mesh.AddPolygon(flat.GetPolygon(i));
        return mesh;
    }

    private static Vector2[] Flat(IEnumerable<P2> ring, P2 origin)
        => ring.Select(q => new Vector2((float)(q.X - origin.X), (float)(q.Z - origin.Z))).ToArray();
}
