using System.Collections.Generic;
using Godot;

namespace AnimaNative.Figures;

public partial class FigureManager
{
    private readonly List<(V3 A, V3 B, double R)> _detachedSectionSegments = new();

    /// <summary>
    /// Current pair-channel occupant to display in the section view: the first occupant found for the running pair
    /// interaction the player's avatar takes part in, or — if none is found there — the first pair with an occupant.
    /// Valid after <see cref="PairChannelFrame.Completed"/> (or <see cref="PairChannelFrame.RunSurface"/>) until the
    /// next <see cref="PairChannelFrame.Begin"/>.
    /// </summary>
    public (Figure Owner, Figure Receiver, IReadOnlyList<(V3 A, V3 B, double R)> SegmentsWorld)? SectionViewTarget()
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

        if (avatarInteraction.Length > 0 && TryFindSectionTarget(entries, avatarInteraction, excludeInteractionId: null) is { } own)
            return own;

        return TryFindSectionTarget(entries, filterInteractionId: null,
            excludeInteractionId: avatarInteraction.Length > 0 ? avatarInteraction : null);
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

    private (Figure Owner, Figure Receiver, IReadOnlyList<(V3 A, V3 B, double R)> SegmentsWorld)? TryFindSectionTarget(
        IReadOnlyList<PairChannelFrame.Entry> entries,
        string? filterInteractionId,
        string? excludeInteractionId)
    {
        for (int i = 0; i < entries.Count; i++)
        {
            var e = entries[i];
            if (!e.Live)
                continue;
            if (filterInteractionId is not null && e.InteractionId != filterInteractionId)
                continue;
            if (excludeInteractionId is not null && e.InteractionId == excludeInteractionId)
                continue;

            var occupants = PairChannels.OccupantsOf(e.Name);
            if (occupants.Count == 0)
                continue;
            if (!_figures.TryGetValue(e.Name, out var receiver) || !IsSectionFigureReady(receiver))
                continue;

            for (int j = 0; j < occupants.Count; j++)
            {
                var (from, occ) = occupants[j];
                if (occ.Segments.Count == 0)
                    continue;
                if (!_figures.TryGetValue(from, out var owner) || ReferenceEquals(owner, receiver) || !IsSectionFigureReady(owner))
                    continue;

                return (owner, receiver, SegmentsInWorld(owner, occ.Segments));
            }
        }
        return null;
    }

    private static bool IsSectionFigureReady(Figure fig)
        => IsInstanceValid(fig)
           && fig.Skeleton is { } skel && IsInstanceValid(skel)
           && fig.Body is { } body && IsInstanceValid(body)
           && (fig.IsInsideTree() ? fig.IsVisibleInTree() : fig.Visible);

    /// <summary>
    /// <see cref="SecondaryMotionModifier.StepNow"/> bases its <see cref="MotionRig"/> on <c>skel.GlobalTransform</c>
    /// whenever the skeleton is in the scene tree, so <see cref="SecondaryMotion.ChannelOccupant.Segments"/> are already
    /// in world metres. If a detached skeleton is stepped outside the tree, compose the ancestor transforms above it.
    /// </summary>
    private IReadOnlyList<(V3 A, V3 B, double R)> SegmentsInWorld(
        Figure owner,
        List<(V3 A, V3 B, double R)> segments)
    {
        var skel = owner.Skeleton!;
        if (skel.IsInsideTree())
            return segments;

        var parentTransform = Transform3D.Identity;
        for (Node? n = skel.GetParent(); n is Node3D n3; n = n.GetParent())
            parentTransform = n3.Transform * parentTransform;

        if (parentTransform == Transform3D.Identity)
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
