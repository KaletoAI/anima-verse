using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Numerics;
using AnimaNative.Overview;
using Godot;

namespace AnimaNative.Figures;

/// <summary>
/// Real-time NVIDIA NeDO cloth simulation for ONE figure in Godot (Stage 2 / M3):
/// a <see cref="SkeletonModifier3D"/> under the figure's skeleton that drives free-flowing garments
/// (<c>skirt</c>, <c>dress</c> below waist, <c>cape</c>, lower <c>jacket</c>) using <see cref="NedoClothSim"/>
/// and the figure's analytical <see cref="CollisionBinding"/> body capsules.
///
/// Controlled live by the client's Graphics Settings (<see cref="GraphicsPrefs.ClothPhysics"/>, default off).
/// When off, every garment keeps its original template <see cref="ArrayMesh"/> and <see cref="Skin"/> untouched.
/// When on, each eligible garment gets an uncompressed clone uploaded per frame via
/// <c>RenderingServer.MeshSurfaceUpdateVertexRegion</c> (<see cref="StrandUpload"/>), and is excluded from
/// <see cref="GarmentPushModifier"/> while simulated.
/// </summary>
public partial class ClothSimModifier : SkeletonModifier3D
{
    /// <summary>Global live toggle driven by <see cref="GraphicsPrefs.ClothPhysics"/>.</summary>
    public static bool EnabledGlobal { get; set; }

    private static readonly HashSet<string> EligibleKinds = new(StringComparer.OrdinalIgnoreCase)
    {
        "skirt", "dress", "cape", "jacket",
    };

    private static readonly object WeightsLock = new();
    private static NedoClothNet? _sharedNet;
    private static bool _weightsChecked;

    private sealed class GarmentEntry
    {
        public required MeshInstance3D Mesh { get; init; }
        public required ArrayMesh Template { get; init; }
        public required Skin OriginalSkin { get; init; }
        public required int Surface { get; init; }
        public required string Kind { get; init; }
        public required int VertexCount { get; init; }
        public required float[] RestPos { get; init; }
        public required int[] Faces { get; init; }
        public required bool[] Pinned { get; init; }
        public required int[] PinIndices { get; init; }
        public required int BonesPerVertex { get; init; }
        public required int[] BoneIndices { get; init; }
        public required float[] BoneWeights { get; init; }
        public required int[] BindToBone { get; init; }
        public required Transform3D[] BindPoses { get; init; }
        public required NedoClothSim Sim { get; init; }
        public required float[] PinTargets { get; init; }
        public required float[] Normals { get; init; }
        public ArrayMesh? Clone { get; set; }
        public byte[]? Buffer { get; set; }
        public StrandVertexLayout Layout { get; set; }
    }

    private readonly List<GarmentEntry> _entries;
    private readonly CollisionBinding? _collision;
    private readonly GarmentPushModifier? _garmentPush;
    private readonly List<NedoClothEnergy.Capsule> _capsules = new();
    private readonly Stopwatch _clock = new();

    public bool Enabled { get; private set; }
    public bool Frozen { get; set; }
    public double LastStepMs { get; private set; }
    public int Steps { get; private set; }

    private ClothSimModifier(List<GarmentEntry> entries, CollisionBinding? collision, GarmentPushModifier? garmentPush)
    {
        _entries = entries;
        _collision = collision;
        _garmentPush = garmentPush;
    }

    /// <summary>Lazy-load the 455 KB NeDO weights once per process (returns null if the file is absent).</summary>
    public static NedoClothNet? SharedNet()
    {
        if (_weightsChecked) return _sharedNet;
        lock (WeightsLock)
        {
            if (_weightsChecked) return _sharedNet;
            _weightsChecked = true;
            foreach (var candidate in WeightCandidates())
            {
                if (!File.Exists(candidate)) continue;
                try
                {
                    _sharedNet = NedoClothNet.Load(candidate);
                    GD.Print($"[ClothSim] Loaded NeDO weights from {candidate} (width={_sharedNet.Width}, depth={_sharedNet.Depth})");
                    break;
                }
                catch (Exception ex)
                {
                    GD.PushWarning($"[ClothSim] Failed to load NeDO weights {candidate}: {ex.Message}");
                }
            }
            if (_sharedNet is null)
                GD.PushWarning("[ClothSim] NeDO weights shared/models/cloth/nedo_2026-12-08.bin not found — cloth physics unavailable");
            return _sharedNet;
        }
    }

    private static IEnumerable<string> WeightCandidates()
    {
        const string rel = "shared/models/cloth/nedo_2026-12-08.bin";
        yield return Path.Combine(AppContext.BaseDirectory, rel);
        var dir = new DirectoryInfo(AppContext.BaseDirectory);
        for (int i = 0; i < 6 && dir is not null; i++, dir = dir.Parent)
            yield return Path.Combine(dir.FullName, rel);
        string resPath = ProjectSettings.GlobalizePath("res://../" + rel);
        if (!string.IsNullOrEmpty(resPath)) yield return resPath;
    }

    public static ClothSimModifier? TryCreate(Node3D body, Skeleton3D skel, CollisionPayload? collision,
                                              GarmentPushModifier? garmentPush)
    {
        var net = SharedNet();
        if (net is null) return null;

        var entries = new List<GarmentEntry>();
        foreach (var mi in Walk(body).OfType<MeshInstance3D>())
        {
            if (mi.Mesh is not ArrayMesh am || mi.Skin is not { } skin) continue;
            string kind = GarmentPush.KindFromName(mi.Name);
            if (!EligibleKinds.Contains(kind)) continue;
            if (am.GetSurfaceCount() == 0) continue;

            // Simulate surface 0 (garment templates have one primary cloth surface)
            const int surface = 0;
            if (am.SurfaceGetPrimitiveType(surface) != Godot.Mesh.PrimitiveType.Triangles) continue;
            var arrays = am.SurfaceGetArrays(surface);
            var verts = arrays[(int)Godot.Mesh.ArrayType.Vertex].AsVector3Array();
            if (verts.Length < 12) continue;

            int[] faces;
            var idxVar = arrays[(int)Godot.Mesh.ArrayType.Index];
            if (idxVar.VariantType == Variant.Type.PackedInt32Array)
            {
                faces = idxVar.AsInt32Array();
            }
            else
            {
                faces = new int[verts.Length];
                for (int i = 0; i < verts.Length; i++) faces[i] = i;
            }
            if (faces.Length < 3 || faces.Length % 3 != 0) continue;

            var fmt = am.SurfaceGetFormat(surface);
            int per = (fmt & Godot.Mesh.ArrayFormat.FlagUse8BoneWeights) != 0 ? 8 : 4;
            var bones = arrays[(int)Godot.Mesh.ArrayType.Bones].AsInt32Array();
            var weights = arrays[(int)Godot.Mesh.ArrayType.Weights].AsFloat32Array();
            if (bones.Length < verts.Length * per || weights.Length < verts.Length * per) continue;

            int bindCount = skin.GetBindCount();
            var bindToBone = new int[bindCount];
            var bindPoses = new Transform3D[bindCount];
            for (int b = 0; b < bindCount; b++)
            {
                string bname = skin.GetBindName(b);
                int bone = bname.Length > 0 ? skel.FindBone(bname) : skin.GetBindBone(b);
                bindToBone[b] = bone >= 0 && bone < skel.GetBoneCount() ? bone : -1;
                bindPoses[b] = skin.GetBindPose(b);
            }

            var rest = new float[verts.Length * 3];
            float minY = float.PositiveInfinity, maxY = float.NegativeInfinity;
            for (int i = 0; i < verts.Length; i++)
            {
                rest[i * 3 + 0] = verts[i].X;
                rest[i * 3 + 1] = verts[i].Y;
                rest[i * 3 + 2] = verts[i].Z;
                if (verts[i].Y < minY) minY = verts[i].Y;
                if (verts[i].Y > maxY) maxY = verts[i].Y;
            }
            float height = MathF.Max(maxY - minY, 1e-4f);
            float pinThresholdY = kind.ToLowerInvariant() switch
            {
                "skirt" => maxY - 0.03f,
                "cape" => maxY - 0.08f,
                "dress" => minY + 0.58f * height,
                "jacket" => minY + 0.35f * height,
                _ => maxY - 0.04f,
            };

            var pinned = new bool[verts.Length];
            var pinList = new List<int>();
            for (int i = 0; i < verts.Length; i++)
            {
                if (verts[i].Y >= pinThresholdY)
                {
                    pinned[i] = true;
                    pinList.Add(i);
                }
            }
            if (pinList.Count == 0 || pinList.Count == verts.Length) continue;

            var sim = new NedoClothSim(net, rest, faces, pinned, new NedoClothEnergy.Config
            {
                Dt = 1f / 60f,
                DampingRate = 2.5f,
            })
            {
                Iterations = 4,
            };

            entries.Add(new GarmentEntry
            {
                Mesh = mi,
                Template = am,
                OriginalSkin = skin,
                Surface = surface,
                Kind = kind,
                VertexCount = verts.Length,
                RestPos = rest,
                Faces = faces,
                Pinned = pinned,
                PinIndices = pinList.ToArray(),
                BonesPerVertex = per,
                BoneIndices = bones,
                BoneWeights = weights,
                BindToBone = bindToBone,
                BindPoses = bindPoses,
                Sim = sim,
                PinTargets = new float[verts.Length * 3],
                Normals = new float[verts.Length * 3],
            });
        }

        if (entries.Count == 0) return null;

        CollisionBinding? colBinding = null;
        if (collision is { Capsules.Count: > 0 })
        {
            var clothCaps = GarmentPush.Capsules("skirt", collision.Capsules, c => c.Region);
            if (clothCaps.Count > 0)
            {
                colBinding = CollisionBinding.Bind(
                    new CollisionPayload(collision.Version, clothCaps),
                    StrandHairModifier.BodyJoints(body, skel),
                    Affine.Identity);
            }
        }

        var mod = new ClothSimModifier(entries, colBinding, garmentPush);
        skel.AddChild(mod);
        if (skel.GetChildren().OfType<FirstPersonBodyModifier>().FirstOrDefault() is { } fp)
            skel.MoveChild(fp, -1);
        if (EnabledGlobal) mod.SetEnabled(true);
        return mod;
    }

    public void SetEnabled(bool on)
    {
        if (on == Enabled) return;
        Enabled = on;
        var skel = GetSkeleton();
        foreach (var e in _entries)
        {
            if (!IsInstanceValid(e.Mesh)) continue;
            if (on)
            {
                var clone = CloneUncompressed(e.Template);
                e.Clone = clone;
                e.Mesh.Mesh = clone;
                e.Mesh.Skin = null; // Simulated vertices are already in skeleton space
                _garmentPush?.Exclude(e.Mesh, true);

                var fmt = clone.SurfaceGetFormat(e.Surface);
                int n = clone.SurfaceGetArrayLen(e.Surface);
                var rsFmt = (RenderingServer.ArrayFormat)(ulong)fmt;
                e.Layout = new StrandVertexLayout(
                    n,
                    (int)RenderingServer.MeshSurfaceGetFormatOffset(rsFmt, n, (int)Godot.Mesh.ArrayType.Vertex),
                    (int)RenderingServer.MeshSurfaceGetFormatVertexStride(rsFmt, n),
                    (int)RenderingServer.MeshSurfaceGetFormatOffset(rsFmt, n, (int)Godot.Mesh.ArrayType.Normal),
                    (int)RenderingServer.MeshSurfaceGetFormatNormalTangentStride(rsFmt, n));
                e.Buffer = RenderingServer.MeshGetSurface(clone.GetRid(), e.Surface)["vertex_data"].AsByteArray();

                if (skel is not null)
                {
                    SkinAll(e, skel, e.PinTargets);
                    e.Sim.Reset(e.PinTargets);
                    Upload(e);
                }
            }
            else
            {
                e.Mesh.Mesh = e.Template;
                e.Mesh.Skin = e.OriginalSkin;
                _garmentPush?.Exclude(e.Mesh, false);
                e.Clone = null;
                e.Buffer = null;
            }
        }
    }

    public override void _ProcessModificationWithDelta(double delta)
    {
        if (!Enabled || Frozen || delta <= 0) return;
        var skel = GetSkeleton();
        if (skel is null) return;

        _clock.Restart();
        UpdateCapsules(skel);
        float dt = Math.Clamp((float)delta, 1f / 120f, 1f / 30f);

        foreach (var e in _entries)
        {
            if (e.Clone is null || e.Buffer is null || !IsInstanceValid(e.Mesh)) continue;
            e.Sim.Config.Dt = dt;
            SkinPinned(e, skel, e.PinTargets);
            e.Sim.Step(e.PinTargets, System.Runtime.InteropServices.CollectionsMarshal.AsSpan(_capsules));
            Upload(e);
        }
        LastStepMs = _clock.Elapsed.TotalMilliseconds;
        Steps++;
    }

    private void UpdateCapsules(Skeleton3D skel)
    {
        _capsules.Clear();
        if (_collision is null) return;
        // Skeleton-local capsule positions (matching mesh space when mesh hangs directly under Skeleton3D)
        _collision.Update(bone => SecondaryMotionModifier.ToAffine(skel.GetBoneGlobalPose(bone)), Affine.Identity, Affine.Identity);
        foreach (var c in _collision.Capsules)
        {
            var a = c.Now.A;
            var b = c.Now.B;
            _capsules.Add(new NedoClothEnergy.Capsule(
                new System.Numerics.Vector3((float)a.X, (float)a.Y, (float)a.Z),
                new System.Numerics.Vector3((float)b.X, (float)b.Y, (float)b.Z),
                (float)c.Now.R));
        }
    }

    private static void SkinAll(GarmentEntry e, Skeleton3D skel, float[] dst)
    {
        int bindCount = e.BindToBone.Length;
        Span<Transform3D> mats = bindCount <= 128 ? stackalloc Transform3D[bindCount] : new Transform3D[bindCount];
        BuildSkinMatrices(e, skel, mats);
        for (int v = 0; v < e.VertexCount; v++)
            SkinVertex(e, mats, v, dst);
    }

    private static void SkinPinned(GarmentEntry e, Skeleton3D skel, float[] dst)
    {
        int bindCount = e.BindToBone.Length;
        Span<Transform3D> mats = bindCount <= 128 ? stackalloc Transform3D[bindCount] : new Transform3D[bindCount];
        BuildSkinMatrices(e, skel, mats);
        var pins = e.PinIndices;
        for (int p = 0; p < pins.Length; p++)
            SkinVertex(e, mats, pins[p], dst);
    }

    private static void BuildSkinMatrices(GarmentEntry e, Skeleton3D skel, Span<Transform3D> mats)
    {
        for (int b = 0; b < mats.Length; b++)
        {
            int bone = e.BindToBone[b];
            mats[b] = bone >= 0 ? skel.GetBoneGlobalPose(bone) * e.BindPoses[b] : Transform3D.Identity;
        }
    }

    private static void SkinVertex(GarmentEntry e, ReadOnlySpan<Transform3D> mats, int v, float[] dst)
    {
        int v3 = v * 3;
        var rest = new Godot.Vector3(e.RestPos[v3], e.RestPos[v3 + 1], e.RestPos[v3 + 2]);
        float sx = 0f, sy = 0f, sz = 0f, wSum = 0f;
        int off = v * e.BonesPerVertex;
        for (int k = 0; k < e.BonesPerVertex; k++)
        {
            float w = e.BoneWeights[off + k];
            if (w <= 0f) continue;
            int bind = e.BoneIndices[off + k];
            if ((uint)bind >= (uint)mats.Length) continue;
            var p = mats[bind] * rest;
            sx += p.X * w; sy += p.Y * w; sz += p.Z * w;
            wSum += w;
        }
        if (wSum > 1e-6f)
        {
            float inv = 1f / wSum;
            dst[v3] = sx * inv; dst[v3 + 1] = sy * inv; dst[v3 + 2] = sz * inv;
        }
        else
        {
            dst[v3] = rest.X; dst[v3 + 1] = rest.Y; dst[v3 + 2] = rest.Z;
        }
    }

    private static void Upload(GarmentEntry e)
    {
        if (e.Clone is null || e.Buffer is null) return;
        var pos = e.Sim.PositionsArray;
        RecomputeNormals(pos, e.Faces, e.Normals);
        StrandUpload.Write(e.Buffer, e.Layout, pos, e.Normals);
        RenderingServer.MeshSurfaceUpdateVertexRegion(e.Clone.GetRid(), e.Surface, 0, e.Buffer);
    }

    private static void RecomputeNormals(ReadOnlySpan<float> pos, int[] faces, float[] nrm)
    {
        Array.Clear(nrm);
        for (int f = 0; f < faces.Length; f += 3)
        {
            int i0 = faces[f] * 3, i1 = faces[f + 1] * 3, i2 = faces[f + 2] * 3;
            float ax = pos[i1] - pos[i0], ay = pos[i1 + 1] - pos[i0 + 1], az = pos[i1 + 2] - pos[i0 + 2];
            float bx = pos[i2] - pos[i0], by = pos[i2 + 1] - pos[i0 + 1], bz = pos[i2 + 2] - pos[i0 + 2];
            float nx = ay * bz - az * by;
            float ny = az * bx - ax * bz;
            float nz = ax * by - ay * bx;
            nrm[i0] += nx; nrm[i0 + 1] += ny; nrm[i0 + 2] += nz;
            nrm[i1] += nx; nrm[i1 + 1] += ny; nrm[i1 + 2] += nz;
            nrm[i2] += nx; nrm[i2 + 1] += ny; nrm[i2 + 2] += nz;
        }
        for (int i = 0; i < nrm.Length; i += 3)
        {
            float lenSq = nrm[i] * nrm[i] + nrm[i + 1] * nrm[i + 1] + nrm[i + 2] * nrm[i + 2];
            if (lenSq > 1e-12f)
            {
                float inv = 1f / MathF.Sqrt(lenSq);
                nrm[i] *= inv; nrm[i + 1] *= inv; nrm[i + 2] *= inv;
            }
            else
            {
                nrm[i] = 0f; nrm[i + 1] = 1f; nrm[i + 2] = 0f;
            }
        }
    }

    private static ArrayMesh CloneUncompressed(ArrayMesh src)
    {
        var clone = new ArrayMesh { BlendShapeMode = src.BlendShapeMode };
        for (int i = 0; i < src.GetBlendShapeCount(); i++) clone.AddBlendShape(src.GetBlendShapeName(i));
        for (int s = 0; s < src.GetSurfaceCount(); s++)
        {
            var arrays = src.SurfaceGetArrays(s);
            var fmt = src.SurfaceGetFormat(s);
            var blends = src.SurfaceGetBlendShapeArrays(s);
            clone.AddSurfaceFromArrays(src.SurfaceGetPrimitiveType(s), arrays, blends,
                                       new Godot.Collections.Dictionary(),
                                       fmt & ~Godot.Mesh.ArrayFormat.FlagCompressAttributes);
            clone.SurfaceSetMaterial(s, src.SurfaceGetMaterial(s));
            clone.SurfaceSetName(s, src.SurfaceGetName(s));
        }
        return clone;
    }

    private static IEnumerable<Node> Walk(Node n)
    {
        yield return n;
        foreach (var c in n.GetChildren()) foreach (var d in Walk(c)) yield return d;
    }

    public void Release()
    {
        SetEnabled(false);
        if (IsInstanceValid(this)) QueueFree();
    }
}
