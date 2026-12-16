using System;
using System.Collections.Generic;
using System.Numerics;

namespace AnimaNative.Figures;

/// <summary>
/// Analytical cloth energy gradients matching <c>nedo/energy/kernels.py</c> and <c>nedo/energy/contact.py</c>
/// (inertia, gravity Y-up, triangle StVK stretch/area, dihedral hinge bending, and analytical body-capsule contact
/// + friction). Godot-free.
/// </summary>
public sealed class NedoClothEnergy
{
    public readonly record struct Capsule(Vector3 A, Vector3 B, float Radius);

    public sealed class Config
    {
        public float Dt = 1f / 60f;
        public float Gravity = 9.81f;
        public float Density = 0.3f;
        public float DampingRate = 2.0f;
        public float TriKe = 40.0f;
        public float TriKa = 80.0f;
        public float EdgeKe = 0.002f;
        public float BodyContactRadius = 0.005f;
        public float BodyContactStiffness = 3000.0f;
        public float Friction = 0.6f;
        public float FrictionEps = 1e-3f;
    }

    public int VertexCount { get; }
    public int FaceCount { get; }
    public int HingeCount { get; }

    public readonly int[] Faces;          // F * 3
    public readonly float[] Dm;           // F * 4 (dm00, dm10, dm01, dm11)
    public readonly float[] FaceArea;     // F
    public readonly float[] VertexMass;   // N
    public readonly int[] Hinges;         // H * 4 (opp0, opp1, e0, e1)
    public readonly float[] HingeWeight;  // H
    public readonly int[] GraphNeighbors;
    public readonly int[] GraphRowPtr;

    public NedoClothEnergy(ReadOnlySpan<float> restPositions, ReadOnlySpan<int> faces, float density = 0.3f, float edgeKe = 0.002f)
    {
        VertexCount = restPositions.Length / 3;
        FaceCount = faces.Length / 3;
        Faces = faces.ToArray();
        Dm = new float[FaceCount * 4];
        FaceArea = new float[FaceCount];
        VertexMass = new float[VertexCount];

        // Precompute rest inverse edge matrices Dm, triangle areas, vertex masses, and interior hinges
        var edgeMap = new Dictionary<(int, int), (int opp, float area)>();
        var hinges = new List<int>();
        var hWeights = new List<float>();
        var adjSets = new HashSet<int>[VertexCount];
        for (int i = 0; i < VertexCount; i++) adjSets[i] = new HashSet<int> { i };

        for (int f = 0; f < FaceCount; f++)
        {
            int i0 = Faces[f * 3], i1 = Faces[f * 3 + 1], i2 = Faces[f * 3 + 2];
            adjSets[i0].Add(i1); adjSets[i0].Add(i2);
            adjSets[i1].Add(i0); adjSets[i1].Add(i2);
            adjSets[i2].Add(i0); adjSets[i2].Add(i1);

            Vector3 p0 = V3(restPositions, i0);
            Vector3 p1 = V3(restPositions, i1);
            Vector3 p2 = V3(restPositions, i2);
            Vector3 e1 = p1 - p0;
            Vector3 e2 = p2 - p0;
            float e1Len = e1.Length();
            Vector3 cross = Vector3.Cross(e1, e2);
            float twiceArea = cross.Length();
            float area = 0.5f * twiceArea;
            FaceArea[f] = area;
            float m3 = (area * density) / 3.0f;
            VertexMass[i0] += m3;
            VertexMass[i1] += m3;
            VertexMass[i2] += m3;

            if (e1Len > 1e-8f && twiceArea > 1e-10f)
            {
                // 2D local rest frame: u = e1 / |e1|, v = perp in plane
                float d00 = e1Len;
                float d01 = Vector3.Dot(e1, e2) / e1Len;
                float d11 = twiceArea / e1Len;
                float invDet = 1.0f / (d00 * d11);
                // Dm = inv([[d00, d01], [0, d11]])
                Dm[f * 4 + 0] = d11 * invDet;       // dm00
                Dm[f * 4 + 1] = 0.0f;               // dm10
                Dm[f * 4 + 2] = -d01 * invDet;      // dm01
                Dm[f * 4 + 3] = d00 * invDet;       // dm11
            }

            // Track interior edges for dihedral bending hinges
            AddHingeEdge(edgeMap, hinges, hWeights, i0, i1, i2, area, restPositions, edgeKe);
            AddHingeEdge(edgeMap, hinges, hWeights, i1, i2, i0, area, restPositions, edgeKe);
            AddHingeEdge(edgeMap, hinges, hWeights, i2, i0, i1, area, restPositions, edgeKe);
        }

        // Clamp degenerate vertex masses
        for (int i = 0; i < VertexCount; i++)
            if (VertexMass[i] < 1e-6f) VertexMass[i] = 1e-6f;

        Hinges = hinges.ToArray();
        HingeWeight = hWeights.ToArray();
        HingeCount = HingeWeight.Length;

        // Build CSR adjacency graph (with self-loops)
        var nbrs = new List<int>(VertexCount * 7);
        GraphRowPtr = new int[VertexCount + 1];
        for (int i = 0; i < VertexCount; i++)
        {
            var sorted = new List<int>(adjSets[i]);
            sorted.Sort();
            nbrs.AddRange(sorted);
            GraphRowPtr[i + 1] = nbrs.Count;
        }
        GraphNeighbors = nbrs.ToArray();
    }

    private static void AddHingeEdge(
        Dictionary<(int, int), (int opp, float area)> map,
        List<int> hinges, List<float> weights,
        int a, int b, int opp, float area, ReadOnlySpan<float> rest, float edgeKe)
    {
        var key = a < b ? (a, b) : (b, a);
        if (!map.TryGetValue(key, out var prev))
        {
            map[key] = (opp, area);
            return;
        }
        float el = (V3(rest, key.Item2) - V3(rest, key.Item1)).Length();
        float avgArea = MathF.Max(0.5f * (prev.area + area), 1e-8f);
        hinges.Add(prev.opp);
        hinges.Add(opp);
        hinges.Add(key.Item1);
        hinges.Add(key.Item2);
        weights.Add(edgeKe * (el * el) / (3.0f * avgArea));
    }

    /// <summary>Accumulate total analytical energy gradient into <paramref name="grad"/> (cleared first).</summary>
    public void ComputeGradients(
        ReadOnlySpan<float> x,
        ReadOnlySpan<float> inertial,
        ReadOnlySpan<float> current,
        ReadOnlySpan<Capsule> capsules,
        Config cfg,
        Span<float> grad)
    {
        grad.Clear();
        float invDt2 = 1.0f / (cfg.Dt * cfg.Dt);
        float mu = cfg.TriKe;
        float bulk = cfg.TriKa;
        float slope = (bulk * (1e-10f - 1.0f) - mu) / (2.0f * 1e-10f);

        // 1. Vertex energy: inertia + gravity (Y-up) + body capsule contact + friction
        for (int i = 0; i < VertexCount; i++)
        {
            Vector3 xi = V3(x, i);
            Vector3 inert = V3(inertial, i);
            Vector3 cur = V3(current, i);
            float m = VertexMass[i];
            Vector3 g = (xi - inert) * (m * invDt2) + new Vector3(0f, cfg.Gravity * m, 0f);

            for (int c = 0; c < capsules.Length; c++)
            {
                var cap = capsules[c];
                Vector3 ab = cap.B - cap.A;
                float abLenSq = ab.LengthSquared();
                float t = abLenSq > 1e-10f ? Math.Clamp(Vector3.Dot(xi - cap.A, ab) / abLenSq, 0f, 1f) : 0f;
                Vector3 closest = cap.A + ab * t;
                Vector3 diff = xi - closest;
                float dist = diff.Length();
                float gap = dist - cap.Radius;
                float pen = cfg.BodyContactRadius - gap;
                if (pen > 0f && dist > 1e-7f)
                {
                    Vector3 normal = diff / dist;
                    float load = cfg.BodyContactStiffness * (pen / cfg.BodyContactRadius) * pen;
                    g -= normal * load;

                    // Tangential friction (nedo/energy/contact.py friction_work)
                    Vector3 rel = xi - cur;
                    Vector3 tang = rel - normal * Vector3.Dot(rel, normal);
                    float tDist = tang.Length();
                    if (tDist > 1e-8f)
                    {
                        float fLoad = cfg.Friction * load;
                        float ratio = MathF.Min(tDist / cfg.FrictionEps, 1.0f);
                        float deriv = tDist < cfg.FrictionEps ? fLoad * ratio * (2.0f - ratio) : fLoad;
                        Vector3 fg = (tang / tDist) * deriv;
                        fg -= normal * Vector3.Dot(fg, normal);
                        g += fg;
                    }
                }
            }
            AddV3(grad, i, g);
        }

        // 2. Triangle StVK stretching + area (nedo/energy/kernels.py stretching)
        for (int f = 0; f < FaceCount; f++)
        {
            int i0 = Faces[f * 3], i1 = Faces[f * 3 + 1], i2 = Faces[f * 3 + 2];
            Vector3 a = V3(x, i1) - V3(x, i0);
            Vector3 b = V3(x, i2) - V3(x, i0);
            float dm00 = Dm[f * 4 + 0], dm10 = Dm[f * 4 + 1], dm01 = Dm[f * 4 + 2], dm11 = Dm[f * 4 + 3];
            float area = FaceArea[f];
            Vector3 f0 = a * dm00 + b * dm10;
            Vector3 f1 = a * dm01 + b * dm11;
            Vector3 cross = Vector3.Cross(f0, f1);
            float det = cross.LengthSquared();
            float ratio = MathF.Sqrt(MathF.Max(det, 1e-20f));
            float deriv = det < 1e-20f ? slope : (bulk * (ratio - 1.0f) - mu) / (2.0f * ratio);
            Vector3 p0 = (f0 * mu + Vector3.Cross(f1, cross) * (2.0f * deriv)) * area;
            Vector3 p1 = (f1 * mu + Vector3.Cross(cross, f0) * (2.0f * deriv)) * area;
            Vector3 g1 = p0 * dm00 + p1 * dm01;
            Vector3 g2 = p0 * dm10 + p1 * dm11;
            AddV3(grad, i0, -g1 - g2);
            AddV3(grad, i1, g1);
            AddV3(grad, i2, g2);
        }

        // 3. Dihedral hinge bending (nedo/energy/kernels.py bending)
        for (int h = 0; h < HingeCount; h++)
        {
            int i0 = Hinges[h * 4], i1 = Hinges[h * 4 + 1], i2 = Hinges[h * 4 + 2], i3 = Hinges[h * 4 + 3];
            Vector3 x0 = V3(x, i0), x1 = V3(x, i1), x2 = V3(x, i2), x3 = V3(x, i3);
            Vector3 a = x2 - x0, b = x3 - x0, c = x3 - x1, d = x2 - x1;
            Vector3 first = Vector3.Cross(a, b), second = Vector3.Cross(c, d), edge = x3 - x2;
            float al = first.Length(), bl = second.Length(), el = edge.Length();
            if (al >= 1e-6f && bl >= 1e-6f && el >= 1e-6f)
            {
                Vector3 n1 = first / al, n2 = second / bl, tang = edge / el;
                Vector3 cross = Vector3.Cross(n1, n2);
                float cos = Vector3.Dot(n1, n2);
                float sin = Vector3.Dot(tang, cross);
                float angle = MathF.Atan2(sin, cos);
                float scale = HingeWeight[h] * angle / MathF.Max(cos * cos + sin * sin, 1e-12f);
                float dc = -sin * scale, ds = cos * scale;
                Vector3 g1 = NormalDeriv(n1, al, n2 * dc + Vector3.Cross(n2, tang) * ds);
                Vector3 g2 = NormalDeriv(n2, bl, n1 * dc + Vector3.Cross(tang, n1) * ds);
                Vector3 ge = NormalDeriv(tang, el, cross * ds);
                Vector3 ga = Vector3.Cross(b, g1), gb = Vector3.Cross(g1, a);
                Vector3 gc = Vector3.Cross(d, g2), gd = Vector3.Cross(g2, c);
                AddV3(grad, i0, -ga - gb);
                AddV3(grad, i1, -gc - gd);
                AddV3(grad, i2, ga + gd - ge);
                AddV3(grad, i3, gb + gc + ge);
            }
        }
    }

    private static Vector3 NormalDeriv(Vector3 normal, float len, Vector3 grad)
        => (grad - normal * Vector3.Dot(normal, grad)) / len;

    private static Vector3 V3(ReadOnlySpan<float> arr, int idx)
    {
        int i = idx * 3;
        return new Vector3(arr[i], arr[i + 1], arr[i + 2]);
    }

    private static void AddV3(Span<float> arr, int idx, Vector3 v)
    {
        int i = idx * 3;
        arr[i] += v.X;
        arr[i + 1] += v.Y;
        arr[i + 2] += v.Z;
    }
}
