using System;
using System.Collections.Generic;
using AnimaNative.Figures;
using AnimaNative.Overview;

namespace AnimaNative.Effects;

/// <summary>
/// Triangles of one mesh surface grouped by the dominant skin bind of each triangle's first vertex:
/// <see cref="Triangles"/> holds the triangle indices (<c>0 .. indices.Length / 3 − 1</c>) ordered spatially by the
/// 30-bit rest-centroid Morton code so consecutive slices of <see cref="ChunkTriangles"/> form compact chunks,
/// <see cref="Vertices"/> holds the sorted unique vertex indices referenced by those triangles, and
/// <see cref="RestCenter"/> / <see cref="RestRadius"/> bound those vertices in rest space.
/// </summary>
public sealed record BoneTriangleGroup(
    int Bind, int[] Triangles, int[] Vertices, V3 RestCenter, double RestRadius)
{
    public const int ChunkTriangles = 32;
}

/// <summary>
/// A droplet's anchor on a figure's skinned surface: the triangle it hit (<paramref name="Mesh"/> = index of the
/// figure's skinned mesh, <paramref name="Surface"/> = the mesh surface, <paramref name="I0"/>..<paramref name="I2"/> =
/// its vertex indices), the barycentric weights of the hit point, and the figure cache <paramref name="Generation"/>.
/// </summary>
public readonly record struct SurfaceAnchor(
    string Figure, int Mesh, int Surface, int I0, int I1, int I2, double W0, double W1, double W2,
    int Generation = 0);

/// <summary>
/// What the simulation asks of the figures' real surfaces (implemented on the Godot side by CPU skinning).
/// </summary>
public interface IDropletSurfaces
{
    /// <summary>
    /// First FRONT-FACE crossing of the segment <c>p0→p1</c> with the posed surface of <paramref name="figure"/>
    /// (<c>U</c> in [0, 1] along the segment, the world hit point, the outward unit normal, the anchor); null = no
    /// crossing. A crossing from the inside out (the segment leaves the body) never counts.
    /// </summary>
    (double U, V3 Point, V3 Normal, SurfaceAnchor Anchor)? Cast(string figure, V3 p0, V3 p1);

    /// <summary>
    /// The anchor's triangle as posed NOW (world): its three corners; null when the figure/mesh is gone.
    /// </summary>
    (V3 A, V3 B, V3 C)? Triangle(SurfaceAnchor anchor);

    /// <summary>
    /// Whether <paramref name="figure"/> has a skinned surface at all (false = the capsule skin stays the hit surface).
    /// </summary>
    bool Has(string figure);

    /// <summary>
    /// Coarse world-space bounding sphere of <paramref name="figure"/>'s posed surface for the current frame; null
    /// when unknown (callers must still <see cref="Cast"/>).
    /// </summary>
    (V3 Center, double Radius)? Bounds(string figure);
}

/// <summary>
/// Pure triangle geometry and front-face segment intersection for <see cref="IDropletSurfaces"/> and
/// <see cref="DropletSim"/>. Godot front faces wind clockwise (<c>(c − a) × (b − a)</c>); the winding parameter keeps
/// both orientations unit-testable.
/// </summary>
public static class DropletSurfaceMath
{
    /// <summary>Unit outward normal of triangle <c>(a, b, c)</c> for the chosen front-face winding.</summary>
    public static V3 OutwardNormal(V3 a, V3 b, V3 c, bool clockwiseFront = true)
    {
        V3 raw = clockwiseFront ? (c - a).Cross(b - a) : (b - a).Cross(c - a);
        return raw.Normalized();
    }

    /// <summary>Barycentric point <c>w0·a + w1·b + w2·c</c> on triangle <c>(a, b, c)</c>.</summary>
    public static V3 AnchorPoint(V3 a, V3 b, V3 c, double w0, double w1, double w2)
        => a * w0 + b * w1 + c * w2;

    /// <summary>
    /// Orthonormal frame on triangle <c>(a, b, c)</c>: <c>E1 = normalize(b − a)</c>, <c>N = OutwardNormal</c>,
    /// <c>E2 = N × E1</c>.
    /// </summary>
    public static (V3 E1, V3 E2, V3 N) TriangleFrame(V3 a, V3 b, V3 c, bool clockwiseFront = true)
    {
        V3 e1 = (b - a).Normalized();
        if (e1.LengthSq() <= 1e-24)
            e1 = (c - a).Normalized();
        V3 n = OutwardNormal(a, b, c, clockwiseFront);
        V3 e2 = n.Cross(e1);
        return (e1, e2, n);
    }

    /// <summary>
    /// Möller–Trumbore intersection of segment <c>p0→p1</c> with triangle <c>(a, b, c)</c>, counting ONLY front-face
    /// crossings where the travel direction <c>p1 − p0</c> runs against <see cref="OutwardNormal"/>. Returns the
    /// segment fraction <c>U ∈ [0, 1]</c> and barycentric weights <c>(W0, W1, W2)</c>, or null for a miss / back-face.
    /// </summary>
    public static (double U, double W0, double W1, double W2)? SegmentTriangleFront(
        V3 p0, V3 p1, V3 a, V3 b, V3 c, bool clockwiseFront = true)
    {
        V3 d = p1 - p0;
        double dLenSq = d.LengthSq();
        if (dLenSq <= 1e-30)
            return null;

        V3 e1 = b - a;
        V3 e2 = c - a;
        V3 nRaw = clockwiseFront ? e2.Cross(e1) : e1.Cross(e2);
        double nLenSq = nRaw.LengthSq();
        if (nLenSq <= 1e-30)
            return null;

        // With p = d × e2, det = e1 · p = d · (e2 × e1):
        //   clockwiseFront = true  => nRaw = e2 × e1, front-face (d · nRaw < 0) means -det > 0
        //   clockwiseFront = false => nRaw = e1 × e2, front-face (d · nRaw < 0) means +det > 0
        V3 p = d.Cross(e2);
        double det = e1.Dot(p);
        double frontDet = clockwiseFront ? -det : det;
        double tol = 1e-12 * Math.Sqrt(dLenSq * nLenSq);
        if (!(frontDet > tol))
            return null;

        double inv = 1.0 / det;
        V3 tVec = p0 - a;
        double w1 = tVec.Dot(p) * inv;
        if (w1 < -1e-12 || w1 > 1.0 + 1e-12)
            return null;

        V3 q = tVec.Cross(e1);
        double w2 = d.Dot(q) * inv;
        if (w2 < -1e-12 || w1 + w2 > 1.0 + 1e-12)
            return null;

        double u = e2.Dot(q) * inv;
        if (u < 0.0 || u > 1.0)
            return null;

        double w0 = 1.0 - w1 - w2;
        return (u, w0, w1, w2);
    }

    /// <summary>Closest point on triangle <c>(a, b, c)</c> to <paramref name="p"/> (Voronoi region test).</summary>
    public static V3 ClosestPointOnTriangle(V3 p, V3 a, V3 b, V3 c)
    {
        V3 ab = b - a;
        V3 ac = c - a;
        V3 ap = p - a;
        double d1 = ab.Dot(ap);
        double d2 = ac.Dot(ap);
        if (d1 <= 0.0 && d2 <= 0.0)
            return a;

        V3 bp = p - b;
        double d3 = ab.Dot(bp);
        double d4 = ac.Dot(bp);
        if (d3 >= 0.0 && d4 <= d3)
            return b;

        double vc = d1 * d4 - d3 * d2;
        if (vc <= 0.0 && d1 >= 0.0 && d3 <= 0.0)
        {
            double denomAb = d1 - d3;
            return denomAb > 1e-30 ? a + ab * (d1 / denomAb) : a;
        }

        V3 cp = p - c;
        double d5 = ab.Dot(cp);
        double d6 = ac.Dot(cp);
        if (d6 >= 0.0 && d5 <= d6)
            return c;

        double vb = d5 * d2 - d1 * d6;
        if (vb <= 0.0 && d2 >= 0.0 && d6 <= 0.0)
        {
            double denomAc = d2 - d6;
            return denomAc > 1e-30 ? a + ac * (d2 / denomAc) : a;
        }

        double va = d3 * d6 - d5 * d4;
        if (va <= 0.0 && (d4 - d3) >= 0.0 && (d5 - d6) >= 0.0)
        {
            double denomBc = (d4 - d3) + (d5 - d6);
            return denomBc > 1e-30 ? b + (c - b) * ((d4 - d3) / denomBc) : b;
        }

        double sum = va + vb + vc;
        if (sum <= 1e-30)
            return a;
        double inv = 1.0 / sum;
        return a + ab * (vb * inv) + ac * (vc * inv);
    }

    /// <summary>Euclidean distance from point <paramref name="p"/> to bounded triangle <c>(a, b, c)</c>.</summary>
    public static double PointTriangleDistance(V3 p, V3 a, V3 b, V3 c)
        => (p - ClosestPointOnTriangle(p, a, b, c)).Length();

    /// <summary>Squared Euclidean distance from point <paramref name="p"/> to line segment <c>a→b</c>.</summary>
    public static double PointSegmentDistanceSq(V3 p, V3 a, V3 b)
    {
        V3 ab = b - a;
        double lenSq = ab.LengthSq();
        if (lenSq <= 1e-30)
            return (p - a).LengthSq();
        double t = Math.Clamp((p - a).Dot(ab) / lenSq, 0.0, 1.0);
        return (p - (a + ab * t)).LengthSq();
    }

    /// <summary>Euclidean distance from point <paramref name="p"/> to line segment <c>a→b</c>.</summary>
    public static double PointSegmentDistance(V3 p, V3 a, V3 b)
        => Math.Sqrt(PointSegmentDistanceSq(p, a, b));

    /// <summary>
    /// Skin bind index from the slot (<c>0 .. slots − 1</c>) of <paramref name="vertex"/> carrying the largest weight.
    /// Ties keep the earliest slot; non-positive or missing slots default to bind 0.
    /// </summary>
    public static int DominantBind(ReadOnlySpan<int> bones, ReadOnlySpan<float> weights, int slots, int vertex)
    {
        if (slots <= 0 || vertex < 0)
            return 0;
        int baseSlot = vertex * slots;
        if (baseSlot + slots > bones.Length || baseSlot + slots > weights.Length)
            return 0;
        int bestSlot = 0;
        float bestWeight = weights[baseSlot];
        for (int k = 1; k < slots; k++)
        {
            float w = weights[baseSlot + k];
            if (w > bestWeight)
            {
                bestWeight = w;
                bestSlot = k;
            }
        }
        int bind = bones[baseSlot + bestSlot];
        return bind >= 0 ? bind : 0;
    }

    /// <summary>
    /// Rest-space bounding sphere of <paramref name="vertices"/> in flat <c>x, y, z</c> buffer <paramref name="rest"/>:
    /// centre is the arithmetic mean of their rest positions, radius is the largest distance from that centre.
    /// </summary>
    public static (V3 Center, double Radius) RestSphere(ReadOnlySpan<float> rest, ReadOnlySpan<int> vertices)
    {
        if (vertices.Length == 0)
            return (V3.Zero, 0.0);

        double sx = 0.0, sy = 0.0, sz = 0.0;
        int count = 0;
        for (int i = 0; i < vertices.Length; i++)
        {
            int o = vertices[i] * 3;
            if ((uint)(o + 2) >= (uint)rest.Length)
                continue;
            sx += rest[o];
            sy += rest[o + 1];
            sz += rest[o + 2];
            count++;
        }
        if (count == 0)
            return (V3.Zero, 0.0);

        double inv = 1.0 / count;
        V3 center = new(sx * inv, sy * inv, sz * inv);
        double maxDistSq = 0.0;
        for (int i = 0; i < vertices.Length; i++)
        {
            int o = vertices[i] * 3;
            if ((uint)(o + 2) >= (uint)rest.Length)
                continue;
            double dx = rest[o] - center.X;
            double dy = rest[o + 1] - center.Y;
            double dz = rest[o + 2] - center.Z;
            double dSq = dx * dx + dy * dy + dz * dz;
            if (dSq > maxDistSq)
                maxDistSq = dSq;
        }
        return (center, Math.Sqrt(maxDistSq));
    }

    /// <summary>
    /// 30-bit 3D Morton code for normalised coordinates in <c>[0, 1]</c>.
    /// Bit layout: each axis is clamped to <c>[0, 1]</c> and quantised to 10 bits (<c>0..1023</c> via
    /// <c>round(v · 1023)</c>); bit <c>b ∈ [0..9]</c> of X sits at bit <c>3b</c> (mask <c>0x09249249</c>), Y at
    /// <c>3b + 1</c> (mask <c>0x12492492</c>), and Z at <c>3b + 2</c> (mask <c>0x24924924</c>), giving
    /// <c>[z9 y9 x9 … z0 y0 x0]</c> in bits <c>29..0</c> (<c>(0,0,0) → 0</c>, <c>(1,1,1) → 0x3FFFFFFF</c>).
    /// </summary>
    public static int MortonCode(double x01, double y01, double z01)
    {
        uint x = ExpandBits10(Quantise10(x01));
        uint y = ExpandBits10(Quantise10(y01));
        uint z = ExpandBits10(Quantise10(z01));
        return (int)(x | (y << 1) | (z << 2));
    }

    private static uint Quantise10(double v)
    {
        if (!(v > 0.0))
            return 0u;
        if (v >= 1.0)
            return 1023u;
        return (uint)Math.Clamp((int)(v * 1023.0 + 0.5), 0, 1023);
    }

    private static uint ExpandBits10(uint v)
    {
        v &= 0x000003FFu;
        v = (v | (v << 16)) & 0x030000FFu;
        v = (v | (v << 8)) & 0x0300F00Fu;
        v = (v | (v << 4)) & 0x030C30C3u;
        v = (v | (v << 2)) & 0x09249249u;
        return v;
    }

    /// <summary>
    /// Partition a mesh surface's triangles into <see cref="BoneTriangleGroup"/>s keyed by the dominant bind of each
    /// triangle's first vertex index, sorted by ascending bind index, with each group's triangles ordered spatially by
    /// the 30-bit Morton code of their rest centroid over the group's rest bounding box (ties broken by triangle index).
    /// </summary>
    public static BoneTriangleGroup[] BuildBoneGroups(
        ReadOnlySpan<float> rest, ReadOnlySpan<int> bones, ReadOnlySpan<float> weights, int slots,
        ReadOnlySpan<int> indices)
    {
        int vertCount = rest.Length / 3;
        int triCount = indices.Length / 3;
        if (vertCount <= 0 || triCount <= 0)
            return Array.Empty<BoneTriangleGroup>();

        var domBinds = new int[vertCount];
        for (int v = 0; v < vertCount; v++)
            domBinds[v] = DominantBind(bones, weights, slots, v);

        var builders = new SortedDictionary<int, (List<int> Tris, HashSet<int> Verts)>();
        for (int t = 0; t < triCount; t++)
        {
            int baseIdx = t * 3;
            int i0 = indices[baseIdx];
            int i1 = indices[baseIdx + 1];
            int i2 = indices[baseIdx + 2];
            if ((uint)i0 >= (uint)vertCount || (uint)i1 >= (uint)vertCount || (uint)i2 >= (uint)vertCount)
                continue;

            int bind = domBinds[i0];
            if (!builders.TryGetValue(bind, out var group))
            {
                group = (new List<int>(), new HashSet<int>());
                builders[bind] = group;
            }
            group.Tris.Add(t);
            group.Verts.Add(i0);
            group.Verts.Add(i1);
            group.Verts.Add(i2);
        }

        if (builders.Count == 0)
            return Array.Empty<BoneTriangleGroup>();

        var result = new BoneTriangleGroup[builders.Count];
        int outIdx = 0;
        foreach (var (bind, group) in builders)
        {
            int[] tris = group.Tris.ToArray();
            int[] verts = new int[group.Verts.Count];
            group.Verts.CopyTo(verts);
            Array.Sort(verts);
            OrderTrianglesSpatially(rest, indices, verts, tris);
            var (center, radius) = RestSphere(rest, verts);
            result[outIdx++] = new BoneTriangleGroup(bind, tris, verts, center, radius);
        }
        return result;
    }

    private static void OrderTrianglesSpatially(
        ReadOnlySpan<float> rest, ReadOnlySpan<int> indices, int[] groupVerts, int[] tris)
    {
        if (tris.Length <= 1 || groupVerts.Length == 0)
            return;

        double minX = double.PositiveInfinity, minY = double.PositiveInfinity, minZ = double.PositiveInfinity;
        double maxX = double.NegativeInfinity, maxY = double.NegativeInfinity, maxZ = double.NegativeInfinity;
        for (int i = 0; i < groupVerts.Length; i++)
        {
            int o = groupVerts[i] * 3;
            double x = rest[o], y = rest[o + 1], z = rest[o + 2];
            if (x < minX) minX = x;
            if (x > maxX) maxX = x;
            if (y < minY) minY = y;
            if (y > maxY) maxY = y;
            if (z < minZ) minZ = z;
            if (z > maxZ) maxZ = z;
        }

        double invDx = maxX > minX + 1e-18 ? 1.0 / (maxX - minX) : 0.0;
        double invDy = maxY > minY + 1e-18 ? 1.0 / (maxY - minY) : 0.0;
        double invDz = maxZ > minZ + 1e-18 ? 1.0 / (maxZ - minZ) : 0.0;

        var keys = new ulong[tris.Length];
        const double third = 1.0 / 3.0;
        for (int i = 0; i < tris.Length; i++)
        {
            int t = tris[i];
            int b = t * 3;
            int o0 = indices[b] * 3;
            int o1 = indices[b + 1] * 3;
            int o2 = indices[b + 2] * 3;
            double cx = (rest[o0] + rest[o1] + rest[o2]) * third;
            double cy = (rest[o0 + 1] + rest[o1 + 1] + rest[o2 + 1]) * third;
            double cz = (rest[o0 + 2] + rest[o1 + 2] + rest[o2 + 2]) * third;
            int code = MortonCode((cx - minX) * invDx, (cy - minY) * invDy, (cz - minZ) * invDz);
            keys[i] = ((ulong)(uint)code << 32) | (uint)t;
        }
        Array.Sort(keys, tris);
    }

    /// <summary>
    /// Transform a bone group's rest-space sphere by its bind's world skinning matrix <paramref name="m"/>:
    /// <c>centre = m · restCenter</c>, <c>radius = restRadius · maxColumnLength(m) · 1.25 + 0.03</c>.
    /// </summary>
    public static (V3 Center, double Radius) PosedSphere(V3 restCenter, double restRadius, Affine m)
    {
        Vec3 c = m.Apply(restCenter.X, restCenter.Y, restCenter.Z);
        double colXSq = m.Xx * m.Xx + m.Xy * m.Xy + m.Xz * m.Xz;
        double colYSq = m.Yx * m.Yx + m.Yy * m.Yy + m.Yz * m.Yz;
        double colZSq = m.Zx * m.Zx + m.Zy * m.Zy + m.Zz * m.Zz;
        double maxColLen = Math.Sqrt(Math.Max(colXSq, Math.Max(colYSq, colZSq)));
        double radius = restRadius * maxColLen * 1.25 + 0.03;
        return (new V3(c.X, c.Y, c.Z), radius);
    }
}
