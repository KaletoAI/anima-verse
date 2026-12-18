using System;
using System.Collections.Generic;
using System.Text.Json;
using AnimaNative.Scatter;
using AnimaNative.World;

namespace AnimaNative.Embody;

/// <summary>One server-authored rotated blocker rectangle on the world XZ plane (<c>blockers.boxes[]</c>).</summary>
public sealed record BlockBox(string Id, string Src, double X, double Z, double YawDeg, double HalfW, double HalfD);

/// <summary>One walk-blocking polygon barrier (<c>blockers.barriers[]</c>); active inside places only when <see cref="InsidePlaces"/> is true.</summary>
public sealed record Barrier(string Id, string Kind, bool InsidePlaces, IReadOnlyList<P2> Polygon);

/// <summary>
/// Server-authored hard walk boundaries from <c>GET /play/terrain</c> (<c>blockers</c>): rotated prop/along boxes,
/// polygon barriers and optional outer <c>walk_bounds</c>, indexed once on a 16 m uniform grid for per-frame point
/// probes, wall-segment queries and AABB box lookups.
/// </summary>
public sealed class WalkBlockers
{
    /// <summary>The server's walking figure radius in metres (deliberately larger than <see cref="Collide.BodyRadiusM"/>).</summary>
    public const double FigureRadiusM = 0.3;

    private const double CellM = 16.0;
    private const double GeomEps = 1e-12;
    private const double SegEps = 1e-9;
    private const double Sqrt2 = 1.4142135623730951;
    private const long MaxCellsPerItem = 4096;

    private readonly record struct PreparedBox(
        double X, double Z, double Cos, double Sin, double HalfW, double HalfD,
        double MinX, double MinZ, double MaxX, double MaxZ,
        WallSegment S0, WallSegment S1, WallSegment S2, WallSegment S3);

    // BarrierIndex >= 0 refers to _barriers[BarrierIndex]; BarrierIndex == -1 is a walk_bounds edge.
    private readonly record struct PreparedEdge(
        int BarrierIndex, WallSegment Segment,
        double MinX, double MinZ, double MaxX, double MaxZ);

    private readonly record struct PreparedPoly(double MinX, double MinZ, double MaxX, double MaxZ);

    public IReadOnlyList<BlockBox> Boxes { get; }
    public IReadOnlyList<Barrier> Barriers { get; }
    public IReadOnlyList<P2>? Bounds { get; }

    public static WalkBlockers Empty { get; } = new(Array.Empty<BlockBox>(), Array.Empty<Barrier>(), null);

    private readonly BlockBox[] _rawBoxes;
    private readonly Barrier[] _barriers;
    private readonly P2[]? _bounds;
    private readonly PreparedBox[] _boxes;
    private readonly PreparedEdge[] _edges;
    private readonly PreparedPoly[] _polys;

    private readonly Dictionary<(int, int), int[]> _boxGrid;
    private readonly int[] _wideBoxes;
    private readonly int _boxMinCx, _boxMaxCx, _boxMinCz, _boxMaxCz;

    private readonly Dictionary<(int, int), int[]> _edgeGrid;
    private readonly int[] _wideEdges;
    private readonly int _edgeMinCx, _edgeMaxCx, _edgeMinCz, _edgeMaxCz;

    private readonly Dictionary<(int, int), int[]> _polyGrid;
    private readonly int[] _widePolys;

    // Per-call memo of Segments(excludeContaining): "barrier bi contains the exclusion point" is valid while
    // _exStamp[bi] == _exGeneration (one increment per call, no clearing, no per-frame allocation). Reused instance
    // state: Segments / SegmentCrosses are NOT thread-safe (the avatar step and the click walk call them on the main
    // thread only).
    private readonly int[] _exStamp;
    private readonly bool[] _exSkip;
    private int _exGeneration;

    private WalkBlockers(BlockBox[] boxes, Barrier[] barriers, P2[]? bounds)
    {
        _rawBoxes = boxes;
        _barriers = barriers;
        _bounds = bounds;
        _exStamp = new int[barriers.Length];
        _exSkip = new bool[barriers.Length];
        Boxes = boxes;
        Barriers = barriers;
        Bounds = bounds;

        _boxes = new PreparedBox[boxes.Length];
        var boxBuckets = new Dictionary<(int, int), List<int>>();
        var wideBoxes = new List<int>();
        int bMinCx = int.MaxValue, bMaxCx = int.MinValue, bMinCz = int.MaxValue, bMaxCz = int.MinValue;

        for (int i = 0; i < boxes.Length; i++)
        {
            var b = boxes[i];
            double yawRad = b.YawDeg * Math.PI / 180.0;
            double cos = Math.Cos(yawRad), sin = Math.Sin(yawRad);
            double extX = b.HalfW * Math.Abs(cos) + b.HalfD * Math.Abs(sin);
            double extZ = b.HalfW * Math.Abs(sin) + b.HalfD * Math.Abs(cos);
            var c = CornersCore(b.X, b.Z, cos, sin, b.HalfW, b.HalfD);
            var pb = new PreparedBox(
                b.X, b.Z, cos, sin, b.HalfW, b.HalfD,
                b.X - extX, b.Z - extZ, b.X + extX, b.Z + extZ,
                new WallSegment(c[0].X, c[0].Z, c[1].X, c[1].Z),
                new WallSegment(c[1].X, c[1].Z, c[2].X, c[2].Z),
                new WallSegment(c[2].X, c[2].Z, c[3].X, c[3].Z),
                new WallSegment(c[3].X, c[3].Z, c[0].X, c[0].Z));
            _boxes[i] = pb;
            InsertAabb(i, pb.MinX, pb.MinZ, pb.MaxX, pb.MaxZ, boxBuckets, wideBoxes,
                ref bMinCx, ref bMaxCx, ref bMinCz, ref bMaxCz);
        }

        _boxGrid = Freeze(boxBuckets);
        _wideBoxes = wideBoxes.Count == 0 ? Array.Empty<int>() : wideBoxes.ToArray();
        _boxMinCx = bMinCx; _boxMaxCx = bMaxCx; _boxMinCz = bMinCz; _boxMaxCz = bMaxCz;

        _polys = new PreparedPoly[barriers.Length];
        var polyBuckets = new Dictionary<(int, int), List<int>>();
        var widePolys = new List<int>();
        int pMinCx = int.MaxValue, pMaxCx = int.MinValue, pMinCz = int.MaxValue, pMaxCz = int.MinValue;

        var edges = new List<PreparedEdge>();
        for (int bi = 0; bi < barriers.Length; bi++)
        {
            var poly = barriers[bi].Polygon;
            double minX = double.PositiveInfinity, minZ = double.PositiveInfinity;
            double maxX = double.NegativeInfinity, maxZ = double.NegativeInfinity;
            for (int k = 0; k < poly.Count; k++)
            {
                var p = poly[k];
                if (p.X < minX) minX = p.X;
                if (p.X > maxX) maxX = p.X;
                if (p.Z < minZ) minZ = p.Z;
                if (p.Z > maxZ) maxZ = p.Z;
            }
            _polys[bi] = new PreparedPoly(minX, minZ, maxX, maxZ);
            InsertAabb(bi, minX, minZ, maxX, maxZ, polyBuckets, widePolys,
                ref pMinCx, ref pMaxCx, ref pMinCz, ref pMaxCz);
            AddPolygonEdges(poly, bi, edges);
        }

        if (bounds is not null)
            AddPolygonEdges(bounds, -1, edges);

        _polyGrid = Freeze(polyBuckets);
        _widePolys = widePolys.Count == 0 ? Array.Empty<int>() : widePolys.ToArray();

        _edges = edges.Count == 0 ? Array.Empty<PreparedEdge>() : edges.ToArray();
        var edgeBuckets = new Dictionary<(int, int), List<int>>();
        var wideEdges = new List<int>();
        int eMinCx = int.MaxValue, eMaxCx = int.MinValue, eMinCz = int.MaxValue, eMaxCz = int.MinValue;
        for (int ei = 0; ei < _edges.Length; ei++)
        {
            var e = _edges[ei];
            InsertAabb(ei, e.MinX, e.MinZ, e.MaxX, e.MaxZ, edgeBuckets, wideEdges,
                ref eMinCx, ref eMaxCx, ref eMinCz, ref eMaxCz);
        }

        _edgeGrid = Freeze(edgeBuckets);
        _wideEdges = wideEdges.Count == 0 ? Array.Empty<int>() : wideEdges.ToArray();
        _edgeMinCx = eMinCx; _edgeMaxCx = eMaxCx; _edgeMinCz = eMinCz; _edgeMaxCz = eMaxCz;
    }

    private static void AddPolygonEdges(IReadOnlyList<P2> poly, int barrierIndex, List<PreparedEdge> edges)
    {
        int n = poly.Count;
        for (int i = 0; i < n; i++)
        {
            var a = poly[i];
            var b = poly[(i + 1) % n];
            if (double.Hypot(b.X - a.X, b.Z - a.Z) < SegEps) continue;
            edges.Add(new PreparedEdge(
                barrierIndex,
                new WallSegment(a.X, a.Z, b.X, b.Z),
                Math.Min(a.X, b.X), Math.Min(a.Z, b.Z),
                Math.Max(a.X, b.X), Math.Max(a.Z, b.Z)));
        }
    }

    private static int Cell(double v)
    {
        double f = Math.Floor(v / CellM);
        if (f <= int.MinValue + 1) return int.MinValue + 1;
        if (f >= int.MaxValue - 1) return int.MaxValue - 1;
        return (int)f;
    }

    private static void InsertAabb(
        int index, double minX, double minZ, double maxX, double maxZ,
        Dictionary<(int, int), List<int>> buckets, List<int> wide,
        ref int minCx, ref int maxCx, ref int minCz, ref int maxCz)
    {
        int cx0 = Cell(minX), cx1 = Cell(maxX), cz0 = Cell(minZ), cz1 = Cell(maxZ);
        long spanX = (long)cx1 - cx0 + 1, spanZ = (long)cz1 - cz0 + 1;
        if (spanX <= 0 || spanZ <= 0 || spanX > MaxCellsPerItem || spanZ > MaxCellsPerItem || spanX * spanZ > MaxCellsPerItem)
        {
            wide.Add(index);
            return;
        }
        if (cx0 < minCx) minCx = cx0;
        if (cx1 > maxCx) maxCx = cx1;
        if (cz0 < minCz) minCz = cz0;
        if (cz1 > maxCz) maxCz = cz1;
        for (int cz = cz0; cz <= cz1; cz++)
        {
            for (int cx = cx0; cx <= cx1; cx++)
            {
                if (!buckets.TryGetValue((cx, cz), out var list))
                {
                    list = new List<int>();
                    buckets[(cx, cz)] = list;
                }
                list.Add(index);
            }
        }
    }

    private static Dictionary<(int, int), int[]> Freeze(Dictionary<(int, int), List<int>> buckets)
    {
        var frozen = new Dictionary<(int, int), int[]>(buckets.Count);
        foreach (var kv in buckets)
            frozen[kv.Key] = kv.Value.ToArray();
        return frozen;
    }

    /// <summary>
    /// Parse the <c>blockers</c> block of a <c>GET /play/terrain</c> root object; returns <see cref="Empty"/> when absent.
    /// Boxes with non-finite numbers or non-positive half-extents and polygons with fewer than 3 finite vertices are skipped.
    /// </summary>
    public static WalkBlockers Parse(JsonElement terrainRoot)
    {
        if (terrainRoot.ValueKind != JsonValueKind.Object
            || !terrainRoot.TryGetProperty("blockers", out var block)
            || block.ValueKind != JsonValueKind.Object)
            return Empty;

        var boxes = new List<BlockBox>();
        foreach (var b in Json.Arr(block, "boxes"))
        {
            if (b.ValueKind != JsonValueKind.Object) continue;
            if (Json.NumOrNull(b, "x") is not double x || Json.NumOrNull(b, "z") is not double z) continue;
            if (Json.NumOrNull(b, "half_w") is not double hw || Json.NumOrNull(b, "half_d") is not double hd) continue;
            if (hw <= 0 || hd <= 0) continue;
            double yaw = 0;
            if (b.TryGetProperty("yaw_deg", out var yEl))
            {
                // A non-numeric yaw reads as 0, like the server's _unpack_box.
                if (Json.NumOrNull(yEl) is double y) yaw = y;
            }
            boxes.Add(new BlockBox(Json.Str(b, "id"), Json.Str(b, "src"), x, z, yaw, hw, hd));
        }

        var barriers = new List<Barrier>();
        foreach (var br in Json.Arr(block, "barriers"))
        {
            if (br.ValueKind != JsonValueKind.Object) continue;
            if (!br.TryGetProperty("polygon", out var polyEl) || ParsePolygon(polyEl) is not { } poly) continue;
            barriers.Add(new Barrier(Json.Str(br, "id"), Json.Str(br, "kind"), Json.Bool(br, "inside_places"), poly));
        }

        P2[]? bounds = null;
        if (block.TryGetProperty("walk_bounds", out var wbEl) && wbEl.ValueKind == JsonValueKind.Array)
            bounds = ParsePolygon(wbEl);

        if (boxes.Count == 0 && barriers.Count == 0 && bounds is null)
            return Empty;

        return new WalkBlockers(boxes.ToArray(), barriers.ToArray(), bounds);
    }

    private static P2[]? ParsePolygon(JsonElement el)
    {
        if (el.ValueKind != JsonValueKind.Array) return null;
        var pts = new List<P2>();
        foreach (var p in el.EnumerateArray())
        {
            if (p.ValueKind != JsonValueKind.Array || p.GetArrayLength() < 2) return null;
            if (Json.NumOrNull(p[0]) is not double x || Json.NumOrNull(p[1]) is not double z) return null;
            var pt = new P2(x, z);
            if (pts.Count == 0 || pts[^1] != pt) pts.Add(pt);
        }
        while (pts.Count >= 2 && pts[0] == pts[^1]) pts.RemoveAt(pts.Count - 1);
        return pts.Count >= 3 ? pts.ToArray() : null;
    }

    /// <summary>
    /// Four world-metre corners <c>[(-hw,-hd), (+hw,-hd), (+hw,+hd), (-hw,+hd)]</c> mapped through the server's
    /// <c>walk_blockers.box_corners</c> convention (<c>yaw = 0</c> faces <c>+z</c>, <c>yaw = +90°</c> faces <c>+x</c>).
    /// </summary>
    public static P2[] Corners(BlockBox box)
    {
        if (!double.IsFinite(box.X) || !double.IsFinite(box.Z) || !double.IsFinite(box.YawDeg)
            || !double.IsFinite(box.HalfW) || !double.IsFinite(box.HalfD)
            || box.HalfW <= 0 || box.HalfD <= 0)
            return Array.Empty<P2>();
        double yawRad = box.YawDeg * Math.PI / 180.0;
        return CornersCore(box.X, box.Z, Math.Cos(yawRad), Math.Sin(yawRad), box.HalfW, box.HalfD);
    }

    private static P2[] CornersCore(double cx, double cz, double cos, double sin, double hw, double hd)
    {
        P2 Corner(double lx, double lz) => new(cx + lx * cos + lz * sin, cz - lx * sin + lz * cos);
        return new[] { Corner(-hw, -hd), Corner(hw, -hd), Corner(hw, hd), Corner(-hw, hd) };
    }

    /// <summary>
    /// Returns <c>"bounds"</c>, <c>"prop"</c>, <c>"barrier"</c> or <c>""</c> in server priority order.
    /// <paramref name="radius"/> inflates boxes and barriers (distance ≤ radius hits) and shrinks <see cref="Bounds"/>
    /// inward (distance to a bounds edge &lt; radius counts as outside).
    /// </summary>
    public string PointBlocked(double x, double z, bool inPlace, double radius = 0)
    {
        if (!double.IsFinite(x) || !double.IsFinite(z))
            return _bounds is not null ? "bounds" : "";

        double r = double.IsFinite(radius) && radius > 0 ? radius : 0;

        if (_bounds is not null)
        {
            bool inside = ScatterMath.PointInRing(x, z, _bounds);
            if (!inside)
            {
                if (r > 0 || !TouchesAnyEdge(x, z, 0, boundsEdges: true, inPlace: false, inclusive: true))
                    return "bounds";
            }
            else if (r > 0 && TouchesAnyEdge(x, z, r, boundsEdges: true, inPlace: false, inclusive: false))
            {
                return "bounds";
            }
        }

        if (_boxes.Length > 0 && HitsAnyBox(x, z, r))
            return "prop";

        if (_barriers.Length > 0 && HitsAnyBarrier(x, z, inPlace, r))
            return "barrier";

        return "";
    }

    private bool HitsAnyBox(double x, double z, double r)
    {
        double reach = r * Sqrt2 + GeomEps;
        int cx0 = Math.Max(Cell(x - reach), _boxMinCx), cx1 = Math.Min(Cell(x + reach), _boxMaxCx);
        int cz0 = Math.Max(Cell(z - reach), _boxMinCz), cz1 = Math.Min(Cell(z + reach), _boxMaxCz);

        if (cx0 <= cx1 && cz0 <= cz1)
        {
            long cellCount = ((long)cx1 - cx0 + 1) * ((long)cz1 - cz0 + 1);
            if (cellCount > _boxes.Length)
            {
                for (int i = 0; i < _boxes.Length; i++)
                    if (PointInBox(in _boxes[i], x, z, r)) return true;
                return false;
            }
            for (int cz = cz0; cz <= cz1; cz++)
            {
                for (int cx = cx0; cx <= cx1; cx++)
                {
                    if (!_boxGrid.TryGetValue((cx, cz), out var list)) continue;
                    for (int k = 0; k < list.Length; k++)
                        if (PointInBox(in _boxes[list[k]], x, z, r)) return true;
                }
            }
        }

        for (int k = 0; k < _wideBoxes.Length; k++)
            if (PointInBox(in _boxes[_wideBoxes[k]], x, z, r)) return true;

        return false;
    }

    private bool HitsAnyBarrier(double x, double z, bool inPlace, double r)
    {
        int pcx = Cell(x), pcz = Cell(z);
        if (_polyGrid.TryGetValue((pcx, pcz), out var polyList))
        {
            for (int k = 0; k < polyList.Length; k++)
            {
                int bi = polyList[k];
                var br = _barriers[bi];
                if (inPlace && !br.InsidePlaces) continue;
                ref readonly var pp = ref _polys[bi];
                if (x < pp.MinX || x > pp.MaxX || z < pp.MinZ || z > pp.MaxZ) continue;
                if (ScatterMath.PointInRing(x, z, br.Polygon)) return true;
            }
        }
        for (int k = 0; k < _widePolys.Length; k++)
        {
            int bi = _widePolys[k];
            var br = _barriers[bi];
            if (inPlace && !br.InsidePlaces) continue;
            ref readonly var pp = ref _polys[bi];
            if (x < pp.MinX || x > pp.MaxX || z < pp.MinZ || z > pp.MaxZ) continue;
            if (ScatterMath.PointInRing(x, z, br.Polygon)) return true;
        }

        return TouchesAnyEdge(x, z, r, boundsEdges: false, inPlace: inPlace, inclusive: true);
    }

    private bool TouchesAnyEdge(double x, double z, double r, bool boundsEdges, bool inPlace, bool inclusive)
    {
        if (_edges.Length == 0) return false;
        double limit = inclusive ? r + GeomEps : r - GeomEps;
        if (limit < 0) return false;
        double reach = r + GeomEps;
        int cx0 = Math.Max(Cell(x - reach), _edgeMinCx), cx1 = Math.Min(Cell(x + reach), _edgeMaxCx);
        int cz0 = Math.Max(Cell(z - reach), _edgeMinCz), cz1 = Math.Min(Cell(z + reach), _edgeMaxCz);

        bool MatchEdge(in PreparedEdge e)
        {
            if (boundsEdges ? e.BarrierIndex != -1 : e.BarrierIndex < 0) return false;
            if (!boundsEdges && inPlace && !_barriers[e.BarrierIndex].InsidePlaces) return false;
            if (x + limit < e.MinX || x - limit > e.MaxX || z + limit < e.MinZ || z - limit > e.MaxZ) return false;
            double d = PointSegmentDistance(x, z, e.Segment);
            return inclusive ? d <= limit : d < limit;
        }

        if (cx0 <= cx1 && cz0 <= cz1)
        {
            long cellCount = ((long)cx1 - cx0 + 1) * ((long)cz1 - cz0 + 1);
            if (cellCount > _edges.Length)
            {
                for (int i = 0; i < _edges.Length; i++)
                    if (MatchEdge(in _edges[i])) return true;
                return false;
            }
            for (int cz = cz0; cz <= cz1; cz++)
            {
                for (int cx = cx0; cx <= cx1; cx++)
                {
                    if (!_edgeGrid.TryGetValue((cx, cz), out var list)) continue;
                    for (int k = 0; k < list.Length; k++)
                        if (MatchEdge(in _edges[list[k]])) return true;
                }
            }
        }

        for (int k = 0; k < _wideEdges.Length; k++)
            if (MatchEdge(in _edges[_wideEdges[k]])) return true;

        return false;
    }

    /// <summary>
    /// Edges of every box, active barrier and <see cref="Bounds"/> whose axis-aligned bounding box touches the circle
    /// <c>(x, z, reach)</c>. When <paramref name="excludeContaining"/> is given, omits only the specific boxes, active
    /// barriers (evaluated with <paramref name="excludeInPlace"/>, defaulting to <paramref name="inPlace"/>) or
    /// <see cref="Bounds"/> that already contain that point at radius 0, so an escaping step still clamps against all other
    /// blockers. Returns a shared static empty instance when nothing touches (no per-frame allocation). The per-barrier
    /// exclusion memo is reused instance state: not thread-safe.
    /// </summary>
    public IReadOnlyList<WallSegment> Segments(
        double x, double z, double reach, bool inPlace,
        P2? excludeContaining = null, bool? excludeInPlace = null)
    {
        if ((_boxes.Length == 0 && _edges.Length == 0)
            || !double.IsFinite(x) || !double.IsFinite(z) || !double.IsFinite(reach) || reach < 0)
            return Array.Empty<WallSegment>();

        bool hasEx = excludeContaining is { } exPt && double.IsFinite(exPt.X) && double.IsFinite(exPt.Z);
        P2 ex = excludeContaining ?? default;
        bool exInPlace = excludeInPlace ?? inPlace;
        List<WallSegment>? result = null;

        if (_boxes.Length > 0)
        {
            int cx0 = Math.Max(Cell(x - reach), _boxMinCx), cx1 = Math.Min(Cell(x + reach), _boxMaxCx);
            int cz0 = Math.Max(Cell(z - reach), _boxMinCz), cz1 = Math.Min(Cell(z + reach), _boxMaxCz);
            bool multiCell = (cx0 < cx1 || cz0 < cz1) || _wideBoxes.Length > 0;
            HashSet<int>? seen = null;

            void TryAddBox(int idx)
            {
                ref readonly var b = ref _boxes[idx];
                if (!AabbTouchesCircle(b.MinX, b.MinZ, b.MaxX, b.MaxZ, x, z, reach)) return;
                if (hasEx && PointInBox(in b, ex.X, ex.Z, 0)) return;
                if (multiCell && !(seen ??= new HashSet<int>()).Add(idx)) return;
                result ??= new List<WallSegment>();
                result.Add(b.S0);
                result.Add(b.S1);
                result.Add(b.S2);
                result.Add(b.S3);
            }

            if (cx0 <= cx1 && cz0 <= cz1)
            {
                long cellCount = ((long)cx1 - cx0 + 1) * ((long)cz1 - cz0 + 1);
                if (cellCount > _boxes.Length)
                {
                    multiCell = false;
                    for (int i = 0; i < _boxes.Length; i++) TryAddBox(i);
                }
                else
                {
                    for (int cz = cz0; cz <= cz1; cz++)
                    {
                        for (int cx = cx0; cx <= cx1; cx++)
                        {
                            if (!_boxGrid.TryGetValue((cx, cz), out var list)) continue;
                            for (int k = 0; k < list.Length; k++) TryAddBox(list[k]);
                        }
                    }
                }
            }

            if (multiCell)
            {
                for (int k = 0; k < _wideBoxes.Length; k++) TryAddBox(_wideBoxes[k]);
            }
        }

        if (_edges.Length > 0)
        {
            int cx0 = Math.Max(Cell(x - reach), _edgeMinCx), cx1 = Math.Min(Cell(x + reach), _edgeMaxCx);
            int cz0 = Math.Max(Cell(z - reach), _edgeMinCz), cz1 = Math.Min(Cell(z + reach), _edgeMaxCz);
            bool multiCell = (cx0 < cx1 || cz0 < cz1) || _wideEdges.Length > 0;
            HashSet<int>? seen = null;
            bool? boundsExcluded = null;
            int generation = 0;
            if (hasEx)
            {
                if (++_exGeneration == 0)
                {
                    Array.Clear(_exStamp);
                    _exGeneration = 1;
                }
                generation = _exGeneration;
            }

            void TryAddEdge(int idx)
            {
                ref readonly var e = ref _edges[idx];
                if (e.BarrierIndex >= 0 && inPlace && !_barriers[e.BarrierIndex].InsidePlaces) return;
                if (!AabbTouchesCircle(e.MinX, e.MinZ, e.MaxX, e.MaxZ, x, z, reach)) return;
                if (hasEx)
                {
                    if (e.BarrierIndex < 0)
                    {
                        boundsExcluded ??= OutsideBounds(ex.X, ex.Z);
                        if (boundsExcluded == true) return;
                    }
                    else
                    {
                        int bi = e.BarrierIndex;
                        if (_exStamp[bi] != generation)
                        {
                            _exSkip[bi] = PointInBarrier(bi, ex.X, ex.Z, exInPlace);
                            _exStamp[bi] = generation;
                        }
                        if (_exSkip[bi]) return;
                    }
                }
                if (multiCell && !(seen ??= new HashSet<int>()).Add(idx)) return;
                result ??= new List<WallSegment>();
                result.Add(e.Segment);
            }

            if (cx0 <= cx1 && cz0 <= cz1)
            {
                long cellCount = ((long)cx1 - cx0 + 1) * ((long)cz1 - cz0 + 1);
                if (cellCount > _edges.Length)
                {
                    multiCell = false;
                    for (int i = 0; i < _edges.Length; i++) TryAddEdge(i);
                }
                else
                {
                    for (int cz = cz0; cz <= cz1; cz++)
                    {
                        for (int cx = cx0; cx <= cx1; cx++)
                        {
                            if (!_edgeGrid.TryGetValue((cx, cz), out var list)) continue;
                            for (int k = 0; k < list.Length; k++) TryAddEdge(list[k]);
                        }
                    }
                }
            }

            if (multiCell)
            {
                for (int k = 0; k < _wideEdges.Length; k++) TryAddEdge(_wideEdges[k]);
            }
        }

        return result is null ? Array.Empty<WallSegment>() : result;
    }

    /// <summary>
    /// B6b fix round 2: true when the straight path piece <paramref name="a"/> → <paramref name="b"/> crosses or touches an
    /// edge of a box, of a barrier active for <paramref name="inPlace"/> or of <see cref="Bounds"/> (radius 0 — the navmesh
    /// keeps its own agent radius off them). The blockers that already contain <paramref name="excludeContaining"/> (the
    /// walker's start, judged with <paramref name="excludeInPlace"/>) are left out like in <see cref="Segments"/>: a path
    /// that starts outside every other blocker cannot get into one without crossing its edge, so the edge test alone
    /// decides. Not thread-safe (see <see cref="Segments"/>).
    /// </summary>
    public bool SegmentCrosses(P2 a, P2 b, bool inPlace, P2? excludeContaining = null, bool? excludeInPlace = null)
    {
        if (!double.IsFinite(a.X) || !double.IsFinite(a.Z) || !double.IsFinite(b.X) || !double.IsFinite(b.Z)) return false;
        double half = double.Hypot(b.X - a.X, b.Z - a.Z) / 2;
        var segs = Segments((a.X + b.X) / 2, (a.Z + b.Z) / 2, half, inPlace, excludeContaining, excludeInPlace);
        for (int i = 0; i < segs.Count; i++)
            if (PiecesTouch(a, b, segs[i])) return true;
        return false;
    }

    private static bool PiecesTouch(P2 a, P2 b, WallSegment s)
    {
        static double Orient(double ax, double az, double bx, double bz, double cx, double cz)
            => (bx - ax) * (cz - az) - (bz - az) * (cx - ax);
        static bool Within(double ax, double az, double bx, double bz, double px, double pz)
            => px >= Math.Min(ax, bx) - SegEps && px <= Math.Max(ax, bx) + SegEps
            && pz >= Math.Min(az, bz) - SegEps && pz <= Math.Max(az, bz) + SegEps;
        double d1 = Orient(s.Ax, s.Az, s.Bx, s.Bz, a.X, a.Z), d2 = Orient(s.Ax, s.Az, s.Bx, s.Bz, b.X, b.Z);
        double d3 = Orient(a.X, a.Z, b.X, b.Z, s.Ax, s.Az), d4 = Orient(a.X, a.Z, b.X, b.Z, s.Bx, s.Bz);
        if (((d1 > SegEps && d2 < -SegEps) || (d1 < -SegEps && d2 > SegEps))
            && ((d3 > SegEps && d4 < -SegEps) || (d3 < -SegEps && d4 > SegEps)))
            return true;
        return (Math.Abs(d1) <= SegEps && Within(s.Ax, s.Az, s.Bx, s.Bz, a.X, a.Z))
            || (Math.Abs(d2) <= SegEps && Within(s.Ax, s.Az, s.Bx, s.Bz, b.X, b.Z))
            || (Math.Abs(d3) <= SegEps && Within(a.X, a.Z, b.X, b.Z, s.Ax, s.Az))
            || (Math.Abs(d4) <= SegEps && Within(a.X, a.Z, b.X, b.Z, s.Bx, s.Bz));
    }

    private bool OutsideBounds(double x, double z)
        => _bounds is not null
        && !ScatterMath.PointInRing(x, z, _bounds)
        && !TouchesAnyEdge(x, z, 0, boundsEdges: true, inPlace: false, inclusive: true);

    private bool PointInBarrier(int bi, double x, double z, bool inPlace)
    {
        var br = _barriers[bi];
        if (inPlace && !br.InsidePlaces) return false;
        ref readonly var pp = ref _polys[bi];
        if (x < pp.MinX - GeomEps || x > pp.MaxX + GeomEps || z < pp.MinZ - GeomEps || z > pp.MaxZ + GeomEps)
            return false;
        if (ScatterMath.PointInRing(x, z, br.Polygon)) return true;
        for (int i = 0, n = br.Polygon.Count; i < n; i++)
        {
            var a = br.Polygon[i];
            var b = br.Polygon[(i + 1) % n];
            if (PointSegmentDistance(x, z, new WallSegment(a.X, a.Z, b.X, b.Z)) <= GeomEps) return true;
        }
        return false;
    }

    /// <summary>Shortest Euclidean distance from <c>(x, z)</c> to any edge of the closed polygon <paramref name="ring"/>.</summary>
    public static double MinRingDistance(double x, double z, IReadOnlyList<P2> ring)
    {
        int n = ring.Count;
        if (n < 2 || !double.IsFinite(x) || !double.IsFinite(z)) return 0;
        double best = double.PositiveInfinity;
        for (int i = 0; i < n; i++)
        {
            var a = ring[i];
            var b = ring[(i + 1) % n];
            best = Math.Min(best, PointSegmentDistance(x, z, new WallSegment(a.X, a.Z, b.X, b.Z)));
        }
        return double.IsFinite(best) ? best : 0;
    }

    /// <summary>
    /// Penetration depth of <c>(x, z)</c> to the nearest edge of any active blocker containing it at radius 0
    /// (maximum across containing <see cref="Bounds"/>, <see cref="Boxes"/> and active <see cref="Barriers"/>; 0 when outside all).
    /// </summary>
    public double BlockerDepth(double x, double z, bool inPlace)
    {
        if (!double.IsFinite(x) || !double.IsFinite(z))
            return _bounds is not null ? double.PositiveInfinity : 0;

        double maxDepth = 0;
        if (OutsideBounds(x, z))
            maxDepth = Math.Max(maxDepth, MinRingDistance(x, z, _bounds!));

        if (_boxes.Length > 0)
        {
            int cx = Cell(x), cz = Cell(z);
            void MeasureBox(int idx)
            {
                ref readonly var b = ref _boxes[idx];
                if (!PointInBox(in b, x, z, 0)) return;
                double dx = x - b.X, dz = z - b.Z;
                double lx = dx * b.Cos - dz * b.Sin, lz = dx * b.Sin + dz * b.Cos;
                double d = Math.Max(0, Math.Min(b.HalfW - Math.Abs(lx), b.HalfD - Math.Abs(lz)));
                if (d > maxDepth) maxDepth = d;
            }
            if (_boxGrid.TryGetValue((cx, cz), out var boxList))
                for (int k = 0; k < boxList.Length; k++) MeasureBox(boxList[k]);
            for (int k = 0; k < _wideBoxes.Length; k++) MeasureBox(_wideBoxes[k]);
        }

        if (_barriers.Length > 0)
        {
            int cx = Cell(x), cz = Cell(z);
            void MeasureBarrier(int bi)
            {
                var br = _barriers[bi];
                if (inPlace && !br.InsidePlaces) return;
                ref readonly var pp = ref _polys[bi];
                if (x < pp.MinX || x > pp.MaxX || z < pp.MinZ || z > pp.MaxZ) return;
                if (!ScatterMath.PointInRing(x, z, br.Polygon)) return;
                double d = MinRingDistance(x, z, br.Polygon);
                if (d > maxDepth) maxDepth = d;
            }
            if (_polyGrid.TryGetValue((cx, cz), out var polyList))
                for (int k = 0; k < polyList.Length; k++) MeasureBarrier(polyList[k]);
            for (int k = 0; k < _widePolys.Length; k++) MeasureBarrier(_widePolys[k]);
        }

        return maxDepth;
    }

    /// <summary>
    /// True when <paramref name="from"/> already lies inside an active blocker at radius 0, <c>(toX, toZ)</c> enters no
    /// blocker that did not already contain <paramref name="from"/>, and <c>(toX, toZ)</c> either exits all active blockers
    /// or strictly reduces <see cref="BlockerDepth"/>.
    /// </summary>
    public bool Escapes(P2 from, bool fromInPlace, double toX, double toZ, bool toInPlace)
    {
        if (PointBlocked(from.X, from.Z, fromInPlace).Length == 0) return false;
        if (PointBlocked(toX, toZ, toInPlace).Length == 0) return true;

        if (OutsideBounds(toX, toZ) && !OutsideBounds(from.X, from.Z))
            return false;

        if (_boxes.Length > 0)
        {
            int cx = Cell(toX), cz = Cell(toZ);
            bool EntersFreshBox(int idx)
                => PointInBox(in _boxes[idx], toX, toZ, 0) && !PointInBox(in _boxes[idx], from.X, from.Z, 0);
            if (_boxGrid.TryGetValue((cx, cz), out var boxList))
                for (int k = 0; k < boxList.Length; k++)
                    if (EntersFreshBox(boxList[k])) return false;
            for (int k = 0; k < _wideBoxes.Length; k++)
                if (EntersFreshBox(_wideBoxes[k])) return false;
        }

        if (_barriers.Length > 0)
        {
            int cx = Cell(toX), cz = Cell(toZ);
            bool EntersFreshBarrier(int bi)
                => PointInBarrier(bi, toX, toZ, toInPlace) && !PointInBarrier(bi, from.X, from.Z, fromInPlace);
            if (_polyGrid.TryGetValue((cx, cz), out var polyList))
                for (int k = 0; k < polyList.Length; k++)
                    if (EntersFreshBarrier(polyList[k])) return false;
            for (int k = 0; k < _widePolys.Length; k++)
                if (EntersFreshBarrier(_widePolys[k])) return false;
        }

        return BlockerDepth(toX, toZ, toInPlace) < BlockerDepth(from.X, from.Z, fromInPlace) - 1e-9;
    }

    /// <summary>Every <see cref="BlockBox"/> overlapping the closed world-axis rectangle <c>[minX, maxX] × [minZ, maxZ]</c> (exact 2D SAT).</summary>
    public IEnumerable<BlockBox> BoxesTouching(double minX, double minZ, double maxX, double maxZ)
    {
        if (_boxes.Length == 0
            || !double.IsFinite(minX) || !double.IsFinite(minZ) || !double.IsFinite(maxX) || !double.IsFinite(maxZ)
            || minX > maxX || minZ > maxZ)
            return Array.Empty<BlockBox>();

        int cx0 = Math.Max(Cell(minX), _boxMinCx), cx1 = Math.Min(Cell(maxX), _boxMaxCx);
        int cz0 = Math.Max(Cell(minZ), _boxMinCz), cz1 = Math.Min(Cell(maxZ), _boxMaxCz);

        List<int>? matched = null;
        if (cx0 <= cx1 && cz0 <= cz1)
        {
            long cellCount = ((long)cx1 - cx0 + 1) * ((long)cz1 - cz0 + 1);
            if (cellCount > _boxes.Length)
            {
                List<BlockBox>? all = null;
                for (int i = 0; i < _boxes.Length; i++)
                {
                    if (!BoxHitsAabb(in _boxes[i], minX, minZ, maxX, maxZ)) continue;
                    (all ??= new List<BlockBox>()).Add(_rawBoxes[i]);
                }
                return all is null ? Array.Empty<BlockBox>() : all;
            }

            bool multiCell = (cx0 < cx1 || cz0 < cz1) || _wideBoxes.Length > 0;
            HashSet<int>? seen = null;
            for (int cz = cz0; cz <= cz1; cz++)
            {
                for (int cx = cx0; cx <= cx1; cx++)
                {
                    if (!_boxGrid.TryGetValue((cx, cz), out var list)) continue;
                    for (int k = 0; k < list.Length; k++)
                    {
                        int idx = list[k];
                        if (!BoxHitsAabb(in _boxes[idx], minX, minZ, maxX, maxZ)) continue;
                        if (multiCell && !(seen ??= new HashSet<int>()).Add(idx)) continue;
                        (matched ??= new List<int>()).Add(idx);
                    }
                }
            }
            for (int k = 0; k < _wideBoxes.Length; k++)
            {
                int idx = _wideBoxes[k];
                if (!BoxHitsAabb(in _boxes[idx], minX, minZ, maxX, maxZ)) continue;
                if (!(seen ??= new HashSet<int>()).Add(idx)) continue;
                (matched ??= new List<int>()).Add(idx);
            }
        }
        else if (_wideBoxes.Length > 0)
        {
            for (int k = 0; k < _wideBoxes.Length; k++)
            {
                int idx = _wideBoxes[k];
                if (!BoxHitsAabb(in _boxes[idx], minX, minZ, maxX, maxZ)) continue;
                (matched ??= new List<int>()).Add(idx);
            }
        }

        if (matched is null) return Array.Empty<BlockBox>();
        if (matched.Count > 1) matched.Sort();
        var result = new BlockBox[matched.Count];
        for (int i = 0; i < matched.Count; i++) result[i] = _rawBoxes[matched[i]];
        return result;
    }

    private static bool PointInBox(in PreparedBox b, double x, double z, double inflate)
    {
        double dx = x - b.X, dz = z - b.Z;
        double lx = dx * b.Cos - dz * b.Sin;
        double lz = dx * b.Sin + dz * b.Cos;
        return Math.Abs(lx) <= b.HalfW + inflate + GeomEps
            && Math.Abs(lz) <= b.HalfD + inflate + GeomEps;
    }

    private static bool AabbTouchesCircle(double minX, double minZ, double maxX, double maxZ, double cx, double cz, double r)
    {
        double dx = cx < minX ? minX - cx : (cx > maxX ? cx - maxX : 0);
        double dz = cz < minZ ? minZ - cz : (cz > maxZ ? cz - maxZ : 0);
        return dx * dx + dz * dz <= r * r + GeomEps;
    }

    private static double PointSegmentDistance(double px, double pz, WallSegment s)
    {
        double dx = s.Bx - s.Ax, dz = s.Bz - s.Az, len2 = dx * dx + dz * dz;
        if (len2 < 1e-18) return double.Hypot(px - s.Ax, pz - s.Az);
        double t = Math.Clamp(((px - s.Ax) * dx + (pz - s.Az) * dz) / len2, 0, 1);
        return double.Hypot(px - (s.Ax + t * dx), pz - (s.Az + t * dz));
    }

    private static bool BoxHitsAabb(in PreparedBox b, double minX, double minZ, double maxX, double maxZ)
    {
        if (b.MaxX + GeomEps < minX || b.MinX - GeomEps > maxX
            || b.MaxZ + GeomEps < minZ || b.MinZ - GeomEps > maxZ)
            return false;
        double absCos = Math.Abs(b.Cos), absSin = Math.Abs(b.Sin);
        double ax = (minX + maxX) * 0.5, az = (minZ + maxZ) * 0.5;
        double ahw = (maxX - minX) * 0.5, ahd = (maxZ - minZ) * 0.5;
        double dx = ax - b.X, dz = az - b.Z;
        if (Math.Abs(dx * b.Cos - dz * b.Sin) > b.HalfW + ahw * absCos + ahd * absSin + GeomEps)
            return false;
        if (Math.Abs(dx * b.Sin + dz * b.Cos) > b.HalfD + ahw * absSin + ahd * absCos + GeomEps)
            return false;
        return true;
    }
}
