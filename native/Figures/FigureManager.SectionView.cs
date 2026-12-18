using System;
using System.Collections.Generic;
using Godot;

namespace AnimaNative.Figures;

/// <summary>
/// What the section view shows: the pair's part owner and receiver, and either the occupant's segments (ENGAGED: the
/// part is in a channel) or, while it is not, the part's root and tip and the target opening's centre — all in world metres.
/// </summary>
public readonly record struct SectionTarget(
    Figure Owner,
    Figure Receiver,
    IReadOnlyList<(V3 A, V3 B, double R)> SegmentsWorld,
    bool Engaged,
    V3 Root,
    V3 Tip,
    V3 Opening);

public partial class FigureManager
{
    private readonly List<(V3 A, V3 B, double R)> _detachedSectionSegments = new();
    private static readonly (V3 A, V3 B, double R)[] NoSegments = System.Array.Empty<(V3 A, V3 B, double R)>();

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
            $"[figures] pair contact: part of '{t.Owner.CharacterName}' (model {t.Owner.LoadedSig ?? "-"}, root {P(At(t.Owner))}, yaw {t.Owner.Rotation.Y:0.000}) → '{t.Receiver.CharacterName}' (model {t.Receiver.LoadedSig ?? "-"}, root {P(At(t.Receiver))}, yaw {t.Receiver.Rotation.Y:0.000}): {(t.Engaged ? "engaged" : $"tip to opening {gap:0.000} m")}, tip ({t.Tip.X:0.000}, {t.Tip.Y:0.000}, {t.Tip.Z:0.000}), opening ({t.Opening.X:0.000}, {t.Opening.Y:0.000}, {t.Opening.Z:0.000})"));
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

    /// <summary>The section target of one interaction: an engaged occupant first, else its first channel relation.</summary>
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

            for (int j = 0; j < occupants.Count; j++)
            {
                var (from, occ) = occupants[j];
                if (occ.Segments.Count == 0 || !InInteraction(entries, from, interactionId))
                    continue;
                if (!_figures.TryGetValue(from, out var owner) || ReferenceEquals(owner, receiver) || !IsSectionFigureReady(owner))
                    continue;

                var segments = SegmentsInWorld(owner, occ.Segments);
                return new SectionTarget(owner, receiver, segments, true,
                    segments[0].A, segments[segments.Count - 1].B, segments[segments.Count - 1].B);
            }
        }

        for (int i = 0; i < entries.Count; i++)
        {
            var e = entries[i];
            if (!e.Live || e.InteractionId != interactionId)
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
                // The chain as bent this frame (the sample holds it before the bend).
                var points = e.Bends[k].Points.Length >= 2 ? e.Bends[k].Points : sample.Chain;
                if (points.Length < 2)
                    continue;
                return new SectionTarget(owner, receiver, NoSegments, false,
                    InWorld(owner, points[0]), InWorld(owner, points[^1]), InWorld(receiver, sample.O));
            }
        }
        return null;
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

    /// <summary>The occupant's segments in world metres (<see cref="DetachedParent"/>).</summary>
    private IReadOnlyList<(V3 A, V3 B, double R)> SegmentsInWorld(
        Figure owner,
        List<(V3 A, V3 B, double R)> segments)
    {
        if (DetachedParent(owner) is not { } parentTransform)
            return segments;

        var affine = SecondaryMotionModifier.ToAffine(parentTransform);
        double scale = parentTransform.Basis.Scale.Length() / System.Math.Sqrt(3.0);
        _detachedSectionSegments.Clear();
        for (int i = 0; i < segments.Count; i++)
        {
            var seg = segments[i];
            _detachedSectionSegments.Add((affine.Apply(seg.A), affine.Apply(seg.B), seg.R * scale));
        }
        return _detachedSectionSegments;
    }

    internal void RegisterFigureForCheck(Figure figure) => _figures[figure.CharacterName] = figure;

    internal void UnregisterFigureForCheck(string name) => _figures.Remove(name);

    internal void SetAvatarNameForCheck(string avatarName) => AvatarName = avatarName;
}
