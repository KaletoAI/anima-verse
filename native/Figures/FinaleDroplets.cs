using System;
using System.Collections.Generic;
using AnimaNative.Effects;
using AnimaNative.Orders;
using AnimaNative.Overview;
using Godot;

namespace AnimaNative.Figures;

/// <summary>
/// Renders and steps one active <c>"droplets"</c> <see cref="FinaleEffect"/>:
/// flying droplets in one <see cref="MultiMeshInstance3D"/> (small spheres stretched along velocity), landed ones in a
/// second <see cref="MultiMeshInstance3D"/> (flattened ellipsoids re-placed each frame from their bone's current global
/// pose or the rest plane), sharing a <see cref="StandardMaterial3D"/> (<c>roughness = 1 − gloss·0.9</c>,
/// <c>metallic = 0</c>, high specular, alpha transparency driven by per-instance colour alpha).
///
/// Runs in the secondary pass (high process priority + deferred flush behind <c>Skeleton3D</c>'s modifier update) so
/// emitter bones and collision capsules are read on the current frame's final poses. Frees every resource and node it
/// created once finished or when its location is unmounted.
/// </summary>
public partial class FinaleDroplets : Node3D
{
    private sealed class FigureColliderCache
    {
        public Node3D? Body;
        public Skeleton3D? Skel;
        public CollisionPayload? Payload;
        public CollisionBinding? Binding;
        public List<BoundCapsule> Filtered = new();
        public readonly Dictionary<string, int> BoneIndices = new(StringComparer.Ordinal);
        public int LastSecSteps = -1;
        public bool UseSecRig;
    }

    private readonly FigureManager _manager;
    private readonly string _emitterName;
    private readonly string _emitterBoneName;
    private readonly double _finaleDurationS;
    private readonly string _locationId;
    private readonly int? _locationGeneration;
    private readonly HashSet<string> _sceneFigures;
    private readonly Dictionary<string, FigureColliderCache> _caches = new(StringComparer.Ordinal);
    private readonly List<DropletCollider> _colliders = new();
    private readonly Func<DropletBone, Affine?> _boneWorldLookup;

    private StandardMaterial3D? _material;
    private SphereMesh? _mesh;
    private MultiMesh? _flyingMultiMesh;
    private MultiMesh? _stuckMultiMesh;
    private MultiMeshInstance3D? _flyingNode;
    private MultiMeshInstance3D? _stuckNode;

    private bool _firstStep = true;
    private bool _deferredQueued;
    private bool _hasPendingStep;
    private double _pendingDt;
    private bool _released;

    public DropletSim Sim { get; }
    public bool IsReleased => _released;

    internal FinaleDroplets(FigureManager manager, string emitterName, string emitterBoneName, string finaleId,
                            double finaleDurationS, FinaleEffect effect, DropletBudget budget, int effectIndex,
                            IEnumerable<string> sceneFigures, string locationId, int? locationGeneration)
    {
        Name = $"FinaleDroplets_{emitterName}_{finaleId}".ValidateNodeName();
        ProcessPriority = 1000;

        _manager = manager;
        _emitterName = emitterName;
        _emitterBoneName = emitterBoneName;
        _finaleDurationS = finaleDurationS;
        _locationId = locationId;
        _locationGeneration = locationGeneration;
        _sceneFigures = new HashSet<string>(sceneFigures, StringComparer.Ordinal) { emitterName };
        _boneWorldLookup = ResolveBoneWorld;

        Sim = new DropletSim(finaleId, effect, emitterName, budget, effectIndex);

        int capacity = Math.Clamp(effect.PulsesS.Count * effect.Count, 1, DropletSim.MaxLiveDroplets);
        var (cr, cg, cb) = DropletSim.ParseHexRgb(effect.Color);
        _material = new StandardMaterial3D
        {
            AlbedoColor = new Color((float)cr, (float)cg, (float)cb, 1f),
            Roughness = (float)Math.Clamp(1.0 - effect.Gloss * 0.9, 0.0, 1.0),
            Metallic = 0f,
            MetallicSpecular = 0.9f,
            Transparency = BaseMaterial3D.TransparencyEnum.Alpha,
            VertexColorUseAsAlbedo = true,
        };
        _mesh = new SphereMesh
        {
            Radius = 1f,
            Height = 2f,
            RadialSegments = 12,
            Rings = 6,
        };
        _flyingMultiMesh = new MultiMesh
        {
            TransformFormat = MultiMesh.TransformFormatEnum.Transform3D,
            UseColors = true,
            Mesh = _mesh,
            InstanceCount = capacity,
            VisibleInstanceCount = 0,
        };
        _stuckMultiMesh = new MultiMesh
        {
            TransformFormat = MultiMesh.TransformFormatEnum.Transform3D,
            UseColors = true,
            Mesh = _mesh,
            InstanceCount = capacity,
            VisibleInstanceCount = 0,
        };
        _flyingNode = new MultiMeshInstance3D
        {
            Name = "Flying",
            Multimesh = _flyingMultiMesh,
            MaterialOverride = _material,
            CastShadow = GeometryInstance3D.ShadowCastingSetting.Off,
            Visible = false,
        };
        _stuckNode = new MultiMeshInstance3D
        {
            Name = "Stuck",
            Multimesh = _stuckMultiMesh,
            MaterialOverride = _material,
            CastShadow = GeometryInstance3D.ShadowCastingSetting.Off,
            Visible = false,
        };
        AddChild(_flyingNode);
        AddChild(_stuckNode);
    }

    /// <summary>
    /// Find <paramref name="boneName"/> on <paramref name="skel"/>: exact name first, then normalised bone name
    /// (<see cref="BoneNames.Norm"/>, covering Godot's <c>mixamorig_</c> import spelling of <c>mixamorig:</c>).
    /// </summary>
    public static int ResolveBone(Skeleton3D skel, string boneName)
    {
        if (string.IsNullOrEmpty(boneName))
            return -1;
        int exact = skel.FindBone(boneName);
        if (exact >= 0)
            return exact;
        string want = BoneNames.Norm(boneName);
        if (want.Length == 0)
            return -1;
        int count = skel.GetBoneCount();
        for (int i = 0; i < count; i++)
        {
            if (BoneNames.Norm(skel.GetBoneName(i)) == want)
                return i;
        }
        return -1;
    }

    public override void _Process(double delta)
    {
        if (_released || !_manager.AutoTick)
            return;
        double stepDt = _firstStep ? 0.0 : delta;
        _firstStep = false;
        _pendingDt = _hasPendingStep ? _pendingDt + stepDt : stepDt;
        _hasPendingStep = true;
        if (!_deferredQueued)
        {
            _deferredQueued = true;
            Callable.From(FlushDeferredStep).CallDeferred();
        }
    }

    /// <summary>Used by manual ticks (<c>AutoTick == false</c>) after all figures have been posed in <c>Tick</c>.</summary>
    internal void StepManual(double delta)
    {
        if (_released)
            return;
        double stepDt = _firstStep ? 0.0 : delta;
        _firstStep = false;
        StepNow(stepDt, _manager.WorldFrozen);
    }

    private void FlushDeferredStep()
    {
        _deferredQueued = false;
        if (_released || !_hasPendingStep)
            return;
        double dt = _pendingDt;
        _pendingDt = 0.0;
        _hasPendingStep = false;
        StepNow(dt, _manager.WorldFrozen);
    }

    /// <summary>
    /// Execute one secondary-pass step: verify location mount, read final posed bones and capsules of all scene
    /// figures, step <see cref="Sim"/>, and update both <see cref="MultiMesh"/> buffers.
    /// </summary>
    public void StepNow(double dt, bool frozen)
    {
        if (_released)
            return;

        if (!_manager.IsLocationStillMounted(_locationId, _locationGeneration))
        {
            Release();
            return;
        }

        // Keep track of any additional actors that joined the emitter's current scene run.
        _manager.CollectSceneMembers(_emitterName, _sceneFigures);

        // Refresh pose/collider caches for all participating figures still on the map.
        _colliders.Clear();
        double lowestRootY = double.PositiveInfinity;
        foreach (string actor in _sceneFigures)
        {
            if (!_manager.Figures.TryGetValue(actor, out var fig) || !IsInstanceValid(fig))
            {
                _caches.Remove(actor);
                continue;
            }
            double rootY = (fig.IsInsideTree() ? fig.GlobalPosition : fig.Position).Y;
            if (rootY < lowestRootY)
                lowestRootY = rootY;
            RefreshFigure(fig);
        }

        // Check emitter availability and whether an active finale was aborted before its duration ended.
        Affine emitterWorld = Affine.Identity;
        if (_manager.Figures.TryGetValue(_emitterName, out var emitter) && IsInstanceValid(emitter))
        {
            Visible = !emitter.Hidden;
            if (!Sim.AllPulsesFired && !frozen && emitter.Finale?.Id != Sim.FinaleId
                && Sim.ElapsedRealS + dt < _finaleDurationS - 1e-6)
            {
                Sim.StopPulses();
            }
            if (!Sim.AllPulsesFired)
            {
                if (ResolveBoneWorld(new DropletBone(_emitterName, _emitterBoneName)) is { } posed)
                    emitterWorld = posed;
                else
                    Sim.StopPulses();
            }
        }
        else
        {
            Sim.StopPulses();
        }

        double fallbackY = double.IsFinite(lowestRootY) ? lowestRootY : 0.0;
        Sim.Step(dt, frozen, emitterWorld, _colliders, _boneWorldLookup, fallbackY);

        if (Sim.IsFinished)
        {
            Release();
            return;
        }

        UploadMultiMeshes();
    }

    private void RefreshFigure(Figure fig)
    {
        if (fig.Skeleton is not { } skel || !IsInstanceValid(skel) || fig.Body is not { } body || !IsInstanceValid(body))
        {
            _caches.Remove(fig.CharacterName);
            return;
        }

        if (!_caches.TryGetValue(fig.CharacterName, out var cache))
            _caches[fig.CharacterName] = cache = new FigureColliderCache();

        if (!ReferenceEquals(cache.Body, body) || !ReferenceEquals(cache.Skel, skel) || !ReferenceEquals(cache.Payload, fig.Collision))
        {
            cache.Body = body;
            cache.Skel = skel;
            cache.Payload = fig.Collision;
            cache.BoneIndices.Clear();
            cache.LastSecSteps = -1;
            cache.Binding = fig.Collision is not null
                ? CollisionBinding.Bind(fig.Collision, StrandHairModifier.BodyJoints(body, skel), Affine.Identity)
                : null;
            cache.Filtered = cache.Binding is not null
                ? PartnerContact.PartnerCapsules(false, cache.Binding.Capsules, c => c.Capsule.Region)
                : new List<BoundCapsule>();
        }

        if (fig.Secondary is { Manual: false } sec && sec.Steps > 0 && sec.Steps != cache.LastSecSteps)
        {
            cache.LastSecSteps = sec.Steps;
            cache.UseSecRig = true;
        }
        else
        {
            cache.UseSecRig = false;
        }

        if (cache.Binding is null || cache.Filtered.Count == 0)
            return;

        Affine skelWorld = SecondaryMotionModifier.ToAffine(skel.IsInsideTree() ? skel.GlobalTransform : skel.Transform);
        cache.Binding.Update(bone => BoneWorldOf(fig, skel, skelWorld, cache.UseSecRig, bone), Affine.Identity, Affine.Identity);

        int boneCount = skel.GetBoneCount();
        for (int i = 0; i < cache.Filtered.Count; i++)
        {
            var bc = cache.Filtered[i];
            int boneIdx = bc.Ja.Node;
            if (boneIdx < 0 || boneIdx >= boneCount)
                continue;
            string boneName = skel.GetBoneName(boneIdx);
            cache.BoneIndices.TryAdd(boneName, boneIdx);
            string id = fig.CharacterName + ":" + bc.Capsule.Id;
            _colliders.Add(new DropletCollider(id, new DropletBone(fig.CharacterName, boneName), bc.Now));
        }
    }

    private Affine? ResolveBoneWorld(DropletBone target)
    {
        if (!_manager.Figures.TryGetValue(target.Figure, out var fig) || !IsInstanceValid(fig)
            || fig.Skeleton is not { } skel || !IsInstanceValid(skel))
            return null;

        _caches.TryGetValue(target.Figure, out var cache);
        int idx;
        if (cache is not null && ReferenceEquals(cache.Skel, skel))
        {
            if (!cache.BoneIndices.TryGetValue(target.Bone, out idx))
            {
                idx = ResolveBone(skel, target.Bone);
                cache.BoneIndices[target.Bone] = idx;
            }
        }
        else
        {
            idx = ResolveBone(skel, target.Bone);
        }

        if (idx < 0 || idx >= skel.GetBoneCount())
            return null;

        Affine skelWorld = SecondaryMotionModifier.ToAffine(skel.IsInsideTree() ? skel.GlobalTransform : skel.Transform);
        bool useSec = cache is not null && ReferenceEquals(cache.Skel, skel) && cache.UseSecRig;
        return BoneWorldOf(fig, skel, skelWorld, useSec, idx);
    }

    private static Affine BoneWorldOf(Figure fig, Skeleton3D skel, Affine skelWorld, bool useSecRig, int boneIndex)
    {
        if (useSecRig && fig.Secondary is { } sec && boneIndex >= 0 && boneIndex < sec.Rig.Count)
            return sec.Rig.World[boneIndex];
        return skelWorld.Times(SecondaryMotionModifier.ToAffine(skel.GetBoneGlobalPose(boneIndex)));
    }

    private void UploadMultiMeshes()
    {
        if (_flyingMultiMesh is null || _stuckMultiMesh is null || _flyingNode is null || _stuckNode is null)
            return;

        float radius = (float)Sim.Effect.SizeM;

        var flying = Sim.Flying;
        int flyCount = Math.Min(flying.Count, _flyingMultiMesh.InstanceCount);
        _flyingMultiMesh.VisibleInstanceCount = flyCount;
        _flyingNode.Visible = flyCount > 0;
        for (int i = 0; i < flyCount; i++)
        {
            var f = flying[i];
            _flyingMultiMesh.SetInstanceTransform(i, FlyingTransform(f.Position, f.Velocity, radius));
            _flyingMultiMesh.SetInstanceColor(i, Colors.White);
        }

        var stuck = Sim.Stuck;
        int maxStuck = _stuckMultiMesh.InstanceCount;
        int written = 0;
        for (int i = 0; i < stuck.Count && written < maxStuck; i++)
        {
            var s = stuck[i];
            Affine boneXf = Affine.Identity;
            if (s.Bone is { } b)
            {
                if (ResolveBoneWorld(b) is not { } found)
                    continue;
                boneXf = found;
            }
            V3 pos = s.Bone is not null ? boneXf.Apply(s.LocalPosition) : s.LocalPosition;
            V3 nrm = s.Bone is not null ? DropletSim.TransformNormal(boneXf, s.LocalNormal) : s.LocalNormal;
            _stuckMultiMesh.SetInstanceTransform(written, StuckTransform(pos, nrm, radius));
            _stuckMultiMesh.SetInstanceColor(written, new Color(1f, 1f, 1f, (float)s.Alpha));
            written++;
        }
        _stuckMultiMesh.VisibleInstanceCount = written;
        _stuckNode.Visible = written > 0;
    }

    private static Transform3D FlyingTransform(V3 pos, V3 vel, float radius)
    {
        var origin = new Vector3((float)pos.X, (float)pos.Y, (float)pos.Z);
        double speed = vel.Length();
        if (speed <= 1e-4)
            return new Transform3D(Basis.FromScale(new Vector3(radius, radius, radius)), origin);
        var yAxis = new Vector3((float)(vel.X / speed), (float)(vel.Y / speed), (float)(vel.Z / speed));
        float stretch = (float)Math.Clamp(1.0 + speed * 0.35, 1.0, 2.5);
        float perp = 1f / Mathf.Sqrt(stretch);
        Vector3 refUp = Mathf.Abs(yAxis.Y) < 0.99f ? Vector3.Up : Vector3.Right;
        Vector3 xAxis = refUp.Cross(yAxis).Normalized();
        Vector3 zAxis = xAxis.Cross(yAxis);
        var basis = new Basis(xAxis * (radius * perp), yAxis * (radius * stretch), zAxis * (radius * perp));
        return new Transform3D(basis, origin);
    }

    private static Transform3D StuckTransform(V3 pos, V3 normal, float radius)
    {
        var nVec = new Vector3((float)normal.X, (float)normal.Y, (float)normal.Z);
        Vector3 yAxis = nVec.LengthSquared() > 1e-8f ? nVec.Normalized() : Vector3.Up;
        Vector3 refUp = Mathf.Abs(yAxis.Y) < 0.99f ? Vector3.Up : Vector3.Right;
        Vector3 xAxis = refUp.Cross(yAxis).Normalized();
        Vector3 zAxis = xAxis.Cross(yAxis);
        float rNormal = radius * 0.35f;
        float rTangent = radius * 1.45f;
        var basis = new Basis(xAxis * rTangent, yAxis * rNormal, zAxis * rTangent);
        var origin = new Vector3((float)pos.X, (float)pos.Y, (float)pos.Z) + yAxis * (rNormal * 0.5f);
        return new Transform3D(basis, origin);
    }

    public override void _ExitTree() => ReleaseResourcesOnly();

    /// <summary>Free every resource and node created by this effect and remove it from the manager.</summary>
    public void Release()
    {
        if (_released)
            return;
        ReleaseResourcesOnly();
        _manager.RemoveFinaleDroplets(this);
        if (IsInstanceValid(this))
        {
            if (IsInsideTree())
                QueueFree();
            else
                Free();
        }
    }

    private void ReleaseResourcesOnly()
    {
        if (_released)
            return;
        _released = true;
        Sim.Clear();
        _caches.Clear();
        _colliders.Clear();

        if (_flyingNode is not null && IsInstanceValid(_flyingNode))
        {
            _flyingNode.Multimesh = null;
            _flyingNode.MaterialOverride = null;
        }
        if (_stuckNode is not null && IsInstanceValid(_stuckNode))
        {
            _stuckNode.Multimesh = null;
            _stuckNode.MaterialOverride = null;
        }
        if (_flyingMultiMesh is not null)
        {
            _flyingMultiMesh.Mesh = null;
            _flyingMultiMesh.Dispose();
            _flyingMultiMesh = null;
        }
        if (_stuckMultiMesh is not null)
        {
            _stuckMultiMesh.Mesh = null;
            _stuckMultiMesh.Dispose();
            _stuckMultiMesh = null;
        }
        _mesh?.Dispose();
        _mesh = null;
        _material?.Dispose();
        _material = null;
    }
}
