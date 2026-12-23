using System;
using System.Collections.Generic;
using System.Linq;
using System.Numerics;

namespace AnimaNative.Figures;

/// <summary>
/// What a garment's cloth is made of (docs/schnittstellen-3d.md § A3a, node extras <c>garment.cloth</c>): the server
/// decides the numbers (<c>app/core/cloth_fabrics.py</c>), this client only simulates them.
/// </summary>
/// <param name="Fabric">The fabric's name (log and check only).</param>
/// <param name="Bend">How much of a bend the cloth takes back per substep (0..1): a stiff fabric keeps its folds' shape,
/// silk takes almost nothing back and folds under its own weight.</param>
/// <param name="Friction">Coulomb friction on the skin (and on the layer below).</param>
/// <param name="Drag">Air drag as a decay rate of the velocity in 1/s.</param>
/// <param name="Settle">How strongly the piece returns to its draped place, as an acceleration per metre in 1/s².</param>
/// <param name="Reach">How far (m) a particle may move from its draped place at the piece's opening (the neckline):
/// real cloth hangs from the shoulders and hardly stretches, so it swings and slips within this and never balloons off
/// the body.</param>
/// <param name="BodyReach">The same away from the opening on the trunk and the legs — the fabric's reach times the
/// piece's fit (0 = tight: the cloth stays where it is draped).</param>
/// <param name="SleeveReach">The same on the arms, by the sleeves' fit.</param>
/// <param name="OpeningBand">Over how much cloth (m, along it) the reach falls from <paramref name="Reach"/> at the
/// opening's edge to the body's or sleeve's; 0 = the piece has no opening.</param>
/// <param name="Seam">How stiff the piece's edges are, as if a seam ran along them (0 = the cloth's own bend .. 1 =
/// fully stiff): a bend whose two particles both lie within <see cref="ClothMotion.SeamBandM"/> of a border bends
/// with <c>Bend + (1 - Bend) Seam</c>, and such a particle settles <see cref="ClothMotion.SeamSettle"/>^Seam times
/// as strongly.</param>
public readonly record struct ClothFabric(string Fabric, float Bend, float Friction, float Drag, float Settle, float Reach,
                                          float BodyReach, float SleeveReach, float OpeningBand, float Seam)
{
    /// <summary>The block of <c>extras.garment.cloth</c>; null when a number is missing or out of range.</summary>
    public static ClothFabric? Of(string fabric, double? bend, double? friction, double? drag, double? settle, double? reach,
                                  double? bodyReach, double? sleeveReach, double? openingBand, double? seam)
    {
        if (bend is not (>= 0 and <= 1) || friction is not (>= 0 and <= 2) || drag is not (>= 0 and <= 50)
            || settle is not (>= 0 and <= 5000) || reach is not (>= 0.001 and <= 0.5) || bodyReach is not (>= 0 and <= 0.5)
            || sleeveReach is not (>= 0 and <= 0.5) || openingBand is not (>= 0 and <= 0.5) || seam is not (>= 0 and <= 1))
            return null;
        return new ClothFabric(fabric, (float)bend, (float)friction, (float)drag, (float)settle, (float)reach,
                               (float)bodyReach, (float)sleeveReach, (float)openingBand, (float)seam);
    }
}

/// <summary>A linear-blend-skinned point set: the caller hands the bind matrices of the frame, <see cref="Pose"/> poses
/// the points. Matrices are 12 floats per bind, row major (3×4).</summary>
public sealed class ClothSkin
{
    public readonly int Count, Slots;
    public readonly Vector3[] Rest, RestNormal, Point, Normal;
    private readonly int[] _bones;
    private readonly float[] _weights;
    /// <summary>The blended matrix of every point as of the last <see cref="Pose"/> (only with <c>keepMatrices</c>).</summary>
    public readonly float[] Blend;

    public ClothSkin(Vector3[] rest, Vector3[] normals, int[] bones, float[] weights, bool keepMatrices)
    {
        Count = rest.Length;
        Slots = Count == 0 ? 0 : bones.Length / Count;
        Rest = rest;
        RestNormal = normals;
        _bones = bones;
        _weights = weights;
        Point = (Vector3[])rest.Clone();
        Normal = (Vector3[])normals.Clone();
        Blend = keepMatrices ? new float[Count * 12] : Array.Empty<float>();
    }

    /// <summary>The bind with the largest weight of a point.</summary>
    public int Dominant(int v)
    {
        int best = 0;
        for (int k = 1; k < Slots; k++) if (_weights[v * Slots + k] > _weights[v * Slots + best]) best = k;
        return _bones[v * Slots + best];
    }

    public void Pose(ReadOnlySpan<float> mats)
    {
        Span<float> m = stackalloc float[12];
        for (int v = 0; v < Count; v++)
        {
            m.Clear();
            float sum = 0;
            for (int k = 0; k < Slots; k++)
            {
                float w = _weights[v * Slots + k];
                if (w <= 0) continue;
                int at = _bones[v * Slots + k] * 12;
                if ((uint)at >= (uint)mats.Length) continue;
                sum += w;
                for (int i = 0; i < 12; i++) m[i] += w * mats[at + i];
            }
            if (sum > 1e-6f && MathF.Abs(sum - 1) > 1e-5f) for (int i = 0; i < 12; i++) m[i] /= sum;
            var r = Rest[v];
            var n = RestNormal[v];
            Point[v] = new Vector3(m[0] * r.X + m[1] * r.Y + m[2] * r.Z + m[3], m[4] * r.X + m[5] * r.Y + m[6] * r.Z + m[7],
                                   m[8] * r.X + m[9] * r.Y + m[10] * r.Z + m[11]);
            Normal[v] = Unit(new Vector3(m[0] * n.X + m[1] * n.Y + m[2] * n.Z, m[4] * n.X + m[5] * n.Y + m[6] * n.Z,
                                         m[8] * n.X + m[9] * n.Y + m[10] * n.Z));
            if (Blend.Length > 0) m.CopyTo(Blend.AsSpan(v * 12, 12));
        }
    }

    internal static Vector3 Unit(Vector3 v)
    {
        float l = v.LengthSquared();
        return l > 1e-20f ? v / MathF.Sqrt(l) : Vector3.UnitY;
    }
}

/// <summary>
/// The body as the cloth feels it: one skinned surface point (position + outward normal) per <see cref="Spacing"/> cell of
/// the bind pose, with its neighbours — a cloth particle walks over that graph to stay at its nearest point, so it can
/// slide over the real, posed and swinging skin instead of over a few capsules.
/// </summary>
public sealed class ClothBody
{
    public const float Spacing = 0.009f;
    private const int Neighbours = 8;

    public readonly ClothSkin Skin;
    public readonly int[] Near;
    /// <summary>The posed points of the previous and of this frame, relative to this frame's origin.</summary>
    public readonly Vector3[] Before;
    private bool _posed;

    private ClothBody(ClothSkin skin, int[] near)
    {
        Skin = skin;
        Near = near;
        Before = new Vector3[skin.Count];
    }

    public int Count => Skin.Count;
    public int Degree => Neighbours;

    /// <summary>The points of <paramref name="rest"/> within <paramref name="reach"/> of a cloth point, one per cell.</summary>
    public static ClothBody? Build(Vector3[] rest, Vector3[] normals, int[] bones, float[] weights,
                                   IReadOnlyList<Vector3> cloth, float reach)
    {
        if (rest.Length == 0 || cloth.Count == 0) return null;
        var near = new HashSet<(int, int, int)>();
        foreach (var c in cloth)
        {
            var k = Cell(c, reach);
            for (int x = -1; x <= 1; x++) for (int y = -1; y <= 1; y++) for (int z = -1; z <= 1; z++)
                near.Add((k.Item1 + x, k.Item2 + y, k.Item3 + z));
        }
        // Two walls of a thin part share a cell but not a side: the normal's octant is part of the key.
        var cells = new Dictionary<(int, int, int, int), int>();
        for (int v = 0; v < rest.Length; v++)
        {
            if (!near.Contains(Cell(rest[v], reach))) continue;
            var c = Cell(rest[v], Spacing);
            var n = normals[v];
            int side = (n.X > 0 ? 1 : 0) | (n.Y > 0 ? 2 : 0) | (n.Z > 0 ? 4 : 0);
            cells.TryAdd((c.Item1, c.Item2, c.Item3, side), v);
        }
        if (cells.Count < Neighbours + 1) return null;
        var pick = cells.Values.OrderBy(v => v).ToArray();
        int slots = bones.Length / rest.Length;
        var skin = new ClothSkin(pick.Select(v => rest[v]).ToArray(), pick.Select(v => normals[v]).ToArray(),
            pick.SelectMany(v => bones.Skip(v * slots).Take(slots)).ToArray(),
            pick.SelectMany(v => weights.Skip(v * slots).Take(slots)).ToArray(), false);
        var grid = new PointGrid(skin.Rest, Spacing * 2);
        var graph = new int[skin.Count * Neighbours];
        var found = new List<(float D, int I)>();
        for (int v = 0; v < skin.Count; v++)
        {
            grid.Within(skin.Rest[v], Spacing * 3, found, skip: v);
            // A neighbour across a fold (the other wall, the other leg) looks the other way.
            found.RemoveAll(f => Vector3.Dot(skin.RestNormal[f.I], skin.RestNormal[v]) < 0);
            found.Sort();
            for (int k = 0; k < Neighbours; k++) graph[v * Neighbours + k] = k < found.Count ? found[k].I : v;
        }
        return new ClothBody(skin, graph);
    }

    /// <summary>Pose for this frame; <paramref name="shift"/> = how far the origin moved since the last one.</summary>
    public void Pose(ReadOnlySpan<float> mats, Vector3 shift, bool fresh)
    {
        if (_posed && !fresh) for (int i = 0; i < Count; i++) Before[i] = Skin.Point[i] - shift;
        Skin.Pose(mats);
        if (!_posed || fresh) Array.Copy(Skin.Point, Before, Count);
        _posed = true;
    }

    public int Nearest(Vector3 p)
    {
        int best = 0;
        float bd = float.PositiveInfinity;
        for (int i = 0; i < Count; i++)
        {
            float d = Vector3.DistanceSquared(Skin.Rest[i], p);
            if (d < bd) { bd = d; best = i; }
        }
        return best;
    }

    internal static (int, int, int) Cell(Vector3 p, float s)
        => ((int)MathF.Floor(p.X / s), (int)MathF.Floor(p.Y / s), (int)MathF.Floor(p.Z / s));
}

internal sealed class PointGrid
{
    private readonly Dictionary<(int, int, int), List<int>> _cells = new();
    private readonly IReadOnlyList<Vector3> _points;
    private readonly float _s;

    public PointGrid(IReadOnlyList<Vector3> points, float s)
    {
        _points = points;
        _s = s;
        for (int i = 0; i < points.Count; i++)
        {
            var c = ClothBody.Cell(points[i], s);
            if (!_cells.TryGetValue(c, out var l)) _cells[c] = l = new List<int>();
            l.Add(i);
        }
    }

    public void Within(Vector3 p, float r, List<(float D, int I)> found, int skip = -1)
    {
        found.Clear();
        int n = (int)MathF.Ceiling(r / _s);
        var c = ClothBody.Cell(p, _s);
        for (int x = -n; x <= n; x++) for (int y = -n; y <= n; y++) for (int z = -n; z <= n; z++)
            if (_cells.TryGetValue((c.Item1 + x, c.Item2 + y, c.Item3 + z), out var l))
                foreach (int i in l)
                {
                    if (i == skip) continue;
                    float d = Vector3.DistanceSquared(_points[i], p);
                    if (d <= r * r) found.Add((d, i));
                }
    }
}

/// <summary>Which part of the figure a garment vertex belongs to: cloth of two parts never shares a particle.</summary>
public enum ClothPart { Trunk, Neck, LeftArm, RightArm, LeftLeg, RightLeg }

public static class ClothParts
{
    /// <summary>The part a bone (Mixamo name, any prefix) carries: neck and head; arm, forearm and hand per side; upper
    /// leg, leg, foot and toe per side; everything else (hips, spine, shoulders) the trunk.</summary>
    public static ClothPart Of(string bone)
    {
        int colon = bone.LastIndexOf(':');
        var n = (colon >= 0 ? bone[(colon + 1)..] : bone).Replace("mixamorig", "");
        bool left = n.StartsWith("Left", StringComparison.Ordinal), right = n.StartsWith("Right", StringComparison.Ordinal);
        if (n is "Neck" or "Head") return ClothPart.Neck;
        if ((left || right) && (n.Contains("Arm") || n.Contains("Hand"))) return left ? ClothPart.LeftArm : ClothPart.RightArm;
        if ((left || right) && (n.Contains("Leg") || n.Contains("Foot") || n.Contains("Toe")))
            return left ? ClothPart.LeftLeg : ClothPart.RightLeg;
        return ClothPart.Trunk;
    }
}

/// <summary>
/// The cloth of ONE garment, simulated in the world: extended position-based dynamics with small substeps (Macklin et
/// al. 2019). The draped, skinned garment is the REST SHAPE and the place it belongs to, not a leash: gravity, the
/// figure's own movement, the body's push and the friction on the skin decide where the cloth really is.
///
///   what holds it   the places a piece hangs from (<see cref="Holds"/>): the collar at the neck, closed bands (a cuff,
///                   a crew neck), and the upper edge of a piece that no shoulder carries (a skirt, trousers, a
///                   bandeau). Everything else — a neckline, a front, a hem, a sleeve — is free.
///   what stops it   the skin (<see cref="ClothBody"/>), one-sided, with the fabric's friction; its own threads (a cloth
///                   does not stretch); and for a lower layer the piece worn over it.
///   what brings it  <see cref="ClothFabric.Settle"/>: a weak pull to the draped place, so hours of walking do not
///   back            wander a piece off the body. It is no limit: a jerk moves the cloth as far as the physics say.
///
/// Positions are world axes relative to a moving origin (the figure's root), velocities are world velocities — so
/// starting, stopping and turning act on the cloth. Godot-free; <c>ClothMotionModifier</c> is the Godot half.
/// </summary>
public sealed class ClothMotion
{
    /// <summary>A thread pulls fully and pushes back only this share: cloth buckles, it does not stand like a strut.</summary>
    public const float Compress = 0.35f;
    public const float Gravity = 9.81f;
    /// <summary>Substeps per frame at 60 fps; a longer frame takes proportionally more, at most <see cref="MaxSubsteps"/>.</summary>
    public const int Substeps = 5;
    public const int MaxSubsteps = 10;
    /// <summary>The cloth's distance from the skin where the drape leaves room; a tighter spot keeps its own distance.</summary>
    public const float Skin = 0.003f;
    /// <summary>Above this many welded vertices the particles are cells of <see cref="CellSize"/>, not vertices.</summary>
    public const int WeldLimit = 9000;
    public const float CellSize = 0.012f;
    /// <summary>A particle further than this from its place is lost (an exploding contact), not cloth: it starts over.</summary>
    public const float LostM = 1.2f;
    /// <summary>The share of the figure's own turning the cloth is carried along with (a game figure turns on the spot
    /// several times faster than a person does; the rest acts on the cloth as inertia).</summary>
    public const float TurnCarry = 0.8f;
    /// <summary>The thickest cloth shell whose two faces are taken for one cloth.</summary>
    public const float LayerM = 0.012f;
    private const float HoldBandM = 0.02f, BandGapM = 0.013f, BandFlatM = 0.015f;

    public readonly ClothFabric Fabric;
    public readonly ClothSkin Mesh;
    public readonly int Particles;
    public readonly bool[] Held;
    /// <summary>Particle position now, relative to the frame's origin.</summary>
    public readonly Vector3[] Position;
    public readonly Vector3[] Velocity;
    /// <summary>The place the skinned drape has for each particle this frame.</summary>
    public readonly Vector3[] Target;

    private readonly ClothBody _body;
    private readonly Vector3[] _targetBefore, _previous;
    private readonly float[] _w;
    // The drape IS the cloth at rest under gravity: its thread lengths already carry its weight. So the cloth feels
    // gravity less the gravity it was draped under, turned with its body part — nothing while the part stands as it
    // was draped, all the change when it leans or lifts. The swing back about the drape is <see cref="ClothFabric.Settle"/>.
    private readonly Vector3[] _gravity;
    private readonly int[] _at;            // particle → body point
    private readonly float[] _gap, _lid;   // least and greatest distance from the skin
    // thread and bend lengths: those of the bind drape (`_el0`, `_bl0`), and this frame's (the POSED drape's, `_el`, `_bl`)
    private readonly int[] _ea, _eb;
    private readonly float[] _el0, _el;
    private readonly int[] _ba, _bb;
    private readonly float[] _bl0, _bl;
    private readonly int[] _faces;
    // tethers (long range attachments, Kim et al. 2012): every free particle stays within the cloth's own length of the
    // nearest place the piece hangs from — the weave never stretches under its weight, however few iterations run
    private readonly int[] _anchor;
    private readonly float[] _reach0, _reach;   // along the bind drape; this frame's (never short of the posed drape)
    // how far each particle may move from its draped place (the fabric's reach by fit and opening, Rooms)
    private readonly float[] _room;
    // per bend its stiffness (the fabric's, or the seam's along a border, Seams); per particle whether it is seamed
    private readonly float[] _bk;
    private readonly bool[] _seamed;
    // per particle its settle: the fabric's, times SeamSettle^seam where it is seamed
    private readonly float[] _settle;
    // render vertex → particles (Links per vertex; a welded mesh uses the first only)
    private readonly int[] _link;
    private readonly float[] _linkW;
    private readonly int _links;
    // particle → its render vertices (CSR), for the targets
    private readonly int[] _memberAt, _member;
    // render vertex → weld id, for the normals
    private readonly int[] _weld;
    private readonly Vector3[] _shapeN, _nowN, _now;
    public readonly Vector3[] OutPoint, OutNormal;
    private bool _placed;

    public int Edges => _ea.Length;
    public int BendCount => _ba.Length;
    public int HeldCount => Held.Count(h => h);

    public ClothMotion(ClothFabric fabric, ClothSkin mesh, int[] faces, ClothPart[] part, ClothBody body)
    {
        Fabric = fabric;
        Mesh = mesh;
        _faces = faces;
        _body = body;
        int n = mesh.Count;
        _weld = Weld(mesh.Rest, out int welded);
        bool cells = welded > WeldLimit;
        int[] owner;
        if (cells)
        {
            var ids = new Dictionary<(int, int, int, ClothPart), int>();
            owner = new int[n];
            for (int v = 0; v < n; v++)
            {
                var c = ClothBody.Cell(mesh.Rest[v], CellSize);
                var key = (c.Item1, c.Item2, c.Item3, part[v]);
                if (!ids.TryGetValue(key, out int id)) ids[key] = id = ids.Count;
                owner[v] = id;
            }
            Particles = ids.Count;
        }
        else
        {
            owner = Layers(mesh.Rest, faces, part, _weld, welded, out int count);
            Particles = count;
        }

        int p = Particles;
        _memberAt = new int[p + 1];
        foreach (int o in owner) _memberAt[o + 1]++;
        for (int i = 0; i < p; i++) _memberAt[i + 1] += _memberAt[i];
        _member = new int[n];
        var fill = (int[])_memberAt.Clone();
        for (int v = 0; v < n; v++) _member[fill[owner[v]]++] = v;

        var rest = new Vector3[p];
        var parts = new ClothPart[p];
        for (int i = 0; i < p; i++)
        {
            for (int k = _memberAt[i]; k < _memberAt[i + 1]; k++) rest[i] += mesh.Rest[_member[k]];
            rest[i] /= _memberAt[i + 1] - _memberAt[i];
            parts[i] = part[_member[_memberAt[i]]];
        }

        // threads: every edge of the particle mesh; bends: the two corners across an inner edge
        var edges = new Dictionary<(int, int), (int Opp, int Uses)>();
        var bends = new HashSet<(int, int)>();
        var seen = new HashSet<(int, int, int)>();
        var area = new float[p];
        for (int f = 0; f + 2 < faces.Length; f += 3)
        {
            int a = owner[faces[f]], b = owner[faces[f + 1]], c = owner[faces[f + 2]];
            float third = Vector3.Cross(mesh.Rest[faces[f + 1]] - mesh.Rest[faces[f]], mesh.Rest[faces[f + 2]] - mesh.Rest[faces[f]]).Length() / 6;
            area[a] += third; area[b] += third; area[c] += third;
            if (a == b || b == c || a == c) { Thread(edges, bends, a, b, -1); Thread(edges, bends, b, c, -1); continue; }
            int lo = Math.Min(a, Math.Min(b, c)), hi = Math.Max(a, Math.Max(b, c));
            if (!seen.Add((lo, a + b + c - lo - hi, hi))) continue;
            Thread(edges, bends, a, b, c); Thread(edges, bends, b, c, a); Thread(edges, bends, c, a, b);
        }
        var threads = edges.Keys.OrderBy(e => e).ToArray();
        _ea = threads.Select(e => e.Item1).ToArray();
        _eb = threads.Select(e => e.Item2).ToArray();
        _el0 = threads.Select(e => Vector3.Distance(rest[e.Item1], rest[e.Item2])).ToArray();
        _el = (float[])_el0.Clone();
        var across = bends.Where(e => !edges.ContainsKey(e)).OrderBy(e => e).ToArray();
        _ba = across.Select(e => e.Item1).ToArray();
        _bb = across.Select(e => e.Item2).ToArray();
        _bl0 = across.Select(e => Vector3.Distance(rest[e.Item1], rest[e.Item2])).ToArray();
        _bl = (float[])_bl0.Clone();

        // the skin under every particle, and the room the drape leaves there
        _at = new int[p];
        _gap = new float[p];
        _lid = new float[p];
        var gap = new float[p];
        for (int i = 0; i < p; i++)
        {
            int b = _at[i] = body.Nearest(rest[i]);
            gap[i] = Vector3.Dot(rest[i] - body.Skin.Rest[b], body.Skin.RestNormal[b]);
            _gap[i] = Math.Clamp(gap[i], -0.02f, Skin);
            _lid[i] = float.PositiveInfinity;
        }

        Held = Holds(rest, parts, gap, cells ? null : edges, p);
        _w = new float[p];
        _gravity = new Vector3[p];
        (_anchor, _reach0) = Tethers(p, Held);
        _reach = (float[])_reach0.Clone();
        _room = Rooms(rest, parts, cells ? null : edges, p);
        (_seamed, _bk) = Seams(cells ? null : edges, p);
        _settle = new float[p];
        for (int i = 0; i < p; i++)
            _settle[i] = Fabric.Settle * (_seamed[i] ? MathF.Pow(SeamSettle, Fabric.Seam) : 1f);
        for (int i = 0; i < p; i++)
            _w[i] = Held[i] ? 0 : 1f / MathF.Max(area[i], 1e-9f);

        // render vertex → particles
        _links = cells ? 4 : 1;
        _link = new int[n * _links];
        _linkW = new float[n * _links];
        if (cells)
        {
            var grid = new PointGrid(rest, CellSize);
            var found = new List<(float D, int I)>();
            for (int v = 0; v < n; v++)
            {
                grid.Within(mesh.Rest[v], CellSize * 2, found);
                found.RemoveAll(e => parts[e.I] != part[v]);
                found.Sort();
                float sum = 0;
                for (int k = 0; k < _links; k++)
                {
                    int at = v * _links + k;
                    _link[at] = k < found.Count ? found[k].I : owner[v];
                    _linkW[at] = k < found.Count ? MathF.Exp(-found[k].D / (CellSize * CellSize * 0.5f)) : k == 0 ? 1 : 0;
                    sum += _linkW[at];
                }
                for (int k = 0; k < _links; k++) _linkW[v * _links + k] /= sum;
            }
        }
        else for (int v = 0; v < n; v++) { _link[v] = owner[v]; _linkW[v] = 1; }

        Position = (Vector3[])rest.Clone();
        Velocity = new Vector3[p];
        Target = (Vector3[])rest.Clone();
        _targetBefore = (Vector3[])rest.Clone();
        _previous = new Vector3[p];
        _shapeN = new Vector3[welded];
        _nowN = new Vector3[welded];
        _now = new Vector3[n];
        OutPoint = new Vector3[n];
        OutNormal = new Vector3[n];
    }

    /// <summary>This piece is worn under <paramref name="over"/>: where that one lies on it, it keeps it down.</summary>
    public void WornUnder(ClothMotion over)
    {
        var grid = new PointGrid(over.Target, 0.02f);
        var found = new List<(float D, int I)>();
        for (int i = 0; i < Particles; i++)
        {
            grid.Within(Target[i], 0.03f, found);
            if (found.Count == 0) continue;
            found.Sort();
            int b = _at[i], o = found[0].I;
            float mine = Vector3.Dot(Target[i] - _body.Skin.Rest[b], _body.Skin.RestNormal[b]);
            float its = Vector3.Dot(over.Target[o] - _body.Skin.Rest[b], _body.Skin.RestNormal[b]);
            if (its < mine) continue;
            _lid[i] = MathF.Max(_gap[i], MathF.Min(_lid[i], its - 0.001f));
            // and the upper one lies on this one, not on the skin
            over._gap[o] = MathF.Max(over._gap[o], MathF.Min(its, mine + 0.002f));
        }
    }

    /// <summary>Per particle the held particle nearest along the cloth and that distance (-1: none reaches it).</summary>
    private (int[] Anchor, float[] Reach) Tethers(int count, bool[] held)
    {
        var (anchor, reach) = Along(count, held);
        for (int i = 0; i < count; i++) if (held[i] || anchor[i] < 0) anchor[i] = -1;
        return (anchor, reach);
    }

    /// <summary>Per particle the nearest of the <paramref name="sources"/> along the threads (bind lengths) and that
    /// distance (-1 / infinity: none reaches it).</summary>
    private (int[] From, float[] D) Along(int count, bool[] sources)
    {
        var adj = new List<(int To, float L)>[count];
        for (int i = 0; i < count; i++) adj[i] = new List<(int, float)>();
        for (int e = 0; e < _ea.Length; e++) { adj[_ea[e]].Add((_eb[e], _el0[e])); adj[_eb[e]].Add((_ea[e], _el0[e])); }
        var from = Enumerable.Repeat(-1, count).ToArray();
        var dist = Enumerable.Repeat(float.PositiveInfinity, count).ToArray();
        var queue = new PriorityQueue<int, float>();
        for (int i = 0; i < count; i++) if (sources[i]) { from[i] = i; dist[i] = 0; queue.Enqueue(i, 0); }
        while (queue.TryDequeue(out int at, out float d))
        {
            if (d > dist[at]) continue;
            foreach (var (to, l) in adj[at])
                if (d + l < dist[to]) { dist[to] = d + l; from[to] = from[at]; queue.Enqueue(to, dist[to]); }
        }
        return (from, dist);
    }

    /// <summary>
    /// How far each particle may move from its draped place: <see cref="ClothFabric.SleeveReach"/> on the arms,
    /// <see cref="ClothFabric.BodyReach"/> elsewhere — and, when the piece has an opening (<see
    /// cref="ClothFabric.OpeningBand"/> &gt; 0, a welded mesh), the full <see cref="ClothFabric.Reach"/> on the opening's
    /// edge, falling linearly to that over the band along the cloth. The opening is the highest border ring (by its
    /// highest point) that is not a cuff — a neckline reaches up to the neck, the hem stays lower — together with every
    /// other non-cuff border piece nearer than the band to it (a neckline cut by a placket or a collar).
    /// </summary>
    private float[] Rooms(Vector3[] rest, ClothPart[] part, Dictionary<(int, int), (int Opp, int Uses)>? edges, int count)
    {
        var room = new float[count];
        for (int i = 0; i < count; i++)
            room[i] = part[i] is ClothPart.LeftArm or ClothPart.RightArm ? Fabric.SleeveReach : Fabric.BodyReach;
        float band = Fabric.OpeningBand;
        if (band <= 0 || edges is null) return room;
        var rings = BorderRings(edges)
            .Where(r => !r.All(i => part[i] is ClothPart.LeftArm) && !r.All(i => part[i] is ClothPart.RightArm))
            .ToList();
        int first = -1;
        float top = float.NegativeInfinity;
        for (int r = 0; r < rings.Count; r++)
        {
            if (rings[r].Count < 8) continue;
            float y = rings[r].Max(i => rest[i].Y);
            if (y > top) { top = y; first = r; }
        }
        if (first < 0) return room;
        // a neckline is often cut into pieces (a placket, a collar): every border piece nearer than the band to the
        // opening belongs to it, the hem far below does not
        var edge = new bool[count];
        var taken = new bool[rings.Count];
        taken[first] = true;
        foreach (int i in rings[first]) edge[i] = true;
        for (bool grew = true; grew;)
        {
            grew = false;
            for (int r = 0; r < rings.Count; r++)
            {
                if (taken[r] || !rings[r].Any(i => Enumerable.Range(0, count).Any(j => edge[j] && Vector3.Distance(rest[i], rest[j]) < band)))
                    continue;
                taken[r] = grew = true;
                foreach (int i in rings[r]) edge[i] = true;
            }
        }
        var (_, dist) = Along(count, edge);
        for (int i = 0; i < count; i++)
            if (dist[i] < band) room[i] = Fabric.Reach + (room[i] - Fabric.Reach) * (dist[i] / band);
        return room;
    }

    /// <summary>How far along the cloth from a border a particle is seamed (m).</summary>
    public const float SeamBandM = 0.015f;

    /// <summary>How much a seam strengthens the pull back to the drape: settle x SeamSettle^seam on its particles (1 =
    /// the cloth's own, 1000 = the edge held on its drape).</summary>
    public const float SeamSettle = 1000f;

    /// <summary>
    /// Per particle whether it lies within <see cref="SeamBandM"/> of a border (along the threads, a welded mesh with
    /// <see cref="ClothFabric.Seam"/> &gt; 0; every border ring, the hem and the cuffs too), and per bend its stiffness:
    /// <c>Bend + (1 - Bend) Seam</c> when both its particles are seamed, else the fabric's <c>Bend</c>. A seamed
    /// particle also settles with <see cref="SeamSettle"/>^seam times the fabric's pull (<see cref="Substep"/>).
    /// </summary>
    private (bool[] Seamed, float[] K) Seams(Dictionary<(int, int), (int Opp, int Uses)>? edges, int count)
    {
        var seamed = new bool[count];
        var k = new float[_ba.Length];
        Array.Fill(k, Fabric.Bend);
        if (Fabric.Seam <= 0 || edges is null) return (seamed, k);
        var border = new bool[count];
        foreach (var ring in BorderRings(edges)) foreach (int i in ring) border[i] = true;
        var (_, dist) = Along(count, border);
        for (int i = 0; i < count; i++) seamed[i] = dist[i] < SeamBandM;
        float stiff = Fabric.Bend + (1 - Fabric.Bend) * Fabric.Seam;
        for (int e = 0; e < _ba.Length; e++) if (seamed[_ba[e]] && seamed[_bb[e]]) k[e] = stiff;
        return (seamed, k);
    }

    /// <summary>Whether particle <paramref name="i"/> is seamed (<see cref="Seams"/>).</summary>
    public bool SeamedAt(int i) => _seamed[i];

    /// <summary>How far particle <paramref name="i"/> may move from its draped place (<see cref="Rooms"/>).</summary>
    public float RoomOf(int i) => _room[i];

    /// <summary>The closed borders of a welded mesh: the edges one face uses, joined into rings (in the order of their
    /// lowest particle).</summary>
    private static List<List<int>> BorderRings(Dictionary<(int, int), (int Opp, int Uses)> edges)
    {
        var next = new Dictionary<int, List<int>>();
        foreach (var (e, use) in edges)
        {
            if (use.Uses != 1) continue;
            (next.TryGetValue(e.Item1, out var l) ? l : next[e.Item1] = new List<int>()).Add(e.Item2);
            (next.TryGetValue(e.Item2, out var m) ? m : next[e.Item2] = new List<int>()).Add(e.Item1);
        }
        var rings = new List<List<int>>();
        var done = new HashSet<int>();
        foreach (int start in next.Keys.OrderBy(k => k))
        {
            if (!done.Add(start)) continue;
            var ring = new List<int>();
            var open = new Stack<int>();
            open.Push(start);
            while (open.Count > 0)
            {
                int at = open.Pop();
                ring.Add(at);
                foreach (int o in next[at]) if (done.Add(o)) open.Push(o);
            }
            rings.Add(ring);
        }
        return rings;
    }

    private static void Thread(Dictionary<(int, int), (int Opp, int Uses)> edges, HashSet<(int, int)> bends, int a, int b, int opp)
    {
        if (a == b) return;
        var key = a < b ? (a, b) : (b, a);
        if (!edges.TryGetValue(key, out var e)) { edges[key] = (opp, opp < 0 ? 0 : 1); return; }
        if (opp < 0) return;
        if (e.Opp >= 0 && e.Opp != opp) bends.Add(e.Opp < opp ? (e.Opp, opp) : (opp, e.Opp));
        edges[key] = (opp, e.Uses + 1);
    }

    /// <summary>
    /// The particles a piece hangs from. <paramref name="edges"/> null = a cell mesh (its borders are not readable).
    /// (1) what lies round the neck; (2) a closed, flat border ring that sits close (a cuff, a crew neck — never a hem of
    /// the trunk or of a leg, never a V or an open front); (3) when no shoulder, neck or arm carries the piece: its upper
    /// edge, per part (a waistband, a bandeau, a stocking).
    /// </summary>
    private static bool[] Holds(Vector3[] rest, ClothPart[] part, float[] gap,
                                Dictionary<(int, int), (int Opp, int Uses)>? edges, int count)
    {
        var held = new bool[count];
        bool carried = false;
        for (int i = 0; i < count; i++)
        {
            if (part[i] == ClothPart.Neck) held[i] = true;
            if (part[i] is ClothPart.Neck or ClothPart.LeftArm or ClothPart.RightArm) carried = true;
        }
        if (edges is not null)
        {
            foreach (var ring in BorderRings(edges))
            {
                if (ring.Count < 8) continue;
                bool arm = ring.All(i => part[i] is ClothPart.LeftArm) || ring.All(i => part[i] is ClothPart.RightArm);
                bool neck = ring.Any(i => part[i] == ClothPart.Neck);
                if (!arm && !neck) continue;
                if (ring.Average(i => gap[i]) > BandGapM || Flatness(ring.Select(i => rest[i]).ToList()) > BandFlatM) continue;
                foreach (int i in ring) held[i] = true;
            }
        }
        if (!carried)
            foreach (var group in Enumerable.Range(0, count).GroupBy(i => part[i]))
            {
                // legs hang from the trunk's band when there is one
                if (group.Key != ClothPart.Trunk && part.Contains(ClothPart.Trunk)) continue;
                var ids = group.ToList();
                var c = new Vector3(ids.Average(i => rest[i].X), 0, ids.Average(i => rest[i].Z));
                var top = new Dictionary<int, float>();
                int Slice(int i) => (int)MathF.Floor((MathF.Atan2(rest[i].Z - c.Z, rest[i].X - c.X) + MathF.PI) / (MathF.PI / 12));
                foreach (int i in ids) top[Slice(i)] = MathF.Max(top.GetValueOrDefault(Slice(i), float.NegativeInfinity), rest[i].Y);
                foreach (int i in ids) if (rest[i].Y > top[Slice(i)] - HoldBandM) held[i] = true;
            }
        return held;
    }

    /// <summary>The RMS distance of points from their best plane.</summary>
    private static float Flatness(List<Vector3> pts)
    {
        var c = Vector3.Zero;
        foreach (var q in pts) c += q;
        c /= pts.Count;
        // the plane normal by the ring's own area vector (points sorted round the centre would do no better)
        double xx = 0, xy = 0, xz = 0, yy = 0, yz = 0, zz = 0;
        foreach (var q in pts)
        {
            var d = q - c;
            xx += d.X * d.X; xy += d.X * d.Y; xz += d.X * d.Z; yy += d.Y * d.Y; yz += d.Y * d.Z; zz += d.Z * d.Z;
        }
        // smallest eigenvalue of the covariance (closed form, symmetric 3×3)
        double q0 = (xx + yy + zz) / 3, p1 = xy * xy + xz * xz + yz * yz;
        double p2 = (xx - q0) * (xx - q0) + (yy - q0) * (yy - q0) + (zz - q0) * (zz - q0) + 2 * p1;
        double s = Math.Sqrt(p2 / 6);
        if (s < 1e-12) return 0;
        double bx = (xx - q0) / s, by = (yy - q0) / s, bz = (zz - q0) / s, bxy = xy / s, bxz = xz / s, byz = yz / s;
        double r = (bx * (by * bz - byz * byz) - bxy * (bxy * bz - byz * bxz) + bxz * (bxy * byz - by * bxz)) / 2;
        double phi = Math.Acos(Math.Clamp(r, -1, 1)) / 3;
        double least = q0 + 2 * s * Math.Cos(phi + 2 * Math.PI / 3);
        return (float)Math.Sqrt(Math.Max(0, least) / pts.Count);
    }

    /// <summary>
    /// A drape is a closed shell — the cloth's outer and inner face, its thickness apart, joined round every opening.
    /// The two faces are one cloth: each vertex is joined with the vertex facing it across the thickness (opposite
    /// normal, on the normal's line, same body part), so the particle is the cloth's middle and both faces move with it.
    /// Returns vertex → particle.
    /// </summary>
    private static int[] Layers(Vector3[] rest, int[] faces, ClothPart[] part, int[] weld, int welded, out int count)
    {
        var pos = new Vector3[welded];
        var nrm = new Vector3[welded];
        var wpart = new ClothPart[welded];
        for (int v = 0; v < rest.Length; v++) { pos[weld[v]] = rest[v]; wpart[weld[v]] = part[v]; }
        for (int f = 0; f + 2 < faces.Length; f += 3)
        {
            int a = weld[faces[f]], b = weld[faces[f + 1]], c = weld[faces[f + 2]];
            var g = Vector3.Cross(pos[b] - pos[a], pos[c] - pos[a]);
            nrm[a] += g; nrm[b] += g; nrm[c] += g;
        }
        for (int i = 0; i < welded; i++) nrm[i] = ClothSkin.Unit(nrm[i]);
        var root = Enumerable.Range(0, welded).ToArray();
        int Find(int i) { while (root[i] != i) i = root[i] = root[root[i]]; return i; }
        var grid = new PointGrid(pos, LayerM);
        var found = new List<(float D, int I)>();
        for (int i = 0; i < welded; i++)
        {
            grid.Within(pos[i], LayerM, found, skip: i);
            found.Sort();
            foreach (var (d2, j) in found)
            {
                if (wpart[j] != wpart[i] || Vector3.Dot(nrm[i], nrm[j]) > -0.5f) continue;
                var d = pos[j] - pos[i];
                if (MathF.Abs(Vector3.Dot(d, nrm[i])) < 0.7f * MathF.Sqrt(d2)) continue;
                int ri = Find(i), rj = Find(j);
                if (ri != rj) root[Math.Max(ri, rj)] = Math.Min(ri, rj);
                break;                         // the nearest one facing it
            }
        }
        var id = new Dictionary<int, int>();
        var map = new int[rest.Length];
        for (int v = 0; v < rest.Length; v++)
        {
            int r = Find(weld[v]);
            if (!id.TryGetValue(r, out int k)) id[r] = k = id.Count;
            map[v] = k;
        }
        count = id.Count;
        return map;
    }

    private static int[] Weld(Vector3[] rest, out int count)
    {
        var ids = new Dictionary<(int, int, int), int>();
        var map = new int[rest.Length];
        for (int v = 0; v < rest.Length; v++)
        {
            var key = ((int)MathF.Round(rest[v].X * 20000), (int)MathF.Round(rest[v].Y * 20000), (int)MathF.Round(rest[v].Z * 20000));
            if (!ids.TryGetValue(key, out int id)) ids[key] = id = ids.Count;
            map[v] = id;
        }
        count = ids.Count;
        return map;
    }

    /// <summary>The next <see cref="Step"/> starts from the drape (a teleport, a new pose without a way to it).</summary>
    public void Reset() => _placed = false;

    /// <summary>
    /// One frame: <paramref name="mats"/> pose the garment's bind points (world axes, relative to this frame's origin);
    /// <paramref name="shift"/> = how far that origin moved since the last frame, <paramref name="turn"/> = how far the
    /// figure turned about it (radians, + = counter-clockwise from above). The body is posed by the caller first.
    /// </summary>
    public void Step(ReadOnlySpan<float> mats, Vector3 shift, float turn, float dt)
    {
        Mesh.Pose(mats);
        int n = Particles;
        for (int i = 0; i < n; i++) _targetBefore[i] = Target[i] - shift;
        for (int i = 0; i < n; i++)
        {
            var sum = Vector3.Zero;
            for (int k = _memberAt[i]; k < _memberAt[i + 1]; k++) sum += Mesh.Point[_member[k]];
            Target[i] = sum / (_memberAt[i + 1] - _memberAt[i]);
            int o = _member[_memberAt[i]] * 12;
            var up = ClothSkin.Unit(new Vector3(Mesh.Blend[o + 1], Mesh.Blend[o + 5], Mesh.Blend[o + 9]));
            _gravity[i] = (up - Vector3.UnitY) * Gravity;
        }
        // The drape AS POSED is the shape the cloth belongs to. Skinning stretches and squeezes it a little in every pose;
        // lengths kept from the bind drape would fight that and push the cloth off the body, so the threads and bends
        // take this frame's lengths, and a tether always reaches the particle's own drape place.
        for (int e = 0; e < _ea.Length; e++) _el[e] = Vector3.Distance(Target[_ea[e]], Target[_eb[e]]);
        for (int e = 0; e < _ba.Length; e++) _bl[e] = Vector3.Distance(Target[_ba[e]], Target[_bb[e]]);
        for (int i = 0; i < n; i++)
            if (_anchor[i] >= 0) _reach[i] = MathF.Max(_reach0[i], Vector3.Distance(Target[i], Target[_anchor[i]]));
        if (!_placed)
        {
            Array.Copy(Target, Position, n);
            Array.Copy(Target, _targetBefore, n);
            Array.Clear(Velocity);
            _placed = true;
            for (int i = 0; i < n; i++) Follow(i, 40);
            Render();
            return;
        }
        var carry = Quaternion.CreateFromAxisAngle(Vector3.UnitY, turn * TurnCarry);
        for (int i = 0; i < n; i++)
        {
            Position[i] = Vector3.Transform(Position[i] - shift, carry);
            Velocity[i] = Vector3.Transform(Velocity[i], carry);
        }
        dt = Math.Clamp(dt, 1f / 240f, 1f / 20f);
        int steps = Math.Clamp((int)MathF.Round(dt * 60 * Substeps), 2, MaxSubsteps);
        float h = dt / steps;
        for (int s = 1; s <= steps; s++) Substep(h, (float)s / steps, 1f / steps);
        for (int i = 0; i < n; i++)
        {
            var off = Position[i] - Target[i];
            if (!(off.LengthSquared() < LostM * LostM)) { Position[i] = Target[i]; Velocity[i] = Vector3.Zero; }
            Follow(i, 4);
        }
        Render();
    }

    /// <summary>Walk to the nearest skin point over the graph.</summary>
    private void Follow(int i, int hops)
    {
        var pts = _body.Skin.Point;
        var near = _body.Near;
        int deg = _body.Degree, at = _at[i];
        float best = Vector3.DistanceSquared(pts[at], Position[i]);
        for (int h = 0; h < hops; h++)
        {
            int from = at;
            for (int k = from * deg, e = k + deg; k < e; k++)
            {
                float d = Vector3.DistanceSquared(pts[near[k]], Position[i]);
                if (d < best) { best = d; at = near[k]; }
            }
            if (at == from) break;
        }
        _at[i] = at;
    }

    private void Substep(float h, float t, float share)
    {
        int n = Particles;
        var x = Position;
        float keep = MathF.Exp(-Fabric.Drag * h);
        // the pull back is a damped spring, taken implicitly (stable for any strength)
        for (int i = 0; i < n; i++)
        {
            float k = _settle[i], soft = 1f / (1f + h * h * k);
            _previous[i] = x[i];
            var goal = Vector3.Lerp(_targetBefore[i], Target[i], t);
            if (_w[i] == 0) { x[i] = goal; continue; }
            var v = Velocity[i] * keep;
            v += _gravity[i] * h;
            x[i] = (x[i] + v * h + goal * (h * h * k)) * soft;
        }
        Threads(_ea, _eb, _el, 0);
        // a bend as the distance across an edge
        Bends();
        Threads(_ea, _eb, _el, 0);
        Tether();
        Leash(t);
        Contacts(t, share);
        float inv = 1f / h;
        for (int i = 0; i < n; i++) Velocity[i] = (x[i] - _previous[i]) * inv;
    }

    private void Threads(int[] a, int[] b, float[] len, float soft)
    {
        var x = Position;
        for (int e = 0; e < a.Length; e++)
        {
            int i = a[e], j = b[e];
            float w = _w[i] + _w[j];
            if (w == 0) continue;
            var d = x[j] - x[i];
            float l = d.Length();
            if (l < 1e-9f) continue;
            float c = l - len[e];
            if (c < 0) c *= Compress;
            var m = d * (c / (l * (w + soft)));
            x[i] += m * _w[i];
            x[j] -= m * _w[j];
        }
    }

    private void Tether()
    {
        var x = Position;
        for (int i = 0; i < x.Length; i++)
        {
            int a = _anchor[i];
            if (a < 0) continue;
            var d = x[i] - x[a];
            float l = d.Length();
            if (l > _reach[i]) x[i] = x[a] + d * (_reach[i] / l);
        }
    }

    /// <summary>No free particle further than its room (<see cref="Rooms"/>) from its draped place at this substep.</summary>
    private void Leash(float t)
    {
        var x = Position;
        for (int i = 0; i < x.Length; i++)
        {
            if (_w[i] == 0) continue;
            float r = _room[i];
            var goal = Vector3.Lerp(_targetBefore[i], Target[i], t);
            var d = x[i] - goal;
            float l = d.Length();
            if (l > r) x[i] = goal + d * (r / l);
        }
    }

    private void Bends()
    {
        var x = Position;
        for (int e = 0; e < _ba.Length; e++)
        {
            float k = _bk[e];
            int i = _ba[e], j = _bb[e];
            float w = _w[i] + _w[j];
            if (w == 0) continue;
            var d = x[j] - x[i];
            float l = d.Length();
            if (l < 1e-9f) continue;
            var m = d * (k * (l - _bl[e]) / (l * w));
            x[i] += m * _w[i];
            x[j] -= m * _w[j];
        }
    }

    private void Contacts(float t, float share)
    {
        var x = Position;
        var now = _body.Skin.Point;
        var before = _body.Before;
        var normal = _body.Skin.Normal;
        for (int i = 0; i < x.Length; i++)
        {
            if (_w[i] == 0) continue;
            int b = _at[i];
            var n = normal[b];
            var p = Vector3.Lerp(before[b], now[b], t);
            float d = Vector3.Dot(x[i] - p, n);
            float push = 0;
            if (d < _gap[i]) push = _gap[i] - d;
            else if (d > _lid[i]) push = _lid[i] - d;
            else continue;
            x[i] += n * push;
            // friction against the moving skin (Coulomb, position level)
            var slip = x[i] - _previous[i] - (now[b] - before[b]) * share;
            slip -= n * Vector3.Dot(slip, n);
            float s = slip.Length();
            if (s < 1e-9f) continue;
            float hold = Fabric.Friction * MathF.Abs(push);
            x[i] -= slip * (hold >= s ? 1 : hold / s);
        }
    }

    /// <summary>The garment's vertices and normals where the cloth is (<see cref="OutPoint"/> / <see cref="OutNormal"/>).</summary>
    private void Render()
    {
        int n = Mesh.Count;
        for (int v = 0; v < n; v++)
        {
            var off = Vector3.Zero;
            for (int k = v * _links, e = k + _links; k < e; k++)
                off += (Position[_link[k]] - Target[_link[k]]) * _linkW[k];
            _now[v] = OutPoint[v] = Mesh.Point[v] + off;
        }
        // The stored normals carry detail the faces do not (a baked weave, a smoothed shell): they are kept and turned by
        // what the faces turned.
        FaceNormals(Mesh.Point, _shapeN);
        FaceNormals(_now, _nowN);
        for (int v = 0; v < n; v++)
        {
            Vector3 a = _shapeN[_weld[v]], b = _nowN[_weld[v]], m = Mesh.Normal[v];
            float c = Vector3.Dot(a, b);
            if (c < -0.99f) { OutNormal[v] = -m; continue; }
            var axis = Vector3.Cross(a, b);
            // Rodrigues with sin = |axis|, 1/(1+cos)
            OutNormal[v] = ClothSkin.Unit(m * c + Vector3.Cross(axis, m) + axis * (Vector3.Dot(axis, m) / (1 + c)));
        }
    }

    private void FaceNormals(Vector3[] pts, Vector3[] into)
    {
        Array.Clear(into);
        for (int f = 0; f + 2 < _faces.Length; f += 3)
        {
            int a = _faces[f], b = _faces[f + 1], c = _faces[f + 2];
            var g = Vector3.Cross(pts[b] - pts[a], pts[c] - pts[a]);
            into[_weld[a]] += g; into[_weld[b]] += g; into[_weld[c]] += g;
        }
        for (int i = 0; i < into.Length; i++) into[i] = ClothSkin.Unit(into[i]);
    }

    /// <summary>
    /// The vertices back in BIND space: skinning them on the GPU with the same matrices lands exactly on
    /// <see cref="OutPoint"/> — the mesh keeps its skin, its materials and every pass that shares them.
    /// </summary>
    public void ToBind(float[] pos, float[] nrm)
    {
        var m = Mesh.Blend;
        for (int v = 0; v < Mesh.Count; v++)
        {
            var (p, q) = Unskin(m.AsSpan(v * 12, 12), OutPoint[v], OutNormal[v]);
            pos[v * 3] = p.X; pos[v * 3 + 1] = p.Y; pos[v * 3 + 2] = p.Z;
            nrm[v * 3] = q.X; nrm[v * 3 + 1] = q.Y; nrm[v * 3 + 2] = q.Z;
        }
    }

    /// <summary>A point and a normal through the inverse of one 3×4 skin matrix (row major); the normal comes back unit.</summary>
    public static (Vector3 Pos, Vector3 Nrm) Unskin(ReadOnlySpan<float> m, Vector3 point, Vector3 normal)
    {
        float a = m[0], b = m[1], c = m[2], d = m[4], e = m[5], f = m[6], g = m[8], h = m[9], i = m[10];
        float A = e * i - f * h, B = f * g - d * i, C = d * h - e * g;
        float det = a * A + b * B + c * C;
        float s = MathF.Abs(det) > 1e-20f ? 1 / det : 0;
        float x = point.X - m[3], y = point.Y - m[7], z = point.Z - m[11];
        float r00 = A * s, r01 = (c * h - b * i) * s, r02 = (b * f - c * e) * s;
        float r10 = B * s, r11 = (a * i - c * g) * s, r12 = (c * d - a * f) * s;
        float r20 = C * s, r21 = (b * g - a * h) * s, r22 = (a * e - b * d) * s;
        var pos = new Vector3(r00 * x + r01 * y + r02 * z, r10 * x + r11 * y + r12 * z, r20 * x + r21 * y + r22 * z);
        x = normal.X; y = normal.Y; z = normal.Z;
        var nrm = ClothSkin.Unit(new Vector3(r00 * x + r01 * y + r02 * z, r10 * x + r11 * y + r12 * z, r20 * x + r21 * y + r22 * z));
        return (pos, nrm);
    }
}
