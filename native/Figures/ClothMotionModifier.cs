using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Linq;
using System.Threading.Tasks;
using Godot;
using N = System.Numerics;

namespace AnimaNative.Figures;

/// <summary>
/// The cloth motion of ONE figure (the Godot half of <see cref="ClothMotion"/>): a <see cref="SkeletonModifier3D"/> under
/// the figure's skeleton that simulates every garment whose node carries <c>extras.garment.cloth</c>
/// (docs/schnittstellen-3d.md § A3a; the server decides which pieces and the fabric's numbers) against the figure's real
/// skin — the drawn body and the hidden body under the clothing (<c>body_under</c>, shown while the cloth moves).
///
/// Switched by the graphics option "Cloth physics" (<see cref="EnabledGlobal"/>, default off). A figure simulates only
/// on the full tier, while visible and within <see cref="NearM"/> of the camera, at most <see cref="MaxFigures"/> at
/// once (the nearest); otherwise every piece wears its template mesh again. The pieces are built once on a worker
/// thread (the welding, the graph and the holds take some 100 ms per piece); until then the figure stays as it was.
///
/// The simulated vertices are written back in BIND space (<see cref="ClothMotion.ToBind"/>), so each piece keeps its
/// skin, its materials and the passes sharing them; only its mesh is an uncompressed copy while simulated.
/// </summary>
public partial class ClothMotionModifier : SkeletonModifier3D
{
    /// <summary>The graphics option "Cloth physics" (<c>GraphicsPrefs.ClothPhysics</c>).</summary>
    public static bool EnabledGlobal { get; set; }
    /// <summary>The camera of this frame (<see cref="FigureManager"/> sets it); null = none known: no figure simulates.</summary>
    public static Vector3? Camera { get; set; }
    public const float NearM = 12f;
    public const int MaxFigures = 4;
    /// <summary>A root that moved further than this, or turned more than <see cref="JumpTurn"/>, in one frame jumped.</summary>
    public const float JumpM = 1.5f, JumpTurn = 1.0f;
    /// <summary>How far round each cloth point the skin is read as the collision surface.</summary>
    public const float BodyReachM = 0.12f;

    private static readonly Dictionary<ClothMotionModifier, float> Distances = new();
    private static ulong _rankedFrame = ulong.MaxValue;
    private static readonly HashSet<ClothMotionModifier> Live = new();

    private sealed class Piece
    {
        public required MeshInstance3D Mesh { get; init; }
        public required ArrayMesh Template { get; init; }
        public required Skin Skin { get; init; }
        public required ClothFabric Fabric { get; init; }
        public required N.Vector3[] Rest { get; init; }
        public required N.Vector3[] Normals { get; init; }
        public required int[] Bones { get; init; }
        public required float[] Weights { get; init; }
        public required int[] Faces { get; init; }
        public required ClothPart[] Parts { get; init; }
        public ClothMotion? Motion { get; set; }
        public ArrayMesh? Clone { get; set; }
        public byte[]? Buffer { get; set; }
        public StrandVertexLayout Layout { get; set; }
        public float[] Pos = Array.Empty<float>(), Nrm = Array.Empty<float>();
    }

    private readonly List<Piece> _pieces;
    private readonly Node3D _bodyRoot;
    private readonly MeshInstance3D _body;
    private readonly ArrayMesh? _underMesh;
    private MeshInstance3D? _under;
    private readonly SecondaryMotionModifier? _secondary;
    private readonly GarmentPushModifier? _push;
    private ClothBody? _collide;
    private Task? _build;
    private Task? _running;
    private List<Piece>? _pending;
    private double _late;
    private bool _shown;
    private N.Vector3 _origin;
    private float _yaw;
    private bool _placed;
    private readonly Stopwatch _clock = new();

    /// <summary>The world stands still: no step, the cloth stays as it is.</summary>
    public bool Frozen { get; set; }
    /// <summary>The figure is on the low tier: no simulation.</summary>
    public bool Far { get; set; }
    /// <summary>The check steps itself (<see cref="StepNow"/>).</summary>
    public bool Manual { get; set; }
    /// <summary>Solve on the calling thread and upload at once (the check); otherwise a worker solves while the frame runs.</summary>
    public bool Synchronous { get; set; }
    /// <summary>Main-thread time of the last step (matrices, the upload of the previous result).</summary>
    public double LastStepMs { get; private set; }
    /// <summary>The solver's time of the last finished step (on the worker unless <see cref="Synchronous"/>).</summary>
    public double LastSolveMs { get; private set; }
    /// <summary>How long the last step waited for the solve in flight (part of <see cref="LastStepMs"/>).</summary>
    public double LastWaitMs { get; private set; }
    /// <summary>Frames whose step waited for a solve still running (their time went to the next step).</summary>
    public int LateSteps { get; private set; }
    public int Steps { get; private set; }
    public string? BuildError { get; private set; }
    /// <summary>The simulated pieces: node name, fabric, particles, held particles (empty until built).</summary>
    public IReadOnlyList<(string Name, string Fabric, int Particles, int Held)> Pieces
        => _pieces.Where(p => p.Motion is not null).Select(p => (p.Mesh.Name.ToString(), p.Fabric.Fabric, p.Motion!.Particles, p.Motion.HeldCount)).ToList();
    public bool Simulating => _shown;
    /// <summary>The body and every piece are built (the worker finished).</summary>
    public bool Built => _collide is not null;
    /// <summary>Piece <paramref name="i"/>'s last output in bind space (x, y, z per vertex) and its template positions.</summary>
    public (float[] Out, N.Vector3[] Template) Output(int i) => (_pieces[i].Pos, _pieces[i].Rest);
    /// <summary>Piece <paramref name="i"/>'s mesh as drawn now and its simulated copy's vertex buffer (null while not shown).</summary>
    public (MeshInstance3D Mesh, ArrayMesh Template, ArrayMesh? Clone, StrandVertexLayout Layout) Drawn(int i)
        => (_pieces[i].Mesh, _pieces[i].Template, _pieces[i].Clone, _pieces[i].Layout);
    public bool BodyUnderShown => _under is { Visible: true };

    private ClothMotionModifier(List<Piece> pieces, Node3D bodyRoot, MeshInstance3D body, ArrayMesh? under,
                                SecondaryMotionModifier? secondary, GarmentPushModifier? push)
    {
        Name = "ClothMotion";
        _pieces = pieces;
        _bodyRoot = bodyRoot;
        _body = body;
        _underMesh = under;
        _secondary = secondary;
        _push = push;
    }

    /// <summary>The garment's cloth block of a node's <c>extras.garment.cloth</c>; null without one (it stays skinned).</summary>
    public static ClothFabric? FabricOf(Node node)
    {
        if (!node.HasMeta("extras") || node.GetMeta("extras").VariantType != Variant.Type.Dictionary) return null;
        var extras = node.GetMeta("extras").AsGodotDictionary();
        if (!extras.TryGetValue("garment", out var g) || g.VariantType != Variant.Type.Dictionary) return null;
        if (!g.AsGodotDictionary().TryGetValue("cloth", out var c) || c.VariantType != Variant.Type.Dictionary) return null;
        var d = c.AsGodotDictionary();
        double? Num(string key) => d.TryGetValue(key, out var v) && v.VariantType is Variant.Type.Float or Variant.Type.Int ? v.AsDouble() : null;
        string fabric = d.TryGetValue("fabric", out var f) && f.VariantType == Variant.Type.String ? f.AsString() : "";
        return ClothFabric.Of(fabric, Num("bend"), Num("friction"), Num("drag"), Num("settle"), Num("reach"),
            Num("body_reach"), Num("sleeve_reach"), Num("opening_band"), Num("seam"));
    }

    /// <summary>The modifier of a figure with at least one cloth piece and a skinned body; null otherwise.</summary>
    public static ClothMotionModifier? TryCreate(Node3D body, Skeleton3D skel, ArrayMesh? bodyUnder,
                                                 SecondaryMotionModifier? secondary, GarmentPushModifier? push)
    {
        var meshes = Walk(body).OfType<MeshInstance3D>().ToList();
        var pieces = new List<Piece>();
        foreach (var mi in meshes)
        {
            if (mi.Mesh is not ArrayMesh am || mi.Skin is not { } skin || am.GetSurfaceCount() != 1) continue;
            if (FabricOfAncestor(mi, body) is not { } fabric) continue;
            if (Arrays(am, skin, skel) is not { } a) continue;
            pieces.Add(new Piece
            {
                Mesh = mi, Template = am, Skin = skin, Fabric = fabric, Rest = a.Rest, Normals = a.Normals, Bones = a.Bones,
                Weights = a.Weights, Faces = a.Faces, Parts = a.Parts,
            });
        }
        if (pieces.Count == 0) return null;
        // the body: the largest skinned mesh that is no garment
        var bodyMesh = meshes.Where(m => m.Skin is not null && m.Mesh is ArrayMesh && GarmentPushModifier.KindOf(m, body) == "")
                             .OrderByDescending(m => VertexCount((ArrayMesh)m.Mesh)).FirstOrDefault();
        if (bodyMesh is null) return null;
        var mod = new ClothMotionModifier(pieces, body, bodyMesh, bodyUnder, secondary, push);
        skel.AddChild(mod);
        mod.KeepOrder();
        return mod;
    }

    private static ClothFabric? FabricOfAncestor(Node node, Node root)
    {
        for (var n = node; n is not null && n != root; n = n.GetParent())
            if (FabricOf(n) is { } f) return f;
        return null;
    }

    private static int VertexCount(ArrayMesh m)
    {
        int n = 0;
        for (int s = 0; s < m.GetSurfaceCount(); s++) n += m.SurfaceGetArrayLen(s);
        return n;
    }

    private sealed record MeshArrays(N.Vector3[] Rest, N.Vector3[] Normals, int[] Bones, float[] Weights, int[] Faces, ClothPart[] Parts);

    /// <summary>A one-surface skinned mesh's arrays in bind space, and each vertex's part by its dominant bind's bone.</summary>
    private static MeshArrays? Arrays(ArrayMesh am, Skin skin, Skeleton3D skel, int surface = 0)
    {
        if (am.SurfaceGetPrimitiveType(surface) != Mesh.PrimitiveType.Triangles) return null;
        var arrays = am.SurfaceGetArrays(surface);
        var v = arrays[(int)Mesh.ArrayType.Vertex].AsVector3Array();
        var nv = arrays[(int)Mesh.ArrayType.Normal].AsVector3Array();
        var bones = arrays[(int)Mesh.ArrayType.Bones].AsInt32Array();
        var weights = arrays[(int)Mesh.ArrayType.Weights].AsFloat32Array();
        var idx = arrays[(int)Mesh.ArrayType.Index];
        int[] faces = idx.VariantType == Variant.Type.PackedInt32Array ? idx.AsInt32Array() : Enumerable.Range(0, v.Length).ToArray();
        if (v.Length < 12 || faces.Length < 3 || nv.Length != v.Length || bones.Length == 0 || bones.Length != weights.Length
            || bones.Length % v.Length != 0) return null;
        int slots = bones.Length / v.Length;
        var rest = v.Select(p => new N.Vector3(p.X, p.Y, p.Z)).ToArray();
        var normals = nv.Select(p => new N.Vector3(p.X, p.Y, p.Z)).ToArray();
        var bindPart = new ClothPart[skin.GetBindCount()];
        for (int b = 0; b < bindPart.Length; b++)
        {
            string name = skin.GetBindName(b);
            int bone = name.Length > 0 ? skel.FindBone(name) : skin.GetBindBone(b);
            bindPart[b] = bone >= 0 ? ClothParts.Of(skel.GetBoneName(bone)) : ClothPart.Trunk;
        }
        var parts = new ClothPart[v.Length];
        for (int i = 0; i < v.Length; i++)
        {
            int best = 0;
            for (int k = 1; k < slots; k++) if (weights[i * slots + k] > weights[i * slots + best]) best = k;
            int bind = bones[i * slots + best];
            parts[i] = (uint)bind < (uint)bindPart.Length ? bindPart[bind] : ClothPart.Trunk;
        }
        return new MeshArrays(rest, normals, bones, weights, faces, parts);
    }

    /// <summary>After the secondary motion and the garment push, before the first-person head.</summary>
    public void KeepOrder()
    {
        if (GetParent() is not Skeleton3D skel) return;
        var fp = skel.GetChildren().OfType<FirstPersonBodyModifier>().FirstOrDefault();
        skel.MoveChild(this, -1);
        if (fp is not null) skel.MoveChild(fp, -1);
    }

    /// <summary>The next step starts every piece from its drape (a jump, a snap, an arrival).</summary>
    public void RequestReset() => _placed = false;

    public override void _ProcessModificationWithDelta(double delta)
    {
        if (!Manual) StepNow(delta);
    }

    /// <summary>Whether this figure simulates this frame (the option, its tier, its visibility, its rank by distance).</summary>
    private bool Wanted(Skeleton3D skel)
    {
        Distances.Remove(this);
        if (!EnabledGlobal || Far || Camera is not { } cam || !skel.IsVisibleInTree()) return false;
        float d = skel.GlobalPosition.DistanceTo(cam);
        if (d > NearM) return false;
        Distances[this] = d;
        ulong frame = Engine.GetProcessFrames();
        if (frame != _rankedFrame)
        {
            // the ranking of the distances known at this frame's first call (the others' are a frame old)
            _rankedFrame = frame;
            Live.Clear();
            foreach (var (m, _) in Distances.Where(e => IsInstanceValid(e.Key)).OrderBy(e => e.Value).Take(MaxFigures)) Live.Add(m);
        }
        return Live.Contains(this) || Live.Count < MaxFigures;
    }

    public void StepNow(double delta)
    {
        var skel = GetSkeleton();
        if (skel is null) return;
        if (!Wanted(skel)) { Show(false); return; }
        if (_collide is null)
        {
            if (BuildError is null && _build is null) StartBuild(skel);
            if (_build is { IsCompleted: true } done)
            {
                _build = null;
                if (done.Exception is { } e) BuildError = e.InnerException?.Message ?? e.Message;
            }
            if (_collide is null) return;
        }
        Show(true);
        if (Frozen || delta <= 0) return;
        // a solve slower than the frame never stalls it: this frame's time joins the next step
        if (!Synchronous && _running is { IsCompleted: false })
        {
            _late += delta;
            LateSteps++;
            return;
        }
        delta += _late;
        _late = 0;
        _clock.Restart();
        var xf = skel.GlobalTransform;
        var origin = new N.Vector3(xf.Origin.X, xf.Origin.Y, xf.Origin.Z);
        var axes = xf with { Origin = Vector3.Zero };
        float yaw = MathF.Atan2(xf.Basis.Z.X, xf.Basis.Z.Z);
        var shift = _placed ? origin - _origin : N.Vector3.Zero;
        float turn = _placed ? MathF.IEEERemainder(yaw - _yaw, MathF.Tau) : 0;
        bool fresh = !_placed || shift.Length() > JumpM || MathF.Abs(turn) > JumpTurn || delta > 0.25;
        if (fresh) { shift = N.Vector3.Zero; turn = 0; }
        _origin = origin;
        _yaw = yaw;
        var mats = new Dictionary<Skin, float[]>();
        float[] MatsOf(MeshInstance3D mi, Skin skin)
        {
            if (!mats.TryGetValue(skin, out var m)) mats[skin] = m = Matrices(mi, skin, skel, axes);
            return m;
        }
        var bodyMats = MatsOf(_body, _body.Skin!);
        var work = new List<(Piece Piece, float[] Mats)>();
        foreach (var p in _pieces)
            if (p.Motion is not null && p.Buffer is not null && p.Clone is not null && IsInstanceValid(p.Mesh)) work.Add((p, MatsOf(p.Mesh, p.Skin)));
        // the last frame's result goes up first: the solver works one frame behind, in bind space, so the cloth still
        // hangs on this frame's bones and only its swing is a frame old
        Finish();
        var body = _collide;
        float dt = (float)delta;
        void Solve()
        {
            var t = Stopwatch.StartNew();
            body.Pose(bodyMats, shift, fresh);
            foreach (var (p, m) in work)
            {
                if (fresh) p.Motion!.Reset();
                p.Motion!.Step(m, shift, turn, dt);
                p.Motion.ToBind(p.Pos, p.Nrm);
            }
            LastSolveMs = t.Elapsed.TotalMilliseconds;
        }
        _pending = work.Select(w => w.Piece).ToList();
        if (Synchronous) { Solve(); Finish(); }
        else _running = Task.Run(Solve);
        _placed = true;
        Steps++;
        LastStepMs = _clock.Elapsed.TotalMilliseconds;
    }

    /// <summary>Wait for the solve in flight and upload its result (nothing when none runs).</summary>
    public void Finish()
    {
        if (_running is { } running)
        {
            _running = null;
            var wait = Stopwatch.StartNew();
            try { running.Wait(); }
            catch (AggregateException e)
            {
                BuildError = "step: " + (e.InnerException?.Message ?? e.Message);
                _collide = null;
                _pending = null;
                Show(false);
                return;
            }
            LastWaitMs = wait.Elapsed.TotalMilliseconds;
        }
        if (_pending is not { } done) return;
        _pending = null;
        foreach (var p in done)
        {
            if (p.Buffer is null || p.Clone is null || !IsInstanceValid(p.Mesh)) continue;
            StrandUpload.Write(p.Buffer, p.Layout, p.Pos, p.Nrm);
            RenderingServer.MeshSurfaceUpdateVertexRegion(p.Clone.GetRid(), 0, 0, p.Buffer);
            // every skin reference has its own skeleton on the RenderingServer: each piece's must re-skin
            Reskin(p.Mesh);
        }
    }

    /// <summary>Each bind's skin matrix as world axes about the skeleton's origin, 12 floats row major: the secondary
    /// motion's exact matrix when it stepped this frame, else the bone's global pose times the bind pose.</summary>
    private float[] Matrices(MeshInstance3D mi, Skin skin, Skeleton3D skel, Transform3D axes)
    {
        int n = skin.GetBindCount();
        var outM = new float[n * 12];
        Overview.Affine[]? exact = _secondary is { FreshRig: true } s ? s.LastSkins.FirstOrDefault(e => e.Mesh == mi).Skin : null;
        for (int b = 0; b < n; b++)
        {
            Transform3D t;
            if (exact is not null && b < exact.Length) t = SecondaryMotionModifier.ToTransform(exact[b]);
            else
            {
                string name = skin.GetBindName(b);
                int bone = name.Length > 0 ? skel.FindBone(name) : skin.GetBindBone(b);
                t = bone >= 0 ? skel.GetBoneGlobalPose(bone) * skin.GetBindPose(b) : Transform3D.Identity;
            }
            t = axes * t;
            int o = b * 12;
            outM[o] = t.Basis.X.X; outM[o + 1] = t.Basis.Y.X; outM[o + 2] = t.Basis.Z.X; outM[o + 3] = t.Origin.X;
            outM[o + 4] = t.Basis.X.Y; outM[o + 5] = t.Basis.Y.Y; outM[o + 6] = t.Basis.Z.Y; outM[o + 7] = t.Origin.Y;
            outM[o + 8] = t.Basis.X.Z; outM[o + 9] = t.Basis.Y.Z; outM[o + 10] = t.Basis.Z.Z; outM[o + 11] = t.Origin.Z;
        }
        return outM;
    }

    /// <summary>The body (drawn + hidden under the clothing) and every piece, built on a worker thread.</summary>
    private void StartBuild(Skeleton3D skel)
    {
        var bodySkin = _body.Skin!;
        var parts = new List<MeshArrays>();
        for (int s = 0; s < ((ArrayMesh)_body.Mesh).GetSurfaceCount(); s++)
            if (Arrays((ArrayMesh)_body.Mesh, bodySkin, skel, s) is { } a) parts.Add(a);
        if (_underMesh is not null)
            for (int s = 0; s < _underMesh.GetSurfaceCount(); s++)
                if (Arrays(_underMesh, bodySkin, skel, s) is { } a) parts.Add(a);
        if (parts.Count == 0) { BuildError = "no readable body surface"; return; }
        var pieces = _pieces.ToList();
        _build = Task.Run(() =>
        {
            var rest = parts.SelectMany(a => a.Rest).ToArray();
            var normals = parts.SelectMany(a => a.Normals).ToArray();
            int slots = parts.Max(a => a.Bones.Length / a.Rest.Length);
            var bones = new int[rest.Length * slots];
            var weights = new float[rest.Length * slots];
            int at = 0;
            foreach (var a in parts)
            {
                int k = a.Bones.Length / a.Rest.Length;
                for (int v = 0; v < a.Rest.Length; v++, at++)
                    for (int j = 0; j < k; j++) { bones[at * slots + j] = a.Bones[v * k + j]; weights[at * slots + j] = a.Weights[v * k + j]; }
            }
            var cloth = pieces.SelectMany(p => p.Rest).ToList();
            var body = ClothBody.Build(rest, normals, bones, weights, cloth, BodyReachM)
                       ?? throw new InvalidOperationException("no body near the cloth");
            foreach (var p in pieces)
                p.Motion = new ClothMotion(p.Fabric, new ClothSkin(p.Rest, p.Normals, p.Bones, p.Weights, true), p.Faces, p.Parts, body);
            // layers: wherever one piece lies over another, the lower keeps under it
            foreach (var a in pieces) foreach (var b in pieces) if (a != b) a.Motion!.WornUnder(b.Motion!);
            _collide = body;
        });
    }

    /// <summary>The pose shapes of this body: told of every mesh swap, in the same frame.</summary>
    public PoseShapeDriver? PoseShapes { get; set; }

    /// <summary>Swap every piece to its simulated copy (and show the body under the clothing), or back.</summary>
    private void Show(bool on)
    {
        if (on == _shown) return;
        if (!on)
        {
            // a solve in flight writes into the copies' arrays: it ends first, its result is dropped
            try { _running?.Wait(); } catch (AggregateException) { }
            _running = null;
            _pending = null;
        }
        _shown = on;
        foreach (var p in _pieces)
        {
            if (!IsInstanceValid(p.Mesh)) continue;
            if (on)
            {
                p.Clone ??= Uncompressed(p.Template);
                int n = p.Clone.SurfaceGetArrayLen(0);
                var fmt = (RenderingServer.ArrayFormat)(ulong)p.Clone.SurfaceGetFormat(0);
                p.Layout = new StrandVertexLayout(n,
                    (int)RenderingServer.MeshSurfaceGetFormatOffset(fmt, n, (int)Mesh.ArrayType.Vertex),
                    (int)RenderingServer.MeshSurfaceGetFormatVertexStride(fmt, n),
                    (int)RenderingServer.MeshSurfaceGetFormatOffset(fmt, n, (int)Mesh.ArrayType.Normal),
                    (int)RenderingServer.MeshSurfaceGetFormatNormalTangentStride(fmt, n));
                p.Buffer = RenderingServer.MeshGetSurface(p.Clone.GetRid(), 0)["vertex_data"].AsByteArray();
                p.Pos = new float[n * 3];
                p.Nrm = new float[n * 3];
                if (p.Motion is { } m && m.Mesh.Count != n) { p.Motion = null; BuildError = $"{p.Mesh.Name}: vertex count changed"; }
                p.Mesh.Mesh = p.Clone;
                _push?.Exclude(p.Mesh, true);
            }
            else
            {
                p.Mesh.Mesh = p.Template;
                _push?.Exclude(p.Mesh, false);
                p.Clone = null;
                p.Buffer = null;
            }
        }
        if (on && _under is null && _underMesh is not null && _body.GetParent() is Node3D parent)
        {
            _under = new MeshInstance3D
            {
                Name = "body_under", Mesh = _underMesh, Skin = _body.Skin, Transform = _body.Transform,
                CastShadow = _body.CastShadow, Layers = _body.Layers,
            };
            parent.AddChild(_under);
            _under.Skeleton = _under.GetPathTo(GetSkeleton()!);
        }
        PoseShapes?.MeshesSwapped();
        if (_under is not null) _under.Visible = on;
        _placed = false;
    }

    /// <summary>The renderer re-skins a mesh only when its skeleton changed (<c>FigureSurface.Reskin</c>).</summary>
    private static void Reskin(MeshInstance3D mi)
    {
        if (mi.GetSkinReference() is not { } reference) return;
        var rid = reference.GetSkeleton();
        if (!rid.IsValid || RenderingServer.SkeletonGetBoneCount(rid) <= 0) return;
        RenderingServer.SkeletonBoneSetTransform(rid, 0, RenderingServer.SkeletonBoneGetTransform(rid, 0));
    }

    /// <summary>The piece's own copy, uncompressed (the layout <see cref="StrandUpload"/> writes), without blend shapes,
    /// with its material and name, and room for the cloth to move off the bind box.</summary>
    private static ArrayMesh Uncompressed(ArrayMesh src)
    {
        var clone = new ArrayMesh();
        clone.AddSurfaceFromArrays(src.SurfaceGetPrimitiveType(0), src.SurfaceGetArrays(0), null,
                                   new Godot.Collections.Dictionary(), src.SurfaceGetFormat(0) & ~Mesh.ArrayFormat.FlagCompressAttributes);
        clone.SurfaceSetMaterial(0, src.SurfaceGetMaterial(0));
        clone.SurfaceSetName(0, src.SurfaceGetName(0));
        var box = src.GetAabb();
        clone.CustomAabb = box.Grow(0.5f);
        return clone;
    }

    private static IEnumerable<Node> Walk(Node n)
    {
        yield return n;
        foreach (var c in n.GetChildren()) foreach (var d in Walk(c)) yield return d;
    }

    public void Release()
    {
        Show(false);
        Distances.Remove(this);
        Live.Remove(this);
        if (_under is not null && IsInstanceValid(_under)) _under.QueueFree();
        if (IsInstanceValid(this)) QueueFree();
    }
}
