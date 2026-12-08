using System;
using System.Collections.Generic;
using AnimaNative.Overview;

namespace AnimaNative.Figures;

/// <summary>One segment of what occupies a channel (channelOpening.ts <c>OpeningSegment</c>): the axis a → b and its
/// radius r, world metres.</summary>
public readonly record struct OpeningSegment(V3 A, V3 B, double R);

/// <summary>channelOpening.ts <c>OpeningOptions</c> (null = the module's constant).</summary>
public readonly record struct OpeningOptions(double? Margin = null, double? Falloff = null, double? Band = null);

/// <summary>
/// One body mesh surface an opening may displace (channelOpening.ts <c>OpeningMeshGeometry</c> + what the binding
/// reads of a <c>SkinnedMesh</c>): the template's bind-space positions and normals, its triangles, its skin
/// (<see cref="Slots"/> influences per vertex — three has four, a Godot surface four or eight), and per frame the
/// matrices of its binds. <see cref="Pos"/> / <see cref="Nrm"/> are the ONE clone every opening binding of the figure
/// displaces (null until the first apply); <see cref="Open"/> = the clone is what the mesh shows.
/// </summary>
public sealed class OpeningMesh
{
    public required float[] RestPos;
    public float[]? RestNrm;
    /// <summary>Vertex indices, three per triangle.</summary>
    public required int[] Triangles;
    public required int Slots;
    public required int[] SkinIndex;
    public required float[] SkinWeight;
    /// <summary>Per bind, this frame: bind position → world (three: meshWorld · bindMatrix⁻¹ · boneWorld · boneInverse
    /// · bindMatrix), and the bone's world matrix (what <see cref="ChannelOpeningBinding.Changed"/> compares).</summary>
    public Affine[] BindToWorld = Array.Empty<Affine>();
    public Affine[] BoneWorld = Array.Empty<Affine>();
    public float[]? Pos, Nrm;
    internal readonly HashSet<object> Active = new();
    internal int Refs;
    public bool Open => Active.Count > 0;
    public int VertexCount => RestPos.Length / 3;
    /// <summary>Counts the writes into <see cref="Pos"/> / <see cref="Nrm"/> and the changes of <see cref="Open"/>:
    /// the owner uploads when it moved.</summary>
    public int Version { get; internal set; }
    /// <summary>The vertex index range written since the owner last called <see cref="ClearDirty"/> (empty: lo &gt; hi).</summary>
    public int DirtyLo { get; private set; } = int.MaxValue;
    public int DirtyHi { get; private set; } = -1;
    internal void Dirty(int lo, int hi) { if (lo < DirtyLo) DirtyLo = lo; if (hi > DirtyHi) DirtyHi = hi; Version++; }
    public void ClearDirty() { DirtyLo = int.MaxValue; DirtyHi = -1; }
}

/// <summary>
/// THE OPENING of a declared channel (Ruling A102) — packages/scene-render/src/channelOpening.ts: while an attached
/// part of another figure occupies a channel, the receiving body's surface around it opens to the occupant's radius
/// as a stretched, rounded lip. The radial map f(d) = d + T·(1 − d/b)², the axial weight, the candidates, and the
/// binding that applies them to skinned vertices on the CPU (the three binding, on plain arrays). Godot-free.
/// Vectors: shared/test-vectors/channel_rules.json.
/// </summary>
public static class ChannelOpening
{
    /// <summary><c>OPENING_MARGIN_M</c>: the skin margin between the occupant's surface and the opened wall.</summary>
    public const double MarginM = 0.002;
    /// <summary><c>OPENING_FALLOFF_M</c>: the band before the opening and past the bottom over which it fades.</summary>
    public const double FalloffM = 0.02;
    /// <summary><c>OPENING_BAND_M</c> / <c>OPENING_BAND_K</c>: B = max(band, K · max(r, R)).</summary>
    public const double BandM = 0.015;
    public const double BandK = 1.5;
    /// <summary><c>OPENING_SLACK_M</c>: how far across the axis beyond R + f a vertex may be and still be a candidate.</summary>
    public const double SlackM = 0.08;
    /// <summary><c>OPENING_POSE_SLACK_M</c>: the pose drift allowed in the per-frame narrowing.</summary>
    public const double PoseSlackM = 0.01;
    /// <summary><c>OPENING_SKIP_M</c> / <c>OPENING_SKIP_DEG</c>: an opening is recomputed only when its inputs moved more.</summary>
    public const double SkipM = 0.001;
    public const double SkipDeg = 0.5;
    /// <summary><c>OPENING_EPS_M</c>: a push at or below this does not move the point.</summary>
    public const double EpsM = 1e-6;
    /// <summary>frameLoop.ts <c>OPENING_BUDGET</c>: opening recomputes (or first binds) per frame across all figures.</summary>
    public const int Budget = 1;

    /// <summary><c>openingBand</c>.</summary>
    public static double Band(double r, double? band = null, double channelR = 0) => Math.Max(band ?? BandM, BandK * Math.Max(r, channelR));

    /// <summary><c>openedDistance</c> f(d): where a vertex at distance d from the occupant's axis ends.</summary>
    public static double OpenedDistance(double d, double r, OpeningOptions options = default, double channelR = 0)
    {
        double t = r + (options.Margin ?? MarginM);
        double b = t + Band(r, options.Band, channelR);
        if (d >= b) return d;
        double x = 1 - Math.Max(0, d) / b;
        return d + t * x * x;
    }

    /// <summary><c>openingWeight</c> z: 1 for −F ≤ s ≤ D, 1 − smoothstep(e / f) before or past, 0 from e ≥ f.</summary>
    public static double Weight(double s, ChannelNow ch, double falloff = FalloffM)
    {
        double e = s > ch.Depth ? s - ch.Depth : s < -ch.Funnel ? -ch.Funnel - s : 0;
        if (e <= 0) return 1;
        if (!(falloff > 0) || e >= falloff) return 0;
        double t = e / falloff;
        return 1 - t * t * (3 - 2 * t);
    }

    /// <summary><c>openingCandidates</c>: the indices of the flat points with −F − f ≤ s ≤ D + f and ρ ≤ R + f + slack.</summary>
    public static List<int> Candidates(IReadOnlyList<float> positions, ChannelNow ch, double falloff = FalloffM, double slack = SlackM)
    {
        var list = new List<int>();
        for (int i = 0, n = positions.Count / 3; i < n; i++)
        {
            var (s, rho) = Channels.Coords(new V3(positions[3 * i], positions[3 * i + 1], positions[3 * i + 2]), ch);
            if (s >= -ch.Funnel - falloff && s <= ch.Depth + falloff && rho <= ch.R + falloff + slack) list.Add(i);
        }
        return list;
    }

    private static double Hyp(double x, double y, double z) => Math.Sqrt(x * x + y * y + z * z);

    /// <summary>
    /// <c>openingDisplacement</c> / <c>displaceInto</c>: the displacement of one world point, its length returned (0 =
    /// it stays). The nearest segment is the nearest by its SURFACE (d − r); on the occupant's axis the point leaves
    /// radially from the channel axis, else along a fixed perpendicular of u.
    /// </summary>
    public static double Displace(V3 p, ChannelNow ch, IReadOnlyList<OpeningSegment> segments, OpeningOptions options, out V3 push)
    {
        push = V3.Zero;
        if (segments.Count == 0) return 0;
        double rx = p.X - ch.O.X, ry = p.Y - ch.O.Y, rz = p.Z - ch.O.Z;
        double s = rx * ch.U.X + ry * ch.U.Y + rz * ch.U.Z;
        double z = Weight(s, ch, options.Falloff ?? FalloffM);
        if (!(z > 0)) return 0;
        double best = double.PositiveInfinity, qx = 0, qy = 0, qz = 0, r = 0;
        for (int i = 0; i < segments.Count; i++)
        {
            var seg = segments[i];
            double abx = seg.B.X - seg.A.X, aby = seg.B.Y - seg.A.Y, abz = seg.B.Z - seg.A.Z;
            double l2 = abx * abx + aby * aby + abz * abz;
            double t = l2 > 0 ? ((p.X - seg.A.X) * abx + (p.Y - seg.A.Y) * aby + (p.Z - seg.A.Z) * abz) / l2 : 0;
            t = t < 0 ? 0 : t > 1 ? 1 : t;
            double cx = seg.A.X + abx * t, cy = seg.A.Y + aby * t, cz = seg.A.Z + abz * t;
            double dd = Hyp(p.X - cx, p.Y - cy, p.Z - cz);
            if (dd - seg.R < best) { best = dd - seg.R; qx = cx; qy = cy; qz = cz; r = seg.R; }
        }
        double dx = p.X - qx, dy = p.Y - qy, dz = p.Z - qz;
        double d = Hyp(dx, dy, dz);
        double len = z * (OpenedDistance(d, r, options, ch.R) - d);
        if (!(len > EpsM)) return 0;
        if (d > 1e-9) { push = new V3(dx / d * len, dy / d * len, dz / d * len); return len; }
        // On the occupant's axis: radially away from the channel axis, else a fixed perpendicular of u.
        double ex = rx - ch.U.X * s, ey = ry - ch.U.Y * s, ez = rz - ch.U.Z * s;
        double n = Hyp(ex, ey, ez);
        if (n > 1e-9) { push = new V3(ex / n * len, ey / n * len, ez / n * len); return len; }
        var reference = Math.Abs(ch.U.X) < 0.9 ? new V3(1, 0, 0) : new V3(0, 1, 0);
        var c = new V3(ch.U.Y * reference.Z - ch.U.Z * reference.Y, ch.U.Z * reference.X - ch.U.X * reference.Z, ch.U.X * reference.Y - ch.U.Y * reference.X);
        double cn = Hyp(c.X, c.Y, c.Z);
        push = new V3(c.X / cn * len, c.Y / cn * len, c.Z / cn * len);
        return len;
    }

    /// <summary><c>channelOpening</c>: the displacements of the candidates of flat world positions into
    /// <paramref name="into"/> (3 per candidate; 0 for a point that stays), the largest length and how many moved.</summary>
    public static (double MaxPush, int Moved) Apply(IReadOnlyList<float> positions, IReadOnlyList<int> candidates, ChannelNow ch,
        IReadOnlyList<OpeningSegment> segments, double[] into, OpeningOptions options = default)
    {
        double maxPush = 0;
        int moved = 0;
        for (int k = 0; k < candidates.Count; k++)
        {
            int i = candidates[k];
            double len = Displace(new V3(positions[3 * i], positions[3 * i + 1], positions[3 * i + 2]), ch, segments, options, out var d);
            into[3 * k] = d.X; into[3 * k + 1] = d.Y; into[3 * k + 2] = d.Z;
            if (len > 0) { moved++; maxPush = Math.Max(maxPush, Hyp(d.X, d.Y, d.Z)); }
        }
        return (maxPush, moved);
    }

    /// <summary><c>openingReach</c>: the per-frame narrowing — a candidate at bind-time (s, ρ) may move only within the
    /// segments' axial extent ± (largest b + pose slack) and ρ ≤ their largest ρ + largest b + pose slack.</summary>
    public static (double SMin, double SMax, double RhoMax) Reach(IReadOnlyList<OpeningSegment> segments, ChannelNow ch, OpeningOptions options = default,
        double poseSlack = PoseSlackM)
    {
        double sMin = double.PositiveInfinity, sMax = double.NegativeInfinity, rhoSeg = 0, reach = 0;
        for (int i = 0; i < segments.Count; i++)
        {
            var seg = segments[i];
            var (sa, ra) = Channels.Coords(seg.A, ch);
            var (sb, rb) = Channels.Coords(seg.B, ch);
            sMin = Math.Min(sMin, Math.Min(sa, sb)); sMax = Math.Max(sMax, Math.Max(sa, sb)); rhoSeg = Math.Max(rhoSeg, Math.Max(ra, rb));
            reach = Math.Max(reach, seg.R + (options.Margin ?? MarginM) + Band(seg.R, options.Band, ch.R));
        }
        return (sMin - reach - poseSlack, sMax + reach + poseSlack, rhoSeg + reach + poseSlack);
    }
}

/// <summary>
/// channelOpening.ts <c>bindChannelOpening</c> on plain arrays: per body mesh the candidates of one channel in the pose
/// they were bound in. <see cref="Apply"/> displaces the SKINNED world positions and writes them back into the
/// bind-space clone through the inverse of each vertex's blended skin matrix, so the GPU skinning lands them exactly;
/// the normals of what a moved candidate's triangles touch are recomputed (bind space, accumulated per rest-position
/// group so a seam stays one surface). Every mesh has ONE clone shared by all bindings of the figure.
/// The caller fills each mesh's <see cref="OpeningMesh.BindToWorld"/> / <see cref="OpeningMesh.BoneWorld"/> before
/// <see cref="Bind"/>, <see cref="Changed"/> and <see cref="Apply"/>.
/// </summary>
public sealed class ChannelOpeningBinding
{
    private sealed class Entry
    {
        public required OpeningMesh Mesh;
        public required int[] Idx;
        public int Lo, Hi;
        public required float[] SBind, RhoBind, Rest;
        public float[]? RestNormal;
        public required int[] Tris, Slot, Group;
        public int Groups;
        public required byte[] Moved;
        public required int[] UsedBones;
        public required double[] AccN;
        public required byte[] Touched;
        public Affine[]? LastBones;
    }

    private readonly List<Entry> _entries = new();
    private readonly object _token = new();
    private readonly OpeningOptions _options;
    private bool _active, _disposed;
    private double[]? _lastSegs;
    private int _lastCount = -1;
    private V3 _lastO, _lastU;
    private readonly double[] _m = new double[12];

    /// <summary>The channel id the candidates were taken for.</summary>
    public string Channel { get; }
    /// <summary>How many vertices the binding may visit per frame.</summary>
    public int Candidates { get; }

    private ChannelOpeningBinding(string channel, OpeningOptions options, List<Entry> entries)
    {
        Channel = channel;
        _options = options;
        _entries = entries;
        int n = 0;
        foreach (var e in entries) n += e.Idx.Length;
        Candidates = n;
    }

    /// <summary>The blended skin matrix of vertex <paramref name="v"/> (column-major 3 × 4: x, y, z columns, origin).</summary>
    private static void Blend(OpeningMesh mesh, int v, double[] m)
    {
        Array.Clear(m);
        for (int j = 0; j < mesh.Slots; j++)
        {
            double w = mesh.SkinWeight[mesh.Slots * v + j];
            if (!(w > 0)) continue;
            int b = mesh.SkinIndex[mesh.Slots * v + j];
            if ((uint)b >= (uint)mesh.BindToWorld.Length) continue;
            var a = mesh.BindToWorld[b];
            m[0] += a.Xx * w; m[1] += a.Xy * w; m[2] += a.Xz * w;
            m[3] += a.Yx * w; m[4] += a.Yy * w; m[5] += a.Yz * w;
            m[6] += a.Zx * w; m[7] += a.Zy * w; m[8] += a.Zz * w;
            m[9] += a.Ox * w; m[10] += a.Oy * w; m[11] += a.Oz * w;
        }
    }

    /// <summary>
    /// <c>bindChannelOpening</c>: the candidates of <paramref name="ch"/> per mesh in the CURRENT pose of the template
    /// geometry. Null when no vertex is a candidate. <paramref name="meshes"/>: the figure's BODY meshes (never a
    /// garment's), the same objects for every channel of the figure.
    /// </summary>
    public static ChannelOpeningBinding? Bind(IReadOnlyList<OpeningMesh> meshes, ChannelNow ch, OpeningOptions options = default, double slack = ChannelOpening.SlackM)
    {
        double falloff = options.Falloff ?? ChannelOpening.FalloffM;
        var entries = new List<Entry>();
        var m = new double[12];
        foreach (var mesh in meshes)
        {
            int count = mesh.VertexCount;
            var world = new float[count * 3];
            for (int i = 0; i < count; i++)
            {
                Blend(mesh, i, m);
                double x = mesh.RestPos[3 * i], y = mesh.RestPos[3 * i + 1], z = mesh.RestPos[3 * i + 2];
                world[3 * i] = (float)(m[0] * x + m[3] * y + m[6] * z + m[9]);
                world[3 * i + 1] = (float)(m[1] * x + m[4] * y + m[7] * z + m[10]);
                world[3 * i + 2] = (float)(m[2] * x + m[5] * y + m[8] * z + m[11]);
            }
            var idx = ChannelOpening.Candidates(world, ch, falloff, slack);
            if (idx.Count == 0) continue;
            mesh.Refs++;
            var slot = new int[count];
            Array.Fill(slot, -1);
            for (int k = 0; k < idx.Count; k++) slot[idx[k]] = k;
            var sBind = new float[idx.Count];
            var rhoBind = new float[idx.Count];
            for (int k = 0; k < idx.Count; k++)
            {
                int i = idx[k];
                var (s, rho) = Channels.Coords(new V3(world[3 * i], world[3 * i + 1], world[3 * i + 2]), ch);
                sBind[k] = (float)s; rhoBind[k] = (float)rho;
            }
            var tri = new List<int>();
            for (int f = 0; f + 2 < mesh.Triangles.Length; f += 3)
            {
                int a = mesh.Triangles[f], b = mesh.Triangles[f + 1], c = mesh.Triangles[f + 2];
                if (slot[a] >= 0 || slot[b] >= 0 || slot[c] >= 0) { tri.Add(a); tri.Add(b); tri.Add(c); }
            }
            // Candidates sharing one rest position (a seam's split vertices) share a group: the TypeScript keys them by
            // toFixed(6) of the three coordinates, which keeps the sign of a value that rounds to zero.
            var groupOf = new Dictionary<(long, long, long, int), int>();
            var group = new int[idx.Count];
            var rest = new float[idx.Count * 3];
            var restNormal = mesh.RestNrm is null ? null : new float[idx.Count * 3];
            var used = new SortedSet<int>();
            var usedOrder = new List<int>();
            for (int k = 0; k < idx.Count; k++)
            {
                int i = idx[k];
                float x = mesh.RestPos[3 * i], y = mesh.RestPos[3 * i + 1], z = mesh.RestPos[3 * i + 2];
                long kx = Fixed6(x), ky = Fixed6(y), kz = Fixed6(z);
                int signs = (kx == 0 && x < 0 ? 1 : 0) | (ky == 0 && y < 0 ? 2 : 0) | (kz == 0 && z < 0 ? 4 : 0);
                if (!groupOf.TryGetValue((kx, ky, kz, signs), out int g)) groupOf[(kx, ky, kz, signs)] = g = groupOf.Count;
                group[k] = g;
                rest[3 * k] = x; rest[3 * k + 1] = y; rest[3 * k + 2] = z;
                if (restNormal is not null)
                {
                    restNormal[3 * k] = mesh.RestNrm![3 * i]; restNormal[3 * k + 1] = mesh.RestNrm[3 * i + 1]; restNormal[3 * k + 2] = mesh.RestNrm[3 * i + 2];
                }
                for (int j = 0; j < mesh.Slots; j++)
                    if (mesh.SkinWeight[mesh.Slots * i + j] > 0 && used.Add(mesh.SkinIndex[mesh.Slots * i + j])) usedOrder.Add(mesh.SkinIndex[mesh.Slots * i + j]);
            }
            entries.Add(new Entry
            {
                Mesh = mesh, Idx = idx.ToArray(), Lo = idx[0], Hi = idx[idx.Count - 1], SBind = sBind, RhoBind = rhoBind, Rest = rest, RestNormal = restNormal, Tris = tri.ToArray(), Slot = slot,
                Group = group, Groups = groupOf.Count, Moved = new byte[idx.Count], UsedBones = usedOrder.ToArray(),
                AccN = new double[groupOf.Count * 3], Touched = new byte[groupOf.Count],
            });
        }
        return entries.Count == 0 ? null : new ChannelOpeningBinding(ch.Id, options, entries);
    }

    /// <summary>The integer a coordinate's <c>toFixed(6)</c> shows.</summary>
    private static long Fixed6(float v) => (long)Math.Round((double)v * 1e6, MidpointRounding.AwayFromZero);

    private void PutBack()
    {
        foreach (var e in _entries)
        {
            var sh = e.Mesh;
            if (sh.Pos is null || !sh.Active.Contains(_token)) continue;
            for (int k = 0; k < e.Idx.Length; k++)
            {
                int i = e.Idx[k];
                sh.Pos[3 * i] = e.Rest[3 * k]; sh.Pos[3 * i + 1] = e.Rest[3 * k + 1]; sh.Pos[3 * i + 2] = e.Rest[3 * k + 2];
                if (sh.Nrm is not null && e.RestNormal is not null)
                {
                    sh.Nrm[3 * i] = e.RestNormal[3 * k]; sh.Nrm[3 * i + 1] = e.RestNormal[3 * k + 1]; sh.Nrm[3 * i + 2] = e.RestNormal[3 * k + 2];
                }
            }
            // Another channel still open on this mesh keeps the clone (with its opening) on it.
            sh.Active.Remove(_token);
            sh.Dirty(e.Lo, e.Hi);
        }
        _active = false;
    }

    /// <summary>The normals of the candidates a moved candidate's triangle touches, from their triangles (area-weighted
    /// face normals, bind space, accumulated per group). Every other vertex keeps its own normal.</summary>
    private static void Renormal(Entry e, float[] pos, float[] nrm)
    {
        Array.Clear(e.AccN);
        Array.Clear(e.Touched);
        var tris = e.Tris; var slot = e.Slot; var mv = e.Moved; var grp = e.Group; var acc = e.AccN;
        for (int t = 0; t < tris.Length; t += 3)
        {
            int a = tris[t], b = tris[t + 1], c = tris[t + 2];
            int ka = slot[a], kb = slot[b], kc = slot[c];
            bool hot = (ka >= 0 && mv[ka] == 1) || (kb >= 0 && mv[kb] == 1) || (kc >= 0 && mv[kc] == 1);
            if (!hot && !(ka >= 0 && mv[ka] == 2) && !(kb >= 0 && mv[kb] == 2) && !(kc >= 0 && mv[kc] == 2)) continue;
            double ax = pos[3 * a], ay = pos[3 * a + 1], az = pos[3 * a + 2];
            double ux = pos[3 * b] - ax, uy = pos[3 * b + 1] - ay, uz = pos[3 * b + 2] - az;
            double vx = pos[3 * c] - ax, vy = pos[3 * c + 1] - ay, vz = pos[3 * c + 2] - az;
            double nx = uy * vz - uz * vy, ny = uz * vx - ux * vz, nz = ux * vy - uy * vx;
            if (ka >= 0) { int g = grp[ka]; acc[3 * g] += nx; acc[3 * g + 1] += ny; acc[3 * g + 2] += nz; if (hot) e.Touched[g] = 1; }
            if (kb >= 0) { int g = grp[kb]; acc[3 * g] += nx; acc[3 * g + 1] += ny; acc[3 * g + 2] += nz; if (hot) e.Touched[g] = 1; }
            if (kc >= 0) { int g = grp[kc]; acc[3 * g] += nx; acc[3 * g + 1] += ny; acc[3 * g + 2] += nz; if (hot) e.Touched[g] = 1; }
        }
        for (int k = 0; k < e.Idx.Length; k++)
        {
            int g = grp[k];
            if (e.Touched[g] == 0) continue;
            double n = Math.Sqrt(acc[3 * g] * acc[3 * g] + acc[3 * g + 1] * acc[3 * g + 1] + acc[3 * g + 2] * acc[3 * g + 2]);
            if (!(n > 0)) continue;
            int i = e.Idx[k];
            nrm[3 * i] = (float)(acc[3 * g] / n); nrm[3 * i + 1] = (float)(acc[3 * g + 1] / n); nrm[3 * i + 2] = (float)(acc[3 * g + 2] / n);
        }
    }

    /// <summary>
    /// <c>apply</c>: open the surface for this frame's channel and segments (world) — every candidate first back to
    /// its rest, then displaced and its normal recomputed; no segments = <see cref="Restore"/>. Call after the pose is
    /// final. <c>Visited</c>: the candidates the per-frame narrowing kept.
    /// </summary>
    public (double MaxPush, int Moved, int Visited) Apply(ChannelNow now, IReadOnlyList<OpeningSegment> segments, OpeningOptions? options = null)
    {
        var opts = options ?? _options;
        if (segments.Count == 0) { if (_active) PutBack(); return (0, 0, 0); }
        var reach = ChannelOpening.Reach(segments, now, opts);
        double maxPush = 0;
        int moved = 0, visited = 0;
        var m = _m;
        foreach (var e in _entries)
        {
            var sh = e.Mesh;
            sh.Pos ??= (float[])sh.RestPos.Clone();
            if (sh.RestNrm is not null) sh.Nrm ??= (float[])sh.RestNrm.Clone();
            sh.Active.Add(_token);
            var pos = sh.Pos;
            var nrm = sh.Nrm;
            bool any = false, back = false;
            for (int k = 0; k < e.Idx.Length; k++)
            {
                int i = e.Idx[k];
                float rx = e.Rest[3 * k], ry = e.Rest[3 * k + 1], rz = e.Rest[3 * k + 2];
                // Every candidate at rest first: the skinned world positions this frame are then the body's own. A
                // candidate moved last frame (mark 1) is reset; its triangles are renormalled once more (mark 2).
                if (e.Moved[k] == 1)
                {
                    pos[3 * i] = rx; pos[3 * i + 1] = ry; pos[3 * i + 2] = rz;
                    if (nrm is not null && e.RestNormal is not null)
                    {
                        nrm[3 * i] = e.RestNormal[3 * k]; nrm[3 * i + 1] = e.RestNormal[3 * k + 1]; nrm[3 * i + 2] = e.RestNormal[3 * k + 2];
                    }
                    e.Moved[k] = 2;
                    back = true;
                }
                else e.Moved[k] = 0;
                if (e.SBind[k] < reach.SMin || e.SBind[k] > reach.SMax || e.RhoBind[k] > reach.RhoMax) continue;
                visited++;
                Blend(sh, i, m);
                var p = new V3(m[0] * rx + m[3] * ry + m[6] * rz + m[9], m[1] * rx + m[4] * ry + m[7] * rz + m[10], m[2] * rx + m[5] * ry + m[8] * rz + m[11]);
                double push = ChannelOpening.Displace(p, now, segments, opts, out var disp);
                if (!(push > 0)) continue;
                moved++;
                e.Moved[k] = 1;
                if (push > maxPush) maxPush = push;
                // World displacement → bind space through the inverse of the linear part (3 × 3).
                double a = m[0], b = m[3], c = m[6], d = m[1], f = m[4], g = m[7], h = m[2], ii = m[5], jj = m[8];
                double ca = f * jj - g * ii, cb = -(d * jj - g * h), cc = d * ii - f * h;
                double det = a * ca + b * cb + c * cc;
                if (!(Math.Abs(det) > 1e-20)) continue;
                double bx = (ca * disp.X + (c * ii - b * jj) * disp.Y + (b * g - c * f) * disp.Z) / det;
                double by = (cb * disp.X + (a * jj - c * h) * disp.Y + (c * d - a * g) * disp.Z) / det;
                double bz = (cc * disp.X + (b * h - a * ii) * disp.Y + (a * f - b * d) * disp.Z) / det;
                pos[3 * i] = (float)(rx + bx); pos[3 * i + 1] = (float)(ry + by); pos[3 * i + 2] = (float)(rz + bz);
                any = true;
            }
            if (nrm is not null && (any || back)) Renormal(e, pos, nrm);
            sh.Dirty(e.Lo, e.Hi);
        }
        _active = true;
        Snapshot(now, segments);
        return (maxPush, moved, visited);
    }

    private void Snapshot(ChannelNow now, IReadOnlyList<OpeningSegment> segments)
    {
        if (_lastSegs is null || _lastSegs.Length < segments.Count * 7) _lastSegs = new double[segments.Count * 7];
        _lastCount = segments.Count;
        for (int k = 0; k < segments.Count; k++)
        {
            var seg = segments[k];
            int o = 7 * k;
            _lastSegs[o] = seg.A.X; _lastSegs[o + 1] = seg.A.Y; _lastSegs[o + 2] = seg.A.Z;
            _lastSegs[o + 3] = seg.B.X; _lastSegs[o + 4] = seg.B.Y; _lastSegs[o + 5] = seg.B.Z; _lastSegs[o + 6] = seg.R;
        }
        _lastO = now.O; _lastU = now.U;
        foreach (var e in _entries)
        {
            e.LastBones ??= new Affine[e.UsedBones.Length];
            for (int k = 0; k < e.UsedBones.Length; k++)
                if ((uint)e.UsedBones[k] < (uint)e.Mesh.BoneWorld.Length) e.LastBones[k] = e.Mesh.BoneWorld[e.UsedBones[k]];
        }
    }

    /// <summary>Did a world matrix move more than tolM or turn more than tolRad? The turn is read off the largest
    /// change of a unit basis column.</summary>
    private static bool MatrixMoved(Affine m, Affine prev, double tolM, double tolRad)
    {
        static double H(double x, double y, double z) => Math.Sqrt(x * x + y * y + z * z);
        if (H(m.Ox - prev.Ox, m.Oy - prev.Oy, m.Oz - prev.Oz) > tolM) return true;
        double lx = H(m.Xx, m.Xy, m.Xz), ly = H(m.Yx, m.Yy, m.Yz), lz = H(m.Zx, m.Zy, m.Zz);
        if (H(m.Xx - prev.Xx, m.Xy - prev.Xy, m.Xz - prev.Xz) / (lx == 0 ? 1 : lx) > tolRad) return true;
        if (H(m.Yx - prev.Yx, m.Yy - prev.Yy, m.Yz - prev.Yz) / (ly == 0 ? 1 : ly) > tolRad) return true;
        return H(m.Zx - prev.Zx, m.Zy - prev.Zy, m.Zz - prev.Zz) / (lz == 0 ? 1 : lz) > tolRad;
    }

    /// <summary>
    /// <c>changed</c> (A102b): has anything the last <see cref="Apply"/> read moved beyond the tolerance since? True
    /// before the first apply, after <see cref="Restore"/>, when the segment count changed, when a segment end or
    /// radius moved more than <paramref name="tolM"/>, when the channel's opening moved more than that or its axis
    /// turned more than <paramref name="tolDeg"/>, or when a bone the candidates are skinned to did.
    /// </summary>
    public bool Changed(ChannelNow now, IReadOnlyList<OpeningSegment> segments, double tolM = ChannelOpening.SkipM, double tolDeg = ChannelOpening.SkipDeg)
    {
        static double H(double x, double y, double z) => Math.Sqrt(x * x + y * y + z * z);
        if (!_active || _lastSegs is null || _lastCount != segments.Count) return true;
        double tolRad = 2 * Math.Sin(tolDeg * Math.PI / 360);
        for (int k = 0; k < segments.Count; k++)
        {
            var seg = segments[k];
            int o = 7 * k;
            if (H(seg.A.X - _lastSegs[o], seg.A.Y - _lastSegs[o + 1], seg.A.Z - _lastSegs[o + 2]) > tolM) return true;
            if (H(seg.B.X - _lastSegs[o + 3], seg.B.Y - _lastSegs[o + 4], seg.B.Z - _lastSegs[o + 5]) > tolM) return true;
            if (Math.Abs(seg.R - _lastSegs[o + 6]) > tolM) return true;
        }
        if (H(now.O.X - _lastO.X, now.O.Y - _lastO.Y, now.O.Z - _lastO.Z) > tolM) return true;
        if (H(now.U.X - _lastU.X, now.U.Y - _lastU.Y, now.U.Z - _lastU.Z) > tolRad) return true;
        foreach (var e in _entries)
        {
            if (e.LastBones is null) return true;
            for (int k = 0; k < e.UsedBones.Length; k++)
                if ((uint)e.UsedBones[k] < (uint)e.Mesh.BoneWorld.Length && MatrixMoved(e.Mesh.BoneWorld[e.UsedBones[k]], e.LastBones[k], tolM, tolRad)) return true;
        }
        return false;
    }

    /// <summary><c>restore</c>: every candidate back to its rest; the template is back on a mesh once no other binding
    /// sharing its clone is open.</summary>
    public void Restore() { if (_active) PutBack(); }

    /// <summary><c>dispose</c>: <see cref="Restore"/>, and the clone freed once no other binding holds it.</summary>
    public void Dispose()
    {
        PutBack();
        if (_disposed) return;
        _disposed = true;
        foreach (var e in _entries)
        {
            if (--e.Mesh.Refs > 0) continue;
            e.Mesh.Pos = null;
            e.Mesh.Nrm = null;
            e.Mesh.Version++;
        }
    }
}
