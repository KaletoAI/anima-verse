using System;
using System.Collections.Generic;
using System.Linq;
using AnimaNative.Overview;
using AnimaNative.Scatter;

namespace AnimaNative.Nav;

/// <summary>
/// The real floor outline of one piece of furniture for the navigation (fix plan "Kollision im nativen Client", step 1):
/// instead of the world AABB of the whole model — which grows with every yaw of the prop or the location and closes the
/// inner corner of an L sofa — the model's own triangles, cut to the walking band, rastered in the prop's OWN horizontal
/// frame. Hand derivations: native/fixtures/README.md, section "Nav world" ("Prop footprints"); tests:
/// tests/PropFootprintTests.cs, <c>--check nav</c> F1–F4.
/// <list type="number">
/// <item>Every triangle whose height range reaches into the band (top above <c>bandLow</c>, bottom below <c>bandHigh</c>)
/// is clipped to the band; the clipped polygon is projected onto the prop frame (a = along <c>axis</c>, b = across).</item>
/// <item>Grid of <see cref="CellM"/> cells starting at the band geometry's own minimum a / b (so a box edge is never moved);
/// a cell is MARKED when a point of a clipped edge (sampled at most half a cell apart) falls into it, or its centre lies
/// inside a clipped polygon's projection.</item>
/// <item>A cell is FILLED when it is marked, or lies between marked cells both in its row and in its column (a cabinet whose
/// band part is only its four sides gets its inside; the free inner corner of an L stays free).</item>
/// <item>Rows become runs of filled cells, equal runs of neighbouring rows merge into one rectangle; the last row and
/// column end at the geometry's own maximum, not at the cell border.</item>
/// </list>
/// The rectangles come back as world xz outlines (counter-clockwise in (x, z)).
/// </summary>
public static class PropFootprint
{
    /// <summary>The raster cell (m).</summary>
    public const double CellM = 0.05;
    /// <summary>A footprint never gets more cells than this; a larger prop gets a coarser cell.</summary>
    public const int MaxCells = 1_000_000;

    /// <summary>The band part of the prop: its rectangles (world xz) and the height range of the clipped triangles.</summary>
    public sealed record Result(double BottomY, double TopY, IReadOnlyList<P2[]> Outlines)
    {
        /// <summary>The summed area of the rectangles (m²).</summary>
        public double Area
        {
            get
            {
                double a = 0;
                foreach (var o in Outlines) a += Math.Abs(Shoelace(o));
                return a;
            }
        }
    }

    /// <summary>
    /// The footprint of the triangles <paramref name="tris"/> (world, three vertices per triangle) in the frame whose first
    /// horizontal axis is <paramref name="axis"/> (world xz, the prop's own x axis after its yaw and the location's). Null
    /// when nothing of the model reaches into the band (a rug, a ceiling lamp).
    /// </summary>
    public static Result? Of(IReadOnlyList<Vec3> tris, P2 axis, double bandLow, double bandHigh, double cell = CellM)
    {
        var (e1, e2) = Axes(axis);
        var v = new Vec3[tris.Count - tris.Count % 3];
        var index = new int[v.Length];
        for (int i = 0; i < v.Length; i++)
        {
            var t = tris[i];
            v[i] = new Vec3(t.X * e1.X + t.Z * e1.Z, t.Y, t.X * e2.X + t.Z * e2.Z);
            index[i] = i;
        }
        return Raster(v, index, bandLow, bandHigh, cell) is { } own ? Placed(own, axis, default, bandLow, bandHigh) : null;
    }

    /// <summary>
    /// The footprint of a model in its OWN frame (x along the prop's axis, y up, the origin at the placement's), for the band
    /// in that frame; <see cref="Placed"/> moves it into the world. Pure arithmetic, made for a worker thread.
    /// </summary>
    public static Result? InOwnFrame(IReadOnlyList<FacePart> parts, double bandLow, double bandHigh, double cell = CellM)
    {
        int vertices = 0, corners = 0;
        foreach (var p in parts) { vertices += p.Faces.Xyz.Length / 3; corners += 3 * p.Faces.Triangles; }
        var v = new Vec3[vertices];
        var index = new int[corners];
        int vi = 0, ii = 0;
        foreach (var p in parts)
        {
            int first = vi;
            var xyz = p.Faces.Xyz;
            for (int i = 0; i + 2 < xyz.Length; i += 3) v[vi++] = p.Map(new Vec3(xyz[i], xyz[i + 1], xyz[i + 2]));
            for (int i = 0; i < 3 * p.Faces.Triangles; i++) index[ii++] = first + p.Faces.Indices[i];
        }
        return Raster(v, index, bandLow, bandHigh, cell);
    }

    /// <summary>
    /// A footprint in its own frame, placed: its x axis along <paramref name="axis"/> (world xz), its origin at
    /// <paramref name="origin"/>. The heights stay inside the placement's band <paramref name="bandLow"/> …
    /// <paramref name="bandHigh"/> (world) — the shared outline may have been cut up to a millimetre beside it.
    /// </summary>
    public static Result Placed(Result own, P2 axis, Vec3 origin, double bandLow, double bandHigh)
    {
        var (e1, e2) = Axes(axis);
        var outlines = own.Outlines.Select(ring => ring.Select(q =>
            new P2(origin.X + q.X * e1.X + q.Z * e2.X, origin.Z + q.X * e1.Z + q.Z * e2.Z)).ToArray()).ToList();
        return new Result(Math.Clamp(own.BottomY + origin.Y, bandLow, bandHigh), Math.Clamp(own.TopY + origin.Y, bandLow, bandHigh), outlines);
    }

    /// <summary>The two horizontal unit axes of the prop frame in world xz.</summary>
    public static (P2 E1, P2 E2) Axes(P2 axis)
    {
        double al = Math.Sqrt(axis.X * axis.X + axis.Z * axis.Z);
        var e1 = al > 1e-12 && double.IsFinite(al) ? new P2(axis.X / al, axis.Z / al) : new P2(1, 0);
        return (e1, new P2(-e1.Z, e1.X));
    }

    /// <summary>
    /// Steps 1–4 on triangles in the prop frame (x = a, z = b). Two passes over the triangles with the same few buffers — the
    /// bounds, then the cells — so a large model leaves no garbage per triangle.
    /// </summary>
    private static Result? Raster(Vec3[] v, int[] index, double bandLow, double bandHigh, double cell)
    {
        Span<Vec3> tri = stackalloc Vec3[3];
        Span<Vec3> cut = stackalloc Vec3[8];
        Span<Vec3> poly = stackalloc Vec3[8];
        double bottom = double.PositiveInfinity, top = double.NegativeInfinity;
        double a0 = double.PositiveInfinity, b0 = double.PositiveInfinity, a1 = double.NegativeInfinity, b1 = double.NegativeInfinity;
        for (int t = 0; t + 2 < index.Length; t += 3)
        {
            int n = InBand(t, tri, cut, poly);
            for (int i = 0; i < n; i++)
            {
                var q = poly[i];
                bottom = Math.Min(bottom, q.Y);
                top = Math.Max(top, q.Y);
                a0 = Math.Min(a0, q.X); a1 = Math.Max(a1, q.X);
                b0 = Math.Min(b0, q.Z); b1 = Math.Max(b1, q.Z);
            }
        }
        if (!(bottom <= top)) return null;

        double c = cell > 0 && double.IsFinite(cell) ? cell : CellM;
        double spanA = a1 - a0, spanB = b1 - b0;
        if ((spanA / c + 1) * (spanB / c + 1) > MaxCells) c = Math.Sqrt((spanA + c) * (spanB + c) / MaxCells) * 1.01;
        int na = Math.Max(1, (int)Math.Ceiling(spanA / c - 1e-6));
        int nb = Math.Max(1, (int)Math.Ceiling(spanB / c - 1e-6));
        int Ia(double a) => Math.Clamp((int)Math.Floor((a - a0) / c), 0, na - 1);
        int Ib(double b) => Math.Clamp((int)Math.Floor((b - b0) / c), 0, nb - 1);
        var marked = new bool[na, nb];

        for (int t = 0; t + 2 < index.Length; t += 3)
        {
            int count = InBand(t, tri, cut, poly);
            if (count == 0) continue;
            // the edges, sampled at most half a cell apart
            double pa0 = double.PositiveInfinity, pa1 = double.NegativeInfinity, pb0 = double.PositiveInfinity, pb1 = double.NegativeInfinity;
            for (int i = 0; i < count; i++)
            {
                double pa = poly[i].X, pb = poly[i].Z, qa = poly[(i + 1) % count].X, qb = poly[(i + 1) % count].Z;
                pa0 = Math.Min(pa0, pa); pa1 = Math.Max(pa1, pa);
                pb0 = Math.Min(pb0, pb); pb1 = Math.Max(pb1, pb);
                double len = Math.Sqrt((qa - pa) * (qa - pa) + (qb - pb) * (qb - pb));
                int n = Math.Max(1, (int)Math.Ceiling(len / (c / 2)));
                for (int k = 0; k <= n; k++)
                {
                    double f = (double)k / n;
                    marked[Ia(pa + (qa - pa) * f), Ib(pb + (qb - pb) * f)] = true;
                }
            }
            // the projected area: every cell whose centre lies inside
            if (count < 3) continue;
            for (int i = Ia(pa0); i <= Ia(pa1); i++)
                for (int j = Ib(pb0); j <= Ib(pb1); j++)
                    if (!marked[i, j] && Inside(poly[..count], a0 + (i + 0.5) * c, b0 + (j + 0.5) * c)) marked[i, j] = true;
        }

        // filled = marked, or between marked cells in its row AND in its column
        var rowLo = new int[nb];
        var rowHi = new int[nb];
        var colLo = new int[na];
        var colHi = new int[na];
        Array.Fill(rowLo, int.MaxValue); Array.Fill(rowHi, int.MinValue);
        Array.Fill(colLo, int.MaxValue); Array.Fill(colHi, int.MinValue);
        for (int i = 0; i < na; i++)
            for (int j = 0; j < nb; j++)
                if (marked[i, j])
                {
                    rowLo[j] = Math.Min(rowLo[j], i); rowHi[j] = Math.Max(rowHi[j], i);
                    colLo[i] = Math.Min(colLo[i], j); colHi[i] = Math.Max(colHi[i], j);
                }
        bool Filled(int i, int j) => marked[i, j] || (rowLo[j] < i && i < rowHi[j] && colLo[i] < j && j < colHi[i]);

        // runs per row, equal runs of neighbouring rows merged
        var outlines = new List<P2[]>();
        var open = new List<(int I0, int I1, int J0)>();
        for (int j = 0; j <= nb; j++)
        {
            var runs = new List<(int I0, int I1)>();
            if (j < nb)
                for (int i = 0; i < na; i++)
                {
                    if (!Filled(i, j)) continue;
                    int s = i;
                    while (i + 1 < na && Filled(i + 1, j)) i++;
                    runs.Add((s, i));
                }
            var next = new List<(int I0, int I1, int J0)>();
            foreach (var o in open)
            {
                if (runs.Remove((o.I0, o.I1))) next.Add(o);
                else outlines.Add(Outline(o.I0, o.I1, o.J0, j - 1));
            }
            foreach (var r in runs) next.Add((r.I0, r.I1, j));
            open = next;
        }
        return new Result(bottom, top, outlines);

        P2[] Outline(int i0, int i1, int j0, int j1)
        {
            double xa = a0 + i0 * c, xb = Math.Min(a0 + (i1 + 1) * c, a1);
            double za = b0 + j0 * c, zb = Math.Min(b0 + (j1 + 1) * c, b1);
            if (xb - xa < 1e-9) xb = xa + Math.Min(c, 1e-3);
            if (zb - za < 1e-9) zb = za + Math.Min(c, 1e-3);
            return new[] { new P2(xa, za), new P2(xb, za), new P2(xb, zb), new P2(xa, zb) };   // counter-clockwise
        }

        // The part of triangle t inside the band, in `into`; 0 when it does not reach into it (or is no real triangle).
        int InBand(int t, Span<Vec3> corner, Span<Vec3> half, Span<Vec3> into)
        {
            for (int i = 0; i < 3; i++)
            {
                corner[i] = v[index[t + i]];
                if (!double.IsFinite(corner[i].X) || !double.IsFinite(corner[i].Y) || !double.IsFinite(corner[i].Z)) return 0;
            }
            double lo = Math.Min(corner[0].Y, Math.Min(corner[1].Y, corner[2].Y)), hi = Math.Max(corner[0].Y, Math.Max(corner[1].Y, corner[2].Y));
            if (!(hi > bandLow) || !(lo < bandHigh)) return 0;   // the same test as NavSource's Blocks
            int n = Clip(corner, bandLow, true, half);
            n = Clip(half[..n], bandHigh, false, into);
            return n < 2 ? 0 : n;
        }
    }

    /// <summary>
    /// Sutherland–Hodgman against one horizontal plane: keeps y ≥ <paramref name="y"/> (keepAbove) or y ≤ it. Writes the kept
    /// polygon to <paramref name="res"/> (room for one more vertex than <paramref name="poly"/>) and returns its size.
    /// </summary>
    private static int Clip(ReadOnlySpan<Vec3> poly, double y, bool keepAbove, Span<Vec3> res)
    {
        int count = 0;
        for (int i = 0; i < poly.Length; i++)
        {
            var p = poly[i];
            var q = poly[(i + 1) % poly.Length];
            bool pin = keepAbove ? p.Y >= y : p.Y <= y;
            bool qin = keepAbove ? q.Y >= y : q.Y <= y;
            if (pin) res[count++] = p;
            if (pin != qin)
            {
                double f = (y - p.Y) / (q.Y - p.Y);
                res[count++] = new Vec3(p.X + (q.X - p.X) * f, y, p.Z + (q.Z - p.Z) * f);
            }
        }
        return count;
    }

    /// <summary>Even–odd point-in-polygon in (x, z) (a degenerate, edge-on projection contains no point).</summary>
    private static bool Inside(ReadOnlySpan<Vec3> poly, double a, double b)
    {
        bool inside = false;
        for (int i = 0, k = poly.Length - 1; i < poly.Length; k = i++)
        {
            double ia = poly[i].X, ib = poly[i].Z, ka = poly[k].X, kb = poly[k].Z;
            if ((ib > b) != (kb > b) && a < (ka - ia) * (b - ib) / (kb - ib) + ia) inside = !inside;
        }
        return inside;
    }

    private static double Shoelace(IReadOnlyList<P2> ring)
    {
        double s = 0;
        for (int i = 0; i < ring.Count; i++)
        {
            var p = ring[i];
            var q = ring[(i + 1) % ring.Count];
            s += p.X * q.Z - q.X * p.Z;
        }
        return s / 2;
    }
}
