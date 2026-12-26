using System;
using System.Collections.Generic;
using System.Linq;
using AnimaNative.Overview;
using AnimaNative.Scatter;
using Godot;

namespace AnimaNative.Figures;

/// <summary>
/// One character on the map. The node sits at the figure's FEET (the browser's NPC root) in world metres, turned to its
/// facing; its body is either the character's GLB (scaled to its height, with an AnimationPlayer carrying the WHOLE
/// retargeted clip library along its set chain, one action per kind plus the browser's synonym aliases), an FBX animal
/// with its own takes, a fallback-pool model or the portrait sprite. A model without any action (a clip-less animal rig,
/// an unrigged mesh, rig <c>none</c>) moves procedurally like the browser's <c>isStatic</c> figure: walking swings the
/// detected leg chains and bobs, standing breathes (<see cref="ProceduralGait"/>, Task 34).
///
/// It WALKS like the browser's NPC (Task 30, npcs.ts <c>Npc</c> + figures.ts <c>Figure</c>): the 1 Hz placement writes
/// the goal (<see cref="Target"/>), the stations of a room change (<see cref="Waypoints"/>) and a guided stair climb
/// (<see cref="Ride"/>); <see cref="FigureManager"/> steps it every frame through <see cref="NpcWalk"/>. The yaw eases
/// ×10/s towards the last asked direction (<see cref="FaceTowards"/>), the clip follows the ground word
/// (<see cref="Play"/>).
/// </summary>
public partial class Figure : Node3D
{
    /// <summary>The server's answer for the model: not asked yet, a model, none (404 / no url), a transient failure.</summary>
    public enum ModelAnswer { Unknown, Ready, None, Failed }

    public const double WalkSpeed = 0.2;   // m/s

    public string CharacterName { get; }
    /// <summary>The model_sig the current body was loaded for (null = none / placeholder without a store).</summary>
    public string? LoadedSig { get; set; }
    public string? WantedSig { get; set; }
    /// <summary>The row's <c>model_rev</c> (null = absent) and the <c>model.model_rev</c> the body was loaded with (null = none).</summary>
    public string? WantedRev { get; set; }
    public string? LoadedRev { get; set; }
    public bool Loading { get; set; }
    /// <summary>A load failed transiently and a retry is scheduled (30 s, the browser's <c>setTimeout</c>).</summary>
    public bool RetryPending { get; set; }
    /// <summary>The wanted tier failed to load; a timer asks for it again (<c>FigureManager.SyncTier</c>).</summary>
    public bool TierRetryPending { get; set; }
    public double HeightM { get; set; } = FigureManager.DefaultHeightM;
    /// <summary>
    /// The radius of the figure's avoidance agent (plan E3 Task 11, <see cref="AnimaNative.Orders.AvoidanceClamp.RadiusOf"/>):
    /// a human 0.25 m, an animal half the larger side of its footprint, set when its model is placed.
    /// </summary>
    public double AvoidanceRadiusM { get; set; } = AnimaNative.Orders.AvoidanceClamp.HumanRadiusM;
    /// <summary>The character's set chain (<c>animation_sets</c>, the last non-empty one, like <c>setCharacterSets</c>).</summary>
    public IReadOnlyList<string> Sets { get; set; } = Array.Empty<string>();
    /// <summary>The wanted distance tier (view state) and the tier/URL of the body on screen.</summary>
    public FigureTier WantedTier { get; set; } = FigureTier.Full;
    public FigureTier LoadedTier { get; set; } = FigureTier.Full;
    public string? LoadedUrl { get; set; }
    /// <summary>Library kind → the set its file came from (the set chain's choice), for the check and the log.</summary>
    public IReadOnlyDictionary<string, string> ClipSets { get; set; } = new Dictionary<string, string>();
    /// <summary>Keys of the library clips this figure's template binds (the plan), and the estimated memory of the ones it
    /// holds itself so far (fitted, not shared: keys × <see cref="FigureTemplates.KeyBytes"/>).</summary>
    public long ClipKeys { get; set; }
    public long ClipBytes => ClipBytesOf?.Invoke() ?? 0;
    public Func<long>? ClipBytesOf { get; set; }

    /// <summary>
    /// Asks the template for a planned action that is not fitted yet (Task 35b, <see cref="TemplateClips.Request"/>): true
    /// when it is in the player's library now; null = every action is there already (own takes, no library).
    /// </summary>
    public Func<string, bool>? FitClip { get; set; }
    /// <summary>Clip tracks bound on this figure's skeleton (every kind of its library).</summary>
    public int BoundTracks { get; set; }
    /// <summary>Library kinds this humanoid figure could not bind (<c>missingClipKinds</c>) — it plays a stand-in.</summary>
    public int UnboundClips { get; set; }

    /// <summary>The body is a model (GLB or FBX), not the portrait.</summary>
    public bool IsGlb { get; private set; }

    /// <summary>What the server said about this character's model (figures.ts <c>apiModels</c> + <c>firstAttemptFailed</c>).</summary>
    public ModelAnswer Api { get; set; } = ModelAnswer.Unknown;
    /// <summary>The row's <c>avatar_url</c> (the portrait picture) and whether it is the player's avatar (gold pointer).</summary>
    public string AvatarUrl { get; set; } = "";
    public bool IsAvatar { get; set; }
    /// <summary>The portrait sprite while the figure has no model at all (null otherwise).</summary>
    public Portrait? Portrait { get; private set; }
    /// <summary>The fallback-pool model the body comes from (Soldier / Xbot / Robot), null otherwise.</summary>
    public string? PoolModel { get; private set; }
    /// <summary>A pool model's own height (the manifest's), which the body is scaled to instead of the character's.</summary>
    public double? PoolHeight { get; private set; }

    /// <summary>The height the name tag anchors on (<c>tagAnchorY(figure?.height ?? null)</c>): none for a portrait.</summary>
    public double? TagHeight => Portrait is not null ? null : PoolHeight ?? HeightM;

    /// <summary>Wear the portrait sprite (no model at all).</summary>
    public void SetPortrait(Portrait portrait)
    {
        SetBody(portrait.Root, false, null, null);
        portrait.Root.Position = Vector3.Zero;   // a sprite never drops into the ground (no clip, npcs.ts' sprite branch)
        Portrait = portrait;
        PoolModel = null;
        PoolHeight = null;
    }

    /// <summary>Mark the current body as a fallback-pool model of <paramref name="height"/> m.</summary>
    public void MarkPool(string model, double height)
    {
        PoolModel = model;
        PoolHeight = height;
    }
    public AnimationPlayer? Player { get; private set; }
    public Skeleton3D? Skeleton { get; private set; }
    public Node3D? Body { get; private set; }
    /// <summary>The body's underwater ghost (<c>figure.ghost</c>), made with the body, built on the first submersion.</summary>
    public World.SubmergedGhost? Ghost { get; private set; }

    // ---- walking state (npcs.ts Npc) ---------------------------------------------------------------------------------

    /// <summary>The goal the figure walks to (<c>npc.target</c>): the placement's point, y included.</summary>
    public Vector3 Target { get; set; }
    /// <summary>The stations left on the way (<c>npc.waypoints</c>): doors, stair landings, lift stops.</summary>
    public List<Vector3> Waypoints { get; } = new();
    /// <summary>The guided stair climb while one runs (<c>npc.ride</c>, stairs.ts <c>StairRide</c>); null = none.</summary>
    public Scene.StairRide? Ride { get; set; }
    /// <summary>The ground pace of the next step (<c>npc.pace</c>): 1 for every figure the server drives.</summary>
    public double Pace { get; set; } = 1;
    /// <summary>The player holds the run key (<c>npc.sprint</c>): the player-driven figure only, handed in with the goal
    /// like <see cref="Pace"/> and reset with it. Running still needs ground that allows it.</summary>
    public bool Sprint { get; set; }
    /// <summary>The payload says the character is under way (<c>npc.travelling</c>): it walks without the run boost.</summary>
    public bool Travelling { get; set; }
    /// <summary>
    /// Plan E4 Task 6: a FOREIGN avatar's walk between its event reports (<c>pos_report</c>, <see cref="RemoteWalk"/>);
    /// null for every other figure, and while a place, an interaction, an order or a journey places it.
    /// </summary>
    public RemoteWalkState? Remote { get; set; }
    /// <summary>Task 43: this figure owns its route line, attached to the manager in world-map coordinates.</summary>
    public TravelLine? TravelLine { get; internal set; }
    /// <summary>Task 43: route identity, clamped five-metre trim bucket, and sampled height revision.</summary>
    public string TravelKey { get; internal set; } = "";
    /// <summary>Task 43: cumulative geometry builds; unchanged keys and empty tails allocate no buffers.</summary>
    public int TravelLineBuilds { get; internal set; }

    /// <summary>
    /// Task 43: drop the figure-owned geometry and material on a route change, arrival or removal. Hide immediately;
    /// deferred node deletion releases its resources safely even while the manager's tree is exiting.
    /// </summary>
    internal void DropTravelLine()
    {
        if (IsInstanceValid(TravelLine)) { TravelLine!.Visible = false; TravelLine.QueueFree(); }
        TravelLine = null;
        TravelKey = "";
    }

    public override void _ExitTree() => DropTravelLine();
    /// <summary>The last frame moved the figure (<c>plan.moving</c>) and, moving, ran.</summary>
    public bool Moving { get; private set; }
    public bool Running { get; private set; }
    /// <summary>The ground word the last frame stood on (the movement type: walk_run / walk / swim / crawl).</summary>
    public string Movement { get; private set; } = FigureClips.WalkRun;
    /// <summary>The body's drop under the root (the ground's sink while the ground names the clip, figures.ts <c>setClipDrop</c>).</summary>
    public double Drop { get; private set; }
    public string Rule { get; set; } = "";
    /// <summary>The actual placement surface; ignored while walking.</summary>
    public string SurfaceGroup { get; set; } = "ground";
    /// <summary>The standing facing (world direction, y ignored): a seat's marker or the movement target; null = none.</summary>
    public Vector3? Face { get; set; }
    /// <summary>A seat's lean in degrees (<c>setLean(tilt, roll)</c>, Euler YXZ like the browser's root); null = upright.</summary>
    public (double Tilt, double Roll)? Lean { get; set; }
    /// <summary>
    /// A spot kept after a stand-up (npcs.ts <c>npc.settle</c>, standSettle.ts): the server point it was taken against
    /// and the figure's offset from it; null = the figure walks to the server's point.
    /// </summary>
    public (P2 Server, P2 Offset)? Settle { get; set; }
    /// <summary>The placement hides the figure (another storey, a closed interior).</summary>
    public bool Hidden { get; private set; }

    /// <summary>The root's yaw now and the yaw it eases to (figures.ts <c>root.rotation.y</c> / <c>targetYaw</c>: south, π).</summary>
    public double Yaw { get; private set; }
    public double TargetYaw { get; private set; } = Math.PI;

    public Figure(string name)
    {
        CharacterName = name;
        Name = ("Fig_" + name.Replace(' ', '_')).ValidateNodeName();
    }

    /// <summary>
    /// <c>faceTowards(dir, snap)</c>: the yaw of <paramref name="dir"/> (<see cref="NpcWalk.FacingYaw"/>; too short =
    /// nothing) becomes the target; <paramref name="snap"/> turns the body at once. While a holding bridge runs
    /// (<see cref="HoldsFacing"/>) the turn is only remembered — snap included — and eased into once it has ended.
    /// </summary>
    public void FaceTowards(Vector3 dir, bool snap = false)
    {
        if (NpcWalk.FacingYaw(new Vec3(dir.X, dir.Y, dir.Z)) is not { } yaw) return;
        if (HoldsFacing)
        {
            _pendingYaw = yaw;
            return;
        }
        TargetYaw = yaw;
        if (snap) Yaw = yaw;
        ApplyRotation();
    }

    /// <summary><c>setYaw(yaw)</c>: the root's absolute target yaw; only remembered while a holding bridge runs.</summary>
    public void SetYaw(double yaw)
    {
        if (HoldsFacing)
        {
            _pendingYaw = yaw;
            return;
        }
        TargetYaw = yaw;
    }

    /// <summary>Keep the current root yaw across <see cref="UpdateFigure"/> while photo / free-camera mode holds the avatar.</summary>
    internal void HoldYaw()
    {
        _pendingYaw = null;
        TargetYaw = Yaw;
    }

    /// <summary>
    /// Put the figure at <paramref name="at"/> (a snap: the first placement, a view change) — stations and climb dropped,
    /// goal = the point (npcs.ts <c>update</c>'s <c>st.snap</c> branch).
    /// </summary>
    public void SnapTo(Vector3 at)
    {
        if (_pairFixDelta is not null) DropPairFix();   // the snap replaces the position: nothing to take back off it
        Position = at;
        Target = at;
        Waypoints.Clear();
        Ride = null;
        ResetSecondaryMotion();   // npcs.ts: every placement snap / arrival / first sync resets the secondary motion
    }

    /// <summary>The frame's motion outcome (the manager's step): moving, running, the ground word.</summary>
    public void SetMotion(bool moving, bool running, string movement)
    {
        Moving = moving;
        Running = moving && running;
        Movement = movement;
    }

    /// <summary>
    /// The root's rotation: the eased yaw, and the seat's lean as X (tilt) and Z (roll) in Godot's default Euler order
    /// YXZ — the browser's <c>rotation.order = 'YXZ'</c>.
    /// </summary>
    public void ApplyRotation()
    {
        var lean = Lean ?? (0, 0);
        var previous = _rootEuler;
        var rotation = new Vector3((float)(lean.Tilt * Math.PI / 180), (float)Yaw, (float)(lean.Roll * Math.PI / 180));
        _rootEuler = rotation;
        // A pair fix premultiplies its turn onto the root's own rotation (npcs.ts applyPairFix: the outer root's quaternion
        // over the figure's yaw); Godot's FromEuler is YXZ like Rotation.
        if (_pairFixDelta is null) Rotation = rotation;
        else Quaternion = (PairTurn * Quaternion.FromEuler(rotation)).Normalized();
        if ((HeightCorrectionM != 0 || HorizontalCorrection != default)
            && (previous.X != rotation.X || previous.Z != rotation.Z)) ApplyBody();
    }

    /// <summary>The yaw/lean Euler (YXZ) of the root WITHOUT a pair fix — what the calibration of <see cref="ApplyBody"/> reads.</summary>
    private Vector3 _rootEuler;
    /// <summary>The turn a pair/group half's stored role turn premultiplies onto the root (identity = none).</summary>
    public Quaternion PairTurn { get; private set; } = Quaternion.Identity;
    private Vector3? _pairFixDelta;
    /// <summary>
    /// figures.ts <c>pairHipsBind[1]</c>: the bind hips height over the feet in the root frame (the body anchored and scaled) —
    /// the fallback pivot height of a role turn (<see cref="RoleTurn.FixPivot"/> with (0, this, 0)) when
    /// <see cref="PairHipsAt"/> returns null; the body height × 0.53 without a hips bone, like
    /// <c>rigHipsHeight(inst) ?? height * 0.53</c>.
    /// </summary>
    public double PairHipsBindY { get; private set; }

    // ---- pair height (scene-render pairHeight.ts / pairHeightPose.ts, owner decision 2026-11-25) -----------------------

    private (string Clip, double Offset, bool[] Planted)? _pairHeight;
    private double _pairHeightWeight;
    private PairHeightPose? _pairHeightMod;
    private Skeleton3D? _pairHeightSkel;

    /// <summary>
    /// figures.ts <c>setPairHeight</c>: the constant vertical offset (metres, + = up) this figure's hips take while pair half
    /// <paramref name="clipName"/> plays, with the legs the IK holds ([left, right]); 0 = none. Set by the pair tick every
    /// frame; applied in <see cref="UpdateFigure"/> with the half's crossfade weight, so it fades with the clip transition.
    /// </summary>
    public void SetPairHeight(string clipName, double offsetM, bool[] planted)
    {
        if (!(offsetM != 0 && double.IsFinite(offsetM)))
        {
            if (_pairHeight is { } cur && cur.Clip == clipName) _pairHeight = null;
            return;
        }
        if (_pairHeight is not { } was || was.Clip != clipName) _pairHeightWeight = 0;
        _pairHeight = (clipName, offsetM, planted);
    }

    /// <summary>The offset as applied this frame (offset × weight; 0 = none) — the check reads it.</summary>
    public double PairHeightShown { get; private set; }
    /// <summary>
    /// figures.ts <c>pairBodyNow</c>: the hips height and the legs [left, right] in world metres as the bones stand now
    /// (<see cref="PairHeightPose"/>'s rig); null without a skeleton, hips or a complete leg pair.
    /// </summary>
    public (double HipsM, PairLeg[] Legs)? PairBodyNow()
    {
        if (Skeleton is not { } skel) return null;
        if (_pairHeightMod is null || _pairHeightSkel != skel)
        {
            _pairHeightSkel = skel;
            _pairHeightMod = PairHeightPose.TryCreate(skel);
        }
        if (_pairHeightMod is not { } rig) return null;
        var g = skel.GlobalTransform;
        V3 W(int bone) { var o = (g * skel.GetBoneGlobalPose(bone)).Origin; return new V3(o.X, o.Y, o.Z); }
        var legs = new PairLeg[rig.Legs.Count];
        for (int i = 0; i < legs.Length; i++)
        {
            if (rig.Legs[i] is not { } l) return null;
            legs[i] = new PairLeg(W(l.Upper), W(l.Lower), W(l.Foot));
        }
        return (W(rig.Hips).Y, legs);
    }

    /// <summary>
    /// figures.ts <c>snapshotPose</c>: the root's transform and every bone pose as they are now; the returned call puts
    /// them all back exactly — the pair-height loop sample leaves the frame as it found it. Null without a skeleton.
    /// </summary>
    public Action? SnapshotPairPose()
    {
        if (Skeleton is not { } skel) return null;
        var root = Transform;
        int n = skel.GetBoneCount();
        var p = new Vector3[n];
        var q = new Quaternion[n];
        var s = new Vector3[n];
        for (int i = 0; i < n; i++) { p[i] = skel.GetBonePosePosition(i); q[i] = skel.GetBonePoseRotation(i); s[i] = skel.GetBonePoseScale(i); }
        return () =>
        {
            Transform = root;
            if (!IsInstanceValid(skel)) return;
            for (int i = 0; i < n; i++) { skel.SetBonePosePosition(i, p[i]); skel.SetBonePoseRotation(i, q[i]); skel.SetBonePoseScale(i, s[i]); }
        };
    }

    private readonly Dictionary<string, (Animation Anim, (int Track, Animation.TrackType Type, int Bone)[] Tracks)> _sampleTracks = new(StringComparer.Ordinal);

    /// <summary>The loaded length of pair half <paramref name="clipName"/> (seconds); 0 when it is not bound.</summary>
    public double PairClipDuration(string clipName)
        => Player is { } p && HasAction(clipName) && EnsureClip(clipName) && p.HasAnimation(clipName) ? p.GetAnimation(clipName).Length : 0;

    private readonly Dictionary<string, (Animation Anim, int Track, int Parent)> _pairHipsTracks = new(StringComparer.Ordinal);

    /// <summary>
    /// The hips point of pair half <paramref name="clipName"/> at clip time <paramref name="t"/> (seconds, clamped to the
    /// clip) in this figure's root frame — the body as it hangs under the root now (scale, height correction, shift),
    /// without the pair fix and without what the pose modifiers add. It is the point a role turn is about: the preview
    /// lowers the ROOT by the clip's hips drop, so its pivot root + hipsBind is the hips of that frame; here the root
    /// stays on the ground and the drop is in the hips position track. Null without a skeleton, the clip, a hips bone
    /// or a position track of it (a clip whose hips never move in position has no drop either).
    /// </summary>
    public V3? PairHipsAt(string clipName, double t)
    {
        if (Player is not { } player || Skeleton is not { } skel || !HasAction(clipName) || !EnsureClip(clipName) || !player.HasAnimation(clipName)) return null;
        var anim = player.GetAnimation(clipName);
        if (!_pairHipsTracks.TryGetValue(clipName, out var bound) || !ReferenceEquals(bound.Anim, anim))
        {
            bound = (anim, -1, -1);
            for (int i = 0; i < anim.GetTrackCount(); i++)
            {
                if (anim.TrackGetType(i) != Animation.TrackType.Position3D) continue;
                var path = anim.TrackGetPath(i);
                if (path.GetSubNameCount() == 0) continue;
                int bone = skel.FindBone(path.GetSubName(path.GetSubNameCount() - 1));
                if (bone < 0 || !ClipLibrary.NormBone(skel.GetBoneName(bone)).EndsWith("hips", StringComparison.Ordinal)) continue;
                bound = (anim, i, skel.GetBoneParent(bone));
                break;
            }
            _pairHipsTracks[clipName] = bound;
        }
        if (bound.Track < 0) return null;
        double time = Math.Min(Math.Max(t, 0), anim.Length);
        var local = anim.PositionTrackInterpolate(bound.Track, time);
        var inSkel = bound.Parent >= 0 ? skel.GetBoneGlobalRest(bound.Parent) * local : local;
        var p = FrameOf(skel) * inSkel;
        return new V3(p.X, p.Y, p.Z);
    }

    /// <summary>
    /// figures.ts <c>posePairSample</c>: pose pair half <paramref name="clipName"/> at clip time <paramref name="t"/> from
    /// its own bone tracks alone — no player, no transition, no compensation, no secondary motion (the caller holds
    /// <see cref="SnapshotPairPose"/>). False when the half is not bound on this rig.
    /// </summary>
    public bool PosePairSample(string clipName, double t)
    {
        if (Player is not { } p || Skeleton is not { } skel || !HasAction(clipName) || !EnsureClip(clipName) || !p.HasAnimation(clipName)) return false;
        var anim = p.GetAnimation(clipName);
        if (!_sampleTracks.TryGetValue(clipName, out var bound) || !ReferenceEquals(bound.Anim, anim))
        {
            var rows = new List<(int, Animation.TrackType, int)>();
            for (int i = 0; i < anim.GetTrackCount(); i++)
            {
                var type = anim.TrackGetType(i);
                if (type is not (Animation.TrackType.Position3D or Animation.TrackType.Rotation3D or Animation.TrackType.Scale3D)) continue;
                var path = anim.TrackGetPath(i);
                if (path.GetSubNameCount() == 0) continue;
                int bone = skel.FindBone(path.GetSubName(path.GetSubNameCount() - 1));
                if (bone >= 0) rows.Add((i, type, bone));
            }
            _sampleTracks[clipName] = bound = (anim, rows.ToArray());
        }
        double time = Math.Min(Math.Max(t, 0), anim.Length);
        foreach (var (track, type, bone) in bound.Tracks)
        {
            if (type == Animation.TrackType.Position3D) skel.SetBonePosePosition(bone, anim.PositionTrackInterpolate(track, time));
            else if (type == Animation.TrackType.Rotation3D) skel.SetBonePoseRotation(bone, anim.RotationTrackInterpolate(track, time));
            else skel.SetBonePoseScale(bone, anim.ScaleTrackInterpolate(track, time));
        }
        return bound.Tracks.Length > 0;
    }

    /// <summary>How far the held ankles ended from the clip's in this frame's application (metres; 0 = none).</summary>
    public double PairHeightDriftM => PairHeightShown != 0 ? _pairHeightMod?.DriftM ?? 0 : 0;

    /// <summary>The weight follows the half's crossfade (<see cref="ClipLibraryRules.CrossfadeS"/>, linear like three's):
    /// in while it is the current clip, out after; offset × weight is written into the bone poses here, in phase A
    /// (<see cref="PairHeightPose"/>: before any skeleton updates, so every partner snapshot of phase B reads it).</summary>
    private void TickPairHeight(double dt)
    {
        PairHeightShown = 0;
        if (_pairHeight is { } ph)
        {
            double step = ClipLibraryRules.CrossfadeS > 0 ? dt / ClipLibraryRules.CrossfadeS : 1;
            _pairHeightWeight = CurrentClip == ph.Clip ? Math.Min(1, _pairHeightWeight + step) : Math.Max(0, _pairHeightWeight - step);
            if (_pairHeightWeight <= 1e-4 && CurrentClip != ph.Clip) _pairHeight = null;
        }
        if (_pairHeight is not { } on || !(_pairHeightWeight > 1e-4))
        {
            if (_pairHeightMod is { } idle && _pairHeightSkel is { } was && IsInstanceValid(was) && was == Skeleton) idle.Apply(0, Array.Empty<bool>());
            return;
        }
        if (Skeleton is not { } skel) return;
        if (_pairHeightMod is null || _pairHeightSkel != skel)
        {
            _pairHeightSkel = skel;
            _pairHeightMod = PairHeightPose.TryCreate(skel);
        }
        if (_pairHeightMod is not { } mod) return;
        PairHeightShown = on.Offset * _pairHeightWeight;
        mod.Apply(PairHeightShown, on.Planted);
    }

    /// <summary>
    /// npcs.ts <c>applyPairFix</c>: the root moves by <paramref name="delta"/> (<c>fixRoot(...).position − root</c>) and turns by
    /// <paramref name="turn"/> on top of its yaw, until <see cref="ClearPairFix"/>.
    /// </summary>
    public void SetPairFix(Vector3 delta, Quaternion turn)
    {
        Position += delta;
        _pairFixDelta = delta;
        PairTurn = turn;
        ApplyRotation();
    }

    /// <summary>npcs.ts <c>clearPairFix</c>: take the fix's move and turn back off (every frame, before the figure is placed).</summary>
    public void ClearPairFix()
    {
        if (_pairFixDelta is not { } delta) return;
        Position -= delta;
        DropPairFix();
    }

    private void DropPairFix()
    {
        _pairFixDelta = null;
        PairTurn = Quaternion.Identity;
        ApplyRotation();
    }

    private double HipsBindY(Skeleton3D? skel, double bodyHeight)
    {
        if (skel is not null)
            for (int i = 0; i < skel.GetBoneCount(); i++)
                if (ClipLibrary.NormBone(skel.GetBoneName(i)).EndsWith("hips", StringComparison.Ordinal))
                    return (FrameOf(skel) * skel.GetBoneGlobalRest(i)).Origin.Y;
        return bodyHeight * 0.53;
    }

    /// <summary>Show or hide the figure for the placement (<c>npc.root.visible = !st.hidden</c>).</summary>
    public void SetHidden(bool hidden)
    {
        Hidden = hidden;
        Visible = !hidden;
    }

    /// <summary>Swap the body. The old one is freed (it owns its duplicated meshes/skeleton).</summary>
    /// <param name="clipKinds">the kinds the player's library holds, in bind order (null without a player).</param>
    /// <param name="bindOffset">the Figure constructor's anchoring (<see cref="FigureBind.Offset"/>: centred on the bind box
    /// in XZ, its bottom on 0) in the root frame; null = the body already stands on its origin (portrait).</param>
    /// <param name="bindBox">the body's bind box in the root frame, scaled, BEFORE that anchoring (the browser's
    /// <c>findLegChains(inst, box)</c> box); null = no mesh (no leg chains).</param>
    /// <param name="bodyHeight">the model's height in metres (<c>model.height</c> = raw height × scale): the gait's bob.</param>
    /// <param name="fitClip">This body's lazy fitter; null for a body with only its player's own animations.</param>
    /// <param name="refreshClipKinds">This body's current template plan, including reloaded kinds.</param>
    public void SetBody(Node3D body, bool isGlb, Skeleton3D? skeleton, AnimationPlayer? player,
                        IReadOnlyList<string>? clipKinds = null, V3? bindOffset = null, GaitBox? bindBox = null,
                        double bodyHeight = 0, Func<string, bool>? fitClip = null,
                        Func<IReadOnlyList<string>>? refreshClipKinds = null)
    {
        Secondary?.Release();
        Secondary = null;
        _channels?.Dispose();
        _channels = null;   // bound to the old body's skins and skeleton
        ClothMotion?.Release();
        ClothMotion = null;
        PoseShapes = null;   // bound to the old body's meshes; it owns nothing
        GarmentPush?.Release();
        GarmentPush = null;
        _secondaryPlaced = false;
        SetStrandSource(null);   // a new body: the old strand handle and its source belonged to the old one
        Ghost?.Dispose();
        Body?.QueueFree();
        Body = body;
        Portrait = null;
        PoolModel = null;
        PoolHeight = null;
        Ghost = new World.SubmergedGhost(body);
        IsGlb = isGlb;
        Skeleton = skeleton;
        Player = player;
        _unplayed = 0;
        // Bind the plan to the new body BEFORE UpdateClip can consult it.
        _invalidatedClips.Clear();
        _pairHipsTracks.Clear();
        FitClip = fitClip;
        RefreshClipKinds = refreshClipKinds;
        _loopTwins = null;   // the twins belonged to the old player
        _clipKinds = player is null ? Array.Empty<string>() : clipKinds ?? Array.Empty<string>();
        CurrentKind = CurrentClip = "";
        CurrentPace = 1;
        _terrainClip = false;
        _sink = 0;
        Drop = 0;
        HeightCorrectionM = 0;
        HorizontalCorrection = default;
        HorizontalScale = 1;
        ResetBridges();
        var bind = bindOffset ?? V3.Zero;
        _travelBase = new P2(bind.X, bind.Z);
        _groundY = bind.Y;
        BodyHeight = bodyHeight;
        _legs.Clear();
        _procedural = null;
        AddChild(body);
        ApplyBody();
        PairHipsBindY = HipsBindY(skeleton, bodyHeight);
        // figures.ts Figure constructor: a rig without clips gets its leg chains for the procedural gait.
        if (IsStatic && skeleton is not null && bindBox is { } box) FindLegs(skeleton, box);
        UpdateClip();
        // figures.ts Figure constructor: createSecondaryMotion(THREE, this.root, this.motion, model.template).
        _secondaryRev = Motion?.Rev;
        if (isGlb && skeleton is not null) Secondary = SecondaryMotionModifier.TryCreate(body, skeleton, Motion, collision: Collision);
        // figureRuntime.ts: createGarmentCollision(three, inst, opts.collision) — only with --garment-push (null otherwise).
        if (isGlb && skeleton is not null) GarmentPush = GarmentPushModifier.TryCreate(body, skeleton, Collision, CollidePrimitives);
        if (isGlb && skeleton is not null) ClothMotion = ClothMotionModifier.TryCreate(body, skeleton, BodyUnder, Secondary, GarmentPush);
        // figureRuntime.ts: bindPoseShapes(three, inst) — on either tier, whatever the body carries.
        if (isGlb && skeleton is not null) PoseShapes = PoseShapeDriver.TryCreate(body, skeleton, Ghost);
        if (ClothMotion is not null) ClothMotion.PoseShapes = PoseShapes;
        // A tier swap runs after this frame's UpdateFigure (FigureManager._Process → SyncTier), so does a finished load:
        // the first frame is drawn before the next one.
        PoseShapes?.Update();
        InitFirstPersonBody();
    }

    // ---- secondary motion (figures.ts: secondary, secondaryRev, secondaryPlaced, resetSecondaryMotion) -------------

    /// <summary>The character's motion payload (worldmap <c>motion</c>, else model3d <c>motion</c>); null = none yet.</summary>
    public MotionPayload? Motion { get; set; }
    /// <summary>The model's <c>collision</c> payload (model3d <c>model.collision</c>, figureRuntime: per model, set before
    /// the body is built); the hair chains keep their tips outside its capsules. Null = none.</summary>
    public CollisionPayload? Collision { get; set; }
    /// <summary>The secondary motion of the body (null = no extension bone of the payload on this rig, or no rig).</summary>
    public SecondaryMotionModifier? Secondary { get; private set; }
    /// <summary>The GPU garment push of the body (<c>--garment-push</c>; null = off, or nothing to push).</summary>
    public GarmentPushModifier? GarmentPush { get; private set; }
    /// <summary>The cloth motion of the pieces with <c>extras.garment.cloth</c> (null = none; runs with "Cloth physics").</summary>
    public ClothMotionModifier? ClothMotion { get; private set; }
    /// <summary>The pose shapes of the draped garments (<c>extras.garment.pose_shapes</c>; null = none on this body).</summary>
    public PoseShapeDriver? PoseShapes { get; private set; }
    /// <summary>The model's hidden body under the clothing (<see cref="GlbLoader.BodyUnder"/>), set before the body.</summary>
    public ArrayMesh? BodyUnder { get; set; }
    /// <summary>The GLB primitives with a <c>_COLLIDE</c> weight (the template's; empty = weight 1), set before the body.</summary>
    public IReadOnlyList<StrandGlbPrimitive> CollidePrimitives { get; set; } = Array.Empty<StrandGlbPrimitive>();
    /// <summary>This frame's <c>frozen</c> (the world's <c>game_rate</c> 0; a pair at rate 0) for the secondary motion.</summary>
    public bool SecondaryFrozen { get; set; }
    /// <summary>The check steps the motion itself (<see cref="SecondaryMotionModifier.StepNow"/>).</summary>
    public bool SecondaryManual { get; set; }
    private string? _secondaryRev;
    private Vector3 _secondaryPos;
    private bool _secondaryPlaced;
    private FigureChannels? _channels;
    private PairChannelFrame.Entry? _pairEntry;

    /// <summary>This figure's entry in the pair frame of the current tick (null = never entered); the check reads its bends.</summary>
    public PairChannelFrame.Entry? PairEntry => _pairEntry;
    /// <summary>What partners' chains do to this figure's surface (null before it first entered a pair frame).</summary>
    public FigureSurface? Surface => _channels?.Surface;

    /// <summary>
    /// The figure plays a pair/group half this frame: enter it into phase B (<see cref="PairChannelFrame"/>) with the
    /// clip's contact data. Its channels and hands are bound on first use (<see cref="FigureChannels"/>); the secondary
    /// motion — when the figure has one — reads its partners through the same entry (<see cref="TickSecondary"/>).
    /// Call before <see cref="UpdateFigure"/>.
    /// </summary>
    public void EnterPairFrame(PairChannelFrame frame, PairPlay it, ClipContact? contact)
    {
        if (Skeleton is null || Body is null || !IsGlb) return;
        _channels ??= FigureChannels.Create(Body, Skeleton, Collision);
        if (_pairEntry is null || !ReferenceEquals(_pairEntry.Frame, frame)) _pairEntry = new PairChannelFrame.Entry(frame);
        frame.Enter(_pairEntry, CharacterName, it.Id, it.Kind, it.Role, contact, _channels, Secondary?.Motion, it.SceneId);
        // figureRuntime.ts frameFigure: the hair reads partners too (the strand hair, a GPU-pushed hair mesh); the reach
        // sphere grows out to the hair as last stepped.
        bool strand = _strandOn && StrandHair is not null;
        bool push = GarmentPush?.HasHairPush == true;
        _pairEntry.HairReader = strand || push;
        _pairEntry.HairSpheres.Clear();
        if (push) _pairEntry.HairSpheres.AddRange(GarmentPush!.HairSpheres);
        if (strand && StrandRowsSphere(StrandHair!.Driver.Targets) is { } rows) _pairEntry.HairSpheres.Add(rows);
    }

    /// <summary>figureRuntime.ts <c>hairSpheres</c>' strand part: the box of the rows' targets (world), its centre and
    /// half diagonal; null without rows.</summary>
    private static Sphere? StrandRowsSphere(F32 rows)
    {
        double[] lo = { double.PositiveInfinity, double.PositiveInfinity, double.PositiveInfinity };
        double[] hi = { double.NegativeInfinity, double.NegativeInfinity, double.NegativeInfinity };
        for (int i = 0; i + 2 < rows.Length; i += 3)
            for (int d = 0; d < 3; d++) { lo[d] = Math.Min(lo[d], rows[i + d]); hi[d] = Math.Max(hi[d], rows[i + d]); }
        if (!(lo[0] <= hi[0])) return null;
        var c = new V3((lo[0] + hi[0]) / 2, (lo[1] + hi[1]) / 2, (lo[2] + hi[2]) / 2);
        return new Sphere(c, StrandMath.Hypot(hi[0] - c.X, hi[1] - c.Y, hi[2] - c.Z));
    }

    /// <summary><c>resetSecondaryMotion()</c>: the particles start over at their targets; the jump watch restarts.</summary>
    public void ResetSecondaryMotion()
    {
        Secondary?.RequestReset();
        ClothMotion?.RequestReset();
        _secondaryPlaced = false;
    }

    /// <summary>
    /// The secondary part of <c>Figure.update</c>: a new payload revision reconfigures (or builds the motion once a
    /// payload names bones this rig has), a root that moved more than 2 m since the last frame is a jump (reset), and
    /// the frame's frozen / far go to the modifier, which steps after the mixer with the real frame time.
    /// </summary>
    private void TickSecondary()
    {
        if (Skeleton is null || Body is null) return;
        TickStrand();
        // The hair's partner readers learn this frame's pair entry (null = no pair interaction: own capsules only).
        if (StrandHair is { } strandMod) strandMod.Pair = _pairEntry is { Live: true } ? _pairEntry : null;
        if (GarmentPush is { } push) push.Pair = _pairEntry is { Live: true } ? _pairEntry : null;
        // A figure whose hair runs per strand solves no hair chain (figureRuntime.ts poseStep: withoutHairGroups).
        var motionNow = EffectiveMotion;
        var rev = motionNow?.Rev;
        if (rev != _secondaryRev)
        {
            _secondaryRev = rev;
            if (Secondary is { } s) s.Configure(motionNow);
            else if (IsGlb)
            {
                Secondary = SecondaryMotionModifier.TryCreate(Body, Skeleton, motionNow, collision: Collision);
                // The push reads the bones as the secondary motion left them: it stays after it.
                if (Secondary is not null) GarmentPush?.KeepOrder();
                if (Secondary is not null) ClothMotion?.KeepOrder();
            }
        }
        if (ClothMotion is { } cloth)
        {
            cloth.Frozen = SecondaryFrozen;
            cloth.Far = LoadedTier == FigureTier.Low;
        }
        if (Secondary is not { } motion) return;
        var position = IsInsideTree() ? GlobalPosition : Position;
        // Safety net for owners that replace placement directly: >2 m is a jump.
        if (_secondaryPlaced && position.DistanceTo(_secondaryPos) > 2) motion.RequestReset();
        _secondaryPos = position;
        _secondaryPlaced = true;
        motion.Frozen = SecondaryFrozen;
        motion.Far = LoadedTier == FigureTier.Low;
        // The modifier may have been built this frame: it and the entry learn of each other here.
        motion.Pair = _pairEntry;
        if (_pairEntry is { Live: true } entry) entry.Motion = motion.Motion;
        motion.Manual = SecondaryManual;
    }

    /// <summary><c>setSubmerged(level)</c>: the ghost cut at the mirror over the figure's bed, or hidden (null = dry).</summary>
    public void SetSubmerged(double? waterLevel) => Ghost?.Set(waterLevel);

    /// <summary>The server's movement poses the clip choice reads (the clip library's table).</summary>
    public PoseClips Poses { get; set; } = PoseClips.Default;

    /// <summary>The row's <c>activity_animation</c> (npcs.ts <c>npc.animation</c>): what a STANDING figure plays.</summary>
    public string Activity { get; set; } = "";

    /// <summary>The action kinds of the bound library, in action order (<c>[...this.actions.keys()]</c>).</summary>
    public IReadOnlyList<string> ClipKinds => RefreshClipKinds?.Invoke() ?? _clipKinds;
    public Func<IReadOnlyList<string>>? RefreshClipKinds { get; set; }
    private readonly HashSet<string> _invalidatedClips = new(StringComparer.Ordinal);

    /// <summary>Invalidate only actions whose source changed; retain their current playback.</summary>
    public void InvalidateClips(IEnumerable<string> actions) => _invalidatedClips.UnionWith(actions);
    private IReadOnlyList<string> _clipKinds = Array.Empty<string>();

    /// <summary>The kind last asked for (<c>currentKind</c>), the action that plays it (<c>""</c> = bind pose) and its pace.</summary>
    public string CurrentKind { get; private set; } = "";
    public string CurrentClip { get; private set; } = "";
    public double CurrentPace { get; private set; } = 1;

    /// <summary>
    /// What the figure asked for last (<c>play(kind, terrainClip, sink)</c> of the manager's frame; "" = the standing
    /// pose) — a new body plays it again at once.
    /// </summary>
    public (string Kind, bool TerrainClip, double Sink, string SurfaceGroup) WantedClip { get; private set; } = ("", false, 0, "ground");

    /// <summary>Ask for the wanted clip and calibration surface again after a body replacement.</summary>
    public void UpdateClip() => Play(WantedClip.Kind, WantedClip.TerrainClip, WantedClip.Sink, WantedClip.SurfaceGroup);

    /// <summary>Forget what plays and ask again (after something drove the player directly, e.g. a check).</summary>
    public void Replay()
    {
        CurrentKind = CurrentClip = "";
        UpdateClip();
    }

    private bool _terrainClip;
    private double _sink;

    /// <summary>
    /// The last <see cref="Play"/> asked for a bridge whose clip is still being fitted (lazy, Task
    /// 35b): the rule's accel (≤ 0 = a holding bridge); null = none waits. The owner keeps a holding bridge's height until
    /// it opens, so the lift it hands over is the whole one, as on the frame the eager fit would have opened it.
    /// </summary>
    public double? PendingBridgeAccel { get; private set; }

    // ---- bridges (figures.ts Figure, Task 31) ------------------------------------------------------------------------

    /// <summary>The server's <c>transition_clips</c> (the clip library's table): which bridge opens between two kinds.</summary>
    public IReadOnlyList<ClipTransition> Transitions { get; set; } = Array.Empty<ClipTransition>();
    /// <summary>Per bound Animation the fit's travel / turn / lift / ground offset (the template's, shared).</summary>
    public IReadOnlyDictionary<Animation, ClipExtras> Extras { get; set; } = new Dictionary<Animation, ClipExtras>();
    /// <summary>World metres per template unit (<c>baseScale</c>): the body node's scale.</summary>
    public double BaseScale { get; set; } = 1;
    /// <summary>Calibration from the source behind each planned action, not the potentially shared Animation.</summary>
    public Func<string, ClipHeightOffsets>? HeightOffsetsOf { get; set; }
    public double HeightCorrectionM { get; private set; }
    public ClipShift HorizontalCorrection { get; private set; }
    /// <summary>
    /// What <see cref="HorizontalCorrection"/> is multiplied by (figures.ts <c>clipShiftScale</c>): the figure's scale
    /// a = height / 1.70 while a pair/group half plays (its shift is a length of the 1.70 m arrangement, scene-render
    /// pairScale.ts, <see cref="PairScale.ScaleShift"/>), 1 otherwise (a solo shift is absolute).
    /// </summary>
    public double HorizontalScale { get; private set; } = 1;
    /// <summary>
    /// The clock bridges are timed by, seconds (the browser's <c>performance.now()</c>): the manager's accumulated frame
    /// time, so a headless check runs the same rules on simulated frames. Default: the engine's monotonic clock.
    /// </summary>
    public Func<double> Clock { get; set; } = () => Time.GetTicksUsec() / 1e6;

    /// <summary>One bridge as it played: the clip, its own clock (three's <c>action.time</c>, LoopOnce + clamp), its extras
    /// and when the next clip started fading it out (its weight falls over the crossfade from there).</summary>
    private sealed class BridgeRun
    {
        public required string Kind { get; init; }
        public required double Length { get; init; }
        public ClipExtras? Extras { get; init; }
        public double Time;
        public double? FadeOutAt;
    }

    /// <summary>The running bridge — the gate (<c>transition</c>); null when none runs.</summary>
    private BridgeRun? _transition;
    /// <summary>The bridge whose clip is on screen (<c>current</c> while a bridge plays); null once another clip plays.</summary>
    private BridgeRun? _currentRun;
    /// <summary>Every bridge still fading (its clock and weight are read by the lift until it is gone).</summary>
    private readonly List<BridgeRun> _runs = new();
    private double _bridgeUntil, _bridgeAccel, _bridgeStart;
    /// <summary>The figure's own animation clock (three's mixer time): advanced by every <see cref="UpdateFigure"/>.</summary>
    private double _animTime;
    private double? _pendingYaw;
    // Root motion of a holding bridge (figures.ts `travelBase` … `holding`): the instance follows the travel, the
    // owner takes it over (`TakeTravel`). The base is where the bind anchoring put the body in XZ (centred on its box).
    private P2 _travelBase = new(0, 0);
    /// <summary>figures.ts <c>groundY</c>: the body's height that puts its lowest bind point on the root (feet on y = 0).</summary>
    private double _groundY;
    private RootPath? _travelPath;
    private BridgeRun? _travelAction;
    private P2 _travelOrigin = new(0, 0);
    private P2 _heldTravel = new(0, 0);
    private bool _holding;
    // The turn handed from the hips to the root (figures.ts `turn` … `turnNow`).
    private RootTurn? _turn;
    private BridgeRun? _turnAction;
    private double _turnBase, _turnNow;
    private P2 _turnPivot = new(0, 0);
    // The height of a holding bridge (figures.ts `liftAction` … `liftCarryAt`).
    private BridgeRun? _liftAction;
    private BridgeLiftSpec? _liftSpec;
    private double _liftStart, _lift, _liftCarry, _liftCarryAt;

    /// <summary>The body's bind anchoring in the root frame (x, z = the centring base, y = <c>groundY</c>), for the check.</summary>
    public V3 BindOffset => new(_travelBase.X, _groundY, _travelBase.Z);
    /// <summary>The lift applied right now (metres over the root), for the check.</summary>
    public double Lift => _lift;
    /// <summary>The instance's horizontal offset from its base in the root frame (the held travel, turned back by ψ).</summary>
    public P2 BodyOffset => InstanceOffset();
    /// <summary>The ψ the instance is turned back by right now (0 = none).</summary>
    public double TurnNow => _turnNow;

    private Animation? AnimOf(string kind) => Player is { } p && p.HasAnimation(kind) ? p.GetAnimation(kind) : null;
    private ClipExtras? ExtrasOf(string kind) => AnimOf(kind) is { } a && Extras.TryGetValue(a, out var x) ? x : null;

    /// <summary><c>clipGroundOffset(clip)</c> of a bound kind in world metres (× <see cref="BaseScale"/>), 0 when unmeasured.</summary>
    public double GroundOffsetM(string kind) => (ExtrasOf(kind)?.GroundOffset ?? 0) * BaseScale;

    /// <summary>The rig HAS the action (the plan) — whether or not it is fitted yet; the choice of clips and bridges reads this.</summary>
    private bool HasAction(string kind) => Player is not null && ClipKinds.Contains(kind);

    /// <summary>Exact action availability along this figure's set chain; finales never use a stand-in.</summary>
    public bool HasClip(string kind) => HasAction(kind);
    /// <summary>The length of a bound clip in seconds; null when the figure has no such clip (plan E3: the order's real durations).</summary>
    public double? ClipSeconds(string kind) => AnimOf(kind) is { Length: > 0 } a ? a.Length : null;

    private bool _finaleClip;

    /// <summary>
    /// The action is in the player's library — fitted now if it was not yet and the mode fits at once; false while a lazy
    /// fit runs (the caller keeps what plays and asks again next frame) or when the rig does not have it.
    /// </summary>
    public bool EnsureClip(string action)
    {
        if (Player is not { } p) return false;
        if (p.HasAnimation(action) && (!_invalidatedClips.Contains(action) || action == CurrentClip)) return true;
        if (!ClipKinds.Contains(action)) return false;
        if (FitClip is { } fit)
        {
            bool ready = fit(action) && p.HasAnimation(action);
            if (ready) _invalidatedClips.Remove(action);
            return ready;
        }
        return p.HasAnimation(action);
    }

    /// <summary>Install a future play's animation; the current action is retained until its playback ends.</summary>
    public bool InstallClip(string action, Animation animation)
    {
        if (Player is not { } player) return false;
        if (action == CurrentClip && player.IsPlaying()) return true;
        var library = player.GetAnimationLibrary("");
        if (library.HasAnimation(action) && library.GetAnimation(action) == animation) return true;
        if (_loopTwins is { } twins && twins.HasAnimation(action)) twins.RemoveAnimation(action);
        if (library.HasAnimation(action)) library.RemoveAnimation(action);
        library.AddAnimation(action, animation);
        return true;
    }

    /// <summary>The rig has the action but it is still being fitted (lazy).</summary>
    public bool ClipPending(string action) => HasAction(action) && !EnsureClip(action);

    private bool OwnsBody(BridgeRun? run) => run is not null && _transition == run && _currentRun == run;

    /// <summary>
    /// <c>Figure.play(kind, terrainClip, sink)</c>: the kind lower-cased (empty = the standing pose). A running bridge is
    /// never cut. A transition rule (<see cref="FigureClips.Transition"/>: exact &gt; exit &gt; enter) whose bridge clip
    /// this rig HAS opens it: one-shot, faded in over <see cref="BridgeLift.BridgeFadeInS"/>, deadline = its length +
    /// 0.5 s; a holding rule (<c>accel</c> ≤ 0) takes the facing over and carries the figure along the clip's travel and
    /// turn. Otherwise as before: nothing changes when kind, gate and sink were asked for already; the body drops by
    /// <c>clipGroundOffset·baseScale + sink</c> while the ground names the clip; <c>resolveClipKind</c> over the bound
    /// actions, else the first; the stand-in pace; the action's own loop flag; a crossfade of
    /// <see cref="ClipLibraryRules.CrossfadeS"/> from the start of the clip.
    /// </summary>
    public void Play(string rawKind, bool terrainClip = false, double sink = 0, string? surfaceGroup = null,
                     bool finale = false, bool restart = false)
    {
        surfaceGroup = terrainClip ? "ground" : ClipHeightOffsets.Surface(surfaceGroup);
        WantedClip = (rawKind, terrainClip, sink, surfaceGroup);
        var kind = (rawKind.Length > 0 ? rawKind : FigureClips.PoseKind(FigureClips.Standing, Poses)).ToLowerInvariant();
        // A bridge is running: let it finish; the frame after it asks again.
        if (Bridging && !finale)
        {
            SetHeightCorrection(CurrentClip, "ground");
            return;
        }
        if (RefreshClipKinds is { } refresh) _clipKinds = refresh();
        PendingBridgeAccel = null;
        // A temporary finale keeps the action's place; neither edge is a furniture entry/exit.
        if (finale) ReleaseBridge();
        var rule = finale || _finaleClip ? null : FigureClips.Transition(CurrentKind, kind, Transitions);
        var via = rule?.Kind ?? "";
        if (rule is not null && via.Length > 0 && via != kind && HasAction(via))
        {
            // Lazy (Task 35b): the bridge clip is being fitted — nothing changes this frame; paceLimitFor already holds
            // the figure, as the bridge would (and the owner keeps its height, PendingBridgeAccel).
            if (!EnsureClip(via))
            {
                PendingBridgeAccel = rule.Accel;
                SetHeightCorrection(CurrentClip, surfaceGroup);
                return;
            }
            StartBridge(via, rule.Accel);
            SetHeightCorrection(via, "ground");
            return;
        }
        double sinkM = terrainClip && double.IsFinite(sink) && sink > 0 ? sink : 0;
        if (!restart && finale == _finaleClip && !_bridgeResume && kind == CurrentKind && terrainClip == _terrainClip && sinkM == _sink
            && (_clipKinds.Contains(CurrentClip) || _clipKinds.Count == 0))
        {
            SetHeightCorrection(CurrentClip, surfaceGroup);
            return;
        }
        if (Player is null)
        {
            _bridgeResume = false;
            _terrainClip = terrainClip;
            _sink = sinkM;
            // No actions: `resolved` is undefined in the browser, so the drop is 0 (a static rig's height is its bob's).
            SetClipDrop(0);
            SetHeightCorrection("", surfaceGroup);
            CurrentKind = kind;
            _finaleClip = finale;
            return;
        }
        var chosen = FigureClips.ResolveClipKind(kind, _clipKinds, Poses);
        var resolved = chosen.Length > 0 ? chosen : _clipKinds.FirstOrDefault() ?? "";
        // Lazy (Task 35b): the clip is being fitted — keep what plays (kind, drop, pace) and ask again next frame.
        if (resolved.Length > 0 && !EnsureClip(resolved))
        {
            SetHeightCorrection(CurrentClip, surfaceGroup);
            return;
        }
        SetHeightCorrection(resolved, surfaceGroup);
        _bridgeResume = false;
        _terrainClip = terrainClip;
        _sink = sinkM;
        // The drop belongs to the clip that ACTUALLY plays; the ground's sink comes on top, in world metres.
        SetClipDrop(terrainClip && resolved.Length > 0 ? GroundOffsetM(resolved) + sinkM : terrainClip ? sinkM : 0);
        double pace = ClipLibraryRules.StandInPace(kind, chosen);
        CurrentKind = kind;
        _finaleClip = finale;
        if (resolved.Length == 0 || !Player.HasAnimation(resolved)) return;   // nothing bound: bind pose
        CurrentPace = pace;
        Player.SpeedScale = (float)pace;
        // The same action keeps playing (a stand-in for another kind): only its pace changes.
        var playName = finale ? PlayName(resolved, false) : resolved;
        if (!restart && resolved == CurrentClip && Player.AssignedAnimation == playName) return;
        // A different action starts from its first frame (the browser's reset().fadeIn(0.25)); a bridge on screen fades.
        if (_currentRun is { } run) run.FadeOutAt ??= _animTime;
        _currentRun = null;
        PlayOwed();   // a resting figure's owed time belongs to the clip that ran
        Player.Play(playName, ClipLibraryRules.CrossfadeS);
        if (restart) Player.Seek(0, false);
        CurrentClip = resolved;
    }

    // ---- loop flags per figure (Task 35) ------------------------------------------------------------------------------

    /// <summary>The figure's own library of loop twins (<see cref="LoopTwinLibrary"/>), null until one is needed.</summary>
    private AnimationLibrary? _loopTwins;

    /// <summary>The library name the loop twins are registered under on this figure's player.</summary>
    public const string LoopTwinLibrary = "loop";

    /// <summary>
    /// The name to hand to the player for <paramref name="clip"/> played with <paramref name="loop"/>. three keeps the
    /// loop on the ACTION, one per figure; Godot keeps it on the <see cref="Animation"/>, which every figure of the
    /// template — and, since Task 35, every template whose retarget came out identical — shares. So the shared
    /// Animation keeps the listing's flag forever, and a figure that needs the OTHER flag (a pair interaction stored
    /// with a different <c>loop</c> than the listing, a bridge the listing calls a cycle) plays its own twin: a copy of
    /// that one clip, bit for bit the same keys, with the other loop mode, in the figure's own library
    /// <c>loop/&lt;clip&gt;</c>. Built once per figure and clip; the shared Animation is never written.
    /// </summary>
    public string PlayName(string clip, bool loop)
    {
        if (Player is not { } p || !p.HasAnimation(clip)) return clip;
        var shared = p.GetAnimation(clip);
        var mode = loop ? Animation.LoopModeEnum.Linear : Animation.LoopModeEnum.None;
        if (shared.LoopMode == mode) return clip;
        if (_loopTwins is null)
        {
            _loopTwins = new AnimationLibrary();
            p.AddAnimationLibrary(LoopTwinLibrary, _loopTwins);
        }
        if (!_loopTwins.HasAnimation(clip))
        {
            var twin = KeyWriter.Copy(shared);
            twin.LoopMode = mode;
            _loopTwins.AddAnimation(clip, twin);
        }
        return $"{LoopTwinLibrary}/{clip}";
    }

    /// <summary>The figure's loop twin of <paramref name="clip"/> (null = none built), for the check.</summary>
    public Animation? LoopTwin(string clip) => _loopTwins is { } l && l.HasAnimation(clip) ? l.GetAnimation(clip) : null;

    // ---- pair clips (figures.ts playPair, npcs.ts PairPlay, Task 32) -------------------------------------------------

    /// <summary>The running pair interaction (npcs.ts <c>npc.interaction</c>): placement AND clip come from it; null = none.</summary>
    public PairPlay? Pair { get; set; }

    /// <summary>The per-person finale clock and consumed id survive polls, body swaps and cached placement.</summary>
    public FinalePlay? Finale { get; set; }
    public string FinaleSeen { get; set; } = "";
    /// <summary>The clip clock of the SOLO furniture scene whose place this figure holds (§ A8a); null = none.</summary>
    public HeldClock? Held { get; set; }
    public string FinaleStartedId { get; set; } = "";

    /// <summary>
    /// <c>playPair(clipName, t, frozen, loop, speed)</c>: play the half of a PAIR clip at the clip time <paramref name="t"/>
    /// (CLIP seconds, the phase <see cref="PairClip.Phase"/> derived); between seeks the player runs at
    /// <paramref name="speed"/> (the scene's tempo or a finale's, 0.2..1). The pair takes the body over: a running bridge ends HERE
    /// (its clip fades out), the ground drop is 0. The time is wrapped (cycle) or clamped a millisecond short of the end
    /// (one-shot) against the length the loaded clip has; a new half starts with the 0.25 s fade at that time, the same
    /// half re-seeks only when its own time drifted more than <see cref="PairClip.ResyncS"/> (measured on the circle for
    /// a cycle). <paramref name="frozen"/> stops the player where it stands. False when the half is not bound on this rig.
    /// A finale supplies <paramref name="frameStep"/> for exact frame sampling and <paramref name="restart"/> for a new id.
    /// </summary>
    public bool PlayPair(string clipName, double t, bool frozen, bool loop, string? surfaceGroup = null, bool restart = false,
                         double? frameStep = null, double speed = 1)
    {
        if (Player is not { } p || !HasAction(clipName) || !EnsureClip(clipName)) return false;
        ReleaseBridge();
        SetClipDrop(0);
        SetHeightCorrection(clipName, surfaceGroup);
        _terrainClip = false;
        _sink = 0;
        var anim = p.GetAnimation(clipName);
        PlayOwed();
        double duration = anim.Length > 0 ? anim.Length : 1;
        double clipT = Math.Max(t, 0);
        double want = loop ? clipT % duration : Math.Min(clipT, duration - 1e-3);
        // Finale clocks describe the rendered frame. Seek before the upcoming UpdateFigure advance so large
        // frames cannot advance twice, or rewind on freeze. Ordinary pairs retain their drift-based resync.
        if (frameStep is { } step) want = Math.Max(0, want - (frozen ? 0 : step));
        var name = PlayName(clipName, loop);
        if (restart || CurrentClip != clipName || p.AssignedAnimation != name)
        {
            // three sets the loop on THIS figure's action (setLoop); the shared Animation keeps the listing's flag and a
            // figure that needs the other one plays its own twin (PlayName).
            if (_currentRun is { } run) run.FadeOutAt ??= _animTime;
            _currentRun = null;
            p.Play(name, ClipLibraryRules.CrossfadeS);
            p.Seek(want, false);
            CurrentKind = clipName;
            CurrentClip = clipName;
        }
        else
        {
            double raw = Math.Abs(p.CurrentAnimationPosition - want);
            if (frameStep is not null || (loop ? Math.Min(raw, duration - raw) : raw) > PairClip.ResyncS)
            {
                // A one-shot that ran out stopped (clampWhenFinished holds its last frame): restart it for the seek —
                // under the name it was started with (the clip, or this figure's loop twin of it).
                if (!p.IsPlaying()) p.Play(p.AssignedAnimation.ToString() is { Length: > 0 } started ? started : clipName);
                p.Seek(want, false);
            }
        }
        CurrentPace = 1;
        _finaleClip = false;
        p.SpeedScale = frozen ? 0 : (float)speed;
        return true;
    }

    /// <summary>
    /// figures.ts <c>holdClipAt(t, speed, frozen)</c>: the held clip of a SOLO furniture scene runs on the scene's clip
    /// clock (§ A8a, <c>place.clip_s</c>) — the clip playing now is re-seeked to <paramref name="t"/> CLIP seconds
    /// (wrapped by its length when it cycles, clamped a millisecond short of the end when not) once its own time drifted
    /// more than <see cref="PairClip.ResyncS"/>, and the player runs at <paramref name="speed"/> (the tempo; 0 frozen)
    /// between seeks. Nothing while a bridge or a finale holds the body.
    /// </summary>
    public void HoldClipAt(double t, double speed, bool frozen)
    {
        if (Player is not { } p || Bridging || _finaleClip || CurrentClip.Length == 0) return;
        string name = p.AssignedAnimation.ToString();
        if (name.Length == 0 || !p.HasAnimation(name)) return;
        var anim = p.GetAnimation(name);
        double duration = anim.Length > 0 ? anim.Length : 1;
        bool loop = anim.LoopMode != Animation.LoopModeEnum.None;
        double clipT = Math.Max(t, 0);
        double want = loop ? clipT % duration : Math.Min(clipT, duration - 1e-3);
        // Where the clip stands once a resting figure's owed time is played.
        double at = p.CurrentAnimationPosition + _unplayed * _unplayedSpeed;
        double raw = Math.Abs((loop ? at % duration : Math.Min(at, duration)) - want);
        if ((loop ? Math.Min(raw, duration - raw) : raw) > PairClip.ResyncS)
        {
            _unplayed = 0;
            if (!p.IsPlaying()) p.Play(name);
            p.Seek(want, false);
        }
        p.SpeedScale = frozen ? 0 : (float)speed;
    }

    /// <summary>
    /// The playing clip runs at its pace times <paramref name="rate"/> (an order walk's gait scaled to its tempo, plan E3
    /// Task 11); call it after <see cref="Play"/>, which sets the pace each frame. Nothing while a bridge holds the body.
    /// </summary>
    public void ScaleClip(double rate)
    {
        if (Player is { } p && !Bridging && CurrentClip.Length > 0) p.SpeedScale = (float)(CurrentPace * rate);
    }

    /// <summary>The time the figure's player stands at (the action's own clock), for the check; NaN without a clip.</summary>
    public double ClipTime => Player is { } p && CurrentClip.Length > 0 ? p.CurrentAnimationPosition : double.NaN;

    /// <summary>The played kind a bridge left, cleared by the shared release path.</summary>
    public string? BridgeFrom { get; private set; }
    private bool _bridgeResume;

    /// <summary>The bridge branch of <c>play</c>: the gate, the deadline, the held facing, the travel and the turn.</summary>
    /// <summary>A journey projects its holding exit clip through activity_animation.</summary>
    public bool PlayDeparture(string clip)
    {
        if(!EnsureClip(clip)) return false;
        if(!Bridging) StartBridge(clip,0);
        return true;
    }

    private void StartBridge(string via, double accel)
    {
        var anim = Player!.GetAnimation(via);
        var run = new BridgeRun { Kind = via, Length = anim.Length, Extras = Extras.TryGetValue(anim, out var x) ? x : null };
        BridgeFrom = CurrentKind;
        _bridgeResume = false;
        _transition = run;
        _runs.Add(run);
        double now = Clock();
        // Half a second of slack over the clip: the crossfade at each end, and a frame loop that is never on time.
        _bridgeUntil = now + anim.Length + 0.5;
        _bridgeAccel = accel;
        _bridgeStart = now;
        // A bridge that HOLDS the figure holds all of it: a turn ordered in this very frame is taken back.
        if (accel <= 0)
        {
            TargetYaw = Yaw;
            _pendingYaw = null;
        }
        // Rule 5 of the root motion: a travel still held means its owner never took it — folded in, never dropped.
        if (_holding)
        {
            GD.Print($"[figures] {CharacterName}: bridge {CurrentKind} -> {via} starts while a bridge travel is still held — folding it in");
            _travelOrigin = InstanceOffset();
            _heldTravel = _travelOrigin;
        }
        // Rule 1: only a HOLDING bridge carries the figure, and only along a clip that brought a travel path.
        _travelPath = accel <= 0 ? run.Extras?.Path : null;
        _travelAction = _travelPath is not null ? run : null;
        StartTurn(_travelPath is not null ? run.Extras?.Turn : null, run);
        GD.Print($"[figures] {CharacterName}: bridge {CurrentKind} -> {via}");
        PlayOwed();
        if (_currentRun is { } prev) prev.FadeOutAt ??= _animTime;
        // figures.ts: `bridge.setLoop(THREE.LoopOnce, 1)` — a bridge is a one-shot whatever the listing says.
        var name = PlayName(via, false);
        if (Player.CurrentAnimation == name) Player.Seek(0, false);
        Player.SpeedScale = 1;
        Player.Play(name, BridgeLift.BridgeFadeInS);
        _currentRun = run;
        CurrentKind = via;
        CurrentClip = via;
        CurrentPace = 1;
    }

    /// <summary>
    /// <c>bridging</c>: a bridge clip is running — false again the moment it ends, and after its deadline even if its
    /// end never came (a gate must not wait for ever).
    /// </summary>
    public bool Bridging
    {
        get
        {
            if (_transition is null) return false;
            if (Clock() > _bridgeUntil)
            {
                ReleaseBridge();
                return false;
            }
            return true;
        }
    }

    /// <summary>THE one way a bridge ends: the gate opens; travel, turn, facing and height let go in the same frame.</summary>
    private void ReleaseBridge()
    {
        _transition = null;
        BridgeFrom = null;
        _bridgeResume = false;
        _bridgeUntil = 0;
        _bridgeAccel = 0;
    }

    /// <summary><c>cancelBridge</c>: give the running bridge up; what plays instead is the next frame's business.</summary>
    public void CancelBridge()
    {
        if (_transition is null) return;
        ReleaseBridge();
    }

    /// <summary>Player input resumes the source walk without opening a start-walk rule.</summary>
    public bool CancelStopBridge(string walkKind)
    {
        if (!Bridging || !FigureClips.SteerCancelsBridge(BridgeFrom, walkKind)) return false;
        var from = BridgeFrom!;
        CancelBridge();
        CurrentKind = from;
        // The stop action is still on screen: bypass the same-kind shortcut so Play crossfades back.
        _bridgeResume = true;
        return true;
    }

    /// <summary><c>holdsFacing</c>: a HOLDING bridge plays — faceTowards/setYaw only remember what was asked for.</summary>
    public bool HoldsFacing => Bridging && _bridgeAccel <= 0 && OwnsBody(_transition);

    /// <summary><c>bridgePace</c>: how fast the running bridge lets the figure be (0 while none runs, 0 for a holding rule).</summary>
    public double BridgePace => Bridging ? FigureClips.BridgePace(_bridgeAccel, Clock() - _bridgeStart) : 0;

    /// <summary><c>paceLimit</c>: 1 while no bridge runs, the running bridge's pace while one does.</summary>
    public double PaceLimit => Bridging ? BridgePace : 1;

    /// <summary>
    /// <c>paceLimitFor(kind)</c>: the running bridge's pace, or the pace of the bridge that switching to
    /// <paramref name="kind"/> WOULD open (the very rule <see cref="Play"/> applies), or 1 when neither holds it.
    /// </summary>
    public double PaceLimitFor(string kind)
    {
        if (Bridging) return BridgePace;
        var k = (kind ?? "").ToLowerInvariant();
        var rule = FigureClips.Transition(CurrentKind, k, Transitions);
        var via = rule?.Kind ?? "";
        if (rule is null || via.Length == 0 || via == k || !HasAction(via)) return 1;
        return FigureClips.BridgePace(rule.Accel, 0);
    }

    /// <summary><c>holdsTravel</c>: a bridge's travel the owner has not taken yet (during the bridge and after it).</summary>
    public bool HoldsTravel => _holding;

    /// <summary><c>holdsHeight</c>: from <see cref="BeginBridgeLift"/> until that bridge ends the height is the lift's.</summary>
    public bool HoldsHeight => Bridging && OwnsBody(_liftAction);

    /// <summary>
    /// <c>takeTravel()</c>: the offset of the last root-motion bridge in WORLD metres (turned by the root's yaw) — the
    /// owner moves its root by exactly this — and the instance back on its base; null when nothing is held. With a
    /// turn still running, the rest of it goes on about the pivot and is held again for the next hand-over.
    /// </summary>
    public P2? TakeTravel()
    {
        if (!_holding) return null;
        var o = InstanceOffset();
        var (wx, wz) = BridgeTravel.ToWorld(o.X, o.Z, Yaw);
        _holding = false;
        _heldTravel = new P2(0, 0);
        _travelOrigin = new P2(0, 0);
        _travelPath = null;
        _travelAction = null;
        if (_turnAction is not null)
        {
            var p = _turnPivot;
            var back = BridgeTravel.ToWorld(_travelBase.X + p.X, _travelBase.Z + p.Z, _turnNow);
            _travelOrigin = new P2(back.X - p.X - _travelBase.X, back.Z - p.Z - _travelBase.Z);
            _heldTravel = _travelOrigin;
        }
        else
        {
            _turnNow = 0;
            _turnPivot = new P2(0, 0);
        }
        ApplyBody();
        return new P2(wx, wz);
    }

    /// <summary>Begin the turn of the bridge that opens now, or none; the pivot is the hips' rest point × the body scale.</summary>
    private void StartTurn(RootTurn? turn, BridgeRun run)
    {
        _turn = turn;
        _turnAction = turn is not null ? run : null;
        _turnBase = Yaw;
        _turnNow = 0;
        _turnPivot = new P2(0, 0);
        if (turn is not null && run.Extras?.PivotFrame is { } pf) _turnPivot = new P2(pf.X * BaseScale, pf.Z * BaseScale);
    }

    /// <summary>The instance's offset from its base in the root frame now: the held travel turned back by ψ about the pivot.</summary>
    private P2 InstanceOffset()
    {
        var p = _turnPivot;
        var (x, z) = BridgeTravel.ToWorld(_travelBase.X + _heldTravel.X + p.X, _travelBase.Z + _heldTravel.Z + p.Z, -_turnNow);
        return new P2(x - p.X - _travelBase.X, z - p.Z - _travelBase.Z);
    }

    /// <summary>
    /// <c>beginBridgeLift(startLiftM)</c>: the owner has just put the root of a figure whose HOLDING bridge started this
    /// frame onto the new floor, <paramref name="startLiftM"/> lower; the figure takes that height over (plus a lift
    /// still in force). Only for a holding bridge measured on this rig; false = the owner keeps the height.
    /// </summary>
    public bool BeginBridgeLift(double startLiftM)
    {
        var bridge = _transition;
        if (bridge is null || !Bridging || _bridgeAccel > 0 || !OwnsBody(bridge)) return false;
        if (bridge.Extras?.Lift is not { } spec || !double.IsFinite(startLiftM)) return false;
        _liftAction = bridge;
        _liftSpec = spec;
        _liftStart = startLiftM + _lift;
        _liftCarry = 0;
        _lift = _liftStart;
        ApplyBody();
        return true;
    }

    /// <summary>
    /// <c>shiftBridgeLift(dropM)</c>: the owner's floor changed while the figure holds the height; the root went
    /// <paramref name="dropM"/> lower and the difference is handed over again, the part the ramp no longer carries
    /// fading out over LIFT_RAMP_S. False (nothing done) when no lift is held.
    /// </summary>
    public bool ShiftBridgeLift(double dropM)
    {
        var action = _liftAction;
        if (action is null || _liftSpec is null || !HoldsHeight || !double.IsFinite(dropM)) return false;
        double want = _lift + dropM;
        _liftStart += dropM;
        _liftCarryAt = action.Time;
        _liftCarry = 0;
        _liftCarry = want - LiftValue(action.Time);
        _lift = want;
        ApplyBody();
        return true;
    }

    private double LiftValue(double t)
        => BridgeLift.LiftAt(t, _liftStart, _liftSpec!.EndLift * BaseScale, _liftSpec.FirstContactS)
           + BridgeLift.FadeCarry(_liftCarry, t - _liftCarryAt);

    private void SetHeightCorrection(string clip, string? surfaceGroup)
    {
        var calibration = clip.Length > 0 && HeightOffsetsOf is { } offsets ? offsets(clip) : default;
        double correction = calibration.Metres(surfaceGroup, BodyHeight);
        double shiftScale = clip.Length > 0 && ClipLibraryRules.IsPairName(clip) ? PairScale.FigureScale(BodyHeight) : 1;
        if (HeightCorrectionM == correction && HorizontalCorrection == calibration.Shift && HorizontalScale == shiftScale) return;
        HeightCorrectionM = correction;
        HorizontalCorrection = calibration.Shift;
        HorizontalScale = shiftScale;
        ApplyBody();
    }

    /// <summary>figures.ts <c>setClipDrop</c>: the clip's ground offset (+ the sink) the body hangs under the root.</summary>
    private void SetClipDrop(double drop)
    {
        if (Math.Abs(drop - Drop) < 1e-4) return;
        Drop = drop;
        ApplyBody();
    }

    /// <summary>
    /// The body: <c>(base + offset).xz</c>, height <c>groundY − drop + lift</c>, plus calibration on WORLD up.
    /// A static rig's height and scale are its procedural bob's and breath's alone.
    /// </summary>
    private void ApplyBody()
    {
        if (Body is not { } b || !IsInstanceValid(b)) return;
        if (Portrait is not null)
        {
            b.Position = Vector3.Zero;
            return;
        }
        var o = InstanceOffset();
        double y = _procedural is { } p ? p.Y : _groundY - Drop + _lift;
        double dx = 0, dy = 0, dz = 0;
        if (_procedural is null && HeightCorrectionM != 0)
        {
            // Inverse YXZ root rotation of world up: yaw leaves up unchanged.
            double tilt = _rootEuler.X, roll = _rootEuler.Z;
            double vertical = HeightCorrectionM * Math.Cos(tilt);
            dx = vertical * Math.Sin(roll);
            dy = vertical * Math.Cos(roll);
            dz = -HeightCorrectionM * Math.Sin(tilt);
        }
        if (_procedural is null)
        {
            var horizontal = HorizontalCorrection.Local(_rootEuler.X, _rootEuler.Z);
            // A pair/group half's shift scales with its figure (HorizontalScale); 1 leaves the vector untouched.
            double s = HorizontalScale;
            dx += s == 1 ? horizontal.X : s * horizontal.X;
            dy += s == 1 ? horizontal.Y : s * horizontal.Y;
            dz += s == 1 ? horizontal.Z : s * horizontal.Z;
        }
        b.Position = new Vector3((float)(_travelBase.X + o.X + dx), (float)(y + dy), (float)(_travelBase.Z + o.Z + dz));
        if (_procedural is { } q) b.Scale = Vector3.One * (float)q.Scale;
    }

    // ---- the procedural gait of a clip-less rig (figures.ts isStatic, legs, walkPhase, idlePhase; Task 34) ----------

    /// <summary>One leg chain on this body: the top joint, its bind rotation, the swing axis in its PARENT's frame.</summary>
    public sealed record Leg(int Bone, int Foot, Quaternion Bind, Vector3 Axis, double PhaseWalk, double PhaseRun);

    /// <summary><c>isStatic</c>: a model body without any action (no clips, an unrigged mesh, rig <c>none</c>).</summary>
    public bool IsStatic => Body is not null && Portrait is null && _clipKinds.Count == 0;
    /// <summary>The body moves every frame: a clip player, or a clip-less body walking or breathing procedurally (bench <c>figuresAnimated</c>).</summary>
    public bool Animates => Player is not null || (IsStatic && Procedural);

    /// <summary>The detected leg chains (<c>legs</c>); empty = the standing breath only.</summary>
    public IReadOnlyList<Leg> Legs => _legs;
    private readonly List<Leg> _legs = new();

    /// <summary><c>model.height</c>: the drawn model's height in metres (the gait's bob is 2 % of it per step).</summary>
    public double BodyHeight { get; private set; }

    /// <summary>The gait clocks (<c>walkPhase</c> / <c>idlePhase</c>, radians, random at first like the browser's).</summary>
    public double WalkPhase { get; set; } = Random.Shared.NextDouble() * Math.PI * 2;
    public double IdlePhase { get; set; } = Random.Shared.NextDouble() * Math.PI * 2;

    /// <summary>
    /// The procedural motion runs (default). A check of ANOTHER subsystem on a clip-less fixture body (the secondary
    /// motion's chain) switches it off, so the body stays where that check's numbers put it — like <see cref="SecondaryManual"/>.
    /// </summary>
    public bool Procedural { get; set; } = true;

    /// <summary>The gait the last frame used (<c>proceduralGait(currentKind)</c>: "walk" / "run", null = standing).</summary>
    public string? Gait { get; private set; }

    /// <summary>The body's procedural height over the root and its scale (null until the first frame of a static rig).</summary>
    private (double Y, double Scale)? _procedural;

    /// <summary>
    /// figures.ts <c>findLegChains(inst, box)</c>: every bone of the skeleton with its parent bone and its position in
    /// the ROOT frame (the body anchored, as three reads <c>matrixWorld</c> after <c>root.updateMatrixWorld</c>) against
    /// the bind box taken BEFORE the anchoring (the browser measures the box first) — <see cref="ProceduralGait.FindLegChains"/>;
    /// each chain keeps its bind rotation and the world axis turned into its parent's frame
    /// (<c>axis.applyQuaternion(parentWorldQuaternion.invert()).normalize()</c>).
    /// </summary>
    private void FindLegs(Skeleton3D skel, GaitBox box)
    {
        var toRoot = FrameOf(skel);
        int n = skel.GetBoneCount();
        var bones = new List<GaitBone>(n);
        for (int i = 0; i < n; i++)
        {
            var p = toRoot * skel.GetBoneGlobalPose(i).Origin;
            int parent = skel.GetBoneParent(i);
            bones.Add(new GaitBone(skel.GetBoneName(i), parent >= 0 ? parent : null, new V3(p.X, p.Y, p.Z)));
        }
        foreach (var c in ProceduralGait.FindLegChains(bones, box))
        {
            int parent = skel.GetBoneParent(c.Bone);
            var basis = parent >= 0 ? toRoot.Basis * skel.GetBoneGlobalPose(parent).Basis : toRoot.Basis;
            var axis = (basis.GetRotationQuaternion().Inverse() * new Vector3((float)c.Axis.X, (float)c.Axis.Y, (float)c.Axis.Z)).Normalized();
            _legs.Add(new Leg(c.Bone, c.Foot, skel.GetBonePoseRotation(c.Bone), axis, c.PhaseWalk, c.PhaseRun));
        }
        if (_legs.Count > 0) GD.Print($"[figures] {CharacterName}: procedural gait: {_legs.Count} leg chains detected");
    }

    /// <summary>The transform from <paramref name="node"/>'s space into this figure's root frame (no tree needed).</summary>
    public Transform3D FrameOf(Node3D node)
    {
        var t = Transform3D.Identity;
        for (Node? n = node; n is not null && n != this; n = n.GetParent())
            if (n is Node3D n3) t = n3.Transform * t;
        return t;
    }

    /// <summary>
    /// The static branch of <c>Figure.update</c>: with a walking or running gait (<c>proceduralGait(currentKind)</c>,
    /// by family) the leg chains swing <c>sin(phase + legPhase)·0.45</c> about their axes from the bind pose (the trot's
    /// diagonals when running) and the body bobs <c>|sin phase|·0.02·height</c>; standing, the legs rest and the body
    /// breathes (bob <c>sin·0.012</c> m, scale <c>1 + sin(phase/2)·0.006</c>).
    /// </summary>
    private void TickProcedural(double dt)
    {
        if (!IsStatic || !Procedural) return;
        Gait = FigureClips.ProceduralGait(CurrentKind, Poses);
        if (Gait is { } gait && _legs.Count > 0)
        {
            bool running = gait == "run";
            WalkPhase = ProceduralGait.AdvancePhase(WalkPhase, dt, gait);
            foreach (var leg in _legs)
            {
                var (swing, _) = ProceduralGait.GaitAmplitudes(WalkPhase, running ? leg.PhaseRun : leg.PhaseWalk, BodyHeight);
                Skeleton?.SetBonePoseRotation(leg.Bone, new Quaternion(leg.Axis, (float)swing) * leg.Bind);
            }
            _procedural = (_groundY + ProceduralGait.GaitAmplitudes(WalkPhase, 0, BodyHeight).Bob, BaseScale);
        }
        else
        {
            foreach (var leg in _legs) Skeleton?.SetBonePoseRotation(leg.Bone, leg.Bind);   // rest pose
            IdlePhase = ProceduralGait.AdvancePhase(IdlePhase, dt, null);
            var (bob, scale) = ProceduralGait.IdleAmplitudes(IdlePhase);
            _procedural = (_groundY + bob, BaseScale * scale);
        }
    }

    /// <summary>Forget every bridge (a new body): gate, travel, turn and lift.</summary>
    private void ResetBridges()
    {
        ReleaseBridge();
        _currentRun = _travelAction = _turnAction = _liftAction = null;
        _runs.Clear();
        _bridgeStart = 0;
        _pendingYaw = null;
        _travelPath = null;
        _turn = null;
        _liftSpec = null;
        _holding = false;
        _heldTravel = _travelOrigin = _turnPivot = new P2(0, 0);
        _turnNow = _turnBase = _lift = _liftStart = _liftCarry = _liftCarryAt = 0;
    }

    /// <summary>
    /// Nobody can see the figure (<see cref="FigureManager.Sight"/>): its clip, its hair, its garments and its clothing are
    /// posed at 8 Hz with the summed time (<see cref="FigureRest"/>). The frame it is seen again catches up at once.
    /// </summary>
    public bool Resting { get; set; }
    /// <summary>A pair scene or a finale that began this very frame is posed already.</summary>
    private bool AtRest => Resting && Pair is null && Finale is null;
    private static int _made;
    // The golden ratio spreads any number of figures evenly over the beat.
    private readonly FigureRest _rest = new(_made++ * 0.6180339887 % 1);
    /// <summary>Seconds the player has not advanced yet and the speed they ran at; more than 0 between two calls only
    /// while the figure rests.</summary>
    private double _unplayed;
    private float _unplayedSpeed;
    private (Skeleton3D? Of, bool Manual) _modifiersRest;

    /// <summary>How often the figure was posed (the check).</summary>
    public int PoseSteps { get; private set; }

    /// <summary>One frame's time for the player: it runs at the speed set for this frame.</summary>
    private void OweClip(double dt)
    {
        if (Player is not { } p) return;
        if (_unplayedSpeed != p.SpeedScale) PlayOwed();
        _unplayedSpeed = p.SpeedScale;
        _unplayed += dt;
    }

    private void PlayOwed()
    {
        if (Player is not { } p || _unplayed <= 0) return;
        float now = p.SpeedScale;
        p.SpeedScale = _unplayedSpeed;
        p.Advance(_unplayed);
        p.SpeedScale = now;
        _unplayed = 0;
    }

    /// <summary>
    /// The engine runs the skeleton's modifiers (secondary motion, strand hair, cloth, garment push) once a frame; a
    /// resting figure's run only with its pose (<see cref="UpdateFigure"/>).
    /// </summary>
    private void RestModifiers()
    {
        if (Skeleton is not { } skel) return;
        bool rest = AtRest, was = _modifiersRest.Of == skel && _modifiersRest.Manual;
        if (was != rest)
            skel.ModifierCallbackModeProcess = rest ? Skeleton3D.ModifierCallbackModeProcessEnum.Manual : Skeleton3D.ModifierCallbackModeProcessEnum.Idle;
        _modifiersRest = (skel, rest);
    }

    private double WeightOf(BridgeRun run)
        => run.FadeOutAt is { } at ? Math.Max(0, 1 - (_animTime - at) / ClipLibraryRules.CrossfadeS) : 1;

    /// <summary>
    /// <c>Figure.update(dt)</c> for the native body: a clip-less rig's procedural gait first (<see cref="TickProcedural"/>);
    /// a turn remembered during a holding bridge becomes the target; the
    /// yaw eases; the animation advances (the player in manual mode, so pose and root motion stay in the same frame);
    /// a bridge that reached its end lets go; the turn ψ(t) goes onto the root and the instance is turned back about the
    /// pivot; the travel carries the instance; the lift follows the ramp, fading with the bridge's weight once it no
    /// longer owns the body.
    /// Nobody can see it (<see cref="Resting"/>): the pose waits for its beat, everything about WHERE the figure is goes on.
    /// </summary>
    public void UpdateFigure(double dt)
    {
        bool posed = _rest.Step(AtRest, dt, out double due);
        OweClip(dt);
        RestModifiers();
        if (posed) TickProcedural(due);
        if (_pendingYaw is { } py && !HoldsFacing)
        {
            TargetYaw = py;
            _pendingYaw = null;
        }
        Yaw = NpcWalk.EaseYaw(Yaw, TargetYaw, dt);
        _animTime += dt;
        if (posed)
        {
            PoseSteps++;
            if (Secondary is not null) Secondary.FreshRig = false;
            if (_unplayed > 0) PlayOwed();
            else Player?.Advance(0);
            // The open mouth of the last surface pass, over whatever the clip wrote for the jaw (FigureSurface).
            _channels?.Surface.PoseMouth();
        }
        foreach (var run in _runs) run.Time = Math.Min(run.Length, run.Time + dt);
        if (_transition is { } tr && tr.Time >= tr.Length) ReleaseBridge();   // the mixer's "finished"
        bool turning = _turn is not null && _turnAction is not null;
        if (turning)
        {
            _turnNow = BridgeTravel.TurnAt(_turn!, _turnAction!.Time);
            Yaw = _turnBase + _turnNow;
            TargetYaw = Yaw;
            _holding = true;
            if (!OwnsBody(_turnAction))
            {
                _turn = null;
                _turnAction = null;
            }
        }
        bool travelling = _travelPath is not null && _travelAction is not null;
        if (travelling)
        {
            var (tx, tz) = BridgeTravel.TravelAt(_travelPath!, _travelAction!.Time);
            _heldTravel = new P2(_travelOrigin.X + tx * BaseScale, _travelOrigin.Z + tz * BaseScale);
            _holding = true;
            if (!OwnsBody(_travelAction))
            {
                _travelPath = null;
                _travelAction = null;
            }
        }
        if (_liftAction is { } la && _liftSpec is not null)
        {
            double lift = LiftValue(la.Time);
            if (OwnsBody(la)) _lift = lift;
            else
            {
                double weight = WeightOf(la);
                if (weight > 1e-4) _lift = lift * weight;
                else
                {
                    _lift = 0;
                    _liftCarry = 0;
                    _liftAction = null;
                    _liftSpec = null;
                }
            }
        }
        _runs.RemoveAll(r => r != _transition && r != _currentRun && r != _liftAction && r != _turnAction && r != _travelAction
                             && WeightOf(r) <= 0);
        ApplyRotation();
        ApplyBody();
        if (!posed) return;
        // after the clip pose, in phase A: the offset is in the bone poses before any skeleton updates (PairHeightPose)
        TickPairHeight(due);
        // figureRuntime.ts poseStep: the pose is final, the draped garments take their pose shapes.
        PoseShapes?.Update();
        TickSecondary();
        // The engine counts an awake figure's own frame; what a rest owes comes on top.
        double owed = AtRest ? due : due - dt;
        if (owed > 0) Skeleton?.Advance(owed);
    }
}
