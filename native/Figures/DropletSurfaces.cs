using System;
using System.Collections.Generic;
using System.Linq;
using System.Runtime.CompilerServices;
using AnimaNative.Effects;
using AnimaNative.Overview;
using Godot;

namespace AnimaNative.Figures;

/// <summary>
/// Godot-side <see cref="IDropletSurfaces"/> implementation: caches each figure's skinned
/// <see cref="MeshInstance3D"/> list in stable walk order, stamps figure/mesh visibility, world-space skinning matrices,
/// posed bone-group spheres and figure-wide coarse bounds lazily at most once per frame, skins only the unique vertices
/// of sphere-passing groups alongside exact posed 32-triangle chunk AABBs, and evaluates <see cref="Triangle"/> by
/// skinning only the anchor's three vertices.
/// </summary>
internal sealed class DropletSurfaces : IDropletSurfaces
{
    private sealed class SurfaceState
    {
        public FigureManager.SkinSurface? Source;
        public BoneTriangleGroup[] Groups = Array.Empty<BoneTriangleGroup>();
        public float[] Posed = Array.Empty<float>();
        public (V3 Center, double Radius)[] PosedSpheres = Array.Empty<(V3, double)>();
        public float[][] GroupChunkBoxes = Array.Empty<float[]>();
        public long[] GroupSkinnedFrame = Array.Empty<long>();
        public long SpheresFrame = -1;
    }

    private sealed class MeshEntry
    {
        public required MeshInstance3D Instance;
        public required Skeleton3D Skeleton;
        public Skin? Skin;
        public int[] BindBones = Array.Empty<int>();
        public Affine[] BindPoses = Array.Empty<Affine>();
        public Affine[] Matrices = Array.Empty<Affine>();
        public int BindCount;
        public long MatricesFrame = -1;
        public long VisibleFrame = -1;
        public bool VisibleInFrame;
        public readonly List<SurfaceState> Surfaces = new();
    }

    private sealed class FigureEntry
    {
        public Node3D? Body;
        public Skeleton3D? Skeleton;
        public int Generation;
        public long VisibleFrame = -1;
        public bool VisibleInFrame;
        public long HasFrame = -1;
        public bool HasInFrame;
        public long BoundsFrame = -1;
        public (V3 Center, double Radius)? PosedBounds;
        public readonly List<MeshEntry> Meshes = new();
    }

    private readonly FigureManager _manager;
    private readonly Dictionary<string, FigureEntry> _figures = new(StringComparer.Ordinal);
    private long _frame = 1;
    private int _nextGeneration;

    public int VerticesSkinnedThisFrame { get; private set; }
    public int ChunksTestedThisFrame { get; private set; }
    public int TrianglesTestedThisFrame { get; private set; }
    public long VerticesSkinnedTotal { get; private set; }
    public long ChunksTestedTotal { get; private set; }
    public long TrianglesTestedTotal { get; private set; }
    public int CastsTotal { get; private set; }
    public int HitsTotal { get; private set; }

    internal DropletSurfaces(FigureManager manager)
    {
        _manager = manager;
    }

    /// <summary>Invalidate per-frame visibility, matrix, sphere and group-skinning stamps and reset per-frame counters.</summary>
    public void BeginFrame()
    {
        _frame++;
        VerticesSkinnedThisFrame = 0;
        ChunksTestedThisFrame = 0;
        TrianglesTestedThisFrame = 0;
    }

    /// <summary>Release all cached figure mesh lists and posed vertex buffers.</summary>
    public void Clear()
    {
        _figures.Clear();
        VerticesSkinnedThisFrame = 0;
        ChunksTestedThisFrame = 0;
        TrianglesTestedThisFrame = 0;
    }

    /// <summary>
    /// Resolve <paramref name="figure"/>'s skinned meshes on the main thread and start off-thread bone-group builds for
    /// every surface that does not have one yet. Returns immediately without waiting.
    /// </summary>
    internal void Warm(string figure)
    {
        if (EnsureFigure(figure) is not { } resolved)
            return;
        var meshes = resolved.Entry.Meshes;
        for (int i = 0; i < meshes.Count; i++)
        {
            var mi = meshes[i].Instance;
            if (GodotObject.IsInstanceValid(mi) && mi.Mesh is { } mesh)
                _manager.WarmSkinBoneGroups(mesh);
        }
    }

    public bool Has(string figure)
    {
        if (EnsureFigure(figure) is not { } resolved)
            return false;
        var entry = resolved.Entry;
        if (entry.HasFrame == _frame)
            return entry.HasInFrame;

        bool found = false;
        for (int m = 0; m < entry.Meshes.Count && !found; m++)
        {
            var me = entry.Meshes[m];
            if (!IsMeshVisible(me) || me.Instance.Mesh is not { } mesh)
                continue;
            var surfaces = _manager.SkinData(mesh);
            for (int s = 0; s < surfaces.Length; s++)
            {
                if (surfaces[s].Indices.Length >= 3)
                {
                    found = true;
                    break;
                }
            }
        }
        entry.HasInFrame = found;
        entry.HasFrame = _frame;
        return found;
    }

    public (V3 Center, double Radius)? Bounds(string figure)
    {
        if (EnsureFigure(figure) is not { } resolved)
            return null;
        var (fig, entry) = resolved;
        if (entry.BoundsFrame == _frame)
            return entry.PosedBounds;

        bool allReady = true;
        for (int mIdx = 0; mIdx < entry.Meshes.Count; mIdx++)
        {
            var me = entry.Meshes[mIdx];
            if (!IsMeshVisible(me) || me.Instance.Mesh is not { } mesh)
                continue;
            var surfaces = _manager.SkinData(mesh);
            for (int sIdx = 0; sIdx < surfaces.Length; sIdx++)
            {
                var surf = surfaces[sIdx];
                if (surf.Indices.Length < 3)
                    continue;
                if (GetSurfaceState(me, mesh, sIdx, surf, wait: false) is null)
                    allReady = false;
            }
        }
        if (!allReady)
            return null;

        double minX = double.PositiveInfinity, minY = double.PositiveInfinity, minZ = double.PositiveInfinity;
        double maxX = double.NegativeInfinity, maxY = double.NegativeInfinity, maxZ = double.NegativeInfinity;
        int sphereCount = 0;

        for (int mIdx = 0; mIdx < entry.Meshes.Count; mIdx++)
        {
            var me = entry.Meshes[mIdx];
            if (!me.VisibleInFrame || me.Instance.Mesh is not { } mesh)
                continue;
            var surfaces = _manager.SkinData(mesh);
            if (surfaces.Length == 0 || !EnsureMatrices(fig, me))
                continue;
            var mats = me.Matrices.AsSpan(0, me.BindCount);
            for (int sIdx = 0; sIdx < surfaces.Length; sIdx++)
            {
                if (surfaces[sIdx].Indices.Length < 3)
                    continue;
                var st = me.Surfaces[sIdx];
                if (st.Groups.Length == 0)
                    continue;
                EnsureSurfaceSpheres(st, mats, _frame);
                var spheres = st.PosedSpheres;
                for (int g = 0; g < spheres.Length; g++)
                {
                    var sp = spheres[g];
                    if (sp.Center.X - sp.Radius < minX) minX = sp.Center.X - sp.Radius;
                    if (sp.Center.X + sp.Radius > maxX) maxX = sp.Center.X + sp.Radius;
                    if (sp.Center.Y - sp.Radius < minY) minY = sp.Center.Y - sp.Radius;
                    if (sp.Center.Y + sp.Radius > maxY) maxY = sp.Center.Y + sp.Radius;
                    if (sp.Center.Z - sp.Radius < minZ) minZ = sp.Center.Z - sp.Radius;
                    if (sp.Center.Z + sp.Radius > maxZ) maxZ = sp.Center.Z + sp.Radius;
                    sphereCount++;
                }
            }
        }

        if (sphereCount == 0)
        {
            entry.PosedBounds = null;
            entry.BoundsFrame = _frame;
            return null;
        }

        V3 center = new(0.5 * (minX + maxX), 0.5 * (minY + maxY), 0.5 * (minZ + maxZ));
        double radius = 0.0;
        for (int mIdx = 0; mIdx < entry.Meshes.Count; mIdx++)
        {
            var me = entry.Meshes[mIdx];
            if (!me.VisibleInFrame || me.MatricesFrame != _frame)
                continue;
            for (int sIdx = 0; sIdx < me.Surfaces.Count; sIdx++)
            {
                var st = me.Surfaces[sIdx];
                if (st.SpheresFrame != _frame)
                    continue;
                var spheres = st.PosedSpheres;
                for (int g = 0; g < spheres.Length; g++)
                {
                    var sp = spheres[g];
                    double r = (sp.Center - center).Length() + sp.Radius;
                    if (r > radius)
                        radius = r;
                }
            }
        }

        var bounds = (center, radius);
        entry.PosedBounds = bounds;
        entry.BoundsFrame = _frame;
        return bounds;
    }

    public (double U, V3 Point, V3 Normal, SurfaceAnchor Anchor)? Cast(string figure, V3 p0, V3 p1)
    {
        CastsTotal++;
        if (EnsureFigure(figure) is not { } resolved)
            return null;
        var (fig, entry) = resolved;
        if (entry.Meshes.Count == 0)
            return null;

        double segMinX = Math.Min(p0.X, p1.X), segMaxX = Math.Max(p0.X, p1.X);
        double segMinY = Math.Min(p0.Y, p1.Y), segMaxY = Math.Max(p0.Y, p1.Y);
        double segMinZ = Math.Min(p0.Z, p1.Z), segMaxZ = Math.Max(p0.Z, p1.Z);

        double bestU = double.PositiveInfinity;
        V3 bestA = default, bestB = default, bestC = default;
        SurfaceAnchor bestAnchor = default;
        int generation = entry.Generation;

        for (int mIdx = 0; mIdx < entry.Meshes.Count; mIdx++)
        {
            var me = entry.Meshes[mIdx];
            if (!IsMeshVisible(me) || me.Instance.Mesh is not { } mesh)
                continue;
            var surfaces = _manager.SkinData(mesh);
            if (surfaces.Length == 0 || !EnsureMatrices(fig, me))
                continue;
            var mats = me.Matrices.AsSpan(0, me.BindCount);

            for (int sIdx = 0; sIdx < surfaces.Length; sIdx++)
            {
                var surf = surfaces[sIdx];
                var indices = surf.Indices;
                if (indices.Length < 3)
                    continue;

                var st = GetSurfaceState(me, mesh, sIdx, surf, wait: true)!;
                var groups = st.Groups;
                if (groups.Length == 0)
                    continue;

                EnsureSurfaceSpheres(st, mats, _frame);

                var posed = st.Posed;
                int posedLen = posed.Length;
                for (int g = 0; g < groups.Length; g++)
                {
                    var sphere = st.PosedSpheres[g];
                    if (DropletSurfaceMath.PointSegmentDistanceSq(sphere.Center, p0, p1) > sphere.Radius * sphere.Radius)
                        continue;

                    var grp = groups[g];
                    var tris = grp.Triangles;
                    var chunkBoxes = st.GroupChunkBoxes[g];
                    if (st.GroupSkinnedFrame[g] != _frame)
                    {
                        SkinGroupVertices(surf, mats, grp.Vertices, posed);
                        BuildChunkBoxes(posed, indices, tris, chunkBoxes);
                        st.GroupSkinnedFrame[g] = _frame;
                        VerticesSkinnedThisFrame += grp.Vertices.Length;
                        VerticesSkinnedTotal += grp.Vertices.Length;
                    }

                    int chunkCount = chunkBoxes.Length / 6;
                    for (int cIdx = 0; cIdx < chunkCount; cIdx++)
                    {
                        ChunksTestedThisFrame++;
                        ChunksTestedTotal++;

                        int bOff = cIdx * 6;
                        if (!BoxesOverlap(segMinX, segMinY, segMinZ, segMaxX, segMaxY, segMaxZ,
                                          chunkBoxes[bOff], chunkBoxes[bOff + 1], chunkBoxes[bOff + 2],
                                          chunkBoxes[bOff + 3], chunkBoxes[bOff + 4], chunkBoxes[bOff + 5]))
                        {
                            continue;
                        }

                        int start = cIdx * BoneTriangleGroup.ChunkTriangles;
                        int end = Math.Min(tris.Length, start + BoneTriangleGroup.ChunkTriangles);
                        for (int ti = start; ti < end; ti++)
                        {
                            TrianglesTestedThisFrame++;
                            TrianglesTestedTotal++;

                            int tBase = tris[ti] * 3;
                            int i0 = indices[tBase], i1 = indices[tBase + 1], i2 = indices[tBase + 2];
                            int o0 = i0 * 3, o1 = i1 * 3, o2 = i2 * 3;
                            if ((uint)(o0 + 2) >= (uint)posedLen || (uint)(o1 + 2) >= (uint)posedLen || (uint)(o2 + 2) >= (uint)posedLen)
                                continue;

                            float ax = posed[o0], ay = posed[o0 + 1], az = posed[o0 + 2];
                            float bx = posed[o1], by = posed[o1 + 1], bz = posed[o1 + 2];
                            float cx = posed[o2], cy = posed[o2 + 1], cz = posed[o2 + 2];

                            float triMinX = ax < bx ? (ax < cx ? ax : cx) : (bx < cx ? bx : cx);
                            float triMaxX = ax > bx ? (ax > cx ? ax : cx) : (bx > cx ? bx : cx);
                            float triMinY = ay < by ? (ay < cy ? ay : cy) : (by < cy ? by : cy);
                            float triMaxY = ay > by ? (ay > cy ? ay : cy) : (by > cy ? by : cy);
                            float triMinZ = az < bz ? (az < cz ? az : cz) : (bz < cz ? bz : cz);
                            float triMaxZ = az > bz ? (az > cz ? az : cz) : (bz > cz ? bz : cz);

                            if (!BoxesOverlap(segMinX, segMinY, segMinZ, segMaxX, segMaxY, segMaxZ,
                                              triMinX, triMinY, triMinZ, triMaxX, triMaxY, triMaxZ))
                            {
                                continue;
                            }

                            var a = new V3(ax, ay, az);
                            var b = new V3(bx, by, bz);
                            var c = new V3(cx, cy, cz);
                            if (DropletSurfaceMath.SegmentTriangleFront(p0, p1, a, b, c, clockwiseFront: true) is { } hit
                                && hit.U < bestU)
                            {
                                bestU = hit.U;
                                bestA = a;
                                bestB = b;
                                bestC = c;
                                bestAnchor = new SurfaceAnchor(figure, mIdx, sIdx, i0, i1, i2, hit.W0, hit.W1, hit.W2, generation);
                            }
                        }
                    }
                }
            }
        }

        if (double.IsPositiveInfinity(bestU))
            return null;

        HitsTotal++;
        V3 point = DropletSurfaceMath.AnchorPoint(bestA, bestB, bestC, bestAnchor.W0, bestAnchor.W1, bestAnchor.W2);
        V3 normal = DropletSurfaceMath.OutwardNormal(bestA, bestB, bestC, clockwiseFront: true);
        return (bestU, point, normal, bestAnchor);
    }

    public (V3 A, V3 B, V3 C)? Triangle(SurfaceAnchor anchor)
    {
        if (EnsureFigure(anchor.Figure) is not { } resolved)
            return null;
        var (fig, entry) = resolved;
        if (anchor.Generation != entry.Generation)
            return null;
        if ((uint)anchor.Mesh >= (uint)entry.Meshes.Count)
            return null;

        var me = entry.Meshes[anchor.Mesh];
        if (!IsMeshVisible(me) || me.Instance.Mesh is not { } mesh)
            return null;

        var surfaces = _manager.SkinData(mesh);
        if ((uint)anchor.Surface >= (uint)surfaces.Length)
            return null;
        var surf = surfaces[anchor.Surface];
        int vertCount = surf.Rest.Length / 3;
        if ((uint)anchor.I0 >= (uint)vertCount
            || (uint)anchor.I1 >= (uint)vertCount
            || (uint)anchor.I2 >= (uint)vertCount)
            return null;

        if (!EnsureMatrices(fig, me))
            return null;
        var mats = me.Matrices.AsSpan(0, me.BindCount);
        return (
            SkinVertex(surf, mats, anchor.I0),
            SkinVertex(surf, mats, anchor.I1),
            SkinVertex(surf, mats, anchor.I2));
    }

    private static void EnsureSurfaceSpheres(SurfaceState st, ReadOnlySpan<Affine> mats, long frame)
    {
        if (st.SpheresFrame == frame)
            return;
        var groups = st.Groups;
        for (int g = 0; g < groups.Length; g++)
        {
            var grp = groups[g];
            Affine m = (uint)grp.Bind < (uint)mats.Length
                ? mats[grp.Bind]
                : (mats.Length > 0 ? mats[0] : Affine.Identity);
            st.PosedSpheres[g] = DropletSurfaceMath.PosedSphere(grp.RestCenter, grp.RestRadius, m);
        }
        st.SpheresFrame = frame;
    }

    private SurfaceState? GetSurfaceState(MeshEntry me, Mesh mesh, int sIdx, FigureManager.SkinSurface surf, bool wait)
    {
        while (me.Surfaces.Count <= sIdx)
            me.Surfaces.Add(new SurfaceState());
        var st = me.Surfaces[sIdx];
        if (!ReferenceEquals(st.Source, surf))
        {
            var groups = wait
                ? _manager.SkinBoneGroups(mesh, sIdx, surf)
                : _manager.TryGetSkinBoneGroups(mesh, sIdx, surf);
            if (groups is null)
                return null;

            st.Source = surf;
            st.Groups = groups;
            if (st.Posed.Length != surf.Rest.Length)
                st.Posed = new float[surf.Rest.Length];
            int gCount = groups.Length;
            if (st.PosedSpheres.Length != gCount)
                st.PosedSpheres = new (V3, double)[gCount];
            if (st.GroupChunkBoxes.Length != gCount)
                st.GroupChunkBoxes = new float[gCount][];
            for (int g = 0; g < gCount; g++)
            {
                int chunks = (groups[g].Triangles.Length + BoneTriangleGroup.ChunkTriangles - 1)
                             / BoneTriangleGroup.ChunkTriangles;
                int wantLen = chunks * 6;
                if (st.GroupChunkBoxes[g] is null || st.GroupChunkBoxes[g].Length != wantLen)
                    st.GroupChunkBoxes[g] = new float[wantLen];
            }
            if (st.GroupSkinnedFrame.Length != gCount)
                st.GroupSkinnedFrame = new long[gCount];
            else
                Array.Clear(st.GroupSkinnedFrame, 0, gCount);
            st.SpheresFrame = -1;
        }
        return st;
    }

    private (Figure Fig, FigureEntry Entry)? EnsureFigure(string figure)
    {
        if (string.IsNullOrEmpty(figure) || !_manager.Figures.TryGetValue(figure, out var fig)
            || !GodotObject.IsInstanceValid(fig) || fig.IsFirstPerson || fig.Portrait is not null)
        {
            _figures.Remove(figure);
            return null;
        }
        if (fig.Body is not { } body || !GodotObject.IsInstanceValid(body)
            || fig.Skeleton is not { } figSkel || !GodotObject.IsInstanceValid(figSkel))
        {
            _figures.Remove(figure);
            return null;
        }

        if (!_figures.TryGetValue(figure, out var entry))
        {
            entry = new FigureEntry();
            RebuildFigure(entry, body, figSkel);
            _figures[figure] = entry;
        }
        else if (!ReferenceEquals(entry.Body, body) || !ReferenceEquals(entry.Skeleton, figSkel))
        {
            RebuildFigure(entry, body, figSkel);
        }

        if (!IsFigureVisible(fig, entry))
            return null;
        return (fig, entry);
    }

    private void RebuildFigure(FigureEntry entry, Node3D body, Skeleton3D figSkel)
    {
        entry.Body = body;
        entry.Skeleton = figSkel;
        entry.Generation = ++_nextGeneration;
        entry.VisibleFrame = -1;
        entry.HasFrame = -1;
        entry.BoundsFrame = -1;
        entry.PosedBounds = null;
        entry.Meshes.Clear();

        foreach (var mi in FigureManager.Walk(body).OfType<MeshInstance3D>())
        {
            if (!GodotObject.IsInstanceValid(mi) || mi.HasMeta(World.SubmergedGhost.Meta))
                continue;
            if (mi.Skin is not { } skin || mi.Mesh is null)
                continue;
            if (mi.GetNodeOrNull<Skeleton3D>(mi.Skeleton) is not { } skel || !GodotObject.IsInstanceValid(skel))
                continue;

            var me = new MeshEntry { Instance = mi, Skeleton = skel };
            RefreshBinds(me, skin, skel);
            entry.Meshes.Add(me);
        }
    }

    private static void RefreshBinds(MeshEntry me, Skin skin, Skeleton3D skel)
    {
        me.Skin = skin;
        int binds = skin.GetBindCount();
        int boneCount = skel.GetBoneCount();
        if (me.BindBones.Length < binds)
        {
            me.BindBones = new int[binds];
            me.BindPoses = new Affine[binds];
            me.Matrices = new Affine[binds];
        }
        for (int i = 0; i < binds; i++)
        {
            string name = skin.GetBindName(i);
            int bone = name.Length > 0 ? skel.FindBone(name) : skin.GetBindBone(i);
            if (bone < 0 || bone >= boneCount)
                bone = 0;
            me.BindBones[i] = bone;
            me.BindPoses[i] = SecondaryMotionModifier.ToAffine(skin.GetBindPose(i));
        }
        me.BindCount = binds;
        me.MatricesFrame = -1;
    }

    private bool EnsureMatrices(Figure fig, MeshEntry me)
    {
        if (me.MatricesFrame == _frame)
            return true;
        var mi = me.Instance;
        var skel = me.Skeleton;
        if (!GodotObject.IsInstanceValid(mi) || !GodotObject.IsInstanceValid(skel) || mi.Skin is not { } skin)
            return false;
        if (!ReferenceEquals(me.Skin, skin))
            RefreshBinds(me, skin, skel);

        int boneCount = skel.GetBoneCount();
        Affine skelWorld = FinaleDroplets.SkeletonWorldOf(skel);
        bool useSecRig = ReferenceEquals(skel, fig.Skeleton) && FinaleDroplets.UsesSecondaryRig(fig, skelWorld);
        int binds = me.BindCount;
        for (int i = 0; i < binds; i++)
        {
            int bone = me.BindBones[i];
            Affine boneWorld = boneCount > 0 && bone >= 0 && bone < boneCount
                ? FinaleDroplets.BoneWorldOf(fig, skel, skelWorld, useSecRig, bone)
                : skelWorld;
            me.Matrices[i] = boneWorld.Times(me.BindPoses[i]);
        }
        me.MatricesFrame = _frame;
        return true;
    }

    private bool IsFigureVisible(Figure fig, FigureEntry entry)
    {
        if (entry.VisibleFrame != _frame)
        {
            entry.VisibleInFrame = IsNodeVisible(fig);
            entry.VisibleFrame = _frame;
        }
        return entry.VisibleInFrame;
    }

    private bool IsMeshVisible(MeshEntry me)
    {
        if (me.VisibleFrame != _frame)
        {
            me.VisibleInFrame = IsNodeVisible(me.Instance);
            me.VisibleFrame = _frame;
        }
        return me.VisibleInFrame;
    }

    private static void SkinGroupVertices(
        FigureManager.SkinSurface surf, ReadOnlySpan<Affine> matrices, int[] vertices, float[] posed)
    {
        var rest = surf.Rest;
        var bones = surf.Bones;
        var weights = surf.Weights;
        int slots = surf.Slots;
        for (int i = 0; i < vertices.Length; i++)
        {
            int v = vertices[i];
            int vo = v * 3;
            double x = rest[vo], y = rest[vo + 1], z = rest[vo + 2];
            double sx = 0, sy = 0, sz = 0;
            int baseSlot = v * slots;
            for (int k = 0; k < slots; k++)
            {
                float w = weights[baseSlot + k];
                if (w <= 0)
                    continue;
                int b = bones[baseSlot + k];
                if ((uint)b >= (uint)matrices.Length)
                    continue;
                var p = matrices[b].Apply(x, y, z);
                sx += w * p.X;
                sy += w * p.Y;
                sz += w * p.Z;
            }
            posed[vo] = (float)sx;
            posed[vo + 1] = (float)sy;
            posed[vo + 2] = (float)sz;
        }
    }

    private static void BuildChunkBoxes(float[] posed, int[] indices, int[] tris, float[] boxes)
    {
        int triLen = tris.Length;
        int posedLen = posed.Length;
        int boxOffset = 0;
        for (int start = 0; start < triLen; start += BoneTriangleGroup.ChunkTriangles)
        {
            int end = Math.Min(triLen, start + BoneTriangleGroup.ChunkTriangles);
            float minX = float.PositiveInfinity, minY = float.PositiveInfinity, minZ = float.PositiveInfinity;
            float maxX = float.NegativeInfinity, maxY = float.NegativeInfinity, maxZ = float.NegativeInfinity;
            for (int ti = start; ti < end; ti++)
            {
                int tBase = tris[ti] * 3;
                int o0 = indices[tBase] * 3;
                int o1 = indices[tBase + 1] * 3;
                int o2 = indices[tBase + 2] * 3;
                if ((uint)(o0 + 2) >= (uint)posedLen || (uint)(o1 + 2) >= (uint)posedLen || (uint)(o2 + 2) >= (uint)posedLen)
                    continue;

                float ax = posed[o0], ay = posed[o0 + 1], az = posed[o0 + 2];
                float bx = posed[o1], by = posed[o1 + 1], bz = posed[o1 + 2];
                float cx = posed[o2], cy = posed[o2 + 1], cz = posed[o2 + 2];

                float tMinX = ax < bx ? (ax < cx ? ax : cx) : (bx < cx ? bx : cx);
                float tMaxX = ax > bx ? (ax > cx ? ax : cx) : (bx > cx ? bx : cx);
                float tMinY = ay < by ? (ay < cy ? ay : cy) : (by < cy ? by : cy);
                float tMaxY = ay > by ? (ay > cy ? ay : cy) : (by > cy ? by : cy);
                float tMinZ = az < bz ? (az < cz ? az : cz) : (bz < cz ? bz : cz);
                float tMaxZ = az > bz ? (az > cz ? az : cz) : (bz > cz ? bz : cz);

                if (tMinX < minX) minX = tMinX;
                if (tMaxX > maxX) maxX = tMaxX;
                if (tMinY < minY) minY = tMinY;
                if (tMaxY > maxY) maxY = tMaxY;
                if (tMinZ < minZ) minZ = tMinZ;
                if (tMaxZ > maxZ) maxZ = tMaxZ;
            }
            boxes[boxOffset] = minX;
            boxes[boxOffset + 1] = minY;
            boxes[boxOffset + 2] = minZ;
            boxes[boxOffset + 3] = maxX;
            boxes[boxOffset + 4] = maxY;
            boxes[boxOffset + 5] = maxZ;
            boxOffset += 6;
        }
    }

    [MethodImpl(MethodImplOptions.AggressiveInlining)]
    private static bool BoxesOverlap(
        double aMinX, double aMinY, double aMinZ, double aMaxX, double aMaxY, double aMaxZ,
        float bMinX, float bMinY, float bMinZ, float bMaxX, float bMaxY, float bMaxZ)
        => aMaxX >= bMinX && aMinX <= bMaxX
           && aMaxY >= bMinY && aMinY <= bMaxY
           && aMaxZ >= bMinZ && aMinZ <= bMaxZ;

    private static V3 SkinVertex(FigureManager.SkinSurface surf, ReadOnlySpan<Affine> matrices, int v)
    {
        int vo = v * 3;
        double x = surf.Rest[vo], y = surf.Rest[vo + 1], z = surf.Rest[vo + 2];
        double sx = 0, sy = 0, sz = 0;
        int baseSlot = v * surf.Slots;
        for (int k = 0; k < surf.Slots; k++)
        {
            float w = surf.Weights[baseSlot + k];
            if (w <= 0)
                continue;
            int b = surf.Bones[baseSlot + k];
            if ((uint)b >= (uint)matrices.Length)
                continue;
            var p = matrices[b].Apply(x, y, z);
            sx += w * p.X;
            sy += w * p.Y;
            sz += w * p.Z;
        }
        return new V3((float)sx, (float)sy, (float)sz);
    }

    private static bool IsNodeVisible(Node3D node)
        => GodotObject.IsInstanceValid(node) && (node.IsInsideTree() ? node.IsVisibleInTree() : node.Visible);
}
