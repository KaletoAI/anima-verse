using System;
using System.Collections.Generic;

namespace AnimaNative.Figures;

/// <summary>
/// THE OPEN MOUTH (Ruling A203) — packages/scene-render/src/mouthOpen.ts and its consumer figureRuntime.ts
/// <c>driveMouth</c>: how far the chains at a figure's mouth channel open it, and the jaw turn that shows it. The
/// value drives the morph target <see cref="Target"/> on every body mesh that has it and the bone <see cref="JawBone"/>
/// when the rig has one; a model with neither is not driven at all (<c>bindMouthOpen</c> returns null). The value is
/// max(contact, manual), clamped to [0, 1]; nothing smooths it — it follows the engagement weight w (which ramps by
/// dt / <see cref="Channels.BlendS"/>) and the approach (linear in the distance), and is 0 again when the part has
/// left. Godot-free. Vectors: shared/test-vectors/channel_rules.json.
/// </summary>
public static class MouthOpen
{
    /// <summary><c>MOUTH_OPEN_TARGET</c>: the morph target of the built mouth.</summary>
    public const string Target = "mouth_open";
    /// <summary><c>JAW_BONE</c>: the jaw's normalised bone name.</summary>
    public const string JawBone = "jaw";
    /// <summary><c>JAW_OPEN_DEG</c>: the jaw's turn at value 1 unless the bone carries its own <c>mouth_open_deg</c>.</summary>
    public const double JawOpenDeg = 30;
    /// <summary><c>MOUTH_OPEN_MARGIN_M</c>: the free height beyond the part's diameter.</summary>
    public const double MarginM = 0.004;

    /// <summary><c>mouthPassHeight</c>: the height a part must pass with the mouth fully open — the free height between
    /// the teeth when the body has them, else the lips' opening; 0 without either.</summary>
    public static double PassHeight(double? openHeight, double? teethGap)
    {
        if (teethGap is { } gap && gap > 0) return gap;
        return openHeight is { } h && h > 0 ? h : 0;
    }

    /// <summary><c>mouthPassHeight</c> of a payload channel (null = no built mouth: 0).</summary>
    public static double PassHeight(ChannelRecord? channel) => channel is null ? 0 : PassHeight(channel.OpenHeight, channel.TeethGap);

    /// <summary><c>mouthOpenFor</c>: how far the mouth must open for a part of <paramref name="radius"/> when the fully
    /// open mouth is <paramref name="openHeight"/> high.</summary>
    public static double OpenFor(double radius, double openHeight)
    {
        if (!(radius > 0) || !(openHeight > 0)) return 0;
        return Math.Min(1, Math.Max(0, (2 * radius + MarginM) / openHeight));
    }

    /// <summary>
    /// figureRuntime.ts <c>driveMouth</c>, one occupant of the mouth channel folded into <paramref name="value"/>:
    /// engaged, the value its thickest link × w needs; approaching, approach × the value the whole part needs; the
    /// larger of both, and the largest over the occupants.
    /// </summary>
    public static double Fold(double value, double w, double approach, double maxSegmentR, double height)
        => Math.Max(value, Math.Max(OpenFor(maxSegmentR * w, height), approach * OpenFor(maxSegmentR, height)));

    /// <summary><c>clamp01</c> of the binding: a value that is no finite number is 0.</summary>
    public static double Clamp01(double v) => double.IsFinite(v) ? Math.Min(1, Math.Max(0, v)) : 0;

    /// <summary>The jaw's full turn in radians: the bone's own <c>mouth_open_deg</c> when in (0, 90], else
    /// <see cref="JawOpenDeg"/>.</summary>
    public static double JawFull(double? deg) => (deg is { } d && d > 0 && d <= 90 ? d : JawOpenDeg) * Math.PI / 180;

    /// <summary>The jaw's turn axis in the bone's own axes: the model's +X there — the first ROW of the bone's bind
    /// rotation (model ← bone), normalised.</summary>
    public static V3 JawAxis(Overview.Affine bind)
    {
        double n = Math.Sqrt(bind.Xx * bind.Xx + bind.Yx * bind.Yx + bind.Zx * bind.Zx);
        if (n == 0) n = 1;
        return new V3(bind.Xx / n, bind.Yx / n, bind.Zx / n);
    }

    /// <summary>The jaw's local rotation at <paramref name="value"/>: rest · Q(axis, value · full).</summary>
    public static Quat JawPose(Quat rest, V3 axis, double value, double full)
    {
        double half = value * full / 2, s = Math.Sin(half);
        return rest * new Quat(axis.X * s, axis.Y * s, axis.Z * s, Math.Cos(half));
    }
}

/// <summary>
/// The state of one bound mouth (mouthOpen.ts <c>MouthOpen</c>): contact and manual value, the applied one, and the
/// rule of the jaw — the bone is left alone until the value is first above 0 and is written once more (its rest) when
/// it returns to 0.
/// </summary>
public sealed class MouthOpenState
{
    private double _contact, _manual;
    private bool _driven;
    public double Value { get; private set; }
    /// <summary>The jaw is to be written this frame (see the class comment).</summary>
    public bool WriteJaw { get; private set; }

    public void SetContact(double v) { _contact = MouthOpen.Clamp01(v); Apply(); }
    public void SetManual(double v) { _manual = MouthOpen.Clamp01(v); Apply(); }

    private void Apply()
    {
        Value = Math.Max(_contact, _manual);
        WriteJaw = Value > 0 || _driven;
        if (WriteJaw) _driven = Value > 0;
    }
}
