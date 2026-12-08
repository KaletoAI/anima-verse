using System;
using System.Collections.Generic;
using System.Linq;
using AnimaNative.Overview;
using Godot;

namespace AnimaNative.Figures;

/// <summary>
/// What a partner reads of one figure in a pair frame (figureRuntime.ts <c>partnerSnapshot</c> / <c>targetsNow</c>):
/// its channels (declared ones bound to the body skin, the mouth from the head bones — <see cref="ChannelBinding"/>)
/// and its point targets (the hands), from the bones as the AnimationMixer posed them this frame. It keeps its own
/// <see cref="MotionRig"/> of the skeleton (node = bone index), so a figure without any secondary motion can still be
/// the receiving one. The frames are the native ones of <see cref="CollisionBinding"/>: bone world = skeleton global ·
/// bone global pose, bone inverse = the skin's bind pose, the mesh and bind matrices are the identity.
/// </summary>
public sealed class FigureChannels
{
    private readonly Skeleton3D _skel;
    private readonly MotionRig _rig;
    private readonly ChannelBinding? _binding;
    private readonly PairContact.Nodes _nodes;
    private readonly TargetBones _bones = new();
    private readonly Func<int, Affine> _boneWorld;

    /// <summary>The snapshot of the last <see cref="Take"/> (reused; valid until the next one).</summary>
    public PartnerSnapshot Snapshot { get; } = new();
    /// <summary>The point targets of the last <see cref="Take"/>.</summary>
    public List<TargetFrame> Targets { get; } = new();
    /// <summary>Declared channels and the mouth this figure offers (0 = hands only).</summary>
    public int ChannelCount => _binding?.Channels.Count ?? 0;

    private FigureChannels(Skeleton3D skel, MotionRig rig, ChannelBinding? binding)
    {
        _skel = skel;
        _rig = rig;
        _binding = binding;
        _nodes = PairContact.Nodes.Of(rig);
        _boneWorld = n => _rig.World[n];
    }

    /// <summary>
    /// channels.ts <c>bindChannels</c> for a figure body: the body joints (collision.ts <c>bodyJoints</c>), the BODY
    /// skins' bind positions with four influences per vertex (a surface with eight keeps its four heaviest), the head
    /// bones. A figure without a collision payload still offers its hands.
    /// </summary>
    public static FigureChannels Create(Node3D body, Skeleton3D skel, CollisionPayload? collision)
    {
        var rig = SecondaryMotionModifier.RigOf(skel, SecondaryMotionModifier.ToAffine(skel.IsInsideTree() ? skel.GlobalTransform : skel.Transform));
        ChannelBinding? binding = null;
        if (collision is not null)
        {
            var joints = StrandHairModifier.BodyJoints(body, skel);
            var skins = new List<ChannelSkin>();
            if (collision.Channels.Count > 0)
                foreach (var p in BridgeFit.SkinsOf(body, skel))
                {
                    if (SecondaryMotionModifier.IsGarment(p.Owner as Node, body)) continue;
                    int n = p.VertexCount;
                    var positions = new double[n * 3];
                    for (int i = 0; i < positions.Length; i++) positions[i] = p.Rest[i];
                    var index = new int[n * 4];
                    var weight = new double[n * 4];
                    Span<bool> used = stackalloc bool[Math.Max(1, p.Slots)];
                    for (int v = 0; v < n; v++)
                    {
                        used.Clear();
                        for (int k = 0; k < 4; k++)
                        {
                            // A four-slot surface as stored; of eight slots the four heaviest, the earlier slot on a tie.
                            int slot = -1;
                            if (p.Slots <= 4) slot = k < p.Slots ? k : -1;
                            else
                                for (int s = 0; s < p.Slots; s++)
                                    if (!used[s] && (slot < 0 || p.Weights[v * p.Slots + s] > p.Weights[v * p.Slots + slot])) slot = s;
                            if (slot < 0) continue;
                            used[slot] = true;
                            index[v * 4 + k] = p.Bones[v * p.Slots + slot];
                            weight[v * 4 + k] = p.Weights[v * p.Slots + slot];
                        }
                    }
                    var bones = new BodyJoint[p.BindNodes.Length];
                    for (int i = 0; i < bones.Length; i++) bones[i] = new BodyJoint(p.BindNodes[i], p.BindPoses[i]);
                    skins.Add(new ChannelSkin(positions, index, weight, bones));
                }
            var head = new Dictionary<string, int>();
            for (int i = 0; i < rig.Count; i++)
            {
                string k = BoneNames.Norm(rig.Names[i]);
                if (k is "head" or "headtop_end" or "lefteye" or "righteye") head.TryAdd(k, i);
            }
            binding = ChannelBinding.Bind(collision, joints, skins, head, Affine.Identity, n => rig.World[n], Affine.Identity, Affine.Identity);
        }
        return new FigureChannels(skel, rig, binding);
    }

    /// <summary>Read the posed bones and rebuild channels and targets — once per frame, before anybody's secondary step.</summary>
    public void Take(string name, PartnerInteraction? interaction)
    {
        _rig.Base = SecondaryMotionModifier.ToAffine(_skel.IsInsideTree() ? _skel.GlobalTransform : _skel.Transform);
        for (int i = 0; i < _rig.Count; i++) _rig.Local[i] = SecondaryMotionModifier.ToAffine(_skel.GetBonePose(i));
        _rig.UpdateWorld();
        Snapshot.Name = name;
        Snapshot.Interaction = interaction;
        Snapshot.Channels.Clear();
        if (_binding is not null)
        {
            _binding.Update(_boneWorld, Affine.Identity, Affine.Identity);
            for (int i = 0; i < _binding.Channels.Count; i++) Snapshot.Channels.Add(_binding.Channels[i]);
        }
        PairContact.TargetsNow(_rig, _nodes, _bones, Targets);
    }
}

/// <summary>
/// PHASE B OF THE TWO-PHASE FIGURE FRAME in Godot (scene-render frameLoop.ts <c>runFigureFrame</c>, steps 1–3, and the
/// Poses tab's <c>bendBones</c>). Godot's order of one frame:
///   1. <c>FigureManager.Tick</c> (_Process): every figure is placed and its AnimationPlayer advanced by hand — all
///      skeletons are POSED (phase A). A figure in a running pair interaction is entered here (<see cref="Enter"/>).
///   2. the deferred skeleton updates run the modifiers, one skeleton after the other. The FIRST entered figure's
///      <see cref="SecondaryMotionModifier"/> to step takes every entered figure's snapshot (<see cref="Take"/>) — once,
///      before any solve, so the result does not depend on the order the skeletons are visited in. Channels and hands
///      hang on body bones no modifier of this client moves (the pair height applies no offset here), so a partner
///      read before its own modifiers ran is read on its final pose: no frame of lag.
///   3. each reader's secondary step gets its partners (the other members of ITS interaction — a channel engages only
///      within the same one, <see cref="Channels.Gate"/>, so the sphere plan of partnerFrame.ts would select nobody
///      else that matters; partner capsules are not read here), then the clip's root angle and the chain bend
///      (<see cref="AfterSecondary"/>). The bend reads the receiving figure's snapshot: the same values the
///      TypeScript reads after every secondary step, because that step moves no channel or hand.
///   4. a deferred call queued by the first step runs after the skeleton updates of this flush: <see cref="Completed"/>
///      (the place for what reads <see cref="OccupantsOf"/> — the channel openings).
/// </summary>
public sealed class PairChannelFrame
{
    /// <summary>One figure of a running interaction this frame.</summary>
    public sealed class Entry
    {
        public readonly PairChannelFrame Frame;
        public Entry(PairChannelFrame frame) { Frame = frame; }
        public string Name = "";
        public string InteractionId = "";
        public string Kind = "";
        public string Role = "";
        public ClipContact? Contact;
        public FigureChannels Channels = null!;
        /// <summary>The figure's secondary motion (null = none: it can only be the receiving one).</summary>
        public SecondaryMotion? Motion { get; internal set; }
        internal Entry? AutoReceiving;
        /// <summary>The snapshots of the other members of the interaction, in role order (filled by <see cref="Take"/>).</summary>
        public readonly List<PartnerSnapshot> Partners = new();
        internal readonly List<Entry> Others = new();
        /// <summary>The bend of this frame per relation (null entries are not kept); the check and the readout read it.</summary>
        public readonly List<BendResult> Bends = new();
        public bool RootTurned;
        /// <summary>Entered in the current frame (a figure keeps its entry; one not entered this frame reads nobody).</summary>
        public bool Live { get; internal set; }
    }

    private readonly List<Entry> _entries = new();
    private readonly Dictionary<string, List<(string From, SecondaryMotion.ChannelOccupant Occupant)>> _occupied = new(StringComparer.Ordinal);
    private bool _taken, _finishQueued;
    private readonly HashSet<string> _autoDone = new(StringComparer.Ordinal);
    private readonly List<Entry> _members = new();

    /// <summary>Raised once per frame after every entered figure's secondary step and bend (step 4).</summary>
    public event Action? Completed;
    /// <summary>The figures entered this frame.</summary>
    public IReadOnlyList<Entry> Entries => _entries;
    /// <summary>Frames in which a snapshot pass ran (the check's proof that it runs once).</summary>
    public long Takes { get; private set; }

    /// <summary>Start of a frame (before the figures step): nobody is entered.</summary>
    public void Begin()
    {
        foreach (var e in _entries) e.Live = false;
        _entries.Clear();
        _autoDone.Clear();
        foreach (var list in _occupied.Values) list.Clear();
        _taken = false;
    }

    /// <summary>Enter a figure that plays a pair/group half this frame, on the entry the figure keeps (its modifier
    /// holds the same one).</summary>
    public void Enter(Entry e, string name, string interactionId, string kind, string role, ClipContact? contact, FigureChannels channels,
                       SecondaryMotion? motion)
    {
        if (!ReferenceEquals(e.Frame, this)) throw new ArgumentException("the entry belongs to another frame");
        if (e.Live) return;
        e.Name = name; e.InteractionId = interactionId; e.Kind = kind; e.Role = role; e.Contact = contact; e.Channels = channels; e.Motion = motion; e.AutoReceiving = null;
        e.Partners.Clear(); e.Others.Clear(); e.Bends.Clear(); e.RootTurned = false; e.Live = true;
        _entries.Add(e);
    }

    /// <summary>Step 2: every entered figure's snapshot, once per frame (a later call does nothing).</summary>
    public void Take()
    {
        if (_taken) return;
        _taken = true;
        Takes++;
        foreach (var e in _entries) e.Channels.Take(e.Name, new PartnerInteraction(e.InteractionId, e.Kind));
        foreach (var e in _entries)
        {
            foreach (var o in _entries)
                if (!ReferenceEquals(o, e) && o.InteractionId == e.InteractionId && o.Name != e.Name) e.Others.Add(o);
            e.Others.Sort(static (p, q) => string.CompareOrdinal(p.Role, q.Role));
            for (int i = 0; i < e.Others.Count && i < PartnerFrame.PartnerMax; i++) e.Partners.Add(e.Others[i].Channels.Snapshot);
        }
        // PlacePreview.tsx findHit: a clip without declared relations has ONE auto-detected relation — the first
        // figure in place order one of whose chains a partner's declared channel accepts, with the first such partner.
        foreach (var e in _entries)
        {
            if (e.Contact is { Relations.Count: > 0 } || !_autoDone.Add(e.InteractionId)) continue;
            _members.Clear();
            _members.Add(e);
            _members.AddRange(e.Others);
            _members.Sort(static (p, q) => string.CompareOrdinal(p.Role, q.Role));
            bool found = false;
            foreach (var entering in _members)
            {
                if (found || entering.Motion is not { HasOpChains: true } motion) continue;
                foreach (var receiving in _members)
                {
                    if (ReferenceEquals(receiving, entering)
                        || ChainBend.FindContact(motion.OpChains(), receiving.Channels.Snapshot.Channels, receiving.Channels.Targets) is null) continue;
                    entering.AutoReceiving = receiving;
                    found = true;
                    break;
                }
            }
        }
    }

    /// <summary>
    /// Step 3 after a reader's secondary step: the clip's root angle on the attached part (figureRuntime.ts
    /// <c>applyRootAngle</c>, on the part places of the clip — <see cref="ClipContact.RootFor"/>), then per contact
    /// relation whose part place is this figure the chain bend toward the receiving figure's target under the clip's
    /// limits (<see cref="PairContact.BendToTarget"/>); a clip without relations bends the auto-detected pair. Last,
    /// the chain's occupants are filed under the partner they are in (<see cref="OccupantsOf"/>).
    /// </summary>
    public void AfterSecondary(Entry e, SecondaryMotion motion, MotionRig rig, PairContact.Nodes nodes)
    {
        if (!e.Live || !motion.HasOpChains) return;
        var contact = e.Contact;
        e.RootTurned = PairContact.ApplyRootAngle(motion, rig, nodes, contact?.RootFor(e.Role));
        var limits = contact?.Limits ?? ChainBend.DefaultLimits;
        bool declared = false;
        if (contact is not null)
            foreach (var rel in contact.Relations)
            {
                declared = true;
                if (rel.Part != e.Role || rel.Target == "none") continue;
                foreach (var o in e.Others)
                {
                    if (o.Role != rel.At) continue;
                    if (PairContact.BendToTarget(motion, o.Channels.Snapshot.Channels, o.Channels.Targets, rel.Target, limits) is { } bend) e.Bends.Add(bend);
                    break;
                }
            }
        if (!declared && e.AutoReceiving is { } receiving
            && PairContact.BendToTarget(motion, receiving.Channels.Snapshot.Channels, receiving.Channels.Targets, "channel", limits) is { } auto)
            e.Bends.Add(auto);
        foreach (var occ in motion.ChannelOccupants())
        {
            if (!_occupied.TryGetValue(occ.Partner, out var list)) _occupied[occ.Partner] = list = new();
            list.Add((e.Name, occ));
        }
    }

    /// <summary>frameLoop.ts <c>occupied</c>: who is in which of <paramref name="name"/>'s channels this frame (the
    /// entering figure's name and its occupant row — channel, w, link segments, k, the approach). Valid from
    /// <see cref="Completed"/> until the next <see cref="Begin"/>; the rows are the entering motion's own (reused).</summary>
    public IReadOnlyList<(string From, SecondaryMotion.ChannelOccupant Occupant)> OccupantsOf(string name)
        => _occupied.TryGetValue(name, out var list) ? list : Array.Empty<(string, SecondaryMotion.ChannelOccupant)>();

    /// <summary>Queue <see cref="Completed"/> behind the skeleton updates of this flush (once per frame).</summary>
    internal void QueueFinish()
    {
        if (_finishQueued) return;
        _finishQueued = true;
        Callable.From(Finish).CallDeferred();
    }

    private void Finish()
    {
        _finishQueued = false;
        Completed?.Invoke();
    }
}
