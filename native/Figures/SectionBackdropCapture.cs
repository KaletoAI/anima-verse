using System;
using System.Collections.Generic;
using System.Threading.Tasks;
using Godot;

namespace AnimaNative.Figures;

/// <summary>
/// Takes the section view's backdrop (<see cref="SectionBackdrop"/>): ONE still, side-on picture of the receiving figure
/// only, orthographic on the section plane (<see cref="SectionBackdropShot"/>), lit normally, the whole figure. It renders
/// into its own <see cref="SubViewport"/> with its own world, the figure's meshes as <see cref="RenderingServer"/>
/// instances that share the meshes and hold a FROZEN copy of the skinning (each skin bind's global pose × bind pose at
/// the moment of the request), so the picture shows exactly the pose the shot was planned on. Once the picture is read
/// back it is inked on the CPU (<see cref="SectionBackdrop.Ink"/>), kept as an <see cref="ImageTexture"/>, and the
/// viewport, the instances and the skeleton copies are freed — only what this node created, never the figure's own.
/// A failure (no meshes, nothing rendered — a headless run) leaves no picture; the drawing is unchanged.
/// The arms of the copy hang (<see cref="FrozenPose"/>): the upper arms point down along the trunk with everything below
/// them in its rest pose, so no hand or arm of the pose lies in front of the face or the part. The same node takes the
/// part picture (§ A1.10 part <c>capture</c>): a shot from <see cref="SectionBackdrop.PlanPart"/> with its slab near and far
/// planes, cut out around the part's axis after inking (<see cref="SectionBackdrop.CutPart"/>); only its measured outline
/// (<see cref="Profile"/>) is used, the picture itself is never drawn.
/// </summary>
public sealed partial class SectionBackdropCapture : Node
{
    public enum CaptureState { Idle, Pending, Ready, Failed }

    /// <summary>The ink of the outline (a dark, warm brown, like the drawing's strokes).</summary>
    public static readonly (byte R, byte G, byte B) InkColor = (0x2a, 0x16, 0x1c);
    private const int MaxFrames = 6;
    /// <summary>How far a hanging arm leans out from the trunk (share of the trunk's down per unit of down).</summary>
    public const float HangOut = 0.2f;

    private SectionPartCut? _cut;
    private IReadOnlyList<V3>? _keep;
    /// <summary>A bone counts as one of the kept joints within this distance (metres).</summary>
    public const double KeepJointM = 0.004;

    /// <summary>With kept joints: how many bones were kept (the rest collapsed onto the first joint); 0 otherwise.</summary>
    public int KeptBones { get; private set; }

    /// <summary>A part picture's measured half-width along it once ready (<see cref="SectionBackdrop.MeasureProfile"/>); null otherwise.</summary>
    public SectionPartOutline? Profile { get; private set; }

    private readonly List<Rid> _instances = new();
    private readonly List<Rid> _skeletons = new();
    private SubViewport? _viewport;
    private Camera3D? _camera;
    private int _generation;

    public CaptureState Status { get; private set; } = CaptureState.Idle;
    /// <summary>What the picture belongs to (the caller's key: channel, receiver, part owner); "" while idle.</summary>
    public string Key { get; private set; } = "";
    /// <summary>The rectangle (drawing metres) the picture covers, from the request on.</summary>
    public SectionBackdropShot? Shot { get; private set; }
    /// <summary>The inked picture once <see cref="CaptureState.Ready"/>.</summary>
    public ImageTexture? Texture { get; private set; }
    /// <summary>The largest distance (px) between where the capture camera projects the shot's opening and two far corners
    /// of its rectangle and where <see cref="SectionBackdrop.PixelOfWorld"/> puts them (NaN before a request).</summary>
    public double ProjectionErrorPx { get; private set; } = double.NaN;
    /// <summary>Live RenderingServer instances / skeleton copies this node holds (0 once a capture has finished).</summary>
    public int LiveInstances => _instances.Count;
    public int LiveSkeletons => _skeletons.Count;
    /// <summary>Where the capture camera puts the request's probe points (picture px; empty without probes).</summary>
    public IReadOnlyList<(double X, double Y)> ProbePx { get; private set; } = Array.Empty<(double, double)>();
    /// <summary>The smallest distance (metres, in the picture plane) between a joint of a hanging arm and the head bone;
    /// NaN when the rig has no arms or head.</summary>
    public double ArmClearanceM { get; private set; } = double.NaN;

    public SectionBackdropCapture() { Name = "SectionBackdrop"; }

    /// <summary>Drop the picture and any capture in flight.</summary>
    public void Clear()
    {
        _generation++;
        FreeCapture();
        Texture?.Dispose();
        Texture = null;
        Shot = null;
        Key = "";
        Status = CaptureState.Idle;
        ProjectionErrorPx = double.NaN;
        ArmClearanceM = double.NaN;
        ProbePx = Array.Empty<(double, double)>();
        _cut = null;
        _keep = null;
        KeptBones = 0;
        Profile = null;
    }

    /// <summary>
    /// Start taking the picture of <paramref name="figure"/> for <paramref name="shot"/> (any earlier one is dropped); a
    /// <paramref name="cut"/> cuts the inked picture out around a part. <paramref name="probes"/> (world points) are
    /// projected by the capture camera into <see cref="ProbePx"/>.
    /// </summary>
    public void Request(string key, Figure figure, SectionBackdropShot shot, SectionPartCut? cut = null, IReadOnlyList<V3>? probes = null,
        IReadOnlyList<V3>? keepJoints = null)
    {
        Clear();
        Key = key;
        Shot = shot;
        _cut = cut;
        _keep = keepJoints;
        Status = CaptureState.Pending;
        int generation = _generation;
        if (!Begin(figure, shot, probes))
        {
            FreeCapture();
            Status = CaptureState.Failed;
            return;
        }
        _ = Finish(generation);
    }

    private static Vector3 G(V3 v) => new((float)v.X, (float)v.Y, (float)v.Z);

    /// <summary>The capture camera of a shot: orthographic, the picture's height its size, on the plane's normal.</summary>
    public static void Configure(Camera3D camera, SectionBackdropShot shot)
    {
        camera.Projection = Camera3D.ProjectionType.Orthogonal;
        camera.KeepAspect = Camera3D.KeepAspectEnum.Height;
        camera.Size = (float)(2.0 * shot.HalfHeightM);
        camera.Near = (float)shot.NearM;
        camera.Far = (float)shot.FarM;
        camera.Transform = new Transform3D(new Basis(G(shot.Right), G(shot.Up), G(shot.Back)), G(shot.CameraPosition));
    }

    private bool Begin(Figure figure, SectionBackdropShot shot, IReadOnlyList<V3>? probes)
    {
        if (!IsInsideTree()) return false;
        var meshes = new List<MeshInstance3D>();
        Collect(figure, meshes);
        if (meshes.Count == 0) return false;

        _viewport = new SubViewport
        {
            Name = "BackdropViewport",
            OwnWorld3D = true,
            TransparentBg = true,
            Size = new Vector2I(shot.WidthPx, shot.HeightPx),
            Msaa3D = Godot.Viewport.Msaa.Msaa4X,
            HandleInputLocally = false,
            GuiDisableInput = true,
            RenderTargetUpdateMode = SubViewport.UpdateMode.Once,
        };
        var env = new Godot.Environment
        {
            BackgroundMode = Godot.Environment.BGMode.ClearColor,
            AmbientLightSource = Godot.Environment.AmbientSource.Color,
            AmbientLightColor = new Color(0.86f, 0.80f, 0.82f),
            AmbientLightEnergy = 0.55f,
            ReflectedLightSource = Godot.Environment.ReflectionSource.Disabled,
            TonemapMode = Godot.Environment.ToneMapper.Linear,
        };
        _camera = new Camera3D { Name = "BackdropCamera", Current = true, Environment = env };
        _viewport.AddChild(_camera);
        Configure(_camera, shot);
        // A key light from the front-top of the picture plane, a soft fill from below.
        var key = new DirectionalLight3D { Name = "Key", LightEnergy = 1.0f, ShadowEnabled = false };
        key.Transform = new Transform3D(Basis.LookingAt(-G(shot.Back * 0.75 + shot.Up * 0.55 - shot.Right * 0.35).Normalized(), G(shot.Up)), Vector3.Zero);
        var fill = new DirectionalLight3D { Name = "Fill", LightEnergy = 0.3f, ShadowEnabled = false };
        fill.Transform = new Transform3D(Basis.LookingAt(-G(shot.Back * 0.8 - shot.Up * 0.5 + shot.Right * 0.3).Normalized(), G(shot.Up)), Vector3.Zero);
        _viewport.AddChild(key);
        _viewport.AddChild(fill);
        AddChild(_viewport);

        // The camera against the plan: the opening and two far corners of the rectangle.
        double err = 0;
        foreach (var p in new[]
                 {
                     shot.Opening,
                     shot.Opening + shot.Right * shot.MinX + shot.Up * shot.MaxY,
                     shot.Opening + shot.Right * shot.MaxX + shot.Up * shot.MinY,
                 })
        {
            var got = _camera.UnprojectPosition(G(p));
            var (wx, wy) = SectionBackdrop.PixelOfWorld(shot, p);
            err = Math.Max(err, Math.Sqrt((got.X - wx) * (got.X - wx) + (got.Y - wy) * (got.Y - wy)));
        }
        ProjectionErrorPx = err;
        if (probes is not null)
        {
            var px = new List<(double, double)>(probes.Count);
            foreach (var p in probes)
            {
                var got = _camera.UnprojectPosition(G(p));
                px.Add((got.X, got.Y));
            }
            ProbePx = px;
        }

        World3D? world = _viewport.FindWorld3D() ?? _viewport.World3D;
        if (world is null || !world.Scenario.IsValid) return false;
        var copies = new Dictionary<ulong, Rid>();
        var poses = new Dictionary<ulong, Transform3D[]>();
        foreach (var mi in meshes)
        {
            if (mi.Mesh is not { } mesh || !mesh.GetRid().IsValid) continue;
            Rid inst = RenderingServer.InstanceCreate2(mesh.GetRid(), world.Scenario);
            if (!inst.IsValid) continue;
            _instances.Add(inst);
            if (FrozenSkeleton(mi, copies, poses, shot) is { } skel) RenderingServer.InstanceAttachSkeleton(inst, skel);
            RenderingServer.InstanceSetTransform(inst, mi.IsInsideTree() ? mi.GlobalTransform : Detached(mi));
            RenderingServer.InstanceGeometrySetCastShadowsSetting(inst, RenderingServer.ShadowCastingSetting.Off);
            RenderingServer.InstanceSetExtraVisibilityMargin(inst, 4.0f);
            for (int b = 0; b < mi.GetBlendShapeCount(); b++)
                RenderingServer.InstanceSetBlendShapeWeight(inst, b, mi.GetBlendShapeValue(b));
            if (mi.MaterialOverride is { } mo) RenderingServer.InstanceGeometrySetMaterialOverride(inst, mo.GetRid());
            for (int s = 0; s < mi.GetSurfaceOverrideMaterialCount(); s++)
                if (mi.GetSurfaceOverrideMaterial(s) is { } sm) RenderingServer.InstanceSetSurfaceOverrideMaterial(inst, s, sm.GetRid());
        }
        return _instances.Count > 0;
    }

    /// <summary>
    /// A skeleton RID holding the skinning of <paramref name="mi"/> as it stands now: per skin bind the bone's global pose
    /// (forced up to date by the skeleton) times the bind pose — what the figure's own skeleton uploads for that skin.
    /// One copy per (skeleton, skin) pair; null for an unskinned mesh.
    /// </summary>
    private Rid? FrozenSkeleton(MeshInstance3D mi, Dictionary<ulong, Rid> copies, Dictionary<ulong, Transform3D[]> poses, SectionBackdropShot shot)
    {
        if (mi.GetNodeOrNull(mi.Skeleton) is not Skeleton3D skel) return null;
        if (!poses.TryGetValue(skel.GetInstanceId(), out var pose))
        {
            if (_keep is { Count: > 0 } keep)
            {
                pose = KeptPose(skel, keep, out int kept);
                KeptBones = Math.Max(KeptBones, kept);
            }
            else
            {
                pose = FrozenPose(skel, out double clearance, shot);
                if (double.IsFinite(clearance)) ArmClearanceM = double.IsFinite(ArmClearanceM) ? Math.Min(ArmClearanceM, clearance) : clearance;
            }
            poses[skel.GetInstanceId()] = pose;
        }
        var skin = mi.Skin;
        ulong key = skel.GetInstanceId() ^ ((ulong)(skin?.GetInstanceId() ?? 0) << 1);
        if (copies.TryGetValue(key, out var existing)) return existing;
        int binds = skin?.GetBindCount() ?? skel.GetBoneCount();
        if (binds <= 0) return null;
        Rid copy = RenderingServer.SkeletonCreate();
        RenderingServer.SkeletonAllocateData(copy, binds, false);
        for (int i = 0; i < binds; i++)
        {
            int bone;
            Transform3D bind;
            if (skin is null)
            {
                bone = i;
                bind = skel.GetBoneGlobalRest(i).AffineInverse();
            }
            else
            {
                bone = skin.GetBindBone(i);
                if (bone < 0) bone = skel.FindBone(skin.GetBindName(i));
                bind = skin.GetBindPose(i);
            }
            var xf = bone >= 0 && bone < pose.Length ? pose[bone] * bind : Transform3D.Identity;
            RenderingServer.SkeletonBoneSetTransform(copy, i, xf);
        }
        _skeletons.Add(copy);
        copies[key] = copy;
        return copy;
    }

    /// <summary>
    /// The pose the copy is frozen in (skeleton space): every bone's global pose now, except the arms. Each upper arm
    /// (<c>leftarm</c> / <c>rightarm</c>) keeps its shoulder joint but is laid from its rest pose under the shoulder as it is
    /// now, turned so that it points down the trunk (hips − head) leaning <see cref="HangOut"/> outwards; every bone below it
    /// follows in its rest pose (a straight arm, an open hand). <paramref name="clearanceM"/> is the smallest distance of
    /// the joints below the shoulder joint (elbow, wrist, fingers) from the head bone in the shot's plane (NaN without arms
    /// or head); the shoulder joint itself stays where the pose has it.
    /// </summary>
    public static Transform3D[] FrozenPose(Skeleton3D skel, out double clearanceM, SectionBackdropShot shot)
    {
        clearanceM = double.NaN;
        int n = skel.GetBoneCount();
        var gl = new Transform3D[n];
        for (int i = 0; i < n; i++) gl[i] = skel.GetBoneGlobalPose(i);
        int hips = -1, head = -1, neck = -1;
        var arms = new List<int>();
        for (int i = 0; i < n; i++)
        {
            switch (BoneNames.Norm(skel.GetBoneName(i)))
            {
                case "hips": hips = i; break;
                case "head": head = i; break;
                case "neck": neck = i; break;
                case "leftarm" or "rightarm": arms.Add(i); break;
            }
        }
        if (hips < 0 || head < 0 || arms.Count == 0) return gl;
        var down = gl[hips].Origin - gl[head].Origin;
        if (down.LengthSquared() < 1e-8f) return gl;
        down = down.Normalized();
        var mid = neck >= 0 ? gl[neck].Origin : gl[head].Origin;
        var moved = new List<int>();
        foreach (int a in arms)
        {
            int parent = skel.GetBoneParent(a);
            var g0 = (parent >= 0 ? gl[parent] : Transform3D.Identity) * skel.GetBoneRest(a);
            var kids = skel.GetBoneChildren(a);
            if (kids.Length == 0) continue;
            var along = (g0 * skel.GetBoneRest(kids[0])).Origin - g0.Origin;
            if (along.LengthSquared() < 1e-10f) continue;
            var side = g0.Origin - mid;
            side -= down * side.Dot(down);
            var target = (down + (side.LengthSquared() > 1e-10f ? side.Normalized() * HangOut : Vector3.Zero)).Normalized();
            var turn = new Quaternion(along.Normalized(), target);
            gl[a] = new Transform3D(new Basis(turn) * g0.Basis, g0.Origin);
            Repose(skel, gl, a, moved);
        }
        if (moved.Count == 0) return gl;
        var world = skel.IsInsideTree() ? skel.GlobalTransform : Detached(skel);
        var headW = world * gl[head].Origin;
        double best = double.PositiveInfinity;
        var right = G(shot.Right);
        var up = G(shot.Up);
        foreach (int b in moved)
        {
            var d = world * gl[b].Origin - headW;
            double dx = d.Dot(right), dy = d.Dot(up);
            best = Math.Min(best, Math.Sqrt(dx * dx + dy * dy));
        }
        clearanceM = best;
        return gl;
    }

    /// <summary>
    /// The pose of a part picture: the bones at <paramref name="keep"/> (world points, within <see cref="KeepJointM"/>) and
    /// every bone below them keep their pose now; every other bone is collapsed onto the first kept joint (zero basis), so
    /// what is skinned only to the rest of the body vanishes and what is shared with it tapers into the root. No bone kept
    /// (a rig the joints do not match): the pose now, unchanged.
    /// </summary>
    public static Transform3D[] KeptPose(Skeleton3D skel, IReadOnlyList<V3> keep, out int kept)
    {
        int n = skel.GetBoneCount();
        var gl = new Transform3D[n];
        for (int i = 0; i < n; i++) gl[i] = skel.GetBoneGlobalPose(i);
        kept = 0;
        var world = skel.IsInsideTree() ? skel.GlobalTransform : Detached(skel);
        var keepSet = new bool[n];
        int first = -1;
        double firstD = double.PositiveInfinity;
        for (int i = 0; i < n; i++)
        {
            var p = world * gl[i].Origin;
            for (int k = 0; k < keep.Count; k++)
            {
                double d = (new V3(p.X, p.Y, p.Z) - keep[k]).Length();
                if (d > KeepJointM) continue;
                keepSet[i] = true;
                if (k == 0 && d < firstD) { firstD = d; first = i; }
            }
        }
        for (int i = 0; i < n; i++)
            if (keepSet[i]) MarkBelow(skel, keepSet, i);
        for (int i = 0; i < n; i++) if (keepSet[i]) kept++;
        if (kept == 0) return gl;
        var at = first >= 0 ? gl[first].Origin : world.AffineInverse() * G(keep[0]);
        var collapsed = new Transform3D(new Basis(Vector3.Zero, Vector3.Zero, Vector3.Zero), at);
        for (int i = 0; i < n; i++)
            if (!keepSet[i]) gl[i] = collapsed;
        return gl;
    }

    private static void MarkBelow(Skeleton3D skel, bool[] set, int bone)
    {
        foreach (int c in skel.GetBoneChildren(bone))
        {
            if (set[c]) continue;
            set[c] = true;
            MarkBelow(skel, set, c);
        }
    }

    private static void Repose(Skeleton3D skel, Transform3D[] gl, int bone, List<int> moved)
    {
        foreach (int c in skel.GetBoneChildren(bone))
        {
            gl[c] = gl[bone] * skel.GetBoneRest(c);
            moved.Add(c);
            Repose(skel, gl, c, moved);
        }
    }

    private async Task Finish(int generation)
    {
        for (int frame = 0; frame < MaxFrames; frame++)
        {
            await ToSignal(RenderingServer.Singleton, RenderingServer.SignalName.FramePostDraw);
            if (generation != _generation) return;
            if (_viewport is null || !IsInstanceValid(_viewport) || Shot is not { } shot) break;
            using var image = _viewport.GetTexture()?.GetImage();
            if (image is null || image.IsEmpty())
            {
                _viewport.RenderTargetUpdateMode = SubViewport.UpdateMode.Once;
                continue;
            }
            if (image.GetFormat() != Image.Format.Rgba8) image.Convert(Image.Format.Rgba8);
            var data = image.GetData();
            bool any = false;
            for (int i = 3; i < data.Length && !any; i += 4) any = data[i] >= 128;
            if (!any)
            {
                _viewport.RenderTargetUpdateMode = SubViewport.UpdateMode.Once;
                continue;
            }
            int w = image.GetWidth(), h = image.GetHeight();
            var inked = SectionBackdrop.Ink(data, w, h, InkColor);
            if (_cut is { } cut)
            {
                SectionBackdrop.CutPart(inked, w, h, shot, cut);
                Profile = SectionBackdrop.MeasureProfile(inked, w, h, shot, cut);
            }
            using var done = Image.CreateFromData(w, h, false, Image.Format.Rgba8, inked);
            Texture = ImageTexture.CreateFromImage(done);
            Status = CaptureState.Ready;
            FreeCapture();
            return;
        }
        if (generation != _generation) return;
        FreeCapture();
        Status = CaptureState.Failed;
    }

    private void FreeCapture()
    {
        foreach (var rid in _instances) if (rid.IsValid) RenderingServer.FreeRid(rid);
        _instances.Clear();
        foreach (var rid in _skeletons) if (rid.IsValid) RenderingServer.FreeRid(rid);
        _skeletons.Clear();
        if (_viewport is not null && IsInstanceValid(_viewport))
        {
            if (_camera is not null && IsInstanceValid(_camera)) _camera.Environment = null;
            if (_viewport.GetParent() == this) RemoveChild(_viewport);
            _viewport.QueueFree();
        }
        _viewport = null;
        _camera = null;
    }

    /// <summary>The visible meshes under the figure's body (the receiving figure only).</summary>
    private static void Collect(Figure figure, List<MeshInstance3D> into)
    {
        if (!IsInstanceValid(figure) || figure.Body is not { } body || !IsInstanceValid(body)) return;
        if (body.IsInsideTree() ? !body.IsVisibleInTree() : !body.Visible) return;
        Walk(body, into);
    }

    private static void Walk(Node node, List<MeshInstance3D> into)
    {
        if (!IsInstanceValid(node) || (node is Node3D n3 && !n3.Visible)) return;
        if (node is MeshInstance3D mi && mi.Mesh is not null && !mi.HasMeta(World.SubmergedGhost.Meta))
            into.Add(mi);
        foreach (Node child in node.GetChildren()) Walk(child, into);
    }

    private static Transform3D Detached(Node3D node)
    {
        var xf = Transform3D.Identity;
        for (Node? cur = node; cur is Node3D n3; cur = cur.GetParent()) xf = n3.Transform * xf;
        return xf;
    }

    public override void _ExitTree() => Clear();
}
