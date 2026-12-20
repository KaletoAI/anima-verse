using System;
using System.Collections.Generic;
using System.Linq;
using Godot;

namespace AnimaNative.Figures;

/// <summary>
/// What the section view shows: the pair's part owner and receiver, the drawing's input (<see cref="Input"/>: the
/// receiver's channel and the part's segments with their core radii r_c, both in world metres), whether the part is
/// ENGAGED (in the channel), and the part's root and tip and the target opening's centre (world metres).
/// </summary>
public readonly record struct SectionTarget(
    Figure Owner,
    Figure Receiver,
    SectionInput Input,
    bool Engaged,
    V3 Root,
    V3 Tip,
    V3 Opening)
{
    /// <summary>The part's segments in world metres, root → tip.</summary>
    public IReadOnlyList<(V3 A, V3 B, double R)> SegmentsWorld => Input.Segments;
}

public partial class FigureManager
{

    /// <summary>
    /// The pair the section view shows: the running pair interaction the player's avatar takes part in, else the first one
    /// (in entry order) — whenever that pair has a contact relation between a part and a channel target (a declared
    /// channel or the mouth), engaged or not. Engaged (a channel occupant of that pair with segments): the occupant.
    /// Not engaged: the relation's part chain as bent this frame and the target's opening
    /// (<see cref="PairChannelFrame.Entry.Samples"/>). Valid after <see cref="PairChannelFrame.Completed"/> (or
    /// <see cref="PairChannelFrame.RunSurface"/>) until the next <see cref="PairChannelFrame.Begin"/>.
    /// </summary>
    public SectionTarget? SectionViewTarget()
    {
        var entries = PairChannels.Entries;
        if (entries.Count == 0)
            return null;

        string avatarInteraction = "";
        if (!string.IsNullOrEmpty(AvatarName))
        {
            for (int i = 0; i < entries.Count; i++)
            {
                var e = entries[i];
                if (e.Live && e.Name == AvatarName && e.InteractionId.Length > 0)
                {
                    avatarInteraction = e.InteractionId;
                    break;
                }
            }
        }

        if (avatarInteraction.Length > 0 && SectionTargetOf(entries, avatarInteraction) is { } own)
            return own;

        for (int i = 0; i < entries.Count; i++)
        {
            var e = entries[i];
            if (!e.Live || e.InteractionId.Length == 0 || e.InteractionId == avatarInteraction)
                continue;
            bool seen = false;
            for (int j = 0; j < i && !seen; j++)
                seen = entries[j].Live && entries[j].InteractionId == e.InteractionId;
            if (!seen && SectionTargetOf(entries, e.InteractionId) is { } first)
                return first;
        }
        return null;
    }

    private double _pairContactLogAt = double.NegativeInfinity;

    /// <summary>
    /// One diagnostic line at most every 2 s while a pair with a contact relation runs: who, each figure's loaded model,
    /// where each root stands, and how far the part's tip is from the target opening (or that it is engaged). It is what
    /// a report "the partner is too far away" is checked against. Runs on <see cref="PairChannelFrame.Completed"/>; true
    /// when it wrote the line.
    /// </summary>
    internal bool LogPairContact()
    {
        if (_clock - _pairContactLogAt < 2.0 || SectionViewTarget() is not { } t)
            return false;
        _pairContactLogAt = _clock;
        static string P(Vector3 v) => FormattableString.Invariant($"({v.X:0.000}, {v.Y:0.000}, {v.Z:0.000})");
        Vector3 At(Figure f) => f.IsInsideTree() ? f.GlobalPosition : f.Position;
        double gap = t.Engaged ? 0.0 : (t.Tip - t.Opening).Length();
        _log(FormattableString.Invariant(
            $"[figures] pair contact: part of '{t.Owner.CharacterName}' (model {t.Owner.LoadedSig ?? "-"}, root {P(At(t.Owner))}, yaw {t.Owner.Rotation.Y:0.000}) → '{t.Receiver.CharacterName}' (model {t.Receiver.LoadedSig ?? "-"}, root {P(At(t.Receiver))}, yaw {t.Receiver.Rotation.Y:0.000}): channel '{t.Input.ChannelId}' depth {t.Input.Depth:0.000} m radius {t.Input.Radius:0.0000} m, part '{t.Input.PartOp}' {(t.Engaged ? "engaged" : $"tip to opening {gap:0.000} m")}, tip ({t.Tip.X:0.000}, {t.Tip.Y:0.000}, {t.Tip.Z:0.000}), opening ({t.Opening.X:0.000}, {t.Opening.Y:0.000}, {t.Opening.Z:0.000})"));
        return true;
    }

    internal bool HasLiveOpChainPairEntry()
    {
        var entries = PairChannels.Entries;
        for (int i = 0; i < entries.Count; i++)
        {
            var e = entries[i];
            if (e.Live && e.Motion is { HasOpChains: true })
                return true;
        }
        return false;
    }

    internal bool AnyLiveOpChainManual()
    {
        var entries = PairChannels.Entries;
        for (int i = 0; i < entries.Count; i++)
        {
            var e = entries[i];
            if (e.Live && e.Motion is { HasOpChains: true }
                && _figures.TryGetValue(e.Name, out var fig) && IsInstanceValid(fig) && fig.SecondaryManual)
            {
                return true;
            }
        }
        return false;
    }

    /// <summary>
    /// The section target of one interaction: an engaged occupant first (its channel on the receiver, its segments), else
    /// its first channel relation (the channel whose opening the bend aimed at, the part chain as bent this frame with the
    /// links' core radii r_c).
    /// </summary>
    private SectionTarget? SectionTargetOf(IReadOnlyList<PairChannelFrame.Entry> entries, string interactionId)
    {
        for (int i = 0; i < entries.Count; i++)
        {
            var e = entries[i];
            if (!e.Live || e.InteractionId != interactionId)
                continue;

            var occupants = PairChannels.OccupantsOf(e.Name);
            if (occupants.Count == 0)
                continue;
            if (!_figures.TryGetValue(e.Name, out var receiver) || !IsSectionFigureReady(receiver))
                continue;

            // Several occupants at once (two chains, or one chain touching two channels): the one in the channel the
            // owner's relation aims at comes first, then the order of the frame.
            var order = Enumerable.Range(0, occupants.Count)
                .OrderBy(j => occupants[j].Occupant.Channel == RelationChannelId(entries, occupants[j].From, e, interactionId) ? 0 : 1)
                .ToList();
            foreach (int j in order)
            {
                var (from, occ) = occupants[j];
                if (occ.Segments.Count == 0 || !InInteraction(entries, from, interactionId))
                    continue;
                if (!_figures.TryGetValue(from, out var owner) || ReferenceEquals(owner, receiver) || !IsSectionFigureReady(owner))
                    continue;
                if (ChannelOf(e.Channels, occ.Channel, null) is not { } channel)
                    continue;

                // Drawn with the core radius r_c (the thickness the mesh shows), not the surface radius the channel opens to.
                var core = new List<(V3 A, V3 B, double R)>(occ.Segments.Count);
                for (int s = 0; s < occ.Segments.Count; s++)
                    core.Add((occ.Segments[s].A, occ.Segments[s].B, s < occ.CoreR.Count ? occ.CoreR[s] : occ.Segments[s].R));
                var segments = SegmentsInWorld(owner, core);
                var input = InputOf(receiver, e.Channels, channel, occ.Op, segments, occ.W, engaged: true);
                return new SectionTarget(owner, receiver, input, true,
                    segments[0].A, segments[^1].B, input.Opening);
            }
        }

        for (int i = 0; i < entries.Count; i++)
        {
            var e = entries[i];
            if (!e.Live || e.InteractionId != interactionId || e.Motion is not { } motion)
                continue;
            for (int k = 0; k < e.Samples.Count && k < e.Bends.Count && k < e.SampleReceivers.Count; k++)
            {
                var sample = e.Samples[k];
                if (!sample.Channel)
                    continue;
                string receiverName = e.SampleReceivers[k];
                if (receiverName == e.Name || !InInteraction(entries, receiverName, interactionId))
                    continue;
                if (!_figures.TryGetValue(e.Name, out var owner) || !IsSectionFigureReady(owner)
                    || !_figures.TryGetValue(receiverName, out var receiver) || ReferenceEquals(owner, receiver)
                    || !IsSectionFigureReady(receiver))
                    continue;
                var receiverEntry = EntryOf(entries, receiverName, interactionId);
                if (receiverEntry is null || ChannelOf(receiverEntry.Channels, null, sample.O) is not { } channel)
                    continue;
                // The chain as bent this frame (the sample holds it before the bend).
                var points = e.Bends[k].Points.Length >= 2 ? e.Bends[k].Points : sample.Chain;
                if (points.Length < 2)
                    continue;
                var (op, segments) = ChainSegments(owner, motion, points);
                if (segments.Count == 0)
                    continue;
                var input = InputOf(receiver, receiverEntry.Channels, channel, op, segments, 0.0, engaged: false);
                return new SectionTarget(owner, receiver, input, false,
                    segments[0].A, segments[^1].B, input.Opening);
            }
        }
        return null;
    }

    /// <summary>The id of the receiver's channel whose opening the owner's first channel relation aims at, or null.</summary>
    private static string? RelationChannelId(IReadOnlyList<PairChannelFrame.Entry> entries, string ownerName,
        PairChannelFrame.Entry receiverEntry, string interactionId)
    {
        if (EntryOf(entries, ownerName, interactionId) is not { } ownerEntry) return null;
        for (int k = 0; k < ownerEntry.Samples.Count && k < ownerEntry.SampleReceivers.Count; k++)
            if (ownerEntry.Samples[k].Channel && ownerEntry.SampleReceivers[k] == receiverEntry.Name)
                return ChannelOf(receiverEntry.Channels, null, ownerEntry.Samples[k].O)?.Id;
        return null;
    }

    private static PairChannelFrame.Entry? EntryOf(IReadOnlyList<PairChannelFrame.Entry> entries, string name, string interactionId)
    {
        for (int i = 0; i < entries.Count; i++)
            if (entries[i].Live && entries[i].Name == name && entries[i].InteractionId == interactionId)
                return entries[i];
        return null;
    }

    /// <summary>The receiver's channel of this frame: by id, else the one whose opening lies nearest <paramref name="near"/>.</summary>
    private static ChannelNow? ChannelOf(FigureChannels channels, string? id, V3? near)
    {
        var list = channels.Snapshot.Channels;
        ChannelNow? best = null;
        double bestD = double.PositiveInfinity;
        for (int i = 0; i < list.Count; i++)
        {
            var c = list[i];
            if (id is not null)
            {
                if (c.Id == id) return c;
                continue;
            }
            if (near is { } p && (c.O - p).Length() is var d && d < bestD)
            {
                bestD = d;
                best = c;
            }
        }
        return best;
    }

    /// <summary>
    /// The part chain whose root is nearest <paramref name="points"/>[0] among the owner's op chains: its op and the bent
    /// points as world segments with the links' core radii r_c (a link without a radius is left out, as an occupant row does).
    /// </summary>
    private (string Op, List<(V3 A, V3 B, double R)> Segments) ChainSegments(Figure owner, SecondaryMotion motion, V3[] points)
    {
        var chains = motion.OpChains();
        SecondaryMotion.OpChain? chain = null;
        double best = double.PositiveInfinity;
        for (int i = 0; i < chains.Count; i++)
        {
            double d = (chains[i].Point(0) - points[0]).Length();
            if (d < best) { best = d; chain = chains[i]; }
        }
        var list = new List<(V3 A, V3 B, double R)>();
        if (chain is null)
            return ("", list);
        for (int i = 0; i + 1 < points.Length && i < chain.Segments; i++)
        {
            double r = chain.Radius(i);
            if (!(r > 0)) continue;
            list.Add((points[i], points[i + 1], r));
        }
        return (chain.Op, SegmentsInWorld(owner, list));
    }

    /// <summary>The drawing's input: the channel and the receiver's body directions in world metres, and the part.</summary>
    private static SectionInput InputOf(Figure receiver, FigureChannels channels, ChannelNow channel, string op,
        IReadOnlyList<(V3 A, V3 B, double R)> segments, double engagement, bool engaged)
    {
        V3 o = InWorld(receiver, channel.O);
        V3 axis = InWorld(receiver, channel.O + channel.U) - o;
        double scale = axis.Length();
        if (!(scale > 1e-12)) scale = 1.0;
        var (up, front, headUp) = BodyDirections(receiver, channels);
        return new SectionInput(channel.Id, o, axis * (1.0 / scale), channel.Depth * scale, channel.R * scale, op,
            new List<(V3 A, V3 B, double R)>(segments), engagement, engaged, up, front, headUp);
    }

    /// <summary>
    /// The receiving body's directions from its rig this frame (world): up = hips → head, front = (left upper leg − right
    /// upper leg) × up (a figure facing +Z with +Y up has its left at +X, so X × Y = +Z), the head's up = head → head top
    /// (without a head-top bone: the head bone's +Y).
    /// </summary>
    private static (V3? Up, V3? Front, V3? HeadUp) BodyDirections(Figure fig, FigureChannels channels)
    {
        var rig = channels.Rig;
        int hips = -1, head = -1, top = -1, left = -1, right = -1;
        for (int i = 0; i < rig.Count; i++)
        {
            switch (BoneNames.Norm(rig.Names[i]))
            {
                case "hips": hips = i; break;
                case "head": head = i; break;
                case "headtop_end": top = i; break;
                case "leftupleg": left = i; break;
                case "rightupleg": right = i; break;
            }
        }
        V3 P(int i) => InWorld(fig, rig.World[i].Position());
        V3? up = hips >= 0 && head >= 0 ? P(head) - P(hips) : null;
        V3? front = up is { } u && left >= 0 && right >= 0 ? (P(left) - P(right)).Cross(u) : null;
        // Without a head-top bone (some rigs end at the head): the head bone's own +Y, which runs along the bone towards
        // the crown (Mixamo convention), moved into the world like the points.
        V3? headUp = head >= 0 && top >= 0 ? P(top) - P(head)
            : head >= 0 ? InWorld(fig, rig.World[head].Position() + rig.World[head].ApplyLinear(new V3(0, 1, 0))) - P(head) : null;
        return (up, front, headUp);
    }

    private static bool InInteraction(IReadOnlyList<PairChannelFrame.Entry> entries, string name, string interactionId)
    {
        for (int i = 0; i < entries.Count; i++)
            if (entries[i].Live && entries[i].Name == name && entries[i].InteractionId == interactionId)
                return true;
        return false;
    }

    private static bool IsSectionFigureReady(Figure fig)
        => IsInstanceValid(fig)
           && fig.Skeleton is { } skel && IsInstanceValid(skel)
           && fig.Body is { } body && IsInstanceValid(body)
           && (fig.IsInsideTree() ? fig.IsVisibleInTree() : fig.Visible);

    /// <summary>
    /// The transform above a skeleton stepped OUTSIDE the scene tree (its rigs then hold skeleton-local metres), or null
    /// when the rigs already hold world metres: <see cref="SecondaryMotionModifier.StepNow"/> and
    /// <see cref="FigureChannels.Take"/> base their <see cref="MotionRig"/> on <c>skel.GlobalTransform</c> whenever the
    /// skeleton is in the scene tree.
    /// </summary>
    private static Transform3D? DetachedParent(Figure fig)
    {
        var skel = fig.Skeleton!;
        if (skel.IsInsideTree())
            return null;
        var parentTransform = Transform3D.Identity;
        for (Node? n = skel.GetParent(); n is Node3D n3; n = n.GetParent())
            parentTransform = n3.Transform * parentTransform;
        return parentTransform == Transform3D.Identity ? null : parentTransform;
    }

    private static V3 InWorld(Figure fig, V3 p)
        => DetachedParent(fig) is { } parent ? SecondaryMotionModifier.ToAffine(parent).Apply(p) : p;

    /// <summary>The occupant's segments in world metres (<see cref="DetachedParent"/>), as a fresh list.</summary>
    private static List<(V3 A, V3 B, double R)> SegmentsInWorld(Figure owner, IReadOnlyList<(V3 A, V3 B, double R)> segments)
    {
        var list = new List<(V3 A, V3 B, double R)>(segments.Count);
        if (DetachedParent(owner) is not { } parentTransform)
        {
            for (int i = 0; i < segments.Count; i++) list.Add(segments[i]);
            return list;
        }
        var affine = SecondaryMotionModifier.ToAffine(parentTransform);
        double scale = parentTransform.Basis.Scale.Length() / System.Math.Sqrt(3.0);
        for (int i = 0; i < segments.Count; i++)
        {
            var seg = segments[i];
            list.Add((affine.Apply(seg.A), affine.Apply(seg.B), seg.R * scale));
        }
        return list;
    }

    internal void RegisterFigureForCheck(Figure figure) => _figures[figure.CharacterName] = figure;

    internal void UnregisterFigureForCheck(string name) => _figures.Remove(name);

    internal void SetAvatarNameForCheck(string avatarName) => AvatarName = avatarName;
}
