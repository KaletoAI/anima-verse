using System;
using System.Collections.Generic;

namespace AnimaNative.Figures;

/// <summary>The world positions of the bones the contact targets read (contactTarget.ts <c>TargetBones</c>); a bone
/// the rig lacks stays null. <c>HeadZ</c> is the head bone's unit +Z, <c>HeadY</c> its raw +Y column (its length is the
/// world scale), <c>MouthO</c> / <c>MouthB</c> the measured opening and its throat point.</summary>
public sealed class TargetBones
{
    public V3? LeftHand, LeftHandMiddle1, LeftHandIndex1, LeftHandPinky1;
    public V3? RightHand, RightHandMiddle1, RightHandIndex1, RightHandPinky1;
    public V3? Head, HeadTopEnd, LeftEye, RightEye;
    public V3? HeadZ, HeadY, MouthO, MouthB;

    /// <summary>contactTarget.ts <c>TARGET_BONE_NAMES</c> (normalised bone names).</summary>
    public static readonly string[] Names =
    {
        "lefthand", "lefthandmiddle1", "lefthandindex1", "lefthandpinky1", "righthand", "righthandmiddle1", "righthandindex1",
        "righthandpinky1", "head", "headtop_end", "lefteye", "righteye",
    };

    /// <summary>Set the bone of a normalised name (the keys of the TypeScript object); false for another name.</summary>
    public bool Set(string key, V3? value)
    {
        switch (key)
        {
            case "lefthand": LeftHand = value; return true;
            case "lefthandmiddle1": LeftHandMiddle1 = value; return true;
            case "lefthandindex1": LeftHandIndex1 = value; return true;
            case "lefthandpinky1": LeftHandPinky1 = value; return true;
            case "righthand": RightHand = value; return true;
            case "righthandmiddle1": RightHandMiddle1 = value; return true;
            case "righthandindex1": RightHandIndex1 = value; return true;
            case "righthandpinky1": RightHandPinky1 = value; return true;
            case "head": Head = value; return true;
            case "headtop_end": HeadTopEnd = value; return true;
            case "lefteye": LeftEye = value; return true;
            case "righteye": RightEye = value; return true;
            case "headZ": HeadZ = value; return true;
            case "headY": HeadY = value; return true;
            case "mouthO": MouthO = value; return true;
            case "mouthB": MouthB = value; return true;
            default: return false;
        }
    }
}

/// <summary>A point target in the current frame (contactTarget.ts <c>TargetFrame</c>): the palm centre, the axis across
/// the palm and the target radius.</summary>
public readonly record struct TargetFrame(string Id, V3 O, V3 U, double R);

/// <summary>
/// The contact targets of a clip's contact relations — packages/scene-render/src/contactTarget.ts (the mouth channel
/// from the head bones, the hand point targets) and mouthOpen.ts <c>mouthApproach</c>. Godot-free. Vectors:
/// shared/test-vectors/channel_rules.json.
/// </summary>
public static class ContactTarget
{
    /// <summary><c>CONTACT_TARGETS</c>.</summary>
    public static readonly string[] Targets = { "channel", "mouth", "hand_left", "hand_right", "none" };
    /// <summary><c>POINT_TARGETS</c>.</summary>
    public static readonly string[] PointTargets = { "hand_left", "hand_right" };
    /// <summary><c>POINT_TARGET_OPS</c>: the ops whose chains aim at a point target or the mouth.</summary>
    public static readonly IReadOnlyList<string> PointTargetOps = new[] { "attached_part", "appendage_chain" };
    /// <summary><c>TARGET_RADIUS_M</c> (both hands).</summary>
    public const double TargetRadiusM = 0.025;
    /// <summary><c>MOUTH_CHANNEL_ID</c>.</summary>
    public const string MouthChannelId = "mouth";

    /// <summary><c>MOUTH</c>: the mouth channel's shape as shares of the head length L (bone → head-top end).</summary>
    public const double MouthForward = 0.5, MouthUp = 0.15, MouthLengthM = 0.2, MouthDepth = 0.5, MouthRadius = 0.1, MouthFunnel = 0.15,
        MouthConeDeg = 35, MouthMinLength = 0, MouthCompressMin = 0.6, MouthTiltDeg = -20;

    /// <summary>mouthOpen.ts <c>MOUTH_APPROACH_M</c> / <c>MOUTH_APPROACH_CONE_DEG</c>.</summary>
    public const double MouthApproachM = 0.04;
    public const double MouthApproachConeDeg = 15;

    public static bool IsPointTarget(string? v) => v == "hand_left" || v == "hand_right";
    public static bool IsContactTarget(string? v) => v is not null && Array.IndexOf(Targets, v) >= 0;

    private static double Len(V3 p) => Math.Sqrt(p.X * p.X + p.Y * p.Y + p.Z * p.Z);
    private static V3? Unit(V3 p) { double l = Len(p); return l > 1e-9 ? p * (1 / l) : null; }

    /// <summary><c>tiltAbout</c>: v turned about k by angle (Rodrigues); unchanged for a zero axis or angle.</summary>
    private static V3 TiltAbout(V3 v, V3 k, double angle)
    {
        if (Unit(k) is not { } ku || angle == 0) return v;
        double c = Math.Cos(angle), s = Math.Sin(angle);
        return v * c + ku.Cross(v) * s + ku * (ku.Dot(v) * (1 - c));
    }

    /// <summary><c>targetFrame</c>: O = the midpoint of the hand and the middle-finger root (without one: of the index
    /// and pinky roots), u = pinky − index, normalised; null when a bone is missing.</summary>
    public static TargetFrame? TargetFrameOf(string id, TargetBones bones)
    {
        bool left = id == "hand_left";
        V3? hand = left ? bones.LeftHand : bones.RightHand, idx = left ? bones.LeftHandIndex1 : bones.RightHandIndex1,
            pin = left ? bones.LeftHandPinky1 : bones.RightHandPinky1;
        if (hand is not { } h || idx is not { } ix || pin is not { } pk) return null;
        V3 mid = (left ? bones.LeftHandMiddle1 : bones.RightHandMiddle1) ?? (ix + pk) * 0.5;
        if (Unit(pk - ix) is not { } u) return null;
        return new TargetFrame(id, (h + mid) * 0.5, u, TargetRadiusM);
    }

    /// <summary><c>targetFrames</c>: the point targets the figure has, in <see cref="PointTargets"/> order.</summary>
    public static List<TargetFrame> TargetFramesOf(TargetBones bones)
    {
        var list = new List<TargetFrame>(2);
        foreach (var id in PointTargets) if (TargetFrameOf(id, bones) is { } f) list.Add(f);
        return list;
    }

    /// <summary><c>headFrame</c>: the head bone H, the head length L, up h and the face direction f (the eyes'
    /// midpoint or the head bone's +Z, with its h share removed).</summary>
    private static (V3 H, double L, V3 Up, V3 F)? HeadFrame(TargetBones bones)
    {
        if (bones.Head is not { } hd) return null;
        var top = bones.HeadTopEnd;
        double l = top is { } t ? Len(t - hd) : MouthLengthM * (bones.HeadY is { } hy ? Len(hy) : 1);
        if (!(l > 1e-6)) return null;
        V3 h = (top is { } t2 ? Unit(t2 - hd) : null) ?? (bones.HeadY is { } hy2 ? Unit(hy2) : null) ?? new V3(0, 1, 0);
        V3? f = null;
        if (bones.LeftEye is { } le && bones.RightEye is { } re) f = (le + re) * 0.5 - hd;
        else if (bones.HeadZ is { } hz) f = hz;
        if (f is not { } fv) return null;
        return Unit(fv - h * fv.Dot(h)) is { } fu ? (hd, l, h, fu) : null;
    }

    /// <summary><c>mouthChannel</c> (Ruling A159 / A193): O = H + f·forward·L + h·up·L (or the measured opening),
    /// u = −f (or the measured throat direction) tilted by −tiltDeg about h × f; depth, radius and funnel as shares of
    /// L; accepts <see cref="PointTargetOps"/>, any running pair interaction.</summary>
    public static ChannelNow? MouthChannel(TargetBones bones, IReadOnlyList<string>? suppress = null)
    {
        if (HeadFrame(bones) is not var (hd, l, h, f)) return null;
        V3? measured = bones.MouthO is { } mo && bones.MouthB is { } mb ? Unit(mb - mo) : null;
        return new ChannelNow(MouthChannelId,
            measured is not null ? bones.MouthO!.Value : hd + f * (MouthForward * l) + h * (MouthUp * l),
            TiltAbout(measured ?? f * -1, h.Cross(f), -MouthTiltDeg * Math.PI / 180),
            MouthDepth * l, MouthRadius * l, MouthConeDeg, MouthFunnel * l, PointTargetOps, MouthMinLength, MouthCompressMin, null,
            suppress ?? Array.Empty<string>());
    }

    /// <summary><c>orientAlong</c>: a hand's axis is flipped to run base → tip; a channel's is kept.</summary>
    public static V3 OrientAlong(string id, V3 u, V3 tip, V3 @base)
        => !IsPointTarget(id) ? u : u.Dot(tip - @base) < 0 ? u * -1 : u;

    /// <summary>mouthOpen.ts <c>mouthApproach</c>: 0 … 1, how far a mouth opens for an accepted chain before it
    /// engages — 0 when the lever is more than α + δ off u or the tip lies outside the widened cone, rising linearly
    /// from s = −(F + A) to 1 at s = −F.</summary>
    public static double MouthApproach(double s, double rho, double leverDeg, double r, double funnel, double coneDeg)
    {
        if (!double.IsFinite(s) || !double.IsFinite(rho) || !(leverDeg <= coneDeg + MouthApproachConeDeg)) return 0;
        double allowed = r + Math.Max(0, -s) * Math.Tan((coneDeg + MouthApproachConeDeg) * Math.PI / 180);
        if (rho > allowed) return 0;
        double t = (s + funnel + MouthApproachM) / MouthApproachM;
        return Math.Min(1, Math.Max(0, t));
    }
}
