using System;
using System.Collections.Generic;
using AnimaNative.Overview;

namespace AnimaNative.Figures;

/// <summary>
/// The steps of one figure's frame around a pair contact that sit OUTSIDE the secondary motion in the TypeScript
/// (figureRuntime.ts <c>applyRootAngle</c> / <c>bodyFrame</c> / <c>targetsNow</c>, and the place preview's
/// <c>bendBones</c>: findContact → contactSampleOf → bendSample → bendChain), over a <see cref="MotionRig"/>.
/// Godot-free; the end-to-end vectors (shared/test-vectors/channel_frame.json) run through it.
/// </summary>
public static class PairContact
{
    /// <summary>The rig nodes the body frame and the contact targets read, looked up once per rig.</summary>
    public sealed class Nodes
    {
        public int Hips = -1, Spine = -1, LeftUpLeg = -1, RightUpLeg = -1;
        /// <summary>Node per <see cref="TargetBones.Names"/> entry (−1 = the rig has none).</summary>
        public readonly int[] Targets = new int[TargetBones.Names.Length];

        /// <summary>The first node of each normalised name (figureRuntime.ts takes the first bone in traversal order).</summary>
        public static Nodes Of(MotionRig rig)
        {
            var nodes = new Nodes();
            Array.Fill(nodes.Targets, -1);
            for (int i = 0; i < rig.Count; i++)
            {
                string k = BoneNames.Norm(rig.Names[i]);
                if (k == "hips" && nodes.Hips < 0) nodes.Hips = i;
                else if (k == "spine" && nodes.Spine < 0) nodes.Spine = i;
                else if (k == "leftupleg" && nodes.LeftUpLeg < 0) nodes.LeftUpLeg = i;
                else if (k == "rightupleg" && nodes.RightUpLeg < 0) nodes.RightUpLeg = i;
                int t = Array.IndexOf(TargetBones.Names, k);
                if (t >= 0 && nodes.Targets[t] < 0) nodes.Targets[t] = i;
            }
            return nodes;
        }
    }

    /// <summary>figureRuntime.ts <c>bodyFrame</c>: <see cref="ChainBend.BodyFrameOf"/> from the hips, the spine and the
    /// two hip joints; the figure root's +X / +Y when the rig names none of them (or the body is degenerate).</summary>
    public static BendFrame BodyFrame(MotionRig rig, Nodes nodes)
    {
        if (nodes.Hips >= 0 && nodes.Spine >= 0 && nodes.LeftUpLeg >= 0 && nodes.RightUpLeg >= 0
            && ChainBend.BodyFrameOf(rig.World[nodes.Hips].Position(), rig.World[nodes.Spine].Position(),
                                     rig.World[nodes.LeftUpLeg].Position(), rig.World[nodes.RightUpLeg].Position()) is { } frame) return frame;
        var m = rig.Base;
        static V3 Unit(double x, double y, double z)
        {
            double n = Math.Sqrt(x * x + y * y + z * z);
            if (n == 0) n = 1;
            return new V3(x / n, y / n, z / n);
        }
        return new BendFrame(Unit(m.Xx, m.Xy, m.Xz), Unit(m.Yx, m.Yy, m.Yz));
    }

    /// <summary>figureRuntime.ts <c>targetsNow</c>: the point targets (hands) from the current bones, written into
    /// <paramref name="into"/> (cleared first).</summary>
    public static void TargetsNow(MotionRig rig, Nodes nodes, TargetBones scratch, List<TargetFrame> into)
    {
        into.Clear();
        for (int t = 0; t < nodes.Targets.Length; t++)
        {
            int n = nodes.Targets[t];
            scratch.Set(TargetBones.Names[t], n >= 0 ? rig.World[n].Position() : null);
        }
        foreach (var id in ContactTarget.PointTargets) if (ContactTarget.TargetFrameOf(id, scratch) is { } f) into.Add(f);
    }

    /// <summary>
    /// figureRuntime.ts <c>applyRootAngle</c> (Ruling A158): the clip's root angle as one turn of the first chain with
    /// a point-target op, about the body's side and up axes, at the end of the figure's secondary step and before
    /// anything inspects or bends the chain. True when a turn was applied.
    /// </summary>
    public static bool ApplyRootAngle(SecondaryMotion motion, MotionRig rig, Nodes nodes, RootAngle? angle)
    {
        if (angle is not { } a || (a.PitchDeg == 0 && a.YawDeg == 0)) return false;
        var chains = motion.OpChains();
        int ci = -1;
        for (int i = 0; i < chains.Count && ci < 0; i++)
            if (chains[i].Segments > 0 && Has(ContactTarget.PointTargetOps, chains[i].Op)) ci = i;
        if (ci < 0) return false;
        if (ChainBend.RootTurn(chains[ci].Segments, BodyFrame(rig, nodes), a) is not { } q) return false;
        Span<BendTurn> turn = stackalloc BendTurn[1];
        turn[0] = new BendTurn(0, q);
        motion.BendChain(ci, turn);
        return true;
    }

    /// <summary>
    /// The chain bend of one contact relation, as the Poses tab's place preview applies it after the secondary step
    /// (<c>bendBones</c>): the entering figure's chain that meets the receiving figure's <paramref name="target"/>
    /// (<see cref="ChainBend.FindContact"/>), sampled (<see cref="ChainBend.SampleOf"/>), bent under the clip's limits
    /// at the chain's raised fraction (<see cref="ChainBend.BendOf"/>) and written to the bones
    /// (<see cref="SecondaryMotion.BendChain"/>). Null without a contact.
    /// </summary>
    public static BendResult? BendToTarget(SecondaryMotion entering, IReadOnlyList<ChannelNow> channels, IReadOnlyList<TargetFrame> targets,
                                           string target, BendLimits limits)
        => BendToTarget(entering, channels, targets, target, limits, out _);

    /// <summary>The same, and the sample the bend was solved on (the chain BEFORE it was bent; null without a contact).</summary>
    public static BendResult? BendToTarget(SecondaryMotion entering, IReadOnlyList<ChannelNow> channels, IReadOnlyList<TargetFrame> targets,
                                           string target, BendLimits limits, out ContactSample? sample)
    {
        sample = null;
        var chains = entering.OpChains();
        if (ChainBend.FindContact(chains, channels, targets, target) is not { } hit) return null;
        if (ChainBend.SampleOf(chains, channels, targets, hit) is not { } taken) return null;
        sample = taken;
        var bend = ChainBend.BendOf(taken, limits);
        if (bend is not null && bend.Turns.Length > 0) entering.BendChain(hit.Chain, bend.Turns);
        return bend;
    }

    private static bool Has(IReadOnlyList<string> list, string value)
    {
        for (int i = 0; i < list.Count; i++) if (list[i] == value) return true;
        return false;
    }
}
