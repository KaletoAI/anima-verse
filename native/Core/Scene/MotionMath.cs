using System;

namespace AnimaNative.Scene;

/// <summary>What a screen moves by (the row field <c>motion</c>, kind <c>screen</c>; docs/schnittstellen-3d.md "Moving scenery").</summary>
public sealed record ScreenMotion(int Frames, string Mode, double IntervalS, bool Fade, double SpeedMps, double RunM,
                                  string Glitch, string[] Colors, int Seed);

/// <summary>What a hologram moves by (kind <c>hologram</c>).</summary>
public sealed record HologramMotion(string Mode, double PeriodS, double AmplitudeM, bool Flicker, int Seed);

/// <summary>A screen at one moment: the two pictures and how far the second covers the first, the run of a scrolling picture
/// as a share of its length, the brightness, the glitch pattern (0 = none) and the LINEAR colour of its light.</summary>
public readonly record struct ScreenState(int Frame, int Next, double Mix, double Offset, double Gain, int Glitch,
                                          double R, double G, double B);

/// <summary>A hologram at one moment.</summary>
public readonly record struct HologramState(double YawDeg, double LiftM, double Gain);

/// <summary>
/// Paket 6 D7, the moving scenery as pure functions of the motion clock — the SAME arithmetic as app/core/motion_math.py
/// (vectors: shared/test-vectors/motion.json). Every accident is a hash of the seed and the second, so all clients agree.
/// </summary>
public static class MotionMath
{
    public const double FadeS = 1.0;
    public const double GlitchS = 0.25;
    public const int GlitchHz = 20;
    public const double OutageShare = 0.2, OutageS = 0.15, OutageGain = 0.08, PulsePeriodS = 3.0;
    public const double CollapseShare = 0.08, CollapseS = 0.2, CollapseGain = 0.15;

    /// <summary>The chance per second that a glitch starts.</summary>
    public static double GlitchShare(string level) => level switch { "rare" => 0.05, "often" => 0.25, _ => 0 };

    private static double Smooth(double x)
    {
        x = Math.Clamp(x, 0, 1);
        return x * x * (3 - 2 * x);
    }

    /// <summary>Is an accident running? At most one per second, wholly inside it.</summary>
    private static bool Burst(int seed, double t, double share, double length)
    {
        double k = Math.Floor(t);
        int slot = unchecked((int)(long)(2 * k));
        if (WindowGlowMath.Hash01(seed, slot) >= share) return false;
        double start = (1 - length) * WindowGlowMath.Hash01(seed, unchecked(slot + 1));
        return start <= t - k && t - k < start + length;
    }

    private static double Channel(string colour, int at)
    {
        double c = Convert.ToInt32(colour.Substring(at, 2), 16) / 255.0;
        return c <= .04045 ? c / 12.92 : Math.Pow((c + .055) / 1.055, 2.4);
    }

    public static ScreenState Screen(ScreenMotion m, double t)
    {
        int n = Math.Max(1, m.Frames);
        double k = Math.Floor(t / m.IntervalS);
        int frame = (int)(((long)k % n + n) % n), next = (frame + 1) % n;
        double mix = 0;
        if (n > 1 && m.Fade)
        {
            double fade = Math.Min(FadeS, m.IntervalS / 2);
            mix = Smooth((t - k * m.IntervalS - (m.IntervalS - fade)) / fade);
        }
        double offset = 0;
        if (m.Mode is "scroll" or "ticker")
        {
            double run = t * m.SpeedMps / m.RunM;
            offset = run - Math.Floor(run);
        }
        double gain = 1;
        if (m.Mode == "flicker")
        {
            gain = 0.825 + 0.175 * Math.Sin(2 * Math.PI * t / PulsePeriodS);
            if (Burst(m.Seed + 2, t, OutageShare, OutageS)) gain = OutageGain;
        }
        int glitch = Burst(m.Seed + 1, t, GlitchShare(m.Glitch), GlitchS) ? 1 + (int)((long)Math.Floor(t * GlitchHz) % 4096) : 0;
        double Blend(int at)
        {
            double a = Channel(m.Colors[frame], at);
            return a + (Channel(m.Colors[next], at) - a) * mix;
        }
        return new ScreenState(frame, next, mix, offset, gain, glitch, Blend(1), Blend(3), Blend(5));
    }

    public static HologramState Hologram(HologramMotion m, double t)
    {
        double turn = t / m.PeriodS;
        turn -= Math.Floor(turn);
        double gain = m.Flicker && Burst(m.Seed + 3, t, CollapseShare, CollapseS) ? CollapseGain : 1;
        return new HologramState(m.Mode == "turn" ? 360 * turn : 0,
                                 m.Mode == "bob" ? m.AmplitudeM * Math.Sin(2 * Math.PI * turn) : 0, gain);
    }
}
